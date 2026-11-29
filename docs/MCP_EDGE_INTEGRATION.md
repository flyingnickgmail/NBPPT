# NB-PPT 接入统一 MCP 网关（`mcp-edge`）方案与配置清单

> 基线规范：`/Users/wangliang/00-CODE/mcp-edge/docs/MCP-INTEGRATION-CONTRACT-v0.md`（七条接入铁律）  
> 上游实现：[`gateway/edge_mcp.py`](../gateway/edge_mcp.py) 与深层模块包 [`gateway/edge_mcp_pkg/`](../gateway/edge_mcp_pkg/)（与既有 `gateway/main.py`、`gateway/mcp_server.py` 完全隔离，默认仅监听回环 `127.0.0.1:18775`，并挂载与 `mcp-edge` 字节一致的 `fn_edge_guard` 边界中间件）

---

## 一、暴露工具与 UI 资源（固定命名空间 `nbppt_*` + `ui://nbppt/*`）

| 能力项 | 名称 / URI | 能力标注（Annotations） | 计费事实回传建议（`_meta["flyingnick.com/usage"]`） | 说明 |
|---|---|---|---|---|
| 模板目录 | `nbppt_list_templates` | `readOnlyHint: true`, `idempotentHint: true` | `0` 积分 | 返回品牌色板、母版目录（已剥离本机路径）与 21 种咨询图种填表指南 |
| 规格校验 | `nbppt_validate_spec` | `readOnlyHint: true`, `idempotentHint: true` | `0` 积分 | 对 `Report` + 原文跑结构 Schema、逐字引文、数字与表达规范检查 |
| 确定性出稿 | `nbppt_render_deck` | `readOnlyHint: true`, `idempotentHint: true` + `ui://nbppt/deck-preview.html` | 首次 `2` 积分；同租户同 `resultHash` 复算 `cacheHit: true / 0` 积分 | **零大模型调用**直出 `.pptx` + `.html`（可选 `<500KB` 封面 PNG），带 `audit` 与 `sensitive: true` 不可变图件 |
| 异步长任务 | `nbppt_submit_report_job` | `readOnlyHint: false`, `destructiveHint: false`, `idempotentHint: false` | `local=1` / `ai=5` 积分 | 立即（`<200ms`）返回 `job_id` 防 100s `524` 超时；`ai` 模式若节点无模型 CLI 直接明确报错 |
| 任务查询 | `nbppt_get_job_status` | `readOnlyHint: true`, `idempotentHint: true` + `ui://nbppt/deck-preview.html` | `0` 积分 | 按验证后的 `tenantId` 隔离目录查询，完成后下发不可变 `.pptx` / `.html` 图件与 Markdown 摘要 |
| 灵动网页 | `nbppt_render_interactive_web` | `readOnlyHint: true`, `idempotentHint: true` + `ui://nbppt/deck-preview.html` | 首次 `1` 积分；同租户命中 LRU 缓存 `0` 积分 | 零大模型（或传入 Report JSON）一键生成纯离线单文件交互网页，带三态切换与动态图表 |
| 动效短视频 | `nbppt_render_motion_video` | `readOnlyHint: true`, `idempotentHint: true` + `ui://nbppt/deck-preview.html` | 首次 `3` 积分；同租户命中 LRU 缓存 `0` 积分 | 确定性生成 1280×720 20fps H.264 `.mp4` + 封面 PNG |
| UI 资源 | `ui://nbppt/deck-preview.html` | `text/html;profile=mcp-app` | — | 纯离线暗/浅自适应预览卡，零外链与 `127.0.0.1` 死链 |

---

## 二、遵守《MCP 接入契约 v0》七条铁律对照

1. **铁律 1（无状态 Streamable HTTP + 仅私网回环）**：支持 `MCP 2026-07-28` / `2025-06-18` / `2025-03-26`、`POST /mcp`、`notifications/initialized -> 202`、`DELETE /mcp -> 204`、`GET /mcp -> 405`；通过共享 `fn_edge_guard` 强制锁定回环来源、`Host`/`Origin` 白名单与 `10MB` 请求体上限。
2. **铁律 2（命名空间与不可变图件）**：全部使用 `nbppt_*` 与 `ui://nbppt/*`；产出文件采用 128-bit 内容指纹命名（`nbppt_pptx_<32hex>.pptx` / `nbppt_html_<32hex>.html` / `nbppt_web_<32hex>.html` / `nbppt_video_<32hex>.mp4` / `nbppt_cover_<32hex>.png`），仅经内部受权端点 `/internal/artifacts/{artifactId}` 供给 `mcp-edge` 反代与 HMAC 限时签名。
3. **铁律 3（完整标注与清单钉死）**：全部 7 个工具声明四项布尔标注，工具与资源清单确定性排序（实测摘要见下文，可直接启用 `MCP_EDGE_STRICT_DRIFT=true`）。
4. **铁律 4（身份边界与防越权）**：外部 Key 在 `mcp-edge` 终结；上游校验私有 `0600` Bearer 凭据（`NBPPT_EDGE_UPSTREAM_TOKEN_FILE`）并按 `mcp-edge/src/identity.ts` 同算法验签 `X-FN-Identity`（`iss="mcp-edge"`, `aud="nb-ppt-mcp"`, `±5s` 偏移）。所有异步作业目录与 LRU 缓存按已验签 `tenantId` 哈希隔离，绝不读取入参中的 `tenant_id`。
5. **铁律 5（防 Cloudflare 100s `524` 超时）**：全量原文排版/AI 编排走 `nbppt_submit_report_job` + `nbppt_get_job_status` 异步机制；确定性出稿工具秒级直出。
6. **铁律 6（读写与破坏性边界）**：7 个工具均设 `destructiveHint: false`，不包含账号扣费管理或删除类操作，可安全归入只读演示包（也可在 `toolWhitelist` 中先只放前 3 个零模型工具）。
7. **铁律 7（多端自降级与零泄漏）**：带 UI 的工具在 `content[]` 同步返回完整 Markdown 摘要（保留页数、来源日期与缺数说明，兼容 ZCode/GLM），正文零密钥与 `127.0.0.1` 死链。

