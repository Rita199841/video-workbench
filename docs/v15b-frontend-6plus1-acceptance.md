# SUNSORT V1.5 终版桌面验收

**当前状态**　本地验收通过，等待产品复核。分支 `feat/v15b-frontend-6plus1`，在 `6c25f75` 基础上增量修改，父提交为 `14bb1cd`。未推送、未创建 PR、未合并，未运行 GitHub Actions。

[打开白色版截图索引](../../screenshots/index.html)　·　[总控数据](../../screenshots/white-v15/02-overview.png)　·　[热点采集](../../screenshots/white-v15/07-preflight.png)　·　[脚本库](../../screenshots/white-v15/12-script.png)　·　[口播混剪](../../screenshots/white-v15/18-voice.png)

验收使用独立的本机服务和合成数据。Web 3326，API 8326，PostgreSQL 57528，Redis 57626，模拟 Sorftime MCP 58326。旧版 3325 未替换。只验证桌面端，没有接入发布后分时复盘或共享知识库。运行库实读迁移为 `0028_v15a_backend_upgrade`，未改迁移或依赖锁文件。

## 建议先看这四处

1. 从[白色封面](../../screenshots/white-v15/01-cover.png)进入总控，切换近 7 天、14 天、30 天和全部快照。对照[按达人](../../screenshots/white-v15/03-creators.png)和[四榜明细](../../screenshots/white-v15/04-boards.png)。点击品类行的单量数字也可[打开所选品类](../../screenshots/white-v15/05-drill.png)。
2. 在热点采集点击标签筛选，勾选多个品类或达人后点一键抓取。先核对[预计积分](../../screenshots/white-v15/07-preflight.png)。切换站点后必须重新预检。删除临时监控项并刷新后，对照[品类池](../../screenshots/white-v15/06-refreshed.png)与[达人池](../../screenshots/white-v15/07-handles-saved.png)。
3. 从[视频行盯住达人](../../screenshots/white-v15/07-follow.png)，对照总控「按达人」的已监控状态。点[同步到每日采集](../../screenshots/white-v15/07-sync.png)，核对[每日规则](../../screenshots/white-v15/07-daily.png)的站点、品类和原有开关。
4. 查看混剪预检「建议」列、脚本库底边和[只读成员热点页](../../screenshots/white-v15/27-reader-hot.png)。打开原图可按像素核验。截图按场景分批采集，素材、监控项、待审和排期数量随操作变化。

## 桌面改造与复测

| 范围 | 交互和证据 |
| --- | --- |
| 白色皮肤 | 根节点固定为 light，Ant Design 使用 defaultAlgorithm。删除主题切换和主题缓存读取。每组 Chrome 测试事先写入旧 dark 值，截图前断言白色且没有切换按钮。实测 224 / 60 px 侧栏、46 px 顶栏、白色品牌、封面同会话一次、[手动重播](../../screenshots/white-v15/47-replay.png)和 `?cover=0`。 |
| 总控 | 快照切换、站点币种、四张效率卡、三种经营视图、离线导入、单快照筛选和候选管理均保留。品类整行和达人「看爆款」携带项目、维度、快照和窗口。实测直接点击单量单元格坐标，下钻返回对应品类的 2 条 TTS 记录。 |
| 监控与采集 | 品类、达人及备注可增删，刷新重新登录后保留。总控和视频行共用同一监控池。站点切换 US → GB → US 实测持久化。品类和达人分别预检，单词单页均预计 2 积分，实际预检零消耗。未勾选时无法提交。模拟品类抓取返回 2 条。 |
| 带货视频池 | 切换全部、TTS、Sorftime、本周新品类 Top 10，展示 GPM、距发布天数和 7 天内「新起量」。使用客观排序，无主观综合分。Top 10 取本周一至今发布、当前筛选下官方 GMV 为正的视频，按 GMV、单量排序。话题按标题标签计数。音乐只统计有明确曲名的记录，合成数据缺曲名时显示缺数提示。 |
| 下载与生产 | [模拟下载](../../screenshots/white-v15/32-download.png)走本地素材替代网络传输，验证任务轮询、[原片绑定](../../screenshots/white-v15/33-downloaded.png)和[推荐制作跳转](../../screenshots/white-v15/34-recommended.png)。画面、口播、参考原声、两段 SRT、预检、[自动化抽屉](../../screenshots/white-v15/19-studio-auto.png)、提交 2 条、[逐条审片](../../screenshots/white-v15/21-review.png)与[预览](../../screenshots/white-v15/36-preview.png)已检查。复刻进入[拆解与分镜锁稿](../../screenshots/white-v15/37-analysis.png)，未调用付费模型。 |
| 资产与发布 | [素材库](../../screenshots/white-v15/10-media.png)按产品优先筛选，核对分类替代链、脚本详情和[标题库](../../screenshots/white-v15/13-titles.png)。发布依次核对[配对](../../screenshots/white-v15/22-pairs.png)、[手机渠道](../../screenshots/white-v15/23-devices.png)、[起始时间及间隔](../../screenshots/white-v15/24-schedule.png)、[下周看板](../../screenshots/white-v15/25-board.png)。对已有测试计划勾选 [G3 六项](../../screenshots/white-v15/38-g3.png)后关闭，保留待核对，未推送手机或提交真实发布。 |
| 对话、设置与只读 | 实测[本机对话查全景](../../screenshots/white-v15/46-dialog.png)、运行控制台、每日自动化、[编辑项目](../../screenshots/white-v15/40-project.png)和[费用台账](../../screenshots/white-v15/16-ledger.png)。只读成员逐页查看，监控池写入、抓取、下载、制作、批量排期和配置写入口隐藏。 |
| 旧路由 | `/tools/research` 和 `/analytics` 到 `/hotspots`，`/tools/local-mix` 和 `/tools/viral-clone` 到对应的 `/studio?tab=mix` 和 `/studio?tab=clone`。实测最终页面均为 200，项目、参考片、混剪 ID 与重复查询参数保留。 |

