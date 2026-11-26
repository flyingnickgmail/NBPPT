"""Authenticated NB PPT report workspace, reusing the report studio engine.

Reports use the model account installed on the gateway host. They do not enter
the PPT/video credit settlement pipeline, whose delivery contract is different.
"""
import asyncio
import base64
import hashlib
import json
import os
import re
import shutil
import tempfile
import time
import uuid
from pathlib import Path
from typing import Optional
from urllib.parse import parse_qs, urlencode

from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from pydantic import BaseModel, Field

from gateway.auth import secure_cookie
from gateway.config import BASE_DIR
from gateway.report_shares import SHARE_COOKIE, ShareStore, render_gone_html, render_passcode_gate_html
from tools.report_studio.app import STATIC, _list_brand_packs, export_html, local_report
from tools.report_studio.doc_parser import MAX_UPLOAD_BYTES, parse_uploaded_document
from tools.report_studio.evidence import validate_evidence
import inspect
from tools.report_studio.generator import ai_report, design_editorial, design_reading, refine_report
from tools.report_studio.models import ExportInput, GenerateInput
from tools.report_studio.overview import validate_overview
from tools.report_studio.overview_generation import create_overview
from tools.report_studio.pptx_exporter import audit_pptx_bytes, export_pptx_bytes
from tools.report_studio.quality import review_report


API = '/api/reports'
router = APIRouter()


def _available_report_provider() -> Optional[str]:
    preferred = os.getenv('REPORT_PROVIDER', '').strip().lower()
    if preferred in ('agy', 'gemini', 'codex', 'claude', 'glm'):
        cmd = 'glm-run' if preferred == 'glm' else preferred
        return preferred if shutil.which(cmd) else None
    order = ('agy', 'gemini', 'codex', 'claude', 'glm-run') if preferred == 'auto' else ('codex', 'agy', 'gemini', 'claude', 'glm-run')
    for cmd in order:
        if shutil.which(cmd):
            return 'glm' if cmd == 'glm-run' else cmd
    return None


class CreateShareRequest(BaseModel):
    ttl_hours: Optional[int] = Field(default=168, ge=1, le=8760)
    passcode: str = Field(default='', max_length=32)


def platform_html(data: ExportInput) -> str:
    # Only trusted, server-owned routing configuration is injected; material is
    # escaped by the shared exporter. Offline downloads omit this configuration.
    return export_html(data).replace('<body>', '<body><script>window.ReportStudioConfig={apiBase:"/api/reports",platform:true};</script>', 1)


