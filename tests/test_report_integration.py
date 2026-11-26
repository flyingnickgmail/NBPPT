"""NB PPT report integration: real routing/auth/storage; model calls are stubbed."""
import asyncio
import hashlib
import json
import sqlite3
from pathlib import Path

import httpx
import pytest
from PIL import Image

from gateway import main, reports
from gateway.billing_tcc import BillingManager
from tools.report_studio.models import ExportInput
from tools.report_studio.overview import attach

KEY_A = 'report-test-a-' + 'a' * 40
KEY_B = 'report-test-b-' + 'b' * 40
HEADERS = {'Authorization': 'Bearer ' + KEY_A}


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.delenv('NBPPT_ADMIN_API_KEY', raising=False)
    manager = BillingManager(str(tmp_path / 'platform.db'), tmp_path / 'media')
    run(manager.initialize())
    with sqlite3.connect(manager.db_path) as db:
        for user, key in [('alice', KEY_A), ('bob', KEY_B)]:
            db.execute('INSERT INTO users(id,phone_or_email,tier,credits_available,created_at) VALUES (?,?,?,?,?)', (user, user, 'studio', 2000, 'now'))
            db.execute('INSERT INTO mcp_api_keys(api_key,user_id,created_at) VALUES (?,?,?)', (key, user, 'now'))
    ws = reports.ReportWorkspace(tmp_path / 'reports')
    monkeypatch.setattr(main, 'billing', manager)
    monkeypatch.setattr(reports, 'workspace', ws)
    monkeypatch.setattr(main, 'report_workspace', ws)
    return ws


@pytest.fixture
def sample():
    return json.loads((reports.STATIC.parent / 'sample.json').read_text())


def client():
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url='https://testserver', headers=HEADERS)


async def import_report(c, data):
    response = await c.post('/api/reports/preview', json=data)
    assert response.status_code == 200, response.text
    url = response.json()['url']
    return url, url.rsplit('/', 1)[-1]


def test_main_entry_and_login_boundary(setup):
    async def check():
        async with client() as c:
            assert 'href="/reports"' in (await c.get('/')).text
            unauth = {'Authorization': ''}
            for url in ['/reports/static/studio.js', '/api/reports/health', '/api/reports/sample', '/api/reports/jobs']:
                assert (await c.get(url, headers=unauth)).status_code == 401
            redirect = await c.get('/reports', headers=unauth)
            assert redirect.status_code == 303
            assert redirect.headers['location'] == '/?next=reports'
            page = await c.get('/reports')
            assert page.status_code == 200
            assert 'NB PPT · 研究报告' in page.text
            assert 'apiBase:"/api/reports"' in page.text
            assert '/reports/static/studio.js' in page.text
            assert '我的报告' in page.text
            assert (await c.get('/reports/static/studio.js')).status_code == 200
    run(check())


def test_local_generation_persistence_and_ownership(setup):
    async def check():
        async with client() as c:
            started = await c.post('/api/reports/generate', json={'content': '# 门店核查\n## 依据\n保留原文。', 'title': '本地报告', 'mode': 'local'})
            assert started.status_code == 202
            key = started.json()['id']
            await asyncio.gather(*list(setup.tasks.values()))
            state = (await c.get(started.json()['status_url'])).json()
            assert state['state'] == 'completed'
            assert 'owner' not in state and 'sha256' not in state
            result = await c.get('/api/reports/jobs/' + key + '/result')
            assert result.json()['report']['title'] == '本地报告'
            assert not result.json()['report']['metrics']
            assert (await c.get(state['preview_url'])).status_code == 200
            assert len((await c.get('/api/reports/jobs')).json()['items']) == 1
            for url in [started.json()['status_url'], '/api/reports/jobs/' + key + '/result', state['preview_url'], state['preview_url'] + '/overview.png']:
                assert (await c.get(url, headers={'Authorization': 'Bearer ' + KEY_B})).status_code == 404
            assert (await c.get('/api/reports/jobs', headers={'Authorization': 'Bearer ' + KEY_B})).json()['items'] == []
            # A new process can read completed results without an in-memory preview cache.
            restored = reports.ReportWorkspace(setup.root)
            assert restored.result(key, 'alice').report.title == '本地报告'
    run(check())


