# V1.5-A 后端验收记录

本地复核版，分支 `feat/v15a-backend-upgrade`。GitHub 主线基线为 `fa7010ebe96127a7d062334266e52ebaa8c16486`（V1.4，#32），基线树 `05f3af9d8f87fe53d7babb5438266c9e34eb24b9`。本轮只涉及后端、契约与验收记录。未推送、开 PR、合并或升级演示环境。

## 验收结果

| 检查 | 实测结果 |
| --- | --- |
| PostgreSQL 17.12 全量 | `803 passed, 20 subtests passed in 265.87s` |
| SQLite 全量 | `788 passed, 15 skipped, 20 subtests passed in 257.31s`。跳过项在 PostgreSQL 全量运行中执行 |
| [新增专项测试](../backend/tests/test_v15a.py) | PostgreSQL `20 passed in 6.92s`，包含四种段数、下载防护、FFmpeg、批量排期及降级保护 |
| 迁移及模型一致性 | 独立库从空库升至 `0028_v15a_backend_upgrade`。`alembic check` 返回 `No new upgrade operations detected.`。独立测试库验证 `0027 → 0028 → 0027 → 0028`，写入下载任务后降级被拒且记录仍可读 |
| 静态检查 | `ruff check .` 通过，变更的 41 个 Python 文件通过 `ruff format --check`。`git diff --check` 通过 |
| [OpenAPI](../contracts/openapi.json) | 重新生成并通过 `python -m app.export_openapi --check`。123 个原操作全部保留，新增 14 个操作，共 117 条路径、137 个操作 |
| 本机原生冒烟 | FastAPI 健康检查 200，Next.js 首页成功读取 API，9 个 Skill 加载通过。Redis broker 与结果库 PING 通过，`video-workbench` 和 `track_a_mix` 两个独立 Worker 均完成真实任务往返。混剪 Worker 注册了 `video_workbench.research.download` |

验收使用相同基线的隔离副本与本机便携工具链副本，未在原项目或演示系统运行命令。原生冒烟复用 V1.4 的前端生产构建副本，访问独立的 Web 3282、API 8282、PostgreSQL 57516、Redis 57595。未运行 Docker、远端 CI 或 V1.5-B 前端验收。测试素材均为本地合成，未连接真实下载源、真实手机、商城授权或付费模型。

## 数据与兼容性

[迁移 0028](../backend/migrations/versions/0028_v15a_backend_upgrade.py) 接续 `0027_daily_track_a_mix`。

- `assets` 和 `uploads` 增加 `product_code` 与 `category_code`。存量产品默认 `common`，分类可空。项目配置通过现有 `pack_config` 维护产品、分类及有序替代链。导入只合并给定条目。
- `track_a_runs.mix_policy` 保存预检产品、模式、候选、分类与替代策略快照。`track_a_mixes` 记录产品、合成模式和音源。历史空快照沿用旧库存读取逻辑。
- `tts_video_observations.category` 可空，用于保留离线快照提供的品类。`research_downloads` 按项目和请求编号去重，保存发起人、指定参考项、关联结果、状态和技术元数据。
- 新列存在非默认业务值或已有下载记录时阻止降级。首次升级不会回写旧成片和旧发布计划。降级前应先备份并检查受保护数据。

## 核心规则与证据

| 模块 | 规则与实测 |
| --- | --- |
| 动态配片 | 1、8、20、60 段均通过。优先同产品同类，再走项目替代链、同产品通用分类和公共池。按整条成片分配不同原素材，兼顾后续长段。1000 ms 段接受 750 ms、拒绝 749 ms。按 30fps 累计边界核验，不循环补时。每段返回 `exact / fallback / missing` 和缺料说明 |
| 草稿 | `visual_first` 调用 FFmpeg 场景检测。另用 2 秒双色硬切合成片在本机实测，草稿起点为 `[0, 1000] ms`，时长 `2000 ms`。`voiceover_first` 支持句级 JSON、SRT、已有拆解及本地转写协议。未附带转写模型 |
| 原声音轨 | 红色参考画面与 440 Hz 音源，蓝色系可剪辑素材。`reference_audio` 模式经 FFmpeg 生成 1080×1920 MP4。ffprobe 检出音视频两条流、`30/1`、30 帧，解码音轨有信号。逐帧检查 30 帧缩略像素均符合可剪辑素材色系。将参考片加入画面库存会被拒绝，Worker 重新核实已锁定的所有镜头后才单独加入音源 |
| 批量混剪 | 1–10 条，同一请求可重放，改参数冲突返回 409。请求 3 条且仅有 2 个不同组合时返回 2 个唯一指纹及不足原因，只投递两次。两条都停在 `waiting_review`。旧版两素材两槽的 4 种组合中有 2 种会重复原片，本次只允许 2 种不同排列 |
| 受控下载 | 仅显式编辑权限触发，Worker 再核权限。独立 yt-dlp 子进程限制协议、解析后的实际连接地址、文件大小、超时及输出位置。私有文件先经 FFprobe 和 FFmpeg 解码检查。合成 MP4 首次登记为 `reference_only`，重复文件命中 SHA-256，改封装标签的同内容文件命中 dHash 并复核解码音视频，库内仍为 1 条。覆盖内网、回环、数字 IP、路径穿越、软链、超限、截断及 member 403 |
| 热点 | 仅官方离线证据可以贡献 GMV 和单量，默认先按数值 GMV 再按单量降序，保留零值与缺失差异。高旧综合分未覆盖客观排序。依据分段与项目内可剪辑素材覆盖度提供 `mix / clone` 和说明。无可靠分段时保守建议先拆解 |
| 素材与脚本 | 以带 BOM 的 `category_cn,category_code,scope,notes` 合成 CSV 验证导入、产品与分类筛选、数量汇总。脚本库实测返回已选线的拆解、已确认分析和已锁定分镜，支持来源、搜索和分页 |
| 渠道与批量排期 | 用模拟设备对 A/B 两条已选成片及两条对应标题进行排期。错误配对全批回滚，成功时绑定账号、设备及各自标题标签快照。重放不重复建计划。未完成 G3 时推送被拒，逐条确认后仅派发一次设备队列。沿用单设备锁和 `draft_saved → confirmed_sent` 人工回执 |
| 自动化 | 读取两类任务独立开关、北京时间、配置、最近结果与下次运行。手动单任务使用额外批次，保留当日定时槽。测试分别拦截潜在的跨任务调用，确认只混剪不采集、只采集不混剪。只读成员不可启停或手动执行 |