---

## 三、可直接并入 `mcp-edge` 的配置片段

### 1. `upstreams.json` 新增条目

```json
{
  "id": "nb-ppt-mcp",
  "owner": "NB-PPT",
  "transport": "mcp_streamable_http",
  "baseUrl": "http://127.0.0.1:18775/mcp",
  "healthUrl": "http://127.0.0.1:18775/healthz",
  "auth": {
    "type": "bearer_file",
    "secretFile": "nb-ppt-mcp.token"
  },
  "identityAudience": "nb-ppt-mcp",
  "timeoutMs": 60000,
  "maxStreamMs": 300000,
  "capabilities": ["mcp_streamable_http", "mcp_app_ui", "usage_meta", "signed_artifact"]
}
```

### 2. `packages.json` 新增产品包条目（推荐路由 `/b/ppt/v1/mcp`）

> 如首期只需零外部大模型耗费的纯确定性能力，可将 `toolWhitelist` 收紧为 `["nbppt_list_templates", "nbppt_validate_spec", "nbppt_render_deck"]`（`pinnedToolsDigest` 仍对应上游全量清单摘要，兼容 `mcp-edge` 白名单前后校验逻辑）。

```json
{
  "id": "ppt",
  "major": "v1",
  "displayName": "NB-PPT 商业研究简报与双出引擎包",
  "upstreamId": "nb-ppt-mcp",
  "artifactBaseUrl": "http://127.0.0.1:18775/internal/artifacts",
  "mode": "readonly",
  "toolWhitelist": [
    "nbppt_list_templates",
    "nbppt_validate_spec",
    "nbppt_render_deck",
    "nbppt_submit_report_job",
    "nbppt_get_job_status",
    "nbppt_render_interactive_web",
    "nbppt_render_motion_video"
  ],
  "uiResourcePrefixes": ["ui://nbppt/"],
  "defaultCreditsPerCall": 0,
  "toolCredits": {
    "nbppt_list_templates": 0,
    "nbppt_validate_spec": 0,
    "nbppt_render_deck": 2,
    "nbppt_submit_report_job": 1,
    "nbppt_get_job_status": 0,
    "nbppt_render_interactive_web": 1,
    "nbppt_render_motion_video": 3
  },
  "dedupWindowSeconds": 600,
  "pinnedToolsDigest": "9c5f8790aee8d91741933536b6136c284f1456b7e85a5c087de659a0de4b6a1c",
  "pinnedResourcesDigest": "322def45b3da10aefbb2547010585c844040fcb43b9133a96e0be3248fcc95cf"
}
```

### 3. 本地启动与凭据准备

```bash
SERVICE_DIR=/Users/wangliang/Services/mcp-edge
# 1) 生成与 mcp-edge secrets 同目录的 0600 上游凭据：
(umask 077; set -o noclobber; openssl rand -hex 32 > "$SERVICE_DIR/secrets/nb-ppt-mcp.token")

# 2) 在 NB-PPT 仓库启动独立 MCP 上游（默认只监听 127.0.0.1:18775）：
NBPPT_EDGE_HOST=127.0.0.1 \
NBPPT_EDGE_PORT=18775 \
NBPPT_EDGE_UPSTREAM_TOKEN_FILE="$SERVICE_DIR/secrets/nb-ppt-mcp.token" \
NBPPT_EDGE_IDENTITY_KEY_FILE="$SERVICE_DIR/secrets/identity-hmac.key" \
NBPPT_EDGE_REQUIRE_IDENTITY=1 \
/Users/wangliang/00-CODE/NB-Work/NB-PPT/.venv/bin/python -m gateway.edge_mcp
```

> **保真脚本联调提醒**：跑 `mcp-edge` 的 `fidelity-check`（直连 vs 经网关逐字节比对）时，测试实例需设 `NBPPT_EDGE_REQUIRE_IDENTITY=0` 以便无头直连使用固定 `"direct-probe"` 租户；生产常驻实例保持默认 `NBPPT_EDGE_REQUIRE_IDENTITY=1`。

---

## 四、建议 `mcp-edge` 团队评估的 2 处轻量协作点

1. **`.pptx` 下载文件名透传（`src/proxy.ts:handleArtifactProxy`）**：`nb-ppt-mcp` 会在 `/internal/artifacts/{artifactId}` 返回 `Content-Disposition: attachment; filename="nbppt_pptx_<hash>.pptx"` 与正确的 Office MIME 类型；建议 `handleArtifactProxy` 白名单透传安全的 `content-disposition` 响应头，方便终端用户浏览器直接保存为 `.pptx` 文件。
2. **非 HTTP 头感知的纯 MCP 客户端如何取得签名图件链接**：`mcp-edge` 当前已通过响应头 `x-mcp-edge-signed-artifacts` 下发签名图件 URL；对于无法读取 HTTP 响应头的纯 MCP 聊天宿主，建议后续评估是否通过扩展兼容开关在 `tools/call` 结果 `_meta` 或文本末尾附带签名短链。