def test_model_generation_composes_short_inputs(setup, sample, monkeypatch):
    calls = []
    async def generated(content, title):
        calls.append('generate')
        return ExportInput.model_validate(sample).report
    async def reading(report, content):
        calls.append('reading')
        return report
    async def editorial(report, content):
        calls.append('editorial')
        return report
    monkeypatch.setattr(reports, 'ai_report', generated)
    monkeypatch.setattr(reports, 'design_reading', reading)
    monkeypatch.setattr(reports, 'design_editorial', editorial)
    monkeypatch.setattr(reports.shutil, 'which', lambda _: '/fake/codex')
    async def check():
        async with client() as c:
            response = await c.post('/api/reports/generate', json={'content': sample['content'], 'mode': 'ai'})
            await asyncio.gather(*list(setup.tasks.values()))
            state = (await c.get(response.json()['status_url'])).json()
            assert state['state'] == 'completed'
            assert calls == ['generate', 'reading', 'editorial']
    run(check())


def test_import_export_and_tamper_guard(setup, sample):
    async def check():
        async with client() as c:
            url, key = await import_report(c, sample)
            repeated, repeated_key = await import_report(c, sample)
            assert repeated == url and repeated_key == key
            assert len((await c.get('/api/reports/jobs')).json()['items']) == 1
            preview = await c.get(url)
            assert 'window.ReportStudioConfig={apiBase:"/api/reports",platform:true}' in preview.text
            assert "frame-ancestors 'self'" in preview.headers['content-security-policy']
            download = await c.post('/api/reports/export', json=sample)
            assert download.status_code == 200
            assert 'window.ReportStudioConfig={apiBase:' not in download.text
            assert '<script src=' not in download.text
            path = setup.folder(key) / 'report.json'
            path.write_text(path.read_text() + ' ')
            assert (await c.get(url)).status_code == 409
            assert (await c.get('/api/reports/jobs/' + key + '/result')).status_code == 409
    run(check())


def test_image_download_bytes_and_owner(setup, sample, tmp_path):
    image = tmp_path / 'share.png'
    Image.new('RGB', (640, 800), '#F5F1E9').save(image)
    attached = attach(ExportInput.model_validate(sample), image, '用于验证下载绑定与字节一致性的测试分享图，不是业务结果。')
    async def check():
        async with client() as c:
            url, _ = await import_report(c, attached.model_dump())
            response = await c.get(url + '/overview.png')
            assert response.status_code == 200
            assert response.content == image.read_bytes()
            assert response.headers['content-type'] == 'image/png'
            assert (await c.get(url + '/overview.png', headers={'Authorization': 'Bearer ' + KEY_B})).status_code == 404
    run(check())


def test_rejected_overview_keeps_original_report(setup, sample, monkeypatch):
    async def failed(*args):
        raise ValueError('bad visual')
    monkeypatch.setattr(reports, 'create_overview', failed)
    async def check():
        async with client() as c:
            original, key = await import_report(c, sample)
            original_bytes = (setup.folder(key) / 'report.json').read_bytes()
            response = await c.post('/api/reports/overview', json=sample)
            await asyncio.gather(*list(setup.tasks.values()))
            state = (await c.get(response.json()['status_url'])).json()
            assert state['state'] == 'failed'
            assert (await c.get(original)).status_code == 200
            assert (setup.folder(key) / 'report.json').read_bytes() == original_bytes
            assert (await c.get('/api/reports/overview/' + response.json()['id'] + '/result')).status_code == 409
            assert not setup.lock.locked()
            recovered = await c.get('/api/reports/jobs/' + response.json()['id'] + '/input')
            assert recovered.status_code == 200
            assert recovered.json()['content'] == sample['content']
            assert (await c.get('/api/reports/jobs/' + response.json()['id'] + '/input', headers={'Authorization': 'Bearer ' + KEY_B})).status_code == 404
    run(check())


def test_busy_rejects_duplicate_and_shutdown_marks_failure(setup, sample, monkeypatch):
    async def waiting(*args):
        await asyncio.Event().wait()
    monkeypatch.setattr(reports, 'create_overview', waiting)
    async def check():
        async with client() as c:
            first = await c.post('/api/reports/overview', json=sample)
            second = await c.post('/api/reports/overview', json=sample)
            assert second.status_code == 409
            await setup.shutdown()
            state = (await c.get(first.json()['status_url'])).json()
            assert state['state'] == 'failed'
            assert not setup.lock.locked()
    run(check())