## 新增 API

路径统一加 `/api/v1`。所有读取均校验项目访问权限，写操作要求编辑或管理员。带 `project_id` 的 GET 通过查询参数传入，项目路径中的 ID 除外。

| 方法与路径 | 使用约定 |
| --- | --- |
| `POST /research-items/{item_id}/track-a/draft` | 提供 `synthesis_mode`、`category_code`，口播可传 `sentences`、`sentences_json` 或 `srt`。人工核实草稿后沿用预检及 A 线选择 |
| `POST /track-a/runs/{run_id}/mixes/batch` | `request_id`、`count`、冻结的合成模式和可选产品范围。`voice_source` 可用 `muted`、`ugc_bed`、`own_audio`、`reference_audio`，自有音源另需版本与授权依据 |
| `POST /research/download` | 请求体含 `project_id` 及 `url` 或 `research_item_id`。建议显式传 UUID `request_id`，返回 202 |
| `GET /research/downloads/{job_id}` | 读取任务状态、元数据、实际关联的素材与参考项 |
| `GET /research/downloads` | 按 `project_id` 返回最近 100 个任务 |
| `GET /projects/{project_id}/asset-catalog` | 返回项目产品、分类字典和替代链 |
| `POST /projects/{project_id}/asset-catalog/import` | `category_map_csv` 原文、可选 `product_catalog` 和 `category_fallback_map`。分类作用域为 `sku` 或 `common` |
| `PATCH /assets/{asset_id}/classification` | 维护素材的产品和分类 |
| `GET /assets/summary` | 项目内按产品及分类统计，可带 `product_code`、`category_code` |
| `GET /assets/scripts` | `source=analysis/track_a/storyboard`、`search`、`limit`、`offset`，附带参考、运行和版本 ID |
| `POST /publish/plans/batch` | 指定 `project_id`、`request_id` 和 `device_key`。逐条给 `items`，或给等长的 `output_version_ids` 与 `candidate_ids`，并给 `scheduled_at`、`product_url`、可选 `interval_minutes`。只建立待 G3 的草稿 |
| `GET /automations` | `project_id`，返回 `collection`、`track_a_mix` 两类任务 |
| `PUT /automations/{task}` | 查询参数 `project_id`，请求体 `enabled` |
| `POST /automations/{task}/run` | 查询参数 `project_id`，请求体 `request_id`，返回 202 |

## 既有接口变化与上线边界

- `POST /uploads`、`GET /assets` 支持产品及分类。预检省略 `inventory` 时从项目内有分类的可剪辑原素材选择。显式传空列表仍表示空库存。更换产品或切段模式需重新预检。
- `GET /projects/{project_id}/research-items` 新增 `sort_by=gmv/orders/views/er/published_at`、`category`、`creator`、`source_channel=tts_api/sorftime/manual`。保留旧观察指标。推荐不触发下载或付费。官方指标来自已导入快照，未新接 OAuth 或回调。
- `GET /projects/{project_id}/publishing/devices` 返回 `DRAFTPILOT_DEVICES_JSON` 中的 `account_handle`、`channel_name`、`platform`，不返回设备地址。旧设备可继续走原有单条流程，批量排期要求已绑定账号。设备配置表示人工登记的关系，未联网验证手机当前实际登录账号。
- 下载限制由 `TOKFETCH_MAX_MB` 和 `TOKFETCH_MAX_SECONDS` 配置，默认 500 MiB 和 900 秒，同时遵守上传上限。仅支持允许公开读取的 HTTP(S) 直连 MP4 或可由提取器解析的同类格式。没有登录态、Cookie 或绕过访问控制的回退。重复内容保留既有参考来源，任务分别记录请求项和实际复用项。下载器已锁定依赖并完成离线初始化。真实站点可用性、网络故障下的长时任务和实机传输仍需另行授权验证。
