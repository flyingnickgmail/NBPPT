"""Regression tests for GLM-5.4 subscription routing, agy large-schema fallback, Dual-Core narrative polish, and 6-layout PPT art direction."""
import asyncio
import json

import pytest
from pydantic import BaseModel, Field, ValidationError, create_model

from gateway import config as gw_config
from gateway import deepseek_compiler, reports, subscription_router
from gateway.main import CoProduceRequest
from tools.report_studio import app as report_app
from tools.report_studio import generator
from tools.report_studio.evidence import validate_evidence
from tools.report_studio.models import GenerateInput, Report, Section, Source
from tools.report_studio.quality import review_report


CONTENT = (
    "某华东汽车门店经营诊断材料：进厂1000台，其中成交350台，流失650台。"
    "A项漏损40万元，B项漏损30万元，C项漏损10万元。"
    "当前工位利用率61.4%，单车产值基准2000元。"
)


def _sample_report() -> Report:
    return Report(
        title="华东门店经营诊断与改善方案",
        subtitle="基于进厂1000台的漏损排查（草稿）",
        summary="进厂1000台成交350台，存在40万元A项漏损，需要先核对去重口径后再推演。",
        metrics=[],
        sources=[Source(id="S1", label="门店诊断台账", url="")],
        sections=[
            Section(
                label="一、现状诊断",
                title="A项漏损40万元与650台流失",
                paragraphs=["进厂1000台成交350台，流失650台；当前工位利用率61.4%，需要先核对去重口径。"],
                bullets=["A项漏损40万元占比最大", "单车产值基准2000元"],
                visuals=[
                    {
                        "kind": "concentration",
                        "title": "三项漏损金额帕累托分布",
                        "unit": "万元",
                        "basis": "同一诊断口径下的月度漏损金额",
                        "items": [
                            {"label": "A项漏损", "value": 40, "quote": "A项漏损40万元", "source_ids": ["S1"]},
                            {"label": "B项漏损", "value": 30, "quote": "B项漏损30万元", "source_ids": ["S1"]},
                            {"label": "C项漏损", "value": 10, "quote": "C项漏损10万元", "source_ids": ["S1"]},
                        ],
                        "source_ids": ["S1"],
                    }
                ],
                source_ids=["S1"],
            )
        ],
    )


class _SmallPlan(BaseModel):
    status: str
    sum_val: int


class _FakeSubprocess:
    def __init__(self, stdout_data: bytes):
        self._stdout = stdout_data
        self.returncode = 0

    async def communicate(self, input=None):
        return (self._stdout, b"")

    def kill(self):
        return None

    async def wait(self):
        return self.returncode


def test_glm_channel_detection_flags_and_no_secret_leak(tmp_path, monkeypatch):
    fake_home = tmp_path / "home"
    bin_dir = fake_home / "bin"
    cfg_dir = fake_home / ".config" / "glm-run"
    bin_dir.mkdir(parents=True)
    cfg_dir.mkdir(parents=True)

    glm_bin = bin_dir / "glm-run"
    glm_bin.write_text("#!/bin/sh\necho READY\n", encoding="utf-8")
    glm_bin.chmod(0o755)
    (cfg_dir / "config.json").write_text(
        json.dumps({"api_key": "sk-super-secret-glm-99999", "model": "GLM-5.4"}),
        encoding="utf-8",
    )
    (cfg_dir / "runs.jsonl").write_text('{"ts": "2026-11-25T00:00:00Z", "ok": true}\n', encoding="utf-8")

    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("PATH", f"{bin_dir}:/usr/bin:/bin")
    monkeypatch.delenv("GLM_RUN_BIN", raising=False)
    monkeypatch.setattr(gw_config, "GLM_RUN_BIN_CANDIDATES", [str(glm_bin)])
    monkeypatch.setattr(
        subscription_router,
        "_resolve_bin",
        lambda env_name, cmd_name, fallbacks: str(glm_bin) if cmd_name == "glm-run" else "",
    )

    cli_status = gw_config.detect_local_cli_accounts()
    assert cli_status["glm_installed"] is True
    assert cli_status["glm_bin"] == str(glm_bin)
    assert "sk-super-secret-glm-99999" not in json.dumps(cli_status, ensure_ascii=False)

    channels = subscription_router.detect_subscription_channels()
    assert channels["glm"]["available"] is True
    assert "sk-super-secret-glm-99999" not in json.dumps(channels, ensure_ascii=False)

    recorded_cmds = []

    async def fake_exec(*cmd, **kwargs):
        recorded_cmds.append(list(cmd))
        return _FakeSubprocess(json.dumps({"status": "ok", "sum_val": 42}).encode("utf-8"))

    monkeypatch.setattr(subscription_router.asyncio, "create_subprocess_exec", fake_exec)
    res = asyncio.run(
        subscription_router.invoke_structured_subscription(
            "只返回JSON",
            _SmallPlan,
            role="chinese_editorial",
            provider="glm",
            timeout=30,
        )
    )
    assert res.status == "ok" and res.sum_val == 42
    assert recorded_cmds
    cmd = recorded_cmds[0]
    assert "glm-run" in cmd[0]
    assert "-m" in cmd and "GLM-5.4" in cmd
    assert "--mode" in cmd and "plan" in cmd
    assert "--disallowed-tools" in cmd
    assert "Bash,Edit,Write,Read,Glob,Grep,WebSearch,Task" in cmd
    assert "--cwd" in cmd


