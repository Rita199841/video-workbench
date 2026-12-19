# V1.3-B · TTS 离线四榜与 B 线商业证据验收

2026-12-19 · 本地分支 `feat/v13b-tts-analytics-boards` · 等待复核，未推送。

## 基线与范围

V1.3-A 已在 [PR #30](https://github.com/Rita199841/video-workbench/pull/30) 通过 [5 项 PR 检查](https://github.com/Rita199841/video-workbench/actions/runs/50486400286) 后 Squash 合并。合并提交为 `83bb18b8d8e25dc3ecbd459c69464f8c5df11386`，父提交为 `50a71bf`。已核对 #29 改动、迁移 `0025_sorftime_two_pool` 和文件树 `d9d13ccfdc7b1dcec7ac9b14339fbd05997c92cf`。[合并后 main 检查](https://github.com/Rita199841/video-workbench/actions/runs/50487091148) 也为 5/5。

本阶段从上面的合并提交建立独立工作树。仅使用合成 JSON、本地生成的 MP4 和隔离的测试库。无店铺 OAuth、回调、令牌库、外网下载、付费调用或自动发布。保留原登录与本机演示开关。未运行 V1.3-B 远端 CI、移动端或真实店铺测试。

## 复核路径

1. 以编辑或管理员身份打开侧栏「发布与度量 → 数据复盘」。项目切换沿用 `/analytics?projectId=…`。顶部展示项目整体成本与合格交付，未交付时单条均摊显示「暂无合格交付」。成本和快照销售金额分开显示，不跨币种汇总。
2. 选择「导入 TTS 离线快照」，输入店铺标签，选 UTF-8 JSON 文件或粘贴原文，最大 10 MiB。输入包含 `dates.start_date_ge`、`dates.end_date_lt`、`first_page.videos`，可附 `details.videos` 与 `detail_requested_ids`。缺市场时手填，缺时区标记未知，缺币种或混币拒绝导入。测试样本构造见 `backend/tests/test_tts_analytics.py` 的 `sample()`。原始抓取响应、视频下载地址、访问令牌均不入库。
3. 切换批次，筛选商品 ID、达人 ID、发布日期和门槛。默认最低播放 3,000、最低点击 100、每榜 5 条。成交按归因 GMV 排序，转化按 CTOR 且额外检查点击，完播按完播率，互动按赞评分享之和除以播放。指标缺失不补零，同分再按播放降序、视频 ID 升序。仅已载入且符合筛选的视频，按视频计，非全店汇总。详情状态区分有效、空、失败、未请求和未知。
4. 勾选 1–20 条综合候选。服务端按相同筛选重算榜单并验证资格。送入参考池可跳到来源或为首条创建 B 线任务。核权 CSV 使用 UTF-8 BOM，含视频 ID、证据编号，授权状态始终为 `UNKNOWN`，防范表格公式注入。导出不下载媒体或授予使用权。
5. 要验证自动建议，先按明确的目标商品 ID 筛选后送入。观察窗口与市场匹配、同品至少两位不同达人达到门槛、候选具备正值归因 GMV、点击、CTOR 与完播率等条件时，可显示 `GO_PILOT`。未指定目标、证据不足或跨市场时，不自动判断商业验证通过。既有人工否决条件继续生效。达人 ID 去重不能排除全部转载，归因金额也不代表单品增量收益。G1 仍须人工确认，参考 MP4 缺失仍阻止后续分析。
6. 在素材库检查相似提示。新上传的原片用 FFmpeg 提取首帧 9×8 灰度差分指纹，项目内汉明距离 ≤ 8 提醒。提取失败或历史无指纹时跳过。相同开场、纯色帧可能误报，首帧不同的近似视频可能漏报。提示不改变素材权限或阻断上传。

## 接口与数据

公共前缀为 `/api/v1/projects/{project_id}/analytics/tts`。

| 方法与路径 | 角色 | 约束 |
| --- | --- | --- |
| POST /import | 编辑、管理员 | request_id、shop_label、snapshot_json 原文，可选 market。同项目原文 SHA-256 去重 |
| GET /snapshots | 成员 | 只读，无行锁 |
| GET /snapshots/{snapshot_id}/boards | 成员 | 动态四榜、综合清单、详情分布、现有成本报表，无行锁 |
| POST /snapshots/{snapshot_id}/promote | 编辑、管理员 | request_id、video_ids、filters。链接和已有视频编号去重，重复请求不重复写入 |
| GET /snapshots/{snapshot_id}/export-ids | 编辑、管理员 | 重复 video_ids 查询参数与当前筛选，按白名单验证所选候选 |

额外核对了同一视频以达人链接和规范分享链接反复出现的场景。公开观测与离线证据分开保留，切换来源不嵌套累积历史。已有素材列表新增可空 `dhash` 与 `similar_asset_ids`。OpenAPI 从 97 条路径、117 个操作增至 102 条路径、122 个操作，原路径定义无变更。

## 本机验收结果

| 检查 | 最终结果 |
| --- | --- |
| SQLite 全量 | 753 通过、12 跳过，另有 20 个子测试通过 |
| PostgreSQL 17.12 全量 | 765 通过，另有 20 个子测试通过 |
| TTS 专项 | PostgreSQL 17 项通过，覆盖精确小数、无效输入、重复提交、权限、只读无锁、四榜排序、候选资格、G1、跨源更新、CSV、指纹阈值和异常 |
| Alembic | `0025 → 0026 → 0025 → 0026` 通过。快照有数据和仅有 dhash 两种情况下均拒绝降级。升级 SQL 与 alembic check 通过 |
| 后端静态检查 | Ruff、OpenAPI 导出与 --check、git diff --check 通过 |
| 前端 | 50 项单测通过，TypeScript 和 Next.js 生产构建通过，包含 /analytics |
| 原生服务冒烟 | API、首页、9 个 Skill、数据库、Redis 及 video-workbench、track_a_mix 两队列往返通过。未用 Docker |
| Chrome 1440×984 | 双主题。0 控制台错误、0 警告、0 页面异常、0 站外请求 |

在 Chrome 中用合成文件载入 6/11 条视频，另以粘贴方式导入不同市场与币种的快照，验证 GBP 与 EUR 批次可独立切换。按商品 830071 过滤并改为 Top 3，送入 2 条，CSV 核对 2 条 UNKNOWN。首条证据示例为 EUR 2988.50、转化 9.10%、完播 68.00%，实际挂起 G1。只读账号可调整最低点击，导入、选择、晋升与导出控件均隐藏。两份本地合成视频均上传成功并相互提示相似。

### 仓库外截图

截图保存在本地工作树同级的 `../screenshots/`，不随 Git 交付。

| 文件 | 验收内容 |
| --- | --- |
| 01-import-dark.png | 暗黑导入框 |
| 02-boards-dark.png | 暗黑四榜与项目成本 |
| 03-boards-light.png | 白色四榜与商品筛选 |
| 04-candidates-light.png | 综合候选与送入成功 |
| 05-trend-light.png、06-trend-dark.png | 双主题 B 线商业证据与 G1 |
| 07-research-dark.png | 参考池 TTS 来源 |
| 08-member-dark.png、09-member-light.png | 只读视角与筛选 |
| 10-dhash-dark.png | 素材库相似提醒 |
