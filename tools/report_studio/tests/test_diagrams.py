import copy
import pytest
from pydantic import ValidationError

from tools.report_studio.models import Diagram, Report, Section, Source, ExportInput, Chart
from tools.report_studio.diagrams import DiagramPlan, apply_diagram_plan, design_diagrams
from tools.report_studio.evidence import validate_evidence
from tools.report_studio.app import export_html
from tools.report_studio.generator import strict_schema

Q='方案建议客户关联车辆，服务事项按车辆延续。L0只记录，L1提出建议，L2由人批准后执行。'


def diagram(form='relation'):
    return Diagram(kind='diagram',form=form,title='客户与车辆',question='客户和车辆如何关联？',
                   rationale='关系本身是阅读重点，图解比重复字段表更直接。',order_quote=Q if form in {'layers','ladder','sequence'} else '',
                   source_ids=['S'],nodes=[dict(label=label,detail=detail,nature='proposed',quote=Q,source_ids=['S'],icon=icon)
                   for label,detail,icon in [('客户','联系协调按客户进行','person'),('车辆','服务事项按车辆延续','vehicle')]],
                   edges=[dict(origin=0,target=1,label='关联',meaning='sequence' if form=='sequence' else 'related',quote=Q,source_ids=['S'])])


def report():
    return Report(title='服务方案',subtitle='',summary='拟采用的服务方案',metrics=[],sources=[Source(id='S',label='原材料',url='')],
                  sections=[Section(label='结构',title='身份与事项',paragraphs=['拟采用的结构。'],bullets=[],visuals=[]),
                            Section(label='说明',title='使用边界',paragraphs=['需要联合验证。'],bullets=[],visuals=[])])


def plan(v=None,replace=None):
    return DiagramPlan(sections=[dict(section_index=0,reason='对象之间的明确关系适合图解。',replace_index=replace,diagram=v),
                                 dict(section_index=1,reason='本节仅说明限定，正文已经足够。',replace_index=None,diagram=None)])


def test_checked_diagrams_have_evidence_and_never_accept_model_svg():
    r=report();r.sections[0].visuals=[diagram()];validate_evidence(r,Q)
    for field in ['svg','html','coordinates','weight']:
        with pytest.raises(ValidationError):Diagram.model_validate({**diagram().model_dump(),field:'arbitrary'})
    r.sections[0].visuals[0].nodes[0].quote='没有提供的原句'
    with pytest.raises(ValueError,match='引文'):validate_evidence(r,Q)


def test_rejects_new_numbers_in_nodes_headers_and_sources():
    r=report();r.sections[0].visuals=[diagram()]
    r.sections[0].visuals[0].nodes[0].detail='业绩增长99%'
    with pytest.raises(ValueError,match='数字'):validate_evidence(r,Q)
    r.sections[0].visuals=[diagram()];r.sections[0].visuals[0].title='增长99%'
    with pytest.raises(ValueError,match='数字'):validate_evidence(r,Q)
    r.sections[0].visuals=[diagram()];r.sections[0].visuals[0].edges[0].source_ids=['NEW']
    with pytest.raises(ValueError,match='来源'):validate_evidence(r,Q)


@pytest.mark.parametrize('change', ['self','range','duplicate','disconnected','fake_sequence'])
def test_invalid_relationships_are_blocked(change):
    r=report();v=diagram();r.sections[0].visuals=[v]
    if change=='self':v.edges[0].target=0
    if change=='range':v.edges[0].target=6
    if change=='duplicate':v.edges.append(v.edges[0].model_copy())
    if change=='disconnected':v.nodes.append(v.nodes[0].model_copy(update={'label':'额外对象'}))
    if change=='fake_sequence':v.edges[0].meaning='sequence'
    with pytest.raises(ValueError):validate_evidence(r,Q)


def test_layers_and_order_are_not_assumed_without_quotes():
    for form in ['layers','ladder','sequence']:
        r=report();v=diagram(form);r.sections[0].visuals=[v];validate_evidence(r,Q)
        v.order_quote=''
        with pytest.raises(ValueError):validate_evidence(r,Q)
    r=report();v=diagram('sequence');v.edges=[];r.sections[0].visuals=[v]
    with pytest.raises(ValueError):validate_evidence(r,Q)


def test_model_chooses_each_section_and_preserves_body_and_original():
    r=report();before=r.model_dump();result=apply_diagram_plan(r,Q,plan(diagram()))
    assert r.model_dump()==before
    assert result.sections[0].paragraphs==r.sections[0].paragraphs
    assert result.sources==r.sources and result.metrics==r.metrics
    assert result.diagram_decisions[0].visual_index==0
    assert result.diagram_decisions[1].visual_index is None
    missing=plan(diagram());missing.sections.pop()
    with pytest.raises(ValueError,match='每节'):apply_diagram_plan(r,Q,missing)
    duplicate=plan(diagram());duplicate.sections[1].section_index=0
    with pytest.raises(ValueError,match='重复'):apply_diagram_plan(r,Q,duplicate)
    no_diagram=apply_diagram_plan(r,Q,plan())
    assert not any(s.visuals for s in no_diagram.sections)


def test_a_diagram_cannot_erase_quantitative_evidence():
    r=report();r.sections[0].visuals=[Chart(kind='bar',title='现有数值',unit='项',points=[dict(label='原值',value=2,quote='原值2项')],steps=[])]
    with pytest.raises(ValueError,match='数值图'):apply_diagram_plan(r,Q,plan(diagram(),0))


def test_export_and_cover_use_the_shared_schema_and_inert_data():
    r=apply_diagram_plan(report(),Q,plan(diagram()))
    r.sections[0].visuals[0].nodes[0].label='<script>alert()</script>'
    h=export_html(ExportInput(report=r,content=Q))
    assert 'window.ReportDiagrams=' in h and '<script src=' not in h
    assert '<script>alert()</script>' not in h
    from tools.report_studio.editorial import evidence_catalog
    assert 'sections/0/visuals/0/nodes/0' in evidence_catalog(r)
    assert strict_schema(Diagram)['additionalProperties'] is False


@pytest.mark.anyio
async def test_planner_repairs_invalid_graph_without_hand_authored_fallback():
    calls=[]
    async def invoke(prompt,model,timeout):
        calls.append(prompt)
        bad=plan(diagram())
        if len(calls)==1:bad.sections[0].diagram.edges[0].target=6
        return bad
    result=await design_diagrams(report(),Q,invoke)
    assert len(calls)==2 and '<material>\n'+Q in calls[0]
    assert result.sections[0].visuals[0].edges[0].target==1
    async def fail(*args):raise RuntimeError('model unavailable')
    with pytest.raises(RuntimeError,match='unavailable'):await design_diagrams(report(),Q,fail)


@pytest.mark.anyio
async def test_regular_generation_automatically_runs_visual_planner(monkeypatch,business_question):
    import tools.report_studio.generator as g
    from tools.report_studio.business_question import BusinessQuestion
    seen=[]
    async def invoke(prompt,model,timeout,images=None):
        seen.append(model)
        if model is BusinessQuestion:return business_question
        if model is Report:return report()
        if model is DiagramPlan:return plan(diagram())
        raise AssertionError(model)
    monkeypatch.setattr(g,'invoke',invoke)
    result=await g.ai_report(Q,'')
    assert DiagramPlan in seen and result.diagram_decisions
    assert result.sections[0].visuals[0].kind=='diagram'
