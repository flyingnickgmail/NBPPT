"""Source-checked semantic diagrams and bounded model-selected placement."""
import json
import time
from pathlib import Path

from fastapi import HTTPException
from pydantic import Field

from .models import Diagram, DiagramDecision, Report, StrictModel


class PlannedDiagram(StrictModel):
    section_index: int = Field(ge=0, le=23)
    reason: str = Field(min_length=8, max_length=400)
    replace_index: int | None = Field(default=None, ge=0, le=5)
    diagram: Diagram | None = None


class DiagramPlan(StrictModel):
    sections: list[PlannedDiagram] = Field(min_length=1, max_length=24)


def validate_diagram(v, path, check, refs):
    from .evidence import number_tokens
    available=set(number_tokens(' '.join([n.quote for n in v.nodes]+[e.quote for e in v.edges])))
    if set(number_tokens(v.title+' '+v.question+' '+v.note))-available:
        raise ValueError('图解标题或说明增加了引文外数字。')
    if len({n.label for n in v.nodes}) != len(v.nodes):
        raise ValueError('图解节点名称不能重复。')
    if v.form in {'sequence', 'layers', 'ladder'}:
        check('', v.order_quote, path=path, field='order_quote')
    if v.form == 'hub' and len(v.nodes) < 3:
        raise ValueError('中心辐射图至少需要一个中心与两个相关对象。')
    if v.form in {'relation', 'hub', 'sequence'} and not v.edges:
        raise ValueError('关系与顺序图必须有逐条来源支持的连线。')
    for i, n in enumerate(v.nodes):
        check(n.label+' '+n.detail+' '+n.scope, n.quote, path=f'{path}/nodes/{i}', field='detail')
        refs(n.source_ids)
    edges=set()
    connected={0}
    for i, e in enumerate(v.edges):
        if max(e.origin, e.target) >= len(v.nodes) or e.origin == e.target:
            raise ValueError('图解连线必须引用两个不同的已有节点。')
        key=(e.origin,e.target)
        if key in edges:
            raise ValueError('图解不能重复连接相同对象。')
        edges.add(key)
        if v.form == 'hub' and e.origin != 0 and e.target != 0:
            raise ValueError('中心辐射图的关系必须连接中心对象。')
        if v.form in {'relation','hub'} and e.meaning == 'sequence':
            raise ValueError('并列关系不能自动改成先后流程。')
        if v.form == 'sequence' and (e.meaning != 'sequence' or e.target != e.origin+1):
            raise ValueError('顺序图必须逐项相邻，且每个顺序有原文证据。')
        check(e.label, e.quote, path=f'{path}/edges/{i}', field='label')
        refs(e.source_ids)
    if v.form == 'sequence' and edges != {(i,i+1) for i in range(len(v.nodes)-1)}:
        raise ValueError('顺序图缺少相邻步骤的来源关系。')
    if v.form in {'relation','hub'}:
        for _ in v.nodes:
            for a,b in edges:
                if a in connected or b in connected:
                    connected.update((a,b))
        if len(connected) != len(v.nodes):
            raise ValueError('关系图不能放置没有关系依据的装饰节点。')


def validate_decisions(report):
    if not report.diagram_decisions:
        return  # Backward compatible imports and local typesetting.
    seen=set()
    for d in report.diagram_decisions:
        if d.section_index in seen or d.section_index >= len(report.sections):
            raise ValueError('自动选图决策章节重复或越界。')
        seen.add(d.section_index)
        if d.visual_index is not None:
            visuals=report.sections[d.section_index].visuals
            if d.visual_index >= len(visuals) or visuals[d.visual_index].kind != 'diagram':
                raise ValueError('自动选图决策必须指向实际图解。')
    if seen != set(range(len(report.sections))):
        raise ValueError('自动选图必须检查每节，允许有依据地选择不补图。')


def apply_diagram_plan(report: Report, content: str, plan: DiagramPlan) -> Report:
    from .evidence import validate_evidence
    candidate=report.model_copy(deep=True)
    decisions=[]
    changed=False
    for p in plan.sections:
        if p.section_index >= len(candidate.sections):
            raise ValueError('选图章节越界。')
        section=candidate.sections[p.section_index]
        index=None
        if p.diagram is None:
            if p.replace_index is not None:
                raise ValueError('选择不补图时不能指定替换图。')
        else:
            if p.replace_index is None:
                if len(section.visuals) >= 6:
                    raise ValueError('每节图形已满，应明确替换冗余图。')
                index=len(section.visuals)
                section.visuals.append(p.diagram)
            else:
                if p.replace_index >= len(section.visuals):
                    raise ValueError('替换图解索引越界。')
                index=p.replace_index
                # Measurements and dated plans may not be silently dropped for a diagram.
                if section.visuals[index].kind not in {'matrix','membership','contrast','evidence_strip','mechanism','diagram'}:
                    raise ValueError('不能用定性图解替换数值图或时间计划。')
                section.visuals[index]=p.diagram
            section.reading=None
            changed=True
        decisions.append(DiagramDecision(section_index=p.section_index,visual_index=index,reason=p.reason))
    candidate.diagram_decisions=decisions
    if changed:
        candidate.editorial=candidate.story=candidate.spatial=None
    validate_evidence(candidate,content)
    return candidate


async def design_diagrams(report, content, invoke, deadline=None):
    """The model, not keywords or report-specific code, chooses need and form."""
    from .generator import save_checkpoint
    from .evidence import validate_evidence
    validate_evidence(report, content)
    deadline=deadline or time.monotonic()+600
    prompt=Path(__file__).with_name('diagram_prompt.txt').read_text()
    from .editorial_skill import skill_reference
    prompt+='\n'+skill_reference('diagram-policy.md')
    prompt+='\n当前报告（不可重写正文、数值与来源）：\n'+report.model_dump_json()
    prompt+='\n<material>\n'+content+'\n</material>'
    for attempt in range(2):
        remaining=deadline-time.monotonic()
        if remaining < 15:
            raise HTTPException(504,'正文已保留，自动选图尚未完成；没有使用手工样图代替。')
        plan=await invoke(prompt,DiagramPlan,min(300,remaining))
        try:
            candidate=apply_diagram_plan(report,content,plan)
            save_checkpoint(candidate,content,'diagrams')
            return candidate
        except ValueError as exc:
            if attempt: raise
            prompt+='\n上一轮设计：'+plan.model_dump_json()
            prompt+='\n结构或引文未通过，请修复全部列出问题：'+json.dumps(getattr(exc,'issues',str(exc)),ensure_ascii=False)[:12000]
    raise ValueError('自动选图未完成。')
