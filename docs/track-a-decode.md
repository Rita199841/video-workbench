# A 线归因拆解与库存预检

对应 [MVP 第 13 节](MVP.md)和[协作规范第 8 节](workbench-integration.md)。首期复用项目和既有素材版本，不引入商品库。预检只检查分类和时长。通过后仍需人工核对素材、替代方案、原声和使用范围。

## 来源与边界

从本地交付包 v0.4 移植 `pipeline/tools/viral_decode.py`、`build_tables.py` 及离线测试。交付清单标注 `feature/viral-decode@8c1b902ced7c20c516c165fd483614a5181554f2`。来源按随包 Git 文件校验表复核。已移除个人目录和默认业务素材路径，保留六份合成样例。后续更新分别比对上游规则和工作台验收用例。

- `request` 根据已有句界、音频转写、分类表和可选库存索引生成分析请求。人或分析工具另行给出归因判断，效果假设不能作为实测表现。
- `build` 以句界重建口播和时间轴，校验来源、时长、段序和证据，写出草稿、三张表、库存预检和可读报告。有创意卡时另存一行。输出必须使用新位置。CLI 只供可信的本地工作区使用。
- 在线入口复用 `adapter.preflight`，传入人工核对的口播段、参考版本和已过滤的库存时长。每段一个画面，至少需要段长的 75%，向上取整至毫秒。CTA 可按 STP、BBY、SET、SCN 顺序提出替代。替代原因必须展示。
- 命令行建表要求有效库存文件。工作台若确认可用素材为零，直接保留缺料结果。两种入口都不下载、不调模型、不触发渲染、发布或扣费。

## 从仓库根目录离线复验

```bash
uv run --directory backend --locked pytest tests/test_track_a_decode.py tests/test_track_a_adapter.py
DEMO="$PWD/backend/tests/fixtures/track_a"
OUT="$(mktemp -d)"
TOOL="$PWD/backend/app/integrations/track_a/viral_decode.py"
uv run --directory backend --locked python -B "$TOOL" request \
  --src "$DEMO" --source-id demo --duration 4 --category-map "$DEMO/category_map.csv" \
  --asset-index "$DEMO/asset_index.csv" --out "$OUT/request.json"
uv run --directory backend --locked python -B "$TOOL" build \
  --src "$DEMO" --source-id demo --duration 4 --category-map "$DEMO/category_map.csv" \
  --asset-index "$DEMO/asset_index.csv" --input "$DEMO/viral_segments.json" --out "$OUT/trial"
```

| build 返回码 | 合成验收条件 | 后续处理 |
| --- | --- | --- |
| 0 | 两段均有足够的同类或可替代素材 | 进入 G1，展示替代依据 |
| 3 | 将第一段 SCN 素材时长改成 0.1 秒 | 保存归因及缺口，暂停 A 线，可补料或另选 B 线 |
| 2 | 来源不符、句界异常或输入损坏 | 不生成有效结果，保留原记录 |

合成样例只验证工具协议。示例媒体名仅为占位，授权标记不构成实际入库许可。

## 工作台操作

按 [M1 首批接口联调](m1-integration.md) 配置独立开发库并启动 API 和前端。前端须设置 `VIDEO_TOOLS_API_ORIGIN` 并登录。内存示例模式没有持久化的预检入口。沿用已有项目和示例商品，不需要建立商品库。

1. 进入「爆款复刻」，在「参考视频」里选择与来源链接匹配的参考 MP4，打开「归因拆解与分流」。只有链接时先补齐文件。
2. 管理员或项目编辑填写 1 至 60 段口播。首段起点为 0 毫秒，其余起点递增，末段自动延伸至片尾。可从当前播放位置添加段落。逐段核对原文、画面、角色、分类、手法、依据和效果假设。已有完整且连续的人工标注可预填观察与假设，口播仍由人核对。
3. 从本项目的自有或可编辑授权素材中选择至多 100 个版本，填写与段落相应的分类编码。可留空查看缺口。服务端从已登记的版本获取时长，排除跨项目、参考片和内容重复的候选。预检逐段判断，尚未分配或预留具体镜头。
4. 点击「保存拆解并预检」，回看各段、缺口和替代依据。已保存记录对项目成员可见。重新打开同一参考可恢复最近结果。修改后重新预检会保留旧版本，只有最新版本可以选线。

