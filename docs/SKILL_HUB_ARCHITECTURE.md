# NB-PPT 知识技能中台架构设计与分支合流指南

> **核心目标**：在不增加任何按量 API 账单（**¥0 API 费**）的前提下，利用本机/执行机已登录的 **多订阅 CLI（Google `agy` / `gemini` + OpenAI `codex` + Anthropic `claude` + 包月 GLM）** 实现分轨并行，把 NB-PPT 从单机“纯图片 PPT 脚本”升级为面向国内团队的 **咨询式知识技能中台**。

---

## 1. 零 API 费 · 多订阅分轨矩阵（P0 已落地）

核心模块：[`gateway/subscription_router.py`](../gateway/subscription_router.py)

过去最大的瓶颈在于 `worker/worker_api.py` 的全局单锁 `ACCOUNT_SAFE_SEMAPHORE = asyncio.Semaphore(1)` 以及 `tools/report_studio/generator.py` 写死调用 `codex exec`，导致长文研究报告、审题、网页生成全部和幻灯片生图抢同一把锁。

改造后通过 `SubscriptionChannelPool` 按**订阅渠道**隔离并发槽位，并按**任务专长**路由：

| 任务角色 (`role`) | 默认路由优先级 | 设计理由 |
| :--- | :--- | :--- |
| `framing`（业务审题） | `agy` → `gemini` → `codex` → `claude` | 利用 Google 订阅长上下文与结构化 `--json-schema` 能力快速判定正常基线、真实偏离与替代解释 |
| `reasoning`（咨询策划/报告生成） | `agy` → `claude` → `gemini` → `codex` | 释放 `codex` 槽位，复杂长文由 Google / Claude 订阅并行承接 |
| `repair`（引文/数字局部修复） | `agy` → `gemini` → `codex` → `claude` | 轻量 JSON 补丁修复不再阻塞生图主力 |
| `web_deliverable`（高定交互网页） | `agy` → `claude` → `gemini` → `codex` | 交互报表、响应式页面编排交由 Google / Claude 订阅完成 |
| `slide_image`（幻灯片与全景图） | `codex`（专职锁定） | **保留 Codex `image_gen` 为中文高密咨询视觉幻灯片第一主力**，不受文本任务抢占 |
| `vision_qa`（异模型视觉审校） | `agy` → `gemini` → `claude` → `codex` | 生图后交由异模型（Google）核对汉字清晰度、数字与证据引文一致度，避免同模型盲区 |

### 运行开关
- `REPORT_PROVIDER`：默认 `"codex"`（100% 兼容原有基线）；设为 `"auto"` / `"agy"` / `"gemini"` / `"claude"` 即可启用多订阅分轨路由。
- `NBPPT_SLOTS_<CHANNEL>`：按渠道配置并发槽位数（例如多号部署时设 `NBPPT_SLOTS_AGY=2`、`NBPPT_SLOTS_CODEX=2`），缺省为 `1`。
- `AGY_MODEL` / `GEMINI_MODEL` / `CLAUDE_MODEL`：可选覆盖各订阅 CLI 默认模型。

---

## 2. 统一中间表示（Consulting IR）与两段式交付蓝图

高保真可交互原型：[`docs/prototype/nb-skill-hub-prototype.html`](prototype/nb-skill-hub-prototype.html)（网关免登录访问路径：`/prototype`）

1. **两段式工作流（先审蓝图，再并行出稿）**：
   - **Stage 1（咨询蓝图）**：输出「正常基线 / 真实偏离 / 替代解释 / 证据边界」四维审题卡 + 带 `[E-xx]` 逐字引文锚点的逐页大纲。支持人工增删页、调序、改标题、换图种（对比/增减桥/泳道/架构/趋势/帕累托/队列热图/情景区间/流向）。
   - **Stage 2（一稿多端交付）**：同一份已确认蓝图并行驱动：
     - **视觉级图片 PPT**（`Codex image_gen`）
     - **可编辑原生 PPTX**（`Claude` 母版克隆）
     - **动态 HTML 双态交互报告**（`tools/report_studio` 引擎）
     - **一页高管全景图**（`1600×2000` 4:5 分享海报）
2. **异模型 Vision QA 闭环**：Codex 出图后，Google 订阅模型读图核验口径边界，发现偏差仅触发单页局部重绘。

---

## 3. 便携模板包与技能包规范

核心模块：[`gateway/asset_hub.py`](../gateway/asset_hub.py)、接口：`/api/hub/assets`

已清理 `gateway/template_registry.py` 中写死的个人微信/绝对路径，改为环境变量与便携资产目录 `NBPPT_ASSETS_DIR`（默认 `workspace/assets/`）：

