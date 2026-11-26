# NB PPT 研究报告工作台

> 此目录基于旧版主页，保留最初集成实现。2026-10-24 已在 `codex/voice-video-story` 分支的新内容创作主页完成适配；当前本机目录为 `/Users/wangliang/.codex/worktrees/voice-video-story/NB-PPT`。新版本说明以该目录的 `docs/REPORT_WORKSPACE.md` 为准，下面记录不代表新版主页或生产部署已更新。

入口为主工作台的“研究报告 · 动态图表与分享图”和 `/reports`。输入为文本、Markdown 或完整报告 JSON；输出为带图表与来源的交互网页、结构化报告和独立分享图片。报告与分享图分别生成，便于先核阅正文。

## 复用与运行

- 内容、引文校验、选图、叙事编排、暖纸/铜橙样式与图片复核，复用 `tools/report_studio`。平台适配层在 `gateway/reports.py`，没有复制一套生成提示词。
- 启动既有 `gateway.main:app` 即包含工作台，无需单独启动 8767 实验服务。报告执行在网关所在主机，需要可用的 `codex` 和该主机已登录的模型账户；原文排版与导入无需模型。
- 当前使用模型账户自身额度，没有接入 PPT/视频的积分预授权、结算和远程 worker 调度。不以估算成本伪造实际用量。该边界必须在未来商业化或分离部署时单独处理。
- 每次任务生成独立版本，保存在 `workspace/reports/<id>/`；目录已加入 Git 忽略。应连同数据库、会话配置和主机账户一起按私有运行数据管理。
- 一个报告生成或分享图任务同时运行，其余请求返回忙碌提示；读取与下载历史报告不受影响。页面关闭后任务继续；服务中断标记失败，恢复输入由用户发起重试，不自动重跑模型。

## 同一登录与数据归属

报告页面、静态资源、API、预览与图片下载共用 NB PPT 的 HttpOnly 会话或 Bearer 请求头；不建立另一套登录，也不把凭据加入 URL。每个任务绑定服务端认证用户，其他账户得到 404。会话撤销和跨站写入检查沿用网关规则。

结果包含结构、引文及图片版本校验，并以保存时的 SHA-256 检查文件改变。浏览器任务恢复只存任务编号和报告摘要哈希，不存正文。原始输入通过归属检查后可恢复。分享图生成失败保留原报告，不将失败图片当作已完成结果。

网页预览只对当前账户可见；“分享”指下载离线网页或 PNG 后由使用者分享，不代表自动发布到互联网。下载网页为独立文件，不包含平台路由配置或身份凭据，离线仍可阅读图表和查看已有分享图。

## 平台接口

| 路径 | 用途 |
|---|---|
| `POST /api/reports/generate` | 创建报告任务，202 返回任务编号与状态地址 |
| `POST /api/reports/continue` | 从已保存报告继续内容复审与读图编排 |
| `POST /api/reports/overview` | 从当前版本生成分享图；返回独立任务 |
| `GET /api/reports/jobs` | 当前账户最近报告与任务 |
| `GET /api/reports/jobs/{id}` | 阶段、状态、完成后的预览地址 |
| `GET /api/reports/jobs/{id}/result` | 获取已完成结构化报告 |
| `GET /api/reports/jobs/{id}/input` | 恢复原始输入，供失败后重试 |
| `POST /api/reports/preview` | 校验并保存导入或编辑后的报告快照 |
| `GET /api/reports/preview/{id}` | 同一版本的交互预览 |
| `GET /api/reports/preview/{id}/overview.png` | 下载该版本分享图 |
| `POST /api/reports/export` | 校验并导出可离线阅读的网页 |

原有 `POST /api/jobs/stream` 和 PPT/视频交付协议不变。

原有 `/mcp` 同时提供 `generate_research_report`（生成报告）、`get_research_report`（列表、状态与下载地址）、`generate_report_share_image`（分享图）和 `continue_research_report`（继续复审）。它们复用相同的输入协议、后台任务和账户归属检查；生成操作先返回任务编号，由状态工具读取进度。API 客户端也可使用 `GET /api/reports/jobs/{id}/download` 下载独立网页。

## 验证

```bash
.venv/bin/python -m pytest -q tests/test_report_integration.py tests/test_security_delivery.py
.venv/bin/python -m pytest -q tools/report_studio/tests
node tools/report_studio/tests/overview_generate.cjs
```

离线集成测试覆盖实际登录、任务归属、文件持久化、恢复输入、跨账户拒绝、图片下载字节、内容/版本检查、取消与重启、超大请求和模型不可用；模型调用在测试中替换，不能据此声称真实内容或美术质量通过。真实生成和浏览器检查需另保留结果。此改动没有自动部署、重启生产服务或发布历史报告。