### 两处细节

- **脚本库底边**。复查旧 `12-script-light.png`，主内容区 x=224–1439、y=978–983 的 7,296 个像素均为旧背景色 `#f5f8f6`，没有复现可用于锁定原始原因的文字像素。已针对三列网格拉伸和文本截断的风险加固，网格从顶部按内容高度排布，摘要固定为三个实际行高，裁剪卡片越界。新图同一区域全部为 `#f6f8f7`。本次样本中卡片最下缘 y=459.5625，文档和视口均高 984 px，页面无多余纵向滚动。
- **混剪分类**。按项目产品、分类及通用分类字典分别解析替代码，找不到名称的部分保留原码。合成项目显示「替代匹配 · 通用 / 细节特写」。未在实现中写死该测试品类。

## 数据口径与接口

- 以所选快照的结束日为时间上界，结束日不计入。近 7、14、30 天仅取完整落在范围内的快照。「全部快照」取同店、同站点、同币种、同时区的完整快照。发生日期重叠时先保留所选快照，再优先较新的快照，不按天拆分金额。跨期视频按 ID 去重。多期、重叠、跨店及未知值用单元测试覆盖，浏览器用单份 7 日快照实际切换四档。
- 汇总只代表已载入视频，金额按原币种十进制累加。总数只汇总已知值，完全缺失显示「—」。均产、AOV、GPM 遇必要字段缺失或分母为零显示「—」，有效零值保留。CTOR 按商品点击加权，完播和互动按播放加权。四榜中的成交榜使用归因 GMV。没有将公开播放量与官方 GMV 拼成 GPM。
- 合成样本共 6 条，GMV 11,431.72 USD，单量 1,200，播放 295,194。实测单条均产 1,905.29，AOV 9.53，GPM 38.73，CTOR 15.00%，完播率 55.00%，互动率 4.91%。这些数据不代表经营实绩。
- 新增 `GET /api/v1/projects/{project_id}/analytics/tts/snapshots/{snapshot_id}/videos`，每页最多 200 条，包含未进入前 50 或未达排行阈值的视频。前端核对分页数量及重复 ID，避免用不完整的排行数据算全量指标。下钻按品类或达人筛选现有池，快照窗口内尚未入池的匹配视频单列只读。下钻不自动入池或授权下载。达人优先按 ID 分组，监控使用快照提供的名称或 ID，未联网验证其是否为平台真实账号。
- `GET /api/v1/projects/{project_id}/watchlist` 供成员读取。对应 PUT 仅限编辑和管理员，保存在 `projects.pack_config.watchlist`。默认 US，支持 US、GB、MY、PH、VN、TH、ID、JP。最多 20 个品类词、30 位达人，备注最多 100 字符。校验空值、重复、非法链接、数量和未知字段。跨项目 404，未登录 401，只读写入 403，无效输入 422。前端附带上次读取值，冲突 409，保留项目其他配置。审计仅记站点和数量。
- 手动抓取沿用原接口每批 10 项上限。同步每日采集可一次写入全部 20 个品类词和站点，确认后改用标题检索，保留原开关、时间、配额和预算。未开启的每日规则不会因同步自动启动。

## 可复核的测试结果

| 检查 | 最终结果 |
| --- | --- |
| SQLite 全量 | 804 通过，15 跳过，另 20 个子测试通过，用时 275.42 秒 |
| PostgreSQL 全量 | 819 通过，另 20 个子测试通过，用时 284.26 秒 |
| Ruff 及 OpenAPI | `ruff check .`、`ruff format --check .` 全部通过，235 个 Python 文件符合格式。`python -m app.export_openapi --check` 通过 |
| 前端 | `pnpm --dir apps/web test` 93/93，`pnpm --dir apps/web typecheck` 与 `pnpm --dir apps/web build` 通过，Next.js 16.5.1 |
| Chrome 159.0.8154.108 | 12 组最终交互记录，468 次 API 响应，其中 200 共 465 次、201 共 1 次、202 共 2 次。控制台错误、警告、未捕获异常和 Hydration 警告均为 0 |
| 本地截图 | 68 张 PNG，全为 1440 × 984，分 7 组。图库在工作树外的 `../../screenshots/white-v15/`。原有截图保留，索引只展示终版，支持原图、方向键和 Esc |

测试和生产构建使用隔离副本，已逐字节比对工作树中的前端源文件与测试、后端应用与测试以及生成契约，共 354 个文件。工作树再次通过 Ruff、OpenAPI 和 `git diff --check`。为通过全量 Ruff 格式检查，6 个原有文件仅调整格式，已核对语法树一致，涉及 story_schema、track_b、storage、track_a/mix、后端 orchestrator 和 test_track_a_mix_engine。

未用外网抓取、真实积分、付费模型、真实店铺或手机。截图、测试凭据、服务日志和本机数据都留在仓库外。上一版的测试记录可从本地提交 `6c25f75` 的同名文件查阅。
