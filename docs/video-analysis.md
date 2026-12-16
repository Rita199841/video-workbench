# 轨 B · 参考视频 AI 智能拆解

在[人工逐镜拆解](m2-reference.md)旁打开「AI 智能拆解」。每次提交只处理当前项目中选定的一版参考 MP4。项目成员可读报告，编辑和管理员可提交与锁定，只有管理员能核账。人工笔记、AI 原稿和人工确认稿各自保留。

## 试用与复核

1. 在 [Live 爆款复刻](http://127.0.0.1:3000/tools/viral-clone) 登录并选项目。只保存来源链接会停在 `waiting_input`。绑定同项目、同来源的 `reference_only` 视频版本，最大 32 MiB、最长 5 分钟。只选有权交给外部服务处理的内容。
2. 打开「AI 智能拆解」。核对原片、时长、模型、项目可用余额和单次预留。打开面板不会调用模型。外发前，编辑需明确勾选视频及音轨的处理权限和本次费用授权。缺配置、余额不足或有费用待核实都会暂停新调用。
3. 提交后可关闭面板。返回同一原片可刷新或查看历史任务。点击镜头回看原片，校正台词、字幕、转场、时间和假设。修改切点会同步相邻段。逐镜核实后清除待核实标记，点击「锁定拆解」。**未锁定的人工修改仅在当前页面内保留。**
4. 重新登录，切换「查看 AI 原稿」和「返回确认稿」。只有确认稿可作为后续脚本输入。本阶段不自动写脚本、制作或发布。
5. 管理员在「项目素材与预算 → 费用明细与凭据」核对原记录，依据供应商账单和获批的换算规则填写人民币整数分与理由。核账和内容确认相互独立。金额未知时保留待核实，零费用也需要凭据。

## 部署

先按 [M1 联调](m1-integration.md) 准备独立开发库、Redis、账号和 FFmpeg。迁移 `0005_video_analysis` 从 `0004_research` 增加 `video_analysis_runs`，关联原片版本、预留、费用、原稿、确认人和时间。升级前备份数据库和媒体。已有任何拆解任务时禁止回退该表，需按一致的备份恢复。

API 与 Worker 使用同一数据库、Redis、媒体目录和模型配置。原生部署可通过仓库根目录的本地环境文件或服务环境配置。不要把密钥放到 Web、前端构建参数、日志或仓库里。

| 参数 | 启用条件 |
| --- | --- |
| `CREATIVE_PROVIDER`、`SWANYO_BASE_URL` | 供应商为 `swanyo` 或 `auto`，仅接受 `https://model.swanyo.com/v1`。视频请求使用该主机上的 Gemini 原生路径。 |
| `SWANYO_ANALYSIS_MODEL` | 默认 `gemini-3.7-flash`，不自动换模型。 |
| `SWANYO_API_KEY_FILE` | 建议指向素材目录外的独立私密文件，单行，无软链接，权限 0600。指定文件失效会停用调用。仅在没有指定文件时读取服务端 `SWANYO_API_KEY`。禁止与媒体签名密钥共用。 |
| `CREATIVE_ANALYSIS_RESERVE_CENTS` | 默认 0，禁用提交。经批准后由服务端设置单次预留，单位人民币分，例如 100 表示 1 元。项目预算上限独立设置。**实际扣费可能超过预留。** |

启动前在仓库根目录执行迁移，随后分别打开四个终端运行 API、Worker、单实例 Beat 和 Web。未设置 `VIDEO_TOOLS_API_ORIGIN` 时 Web 使用内存示例。

```sh
./scripts/dev.sh migrate
mkdir -p .run

WEB_ORIGIN=http://127.0.0.1:3000 ./scripts/dev.sh api
./scripts/dev.sh worker
uv run --directory backend --locked celery -A app.workers.celery_app:celery_app beat -s "$PWD/.run/analysis-beat"
API_BASE_URL=http://127.0.0.1:8000 VIDEO_TOOLS_API_ORIGIN=http://127.0.0.1:8000 ./scripts/dev.sh web
```

Compose 部署可叠加 [私有素材目录](media-folder.md)。在宿主机配置 `MEDIA_DIRECTORY`、`MEDIA_KEY_FILE` 和独立的 `ANALYSIS_KEY_FILE` 绝对路径，确保容器 UID 10001 可读两个私密文件。分析覆盖文件只向 API 和 Worker 只读挂载模型密钥，并启动独立调度器。仅使用默认媒体卷时可省略 `-f infra/compose.folder.yaml`。远程浏览器需要相应调整 `WEB_ORIGIN` 与 `VIDEO_TOOLS_API_ORIGIN`。

```sh
docker compose --env-file .env -f infra/compose.yaml -f infra/compose.folder.yaml -f infra/compose.analysis.yaml config --quiet
docker compose --env-file .env -f infra/compose.yaml -f infra/compose.folder.yaml -f infra/compose.analysis.yaml up -d --build --wait
```

## 调用边界与故障恢复

- Worker 在发出请求前复核项目成员、账号、素材 SHA-256、预算及配置。向 Swanyo 固定 HTTPS 主机发送整份 MP4（包括其音轨和内嵌元数据）、时间信息、任务指令和输出结构。请求提示以 3 fps 采样。无需对外开放媒体目录或签名 URL。不会另传来源链接、商品 Brief、其他素材、登录令牌或项目资料。
- 接口均在 `/api/v1` 下。对 `/research-items/{item_id}/video-analysis` 使用 GET 查历史和预算，POST 传 `request_key`、`asset_version_id`、`approved_provider`、`approved_model`、`approved_reserve_cents` 和明确的 `allow_external=true`。响应 202 表示已受理。相同请求键和授权内容返回已有任务。每个项目最多一个排队或执行中的任务。
- 数据库先持久化任务和预留，队列只接收任务 ID。Beat 每分钟安排检查，超过一分钟的未领取任务可重新投递。排队满 15 分钟或外发前已确定失败则释放预留。执行开始后不自动重发。运行超过 5 分钟未返回的任务转待核账。若状态一直不变，先查 Redis、Worker、Beat 和数据库，再查供应商记录。
- 模型成功且通过 [Skill 校验](../skills/video-analysis/SKILL.md) 后进入 `waiting_review`。用 `POST /video-analysis/{run_id}/confirm` 提交完整 `report` 及 `confirmed=true`，锁定一次。原稿保留。字段见 [OpenAPI](../contracts/openapi.json)。
- 外发后成功、429、超时或报告异常均保留预留并记一条待核实费用。能取得的美元金额、标识和用量随任务保存，不自动折算。管理员用 `POST /cost-entries/{entry_id}/reconcile` 在原记录核实，首次核实同时释放对应预留。无可用结果的 `needs_reconciliation` 任务转 `failed`，如需再试须重新授权。网络错误时先刷新任务和账目，勿直接创建新请求。

## 离线验证

```sh
uv run --directory backend --locked pytest tests/test_video_provider.py tests/test_analysis_markdown.py tests/test_video_analysis.py
uv run --directory backend --locked python -m app.export_openapi --check
pnpm --dir apps/web typecheck
pnpm --dir apps/web build
```

测试用虚构数据替代供应商响应。生产账号可用性、真实识别质量、限流与账单需单独授权后验证。