def test_agy_large_schema_omits_json_schema_flag(tmp_path, monkeypatch):
    agy_bin = tmp_path / "agy"
    agy_bin.write_text("#!/bin/sh\necho ok\n", encoding="utf-8")
    agy_bin.chmod(0o755)

    monkeypatch.setattr(
        subscription_router,
        "_resolve_bin",
        lambda env_name, cmd_name, fallbacks: str(agy_bin) if cmd_name == "agy" else "",
    )

    large_fields = {
        f"field_{i:02d}": (
            str,
            Field(
                default="v",
                description=f"Structured consulting field index {i} " + ("detail " * 28),
            ),
        )
        for i in range(60)
    }
    LargePlan = create_model("_LargePlan", **large_fields)
    schema_text = json.dumps(LargePlan.model_json_schema(), ensure_ascii=False)
    assert len(schema_text) > 12000

    recorded_cmds = []
    recorded_inputs = []

    async def fake_exec(*cmd, **kwargs):
        cmd_list = list(cmd)
        recorded_cmds.append(cmd_list)

        class _CapturingProc(_FakeSubprocess):
            async def communicate(self, input=None):
                recorded_inputs.append(input.decode("utf-8", errors="replace") if input else "")
                return (self._stdout, b"")

        if any("field_59" in str(part) for part in cmd_list):
            payload = {f"field_{i:02d}": "ok" for i in range(60)}
        else:
            payload = {"status": "ok", "sum_val": 7}
        return _CapturingProc(json.dumps(payload).encode("utf-8"))

    monkeypatch.setattr(subscription_router.asyncio, "create_subprocess_exec", fake_exec)

    res_small = asyncio.run(
        subscription_router.invoke_structured_subscription(
            "small prompt",
            _SmallPlan,
            provider="agy",
            timeout=30,
        )
    )
    assert res_small.sum_val == 7
    assert "--json-schema" in recorded_cmds[0]

    res_large = asyncio.run(
        subscription_router.invoke_structured_subscription(
            "large prompt",
            LargePlan,
            provider="agy",
            timeout=30,
        )
    )
    assert getattr(res_large, "field_59") == "ok"
    large_cmd = recorded_cmds[1]
    assert "--json-schema" not in large_cmd
    combined_prompt = " ".join(str(x) for x in large_cmd) + " " + (recorded_inputs[1] if len(recorded_inputs) > 1 else "")
    assert "field_59" in combined_prompt