```text
workspace/assets/
├── templates/
│   └── custom-brand/
│       ├── manifest.json    # id, name, badge, palette/theme_tokens, master_pptx
│       └── template.pptx    # 可选原生母版文件
└── skills/
    └── custom-skill/
        ├── manifest.json    # id, name, category, preferred_channels, deliverables
        └── SKILL.md
```

- 对外响应（`/api/hub/assets`）统一剥离宿主文件系统路径，附带 PPT 与交互网页共用的 `theme_tokens`。
- 仓库内悬空的软链接（如指向失效路径的 `gorden-ppt-skill`、`frontend-slides`、`ppt-master`）会准确标记为 `installed: false` / `status: missing_link`，不再误报可用。

---

## 4. 动态 HTML 三合一融合引擎（方案 A + B 已落地）

针对原先 `tools/report_studio`、`worker/html_motion` 与图片查看器相互割裂、配色写死的问题，已完成如下升级：

1. **一页双态（深度阅读 ⇄ 全屏路演）**：[`tools/report_studio/static/presentation.js`](../tools/report_studio/static/presentation.js) 为每份离线导出 HTML 增加「全屏路演」模式，支持 16:9 演示台、键盘翻页、演讲话术（`S`）与逐字证据弹窗，同时保留长文细读能力。
2. **PPT 与网页共源品牌换肤**：[`tools/report_studio/app.py`](../tools/report_studio/app.py) 的 `export_html` 支持按 `brand_id` 从 `asset_hub` 注入 `window.ReportBrandOverride`，[`brand.js`](../tools/report_studio/static/brand.js) 与 [`diagrams.js`](../tools/report_studio/static/diagrams.js) 同步响应浅色/暗房切换与自定义品牌色板。
3. **补齐 5 类咨询核心交互图种**：[`tools/report_studio/consulting_visuals.py`](../tools/report_studio/consulting_visuals.py) 与 [`consulting_visuals.js`](../tools/report_studio/static/consulting_visuals.js) 落地了帕累托二八贡献 (`concentration`)、队列留存热图 (`cohort`)、情景区间扇形 (`scenario_range`)、实测流向桑基 (`measured_flow`)，以及带白名单公式与“模拟推演非实绩”护栏的 **What-If 决策测算器 (`scenario_calculator`)**；所有非 `<diagram>` 的 SVG 图表均支持一键导出 `.svg` 插回可编辑 PPTX。

---

## 5. 仓库分支收拢与无损合流清单（建议人工核对后执行）

当前主目录 `/Users/wangliang/00-CODE/NB-Work/NB-PPT` 位于旧 `main`（`a26761b`），落后 `origin/main`（`01c8f19`）55 个提交，且保留了本地未提交的 `tools/report_studio` v0.28（含 `diagrams.py`）和交付目录 `docs/deliverables/nongan-20261109/`。**请勿直接 `git reset --hard` 或删除 worktree，建议按以下安全顺序合流**：

1. **先备份当前现场分支（零丢失）**：
   ```bash
   cd /Users/wangliang/00-CODE/NB-Work/NB-PPT
   git checkout -b backup/local-20261124-before-merge
   git add -A && git commit -m "chore: snapshot local report_studio v0.28, nongan deliverable, and skill-hub p0"
   ```
2. **基于最新 `origin/main` 新建整洁集成分支**：
   ```bash
   git fetch origin
   git checkout -b feat/skill-hub-integration origin/main
   ```
3. **只挑选需要的增量目录/文件合入新分支**：
   - 将 `tools/report_studio`（`diagrams.py`、`diagram_prompt.txt`、`static/diagrams.*`、`tests/test_diagrams.py` 及最新 `README.md`/`generator.py` 增量）与 `origin/main` 的 `runtime.py`/`overview_feedback.py` 手工比对合并；
   - 合入本轮新增的 `gateway/subscription_router.py`、`gateway/asset_hub.py`、`docs/prototype/nb-skill-hub-prototype.html`、`docs/SKILL_HUB_ARCHITECTURE.md`、`tests/test_subscription_hub.py` 及对应网关/Worker 接口；
   - `docs/deliverables/nongan-20261109/` 按交付物归档规范单独保留或归位。
4. **全量门禁验收后再清理旧 worktree**：
   - 使用 `origin/main` 自带的 `tools/check.sh` 与 `tests/test_subscription_hub.py` 跑通全部检查；
   - 检查 `~/.codex/worktrees/*` 中状态为 `0`（干净）且已合入 `origin/main` 的旧工作树（如 `claude-ppt-integration`、`nbppt-integration-release`、`report-remote-release`），用 `git worktree remove <path>`（不带 `--force`）逐一安全回收；未提交的 `nbppt-direct-generation` 与 `voice-video-story` 须先人工确认是否已合并再处理。