def test_restart_marks_only_interrupted_task_failed(setup):
    status = setup.create('alice', '中断报告', 'generate')
    (setup.folder(status['id']) / 'input.json').write_text('{}')
    state = setup.owned(status['id'], 'alice')
    assert state['state'] == 'failed'
    assert (setup.folder(status['id']) / 'input.json').exists()


def test_shutdown_before_task_first_runs_releases_lock(setup):
    async def check():
        await setup.start('alice', '排版任务', 'generate', reports.GenerateInput(content='原文', mode='local'))
        await setup.shutdown()
        assert not setup.lock.locked()
        assert not setup.tasks
        status_file = next(setup.root.glob('*/status.json'))
        assert json.loads(status_file.read_text())['state'] == 'failed'
    run(check())


def test_invalid_evidence_is_not_persisted(setup, sample):
    sample['report']['sections'][0]['chart']['points'][0]['value'] = 999999
    async def check():
        async with client() as c:
            response = await c.post('/api/reports/preview', json=sample)
            assert response.status_code == 422
            assert list(setup.root.glob('*/report.json')) == []
    run(check())


def test_cookie_auth_origin_and_revocation(setup, monkeypatch):
    monkeypatch.delenv('NBPPT_PUBLIC_ORIGIN', raising=False)
    async def check():
        async with client() as c:
            assert (await c.post('/api/session', json={'api_key': KEY_A})).status_code == 200
            c.headers.pop('Authorization')
            assert (await c.get('/reports')).status_code == 200
            payload = {'content': '报告原文', 'mode': 'local'}
            assert (await c.post('/api/reports/generate', json=payload)).status_code == 403
            assert (await c.post('/api/reports/generate', json=payload, headers={'Origin': 'https://evil.example'})).status_code == 403
            response = await c.post('/api/reports/generate', json=payload, headers={'Origin': 'https://testserver'})
            assert response.status_code == 202
            await asyncio.gather(*list(setup.tasks.values()))
            with sqlite3.connect(main.billing.db_path) as db:
                db.execute('UPDATE mcp_api_keys SET is_active=0 WHERE api_key=?', (KEY_A,))
            assert (await c.get('/reports')).status_code == 303
            assert (await c.get(response.json()['status_url'])).status_code == 401
    run(check())


def test_chunked_size_bound_and_missing_runtime(setup, monkeypatch):
    monkeypatch.setattr(reports.shutil, 'which', lambda _: None)
    async def chunks():
        for _ in range(6):
            yield b'a' * 2_000_000
    async def check():
        async with client() as c:
            assert (await c.post('/api/reports/preview', content=chunks())).status_code == 413
            response = await c.post('/api/reports/generate', json={'content': '真实材料', 'mode': 'ai'})
            assert response.status_code == 503
            assert not setup.tasks
    run(check())


def test_unsafe_job_symlink_cannot_read(setup, sample, tmp_path):
    async def check():
        async with client() as c:
            url, key = await import_report(c, sample)
            path = setup.folder(key) / 'report.json'
            copy = tmp_path / 'outside.json'
            path.rename(copy)
            path.symlink_to(copy)
            assert (await c.get(url)).status_code == 409
            assert (await c.get('/api/reports/jobs/not-a-valid-id')).status_code == 404
    run(check())


def test_mcp_report_tools_use_same_owned_workspace(setup):
    async def call(c, name, args=None, headers=None):
        response = await c.post('/mcp', json={'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {'name': name, 'arguments': args or {}}}, headers=headers)
        body = response.json()['result']
        return body, json.loads(body['content'][0]['text']) if not body['isError'] else None
    async def check():
        async with client() as c:
            listing = await c.post('/mcp', json={'id': 1, 'method': 'tools/list'})
            names = {tool['name'] for tool in listing.json()['result']['tools']}
            assert {'generate_research_report', 'get_research_report', 'generate_report_share_image', 'continue_research_report'} <= names
            body, task = await call(c, 'generate_research_report', {'content': '# MCP材料\n保留原文', 'mode': 'local'})
            assert not body['isError']
            await asyncio.gather(*list(setup.tasks.values()))
            body, state = await call(c, 'get_research_report', {'job_id': task['id']})
            assert not body['isError'] and state['state'] == 'completed'
            assert (await c.get(state['html_url'])).status_code == 200
            assert 'window.ReportStudioConfig={apiBase:' not in (await c.get(state['html_url'])).text
            body, _ = await call(c, 'get_research_report', {'job_id': task['id']}, {'Authorization': 'Bearer ' + KEY_B})
            assert body['isError']
    run(check())