def test_polish_chinese_narrative_applies_clean_patch_and_rolls_back_hallucination(monkeypatch):
    base_report = _sample_report()

    async def fake_invoke_clean(prompt, model_cls, timeout, **kwargs):
        assert kwargs.get("role") == "chinese_editorial"
        return generator.Corrections(
            patches=[
                generator.Correction(
                    path="/summary",
                    text="先把A项漏损40万元堵住，再重点拉升350台成交与61.4%工位利用率。",
                ),
                generator.Correction(
                    path="/sections/0/paragraphs/0",
                    text="进厂1000台仅成交350台、流失650台；优先封堵40万元A项漏损，同步把61.4%工位利用率拉上来。",
                ),
            ]
        )

    monkeypatch.setattr(generator, "invoke", fake_invoke_clean)
    polished = asyncio.run(generator.polish_chinese_narrative(base_report, CONTENT, provider="glm"))
    assert "先把A项漏损40万元堵住" in polished.summary
    assert "先核对去重口径" not in polished.sections[0].paragraphs[0]
    validate_evidence(polished, CONTENT)
    review = review_report(polished, CONTENT)
    assert not any(f["code"] in {"headline_numbers", "body_numbers", "unit_expression"} for f in review["findings"])

    async def fake_invoke_hallucinated(prompt, model_cls, timeout, **kwargs):
        return generator.Corrections(
            patches=[
                generator.Correction(
                    path="/summary",
                    text="半年预计多赚999万元，毛利率飙升至88.8%。",
                )
            ]
        )

    monkeypatch.setattr(generator, "invoke", fake_invoke_hallucinated)
    rolled_back = asyncio.run(generator.polish_chinese_narrative(base_report, CONTENT, provider="glm"))
    assert rolled_back.summary == base_report.summary


def test_build_slide_image_prompt_six_distinct_layouts_and_anti_slop():
    palette = deepseek_compiler.VISUAL_PALETTES["gorden:mckinsey-style"]
    page_types = [
        "cover-hero",
        "executive-summary",
        "data-chart-split",
        "architecture-layers",
        "comparison-matrix",
        "phased-roadmap",
    ]
    prompts = {}
    for idx, pt in enumerate(page_types, start=1):
        slide = {
            "page_type": pt,
            "title": f"第{idx}页：核心结论",
            "visual_spec_cn": "左图右文对比展示40万漏损拆分与三步动作",
            "cards": [
                {"heading": "漏损排查", "metric": "40万元", "detail": "先抓头部漏损再扩展全店流程"},
                {"heading": "工位效率", "metric": "61.4%", "detail": "释放高产值工位给维修回流"},
            ],
        }
        prompts[pt] = deepseek_compiler._build_slide_image_prompt(slide, idx, len(page_types), palette)

    layout_lines = []
    for pt, text in prompts.items():
        line = next((ln for ln in text.splitlines() if ln.startswith("Specific layout composition (")), "")
        assert line, f"Missing Specific layout composition for {pt}"
        assert f"({pt}," in line
        layout_lines.append(line.split(": ", 1)[-1])
        assert "Anti-AI-slop rules:" in text
    assert len(set(layout_lines)) == 6

    fallback_prompt = deepseek_compiler._build_slide_image_prompt(
        {"page_type": "legacy-unknown-type", "title": "旧版兼容页", "cards": []},
        1,
        1,
        palette,
    )
    assert "(executive-summary," in fallback_prompt


def test_engine_mode_accepted_by_generate_and_coproduce_models(monkeypatch):
    for mode in ("dual", "codex", "glm", "agy", "auto"):
        gi = GenerateInput(content=CONTENT, engine_mode=mode)
        cp = CoProduceRequest(content=CONTENT, engine_mode=mode)
        assert gi.engine_mode == mode
        assert cp.engine_mode == mode

    assert GenerateInput(content=CONTENT).engine_mode == "dual"
    assert CoProduceRequest(content=CONTENT).engine_mode == "dual"

    with pytest.raises(ValidationError):
        GenerateInput(content=CONTENT, engine_mode="invalid_engine")
    with pytest.raises(ValidationError):
        CoProduceRequest(content=CONTENT, engine_mode="invalid_engine")

    monkeypatch.setattr(
        report_app.shutil,
        "which",
        lambda name: "/fake/bin/glm-run" if name == "glm-run" else None,
    )
    assert report_app._detect_report_provider() == "glm"
    monkeypatch.setattr(
        reports.shutil,
        "which",
        lambda name: "/fake/bin/glm-run" if name == "glm-run" else None,
    )
    assert reports._available_report_provider() == "glm"
    assert subscription_router.ROLE_ROUTING_DEFAULTS["chinese_editorial"][0] == "agy"
    assert "glm" in subscription_router.ROLE_ROUTING_DEFAULTS["chinese_editorial"]