| 选择 | 条件 | 下一步 |
| --- | --- | --- |
| A · 本地素材混剪 | 全部段落预检通过 | 保存选线并进入 [G1 配片与成片预览](#g1-配片与成片预览)。选线本身不会启动渲染。 |
| B · 爆款视频复刻 | 拆解已保存，允许存在缺料 | 确认选线后打开现有智能拆解页，对照归因逐段回看。仍须单独发起分析、核对并锁定报告。 |

## 接口与版本

在仓库根目录运行 `uv run --directory backend --locked alembic upgrade head`。迁移 `0009_track_a` 新建 `track_a_runs`。仅空表可降回 `0008_render_review`，有记录时迁移会拒绝删表。未增加环境变量。

- `GET /api/v1/research-items/{item_id}/track-a` 返回最新预检，无数据时返回 `null`。
- 同路径 `POST` 提交参考版本、请求编号、上一预检 ID（首次为 `null`）、口播归因和选定库存。快照包含工具版本、输入摘要、素材摘要、分类和逐段结果。相同操作者对最新请求的相同重试返回原记录。
- `POST /api/v1/research-items/{item_id}/track-a/{run_id}/route` 记录一次选线，写入审计。已选择同一产线时重试返回原结果。旧版本、冲突选线或分流前发现素材摘要变化返回 409。选线不会预扣预算或启动下游任务。

## 首轮合成验收记录

命令行用上方 4 秒样例，工作台用 FFmpeg 生成的不同颜色的 1 秒 MP4。分别验证工具返回码和工作台处理方式。

| 情况 | 命令行输入与实测结果 | 工作台输入与实测结果 |
| --- | --- | --- |
| 齐料 | 原始样例 SCN、CTA 各 3 秒，返回 0 | 1 秒 SCN 口播配 1 秒同类素材，需要 750 毫秒，预检通过并可选 A |
| 缺料 | SCN 改为 0.1 秒，CTA 保留 3 秒，返回 3 | 清空候选后保留归因，A 按钮禁用，强制请求 A 返回 409，可选 B |
| 证据错误 | 将来源 ID 改为 `other`，返回 2 | 错误参考版本返回 409，段落越界或口播缺失返回 422，均不创建预检 |

浏览器联调覆盖补料、选 A、重新登录恢复、放弃编辑、重检后转 B 与查看归因。执行以下命令可复验接口和数据库行为。测试仅使用合成素材。

```bash
uv run --directory backend --locked pytest tests/test_track_a_flow.py
uv run --directory backend --locked python -m app.export_openapi --check
```

## G1 配片与成片预览

从本地交付包 v0.4 的 `pick_assets.py`、`cut_segments.py`、`render.py` 和 `qc.py` 复用配片与切段规则。工作台使用独立的 FFmpeg 适配器，接收已经过权限和内容校验的本地副本。沿用原项目中的商品和素材版本。

### 启动与操作

1. 在独立开发库运行 `uv run --directory backend --locked alembic upgrade head` 到 `0010_track_a_mix`，按上文启动登录版工作台、API 和 Redis。API 与 Worker 使用同一个私有存储目录。Worker 的 PATH 需要 FFmpeg、FFprobe 及 libx264 编码器。
2. 运行 `./scripts/dev.sh worker` 消费默认队列。需要周期恢复时按[队列操作说明](video-analysis.md)启动一个 Celery Beat，已启动则直接复用。A 线使用本地 CPU，不需模型、密钥或额外渲染服务。
3. 在「归因拆解与分流」里选择 A 线，或重开已选 A 的结果并点「A 线配片与预览」。检查每段推荐的素材、替代依据和商品匹配，按毫秒调整素材入点，回看原片。入点为 **素材自身时间**。
4. 默认输出静音审核片。需要有声时，选择预检库存中可覆盖全片的授权 MP4，试听并填写原声使用依据。只取该版本从 0 开始的第一条音轨。画面授权与音轨授权须单独核对。仅供参考的 MP4 不参与画面和声音制作。
5. 勾选确认后提交。进入排队或渲染状态时可关闭页面，重新登录后打开相同参考查看进度。成功进入「待人工审核」，可定位每段、对照计划和实测帧数、创建新版本或回看旧版。重检后通过「查看历史混剪」只读查看上次生产记录。

### 规则与异常处理

- 一段一画面。按预检通过的实际分类筛选，含已经明确展示的 CTA 替代。优先推荐当前片中尚未用过的版本，同条件按版本 ID 排序，运营可改选。不会临时更换分类或循环画面补时长。
- 以 30 fps 对累计段尾时间四舍五入，相邻边界之差是计划帧数。入点后至少保留预检最低时长和「计划帧数 × 25 毫秒」两者中较大的值。首版居中裁切至 9∶16，短画面最低降至 0.75 倍。输出 H.264 1080 × 1920 MP4，授权有声版含 AAC。单次最多 60 段、5 分钟、32 MiB。
- 服务端先锁定预检、逐段素材版本、入点、帧数和原声范围。真正渲染时重新核对权限、版本和原件摘要。逐段计帧，并检查合片帧数、分辨率和音画轨首尾。选定原声缺失、时长不足或全静音时停止。失败后核对错误并提交新版本，不会自动换素材或降为静音。
- 预览仅向项目成员提供。服务端校验整文件大小与 SHA-256 后再响应分段读取，工作台对完整下载再次验算。技术检查通过后仍需 G2 人工审核。批量生成、逐版批准、正式发布及商品库不在本阶段范围内。

### 记录与复验

`track_a_mixes` 按预检保存独立版本和审计关联。排队中或运行中禁止再次提交同一预检，重复请求返回原任务。已提交版本不会随重新预检被改写。预检变更后，只有最新且已选 A 的预检能新增混剪。降级仅允许空表，已有记录时保留数据库及对应私有存储。

| API（前缀 `/api/v1`） | 用途 |
| --- | --- |
| `GET /research-items/{item_id}/track-a/{run_id}` | 回看同一参考下的历史预检，按 `previous_a_run_id` 查找较早的生产记录 |
| `GET /track-a/{run_id}/mixes?offset=0` | 推荐素材、不可提交的原因、最近任务和版本，每页 10 条 |
| `POST /track-a/{run_id}/mixes` | 提交 G1 确认、上一版 ID、请求编号、配片和音源，返回 202 |
| `GET /track-a/mixes/{mix_id}/video` | 获取校验后的私有预览，支持 HTTP Range |

队列消息只带混剪编号。Beat 每分钟查找遗留任务，未领取的任务可再次派发，排队超过 15 分钟或运行超过 17 分钟记失败。先排查 Redis、Worker、FFmpeg 和共享存储，再人工重提。

```bash
uv run --directory backend --locked pytest tests/test_track_a_mix.py tests/test_track_a_mix_engine.py
```

2026-12-17 本机合成验收使用独立 PostgreSQL、Redis、Celery Worker、FastAPI 和 Next.js。2 秒样片在 767 毫秒换镜，逐段计划与实测均为 23 帧和 37 帧。静音版实测只有 H.264 视频轨，有声版增加 AAC 音轨。两版均可通过授权接口读取并复核摘要。另在浏览器验证跨版本回看、无效入点拦截和重检后恢复历史。未使用真实商品、业务素材或付费服务。