class ReportWorkspace:
    def __init__(self, root: Path):
        self.root = root
        self.tasks = {}
        self.lock = asyncio.Lock()

    def folder(self, key: str) -> Path:
        if not re.fullmatch(r'[a-f0-9]{32}', key):
            raise HTTPException(404, '报告不存在')
        folder = self.root / key
        if folder.is_symlink() or not folder.resolve().is_relative_to(self.root.resolve()):
            raise HTTPException(404, '报告不存在')
        return folder

    @staticmethod
    def write(path: Path, data: dict):
        temp = path.with_suffix('.tmp')
        temp.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
        temp.replace(path)

    def owned(self, key: str, owner: str) -> dict:
        try:
            folder = self.folder(key)
            path = folder / 'status.json'
            if path.is_symlink():
                raise ValueError('unsafe metadata')
            status = json.loads(path.read_text())
        except (OSError, ValueError):
            raise HTTPException(404, '报告不存在')
        if status.get('owner') != owner:
            raise HTTPException(404, '报告不存在')
        if status['state'] not in {'completed', 'failed'} and key not in self.tasks:
            status.update(state='failed', message='服务已重启，原材料保留；请重新生成。')
            self.write(path, status)
        return status

    @staticmethod
    def public(status: dict) -> dict:
        return {k: v for k, v in status.items() if k not in {'owner', 'sha256', 'input_sha256'}}

    def create(self, owner: str, title: str, kind: str) -> dict:
        key = uuid.uuid4().hex
        folder = self.folder(key)
        folder.mkdir(parents=True, exist_ok=False)
        status = dict(id=key, owner=owner, title=title or '研究报告', kind=kind,
                      created_at=time.time(), state='planning', message='正在准备材料')
        self.write(folder / 'status.json', status)
        return status

    def save(self, status: dict, data: ExportInput):
        html = export_html(data)  # Evidence and artwork version validation.
        folder = self.folder(status['id'])
        raw = data.model_dump_json(indent=2).encode()
        (folder / 'report.json').write_bytes(raw)
        (folder / 'report.html').write_text(html, encoding='utf-8')
        status.update(state='completed', message='报告已保存，请核阅内容后分享。',
                      title=data.report.title, sha256=hashlib.sha256(raw).hexdigest(),
                      preview_url=f"{API}/preview/{status['id']}")
        self.write(folder / 'status.json', status)

    def result(self, key: str, owner: str) -> ExportInput:
        status = self.owned(key, owner)
        if status['state'] != 'completed':
            raise HTTPException(409, '报告尚未完成')
        path = self.folder(key) / 'report.json'
        try:
            if path.is_symlink():
                raise ValueError('unsafe artifact')
            raw = path.read_bytes()
            if hashlib.sha256(raw).hexdigest() != status['sha256']:
                raise ValueError('artifact changed')
            data = ExportInput.model_validate_json(raw)
            validate_evidence(data.report, data.content)
            validate_overview(data)
            return data
        except (OSError, ValueError):
            raise HTTPException(409, '报告文件已改变或无效，请重新生成')

    async def start(self, owner: str, title: str, kind: str, data):
        if self.lock.locked():
            raise HTTPException(409, '已有报告任务正在生成；完成后可继续，历史报告仍可阅读。')
        await self.lock.acquire()
        try:
            status = self.create(owner, title, kind)
            folder = self.folder(status['id'])
            raw = data.model_dump_json(indent=2).encode()
            (folder / 'input.json').write_bytes(raw)
            status['input_sha256'] = hashlib.sha256(raw).hexdigest()
            self.write(folder / 'status.json', status)
            self.tasks[status['id']] = asyncio.create_task(self.run(status, data))
        except Exception:
            self.lock.release()
            raise
        return {'id': status['id'], 'status_url': f"{API}/jobs/{status['id']}"}

    async def run(self, status: dict, data):
        key = status['id']
        folder = self.folder(key)

        async def progress(state, message, **extra):
            status.update(state=state, message=message)
            self.write(folder / 'status.json', status)

        try:
            if status['kind'] == 'overview':
                result = await create_overview(data, folder, progress)
            elif status['kind'] == 'continue':
                await progress('generating', '正在复审内容、选择图表与编排读图')
                data.overview = None
                data.report = await refine_report(data.report, data.content)
                data.report = await design_reading(data.report, data.content)
                data.mode = 'ai'
                result = data
            elif data.mode == 'local':
                result = ExportInput(report=local_report(data.content, data.title), content=data.content,
                                     mode='local', theme=data.theme, brand_id=data.brand_id,
                                     hero_style=getattr(data, 'hero_style', 'auto'))
            else:
                await progress('generating', '正在审题、组织内容并核对图表证据')
                if "engine_mode" in inspect.signature(ai_report).parameters:
                    report = await ai_report(data.content, data.title, engine_mode=getattr(data, "engine_mode", "dual"))
                else:
                    report = await ai_report(data.content, data.title)
                # Long materials already receive these passes in ai_report.
                if len(data.content) < 12000:
                    await progress('composing', '正在编排图表叙事与报告封面')
                    report = await design_reading(report, data.content)
                    report = await design_editorial(report, data.content)
                result = ExportInput(report=report, content=data.content, mode='ai', theme=data.theme,
                                     brand_id=data.brand_id, hero_style=getattr(data, 'hero_style', 'auto'))
            self.save(status, result)
        except asyncio.CancelledError:
            await progress('failed', '服务中断，输入及已保存报告保留，请重试。')
            raise
        except Exception as exc:
            message = exc.detail if isinstance(exc, HTTPException) and isinstance(exc.detail, str) else '生成或校验未通过；输入及原报告保留，请重试。'
            await progress('failed', message)
        finally:
            self.tasks.pop(key, None)
            self.lock.release()

    async def shutdown(self):
        tasks = list(self.tasks.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        # A task cancelled before its coroutine first runs cannot execute its
        # finally block. Finish those records and release their lock here.
        for key in list(self.tasks):
            path = self.folder(key) / 'status.json'
            status = json.loads(path.read_text())
            status.update(state='failed', message='服务中断，输入及已保存报告保留，请重试。')
            self.write(path, status)
            self.tasks.pop(key, None)
        if self.lock.locked():
            self.lock.release()


workspace = ReportWorkspace(BASE_DIR / 'workspace' / 'reports')
share_store = ShareStore(BASE_DIR / 'workspace' / 'report_shares')


def owner(request: Request) -> str:
    # The gateway middleware authenticates every /api/ route and report asset.
    principal = getattr(request.state, 'principal', None)
    if not principal:
        raise HTTPException(401, '请先登录 NB PPT')
    return principal['user_id']


@router.get('/reports', response_class=HTMLResponse)
@router.get('/reports/', response_class=HTMLResponse, include_in_schema=False)
async def studio(request: Request):
    owner(request)
    html = (STATIC / 'index.html').read_text()
    html = html.replace('/static/', '/reports/static/')
    html = html.replace('<body>', '<body class="platform-report"><script>window.ReportStudioConfig={apiBase:"/api/reports",platform:true};</script>', 1)
    html = html.replace('灵动报告实验室', 'NB PPT · 研究报告').replace('灵动<span>报告实验室</span>', 'NB PPT<span>研究报告</span>')
    html = html.replace('本机运行 · 原型版', '友车科技 · 研究报告').replace('原理与使用 ↗', '返回 NB PPT ↗')
    html = html.replace('href="/reports/static/guide.html"', 'href="/"')
    html = html.replace('调用本机已登录的 Codex', '按材料组织观点与图表').replace('材料会发往 Codex 配置的模型服务，使用现有账户额度。', '使用服务端已配置的模型账户额度，报告与分享图分别生成。')
    html = html.replace('全景图任务会在本机保存输入、设计与生成结果，使用已登录模型的账户额度。', '任务输入、设计与结果保存在当前账户的报告中，使用服务端模型账户额度。')
    html = html.replace('</aside>', '<section class="report-history"><h2>我的报告</h2><p id="report-history" role="status">正在读取历史报告…</p></section></aside>', 1)
    return HTMLResponse(html)


@router.get('/reports/static/{asset:path}')
async def static_asset(asset: str, request: Request):
    owner(request)
    path = (STATIC / asset).resolve()
    if not path.is_relative_to(STATIC.resolve()) or not path.is_file():
        raise HTTPException(404)
    from fastapi.responses import FileResponse
    return FileResponse(path)


@router.get(API + '/health')
async def health(request: Request):
    owner(request)
    provider = _available_report_provider()
    return {'status': 'ok', 'codex_installed': bool(shutil.which('codex')), 'provider': provider,
            'ai_ready': bool(provider), 'platform': True, 'limit': 60000, 'version': '0.32.0',
            'busy': workspace.lock.locked()}


@router.get(API + '/brands')
async def brands(request: Request):
    owner(request)
    return {'brands': _list_brand_packs()}


@router.get(API + '/sample')
async def sample(request: Request):
    owner(request)
    return json.loads((STATIC.parent / 'sample.json').read_text())


@router.post(API + '/generate', status_code=202)
async def generate(data: GenerateInput, request: Request):
    return await submit_generation(data, owner(request))


async def submit_generation(data: GenerateInput, user: str):
    if not data.content.strip():
        raise HTTPException(422, '请先输入材料')
    if data.mode == 'ai' and not _available_report_provider():
        raise HTTPException(503, '报告运行节点未找到可用订阅模型 CLI，请在该节点配置模型账户，或先使用原文排版。')
    return await workspace.start(user, data.title, 'generate', data)


@router.post(API + '/continue', status_code=202)
async def continue_report(data: ExportInput, request: Request):
    validate_evidence(data.report, data.content)
    return await workspace.start(owner(request), data.report.title, 'continue', data)


@router.post(API + '/overview', status_code=202)
async def overview(data: ExportInput, request: Request):
    validate_evidence(data.report, data.content)
    data.overview = None
    return await workspace.start(owner(request), data.report.title, 'overview', data)


@router.get(API + '/jobs')
async def history(request: Request):
    return list_reports(owner(request))


def list_reports(user: str):
    items = []
    for path in workspace.root.glob('*/status.json'):
        try:
            status = workspace.owned(path.parent.name, user)
            items.append(workspace.public(status))
        except HTTPException:
            continue
    return {'items': sorted(items, key=lambda s: s['created_at'], reverse=True)[:20]}


@router.get(API + '/jobs/{key}')
@router.get(API + '/overview/{key}')
async def status(key: str, request: Request):
    return workspace.public(workspace.owned(key, owner(request)))


@router.get(API + '/jobs/{key}/result')
@router.get(API + '/overview/{key}/result')
async def result(key: str, request: Request):
    return workspace.result(key, owner(request)).model_dump()


def _cached_report_pptx(key: str, user: str, *, compact: bool = False, template_id: str = ""):
    status = workspace.owned(key, user)
    data = workspace.result(key, user)
    folder = workspace.folder(key)
    safe_tpl = re.sub(r"[^a-zA-Z0-9_-]+", "_", str(template_id or "").strip()).strip("_")
    parts = ["report"]
    if safe_tpl:
        parts.append(safe_tpl)
    if compact:
        parts.append("compact")
    pptx_name = ".".join(parts) + ".pptx"
    pptx_file = folder / pptx_name
    hash_file = folder / f'{pptx_name}.sha256'
    expected_sha = status.get('sha256', '')
    if (
        pptx_file.is_file()
        and not pptx_file.is_symlink()
        and hash_file.is_file()
        and not hash_file.is_symlink()
        and hash_file.read_text(encoding='utf-8').strip() == expected_sha
    ):
        return data, pptx_file.read_bytes()
    raw = export_pptx_bytes(data, compact=compact, template_id=template_id)
    tmp_pptx = folder / f'{pptx_name}.tmp'
    tmp_pptx.write_bytes(raw)
    tmp_pptx.replace(pptx_file)
    hash_file.write_text(expected_sha, encoding='utf-8')
    return data, raw


@router.get(API + '/jobs/{key}/download')
async def download_report(key: str, request: Request):
    data = workspace.result(key, owner(request))
    return HTMLResponse(export_html(data), headers={'Content-Disposition': 'attachment; filename="research-report.html"'})


@router.get(API + '/jobs/{key}/download.pptx')
async def download_report_pptx(key: str, request: Request, compact: bool = False, template_id: str = ""):
    _, raw = _cached_report_pptx(key, owner(request), compact=compact, template_id=template_id)
    return Response(
        content=raw,
        media_type='application/vnd.openxmlformats-officedocument.presentationml.presentation',
        headers={'Content-Disposition': 'attachment; filename="research-report.pptx"'},
    )


@router.get(API + '/jobs/{key}/pptx-audit')
async def audit_report_pptx(key: str, request: Request, compact: bool = False, template_id: str = "", visual_qa: bool = False):
    _, raw = _cached_report_pptx(key, owner(request), compact=compact, template_id=template_id)
    audit = audit_pptx_bytes(raw)
    vqa = None
    if visual_qa:
        from worker.visual_qa import deterministic_slide_checks, render_pptx_to_pngs

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            pptx_path = tmp_dir / 'report.pptx'
            pptx_path.write_bytes(raw)
            pngs = render_pptx_to_pngs(pptx_path, tmp_dir / 'slides')
            vqa = deterministic_slide_checks(pngs, expected_count=audit['slide_count'], pptx_path=pptx_path)
    return {
        'job_id': key,
        'template_id': template_id,
        'compact': compact,
        'audit': audit,
        'visual_qa': vqa,
    }


@router.post(API + '/parse-file')
async def parse_report_file(request: Request, file: UploadFile = File(...)):
    owner(request)
    try:
        raw = await file.read(MAX_UPLOAD_BYTES + 1)
        return parse_uploaded_document(file.filename or 'document.txt', raw)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get(API + '/jobs/{key}/input')
async def saved_input(key: str, request: Request):
    status = workspace.owned(key, owner(request))
    path = workspace.folder(key) / 'input.json'
    try:
        if path.is_symlink():
            raise ValueError('unsafe input')
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != status['input_sha256']:
            raise ValueError('input changed')
        model = GenerateInput if status['kind'] == 'generate' else ExportInput
        return model.model_validate_json(raw).model_dump()
    except (OSError, ValueError, KeyError):
        raise HTTPException(409, '原始输入不可用，请重新导入材料')


@router.post(API + '/preview')
async def preview(data: ExportInput, request: Request):
    # Imports become owned, immutable snapshots; never accept a client owner ID.
    export_html(data)
    user = owner(request)
    digest = hashlib.sha256(data.model_dump_json(indent=2).encode()).hexdigest()
    for path in workspace.root.glob('*/status.json'):
        try:
            existing = workspace.owned(path.parent.name, user)
            if existing.get('sha256') == digest and existing['state'] == 'completed':
                workspace.result(existing['id'], user)
                return {'url': existing['preview_url'], 'id': existing['id']}
        except HTTPException:
            continue
    status = workspace.create(user, data.report.title, 'import')
    workspace.save(status, data)
    return {'url': status['preview_url'], 'id': status['id']}


@router.post(API + '/jobs/{key}/share')
async def create_report_share(key: str, req: CreateShareRequest, request: Request):
    user = owner(request)
    data = workspace.result(key, user)
    return share_store.create_share(
        user,
        key,
        data.report.title,
        ttl_hours=req.ttl_hours,
        passcode=req.passcode,
    )


@router.get(API + '/jobs/{key}/shares')
async def list_report_shares(key: str, request: Request):
    user = owner(request)
    workspace.owned(key, user)
    return {'items': share_store.list_shares(user, job_id=key)}


@router.delete(API + '/shares/{token}')
async def revoke_report_share(token: str, request: Request):
    user = owner(request)
    revoked = share_store.revoke_share(token, user)
    if not revoked:
        raise HTTPException(404, '分享链接不存在')
    return {'revoked': True, 'token': token, 'share': revoked}


def _load_active_share(token: str):
    record = share_store.get_share(token)
    if not record:
        return None, HTMLResponse(render_gone_html('该分享链接不存在或已被清理'), status_code=404)
    ok, reason = share_store.is_active(record)
    if not ok:
        return None, HTMLResponse(render_gone_html(reason), status_code=410)
    return record, None


@router.get('/s/{token}', response_class=HTMLResponse, include_in_schema=False)
async def read_shared_report(token: str, request: Request):
    record, err_resp = _load_active_share(token)
    if err_resp:
        return err_resp
    if record.get('has_passcode') and not share_store.check_cookie_value(
        token, record, request.cookies.get(SHARE_COOKIE, '')
    ):
        return HTMLResponse(render_passcode_gate_html(token, record.get('title', '交互研究报告')))
    try:
        data = workspace.result(record['job_id'], record['owner'])
    except HTTPException:
        return HTMLResponse(render_gone_html('关联报告已失效或未通过完整性校验'), status_code=410)
    share_store.record_view(token)
    return HTMLResponse(export_html(data))


@router.post('/s/{token}/verify', response_class=HTMLResponse, include_in_schema=False)
async def verify_shared_report(token: str, request: Request):
    record, err_resp = _load_active_share(token)
    if err_resp:
        return err_resp
    raw_body = await request.body()
    ctype = (request.headers.get('content-type') or '').lower()
    passcode = ''
    if 'application/json' in ctype:
        try:
            payload = json.loads(raw_body.decode('utf-8') or '{}')
            if isinstance(payload, dict):
                passcode = str(payload.get('passcode', ''))
        except Exception:
            passcode = ''
    else:
        parsed = parse_qs(raw_body.decode('utf-8', errors='ignore'))
        passcode = (parsed.get('passcode') or [''])[0]
    if not share_store.verify_passcode(record, passcode):
        return HTMLResponse(
            render_passcode_gate_html(token, record.get('title', '交互研究报告'), error='访问口令不正确，请重新输入'),
            status_code=403,
        )
    response = RedirectResponse(f'/s/{token}', status_code=303)
    response.set_cookie(
        SHARE_COOKIE,
        share_store.issue_cookie_value(token, record),
        httponly=True,
        secure=secure_cookie() and request.url.scheme == 'https',
        samesite='lax',
        path=f'/s/{token}',
        max_age=8 * 3600,
    )
    return response


@router.get(API + '/preview/{key}')
async def read_preview(key: str, request: Request):
    return HTMLResponse(platform_html(workspace.result(key, owner(request))))


@router.get(API + '/preview/{key}/overview.png')
async def download_overview(key: str, request: Request):
    data = workspace.result(key, owner(request))
    if not data.overview:
        raise HTTPException(404, '本报告尚无分享图')
    return Response(base64.b64decode(data.overview.data_url.split(',', 1)[1]), media_type='image/png',
                    headers={'Content-Disposition': 'attachment; filename="report-overview.png"'})


@router.post(API + '/export')
async def export(data: ExportInput, request: Request):
    owner(request)
    return HTMLResponse(export_html(data))


@router.post(API + '/export-pptx')
async def export_pptx(data: ExportInput, request: Request, compact: bool = False, template_id: str = ""):
    owner(request)
    return Response(
        content=export_pptx_bytes(data, compact=compact, template_id=template_id),
        media_type='application/vnd.openxmlformats-officedocument.presentationml.presentation',
        headers={'Content-Disposition': 'attachment; filename="research-report.pptx"'},
    )


@router.post(API + '/review')
async def review(data: ExportInput, request: Request):
    owner(request)
    return review_report(data.report, data.content)


REPORT_MCP_TOOLS = [
    {'name': 'generate_research_report',
     'description': '根据有来源的材料生成交互研究报告。返回后台任务编号；使用报告运行节点现有模型账户额度，与PPT/视频积分结算分开。',
     'inputSchema': GenerateInput.model_json_schema()},
    {'name': 'get_research_report',
     'description': '不传job_id时列出当前账户报告；传编号时读取状态，完成后返回报告摘要和下载地址。',
     'inputSchema': {'type': 'object', 'properties': {'job_id': {'type': 'string'}}, 'additionalProperties': False}},
    {'name': 'generate_report_share_image',
     'description': '根据当前账户已保存报告自动设计分享图，创建独立任务；不覆盖原报告。',
     'inputSchema': {'type': 'object', 'properties': {'job_id': {'type': 'string'}}, 'required': ['job_id'], 'additionalProperties': False}},
    {'name': 'continue_research_report',
     'description': '从当前账户的已保存报告继续内容复审与图表叙事编排，创建新版本。',
     'inputSchema': {'type': 'object', 'properties': {'job_id': {'type': 'string'}}, 'required': ['job_id'], 'additionalProperties': False}},
    {'name': 'export_report_pptx',
     'description': '从已保存且通过引文校验的交互研究报告直接导出同源 16:9 咨询级 .pptx（零二次大模型改写，带讲稿备注与矢量图表）。',
     'inputSchema': {
         'type': 'object',
         'properties': {
             'job_id': {'type': 'string'},
             'template_id': {'type': 'string'},
             'compact': {'type': 'boolean'},
         },
         'required': ['job_id'],
         'additionalProperties': False,
     }},
]
REPORT_MCP_TOOLS[0]['inputSchema']['properties']['mode']['default'] = 'ai'


async def execute_report_tool(user: str, name: str, arguments: dict):
    if name == 'generate_research_report':
        return await submit_generation(GenerateInput.model_validate({'mode': 'ai', **arguments}), user)
    key = arguments.get('job_id')
    if name == 'get_research_report':
        if not key:
            return list_reports(user)
        state = workspace.public(workspace.owned(key, user))
        if state['state'] == 'completed':
            data = workspace.result(key, user)
            state.update(summary=data.report.summary,
                         html_url=f'{API}/jobs/{key}/download',
                         pptx_url=f'{API}/jobs/{key}/download.pptx',
                         result_url=f'{API}/jobs/{key}/result',
                         image_url=f'{API}/preview/{key}/overview.png' if data.overview else None)
        return state
    if name == 'export_report_pptx':
        tpl = str(arguments.get('template_id') or '')
        cmpct = bool(arguments.get('compact', False))
        data, raw = _cached_report_pptx(key or '', user, compact=cmpct, template_id=tpl)
        qp = {}
        if tpl:
            qp['template_id'] = tpl
        if cmpct:
            qp['compact'] = 'true'
        qs = f'?{urlencode(qp)}' if qp else ''
        return {
            'job_id': key,
            'title': data.report.title,
            'template_id': tpl,
            'compact': cmpct,
            'pptx_url': f'{API}/jobs/{key}/download.pptx{qs}',
            'audit': audit_pptx_bytes(raw),
        }
    if name in {'generate_report_share_image', 'continue_research_report'}:
        data = workspace.result(key or '', user)
        data.overview = None
        kind = 'overview' if name == 'generate_report_share_image' else 'continue'
        return await workspace.start(user, data.report.title, kind, data)
    raise ValueError('Unknown report tool')
