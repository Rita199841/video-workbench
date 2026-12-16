# 视频生产拓展设计：Hypit 与开源 Wan 双轨接入方案（v0.2 定稿）

2026 年 12 月 13 日定稿，12 月 16 日按[架构与协作规范 v0.2](workbench-integration.md)同步工具入口与审核边界。

本文描述制作引擎的目标设计。最初的轨 B 原型用两个独立页面展示虚构样例。整合后的产品导航见 [MVP 第 4 节](MVP.md#4-前端页面与交互)，引擎接入和验收进度按各阶段记录核对。

## 已确认的决策前提

1. **主工作台地位不变**：保留 `video-workbench` 作为唯一业务真相源（项目、商品事实、素材库、版本、权限、质检、审核、成本台账），Hypit 与 Wan 仅作为受控制作引擎接入，不替代工作台。
2. **两条生产线共用工作台。** 伙伴维护 A 线本地素材混剪，Rita 维护工作台和 B 线爆款视频复刻。两条线复用参考拆解、商品事实、脚本库、素材库和标题库，共用质检、版本审核、费用台账与发布中心。
3. **元素替换首版采用开源 Wan**：镜头级人物/物品替换首版基于开源 **Wan** 生态（Wan2.1 / Wan2.2 VACE 与 Wan-Animate）落地，后端通过统一 `ElementSwapAdapter` 接口隔离供应商差异，后续可平滑切换商业视频模型（如 Kling、Runway、Seedance 等）而不改动上层业务流程。
4. **v1 参考视频输入口径**：采用“同事填写参考链接 + 手动上传对应 MP4”。参考链接仅作为来源元数据，不依赖自动爬虫抓取外部平台；无可用本地视频文件时不进入后续自动化制作。
5. **元素替换归入 B 线，项目必选。** 从“视频生产 → 爆款视频复刻”进入，在具体镜头选择元素替换，原工具链接继续兼容。选择所属项目后带出商品卖点、红线禁词、成员角色、预算余额和授权素材池。任务、版本、审计和每笔 `cost_entries.project_id` 都归属该项目。
6. **关键镜头默认先验**。多镜头替换先审样片，单镜头免二次暂停。编辑及以上可申请跳过先验。高风险试跑或跳过先验均需二次确认，具体规则见第 3.3 节。
7. **本机 Studio 精修入口直接可见**。项目编辑及以上可从成片抽屉直接下载所选版本工程包。服务端关闭 Studio 对外端口，本机修改后须回传为新版本并重新质检审核。

---

## 1. 定位、能力边界与非目标

### 1.1 两项核心拓展能力

在 [MVP v0.3](MVP.md) 第 5.4 节定义的三种制作方式（本地混剪、AI 生成、AI 与本地混合）之上，轨 B 重点承担以下两项高复用能力：

| 能力标识 | 能力名称 | 核心输入 | 核心输出 | 适用业务场景 |
| --- | --- | --- | --- | --- |
| `hypit-viral-clone` | **能力 1：爆款视频复刻** | 参考视频 MP4、自有/已授权素材包、商品事实与卖点、目标语言/音色参数 | 含词级时间轴的 `v1.svml` 工程源码包、成片 MP4、素材溯源与费用清单 | 借用爆款结构节奏，快速替换自家实拍 B-roll、配音、逐词动态字幕与商品贴片卡片 |
| `video-element-swap` | **能力 2：镜头级元素替换** | 已授权/自有底片 MP4、目标人物或商品参考图、分镜拆解与替换指令 | 替换片段 MP4（无字幕）、先验或豁免记录、Hypit 总装的完整成片与 SVML | 自有老片翻新、签约达人素材替换新品或本地化换人，局部修改单个镜头画面 |

### 1.2 Hypit 与开源 Wan 的职责边界

两者职责必须严格分离，避免误用导致成本失控或成片不可修改：

- **Hypit（声明式视频编译与总装引擎）**：负责将参考视频或分镜结构编译为结构化工程源码（SVML），通过 WhisperX 将画面、贴片、B-roll 与高亮字幕锚定到**词级时间跨度**而非死板秒数，并基于 HyperFrames（并发 Headless Chromium + FFmpeg）渲染合成最终带动态版式与字幕的 MP4。**Hypit 本身不负责高保真像素级换人或换物重绘。**
- **开源 Wan（像素级单镜头重绘引擎）**：仅针对拆镜后明确需要替换人物或物品的**单镜头短片段（建议 3–5 秒）**执行像素级重绘、角色迁移或局部掩码替换。输出干净、无烧录字幕的替换镜头，交回 Hypit 统一配音、上字幕和总装。

### 1.3 v1 非目标

以下事项明确排除在首版拓展范围之外：

- **不做全网自动抓取**：不接第三方或平台爬虫接口自动下载参考链接视频。
- **不做整片直接重绘**：禁止把 20–60 秒完整成片直接丢给 Wan 做端到端视频重绘（显存、耗时、Logo 变形和字幕糊化风险均不可控）。
- **不向全员暴露 Hypit Studio**：服务端不直接开放 Hypit Studio Web 端口给同事多人同时在线编辑，避免权限绕过、服务器内存打满和工作台状态双写。
- **不跳过审核与费用台账**：任何由 Hypit 或 Wan 产出的视频，必须回流工作台完成技术质检、人工审核和费用记账，外部生成或自建 GPU 算力不得绕过 `cost_entries` 台账。

---

## 2. 总体架构与双轨定位

### 2.1 双轨全景架构

```mermaid
flowchart LR
    U["工作台提交任务 (参考链接 + MP4 + 素材与参考图)"] --> CHK["参考视频就绪检查与版权范围标记"]
    CHK -->|"缺MP4"| WAIT["保持 waiting_input (等待补传MP4)"]
    CHK -->|"文件就绪"| ROUTE{"参考详情 · 确认归因拆解后选择产线"}
    ROUTE -->|"A 线"| PRE{"库存预检、素材与原声范围"}
    PRE -->|"G1 配片确认"| A1["FFmpeg 混剪脚本 (切片 / 变速 / 拼接)"]
    PRE -->|"缺料"| GAP["暂停混剪，列出缺口"]
    GAP -->|"补料后重检"| PRE
    GAP -->|"另开 B 线任务"| PLAN
    ROUTE -->|"B 线"| PLAN["G1 确认原创脚本、分镜和音频方案"]
    PLAN -->|"结构复刻"| B1["Hypit 爆款复刻 (SVML编译 + 填槽渲染)"]
    PLAN -->|"镜头级元素替换"| AUTH{"底片有编辑授权？"}
    AUTH -->|"仅供参考，用户选择转入复刻"| B1
    AUTH -->|"自有或授权"| B2["拆镜分级，高风险优先实拍，试跑或跳过须确认"]
    B2 -->|"默认多镜头"| PILOT["Wan 试跑 1–2 镜，waiting_review"]
    PILOT -->|"放行或降级实拍"| FINISH["处理剩余镜头"]
    B2 -->|"单镜头或授权跳过"| FINISH
    FINISH -->|"无字幕片段"| COMPOSE["Hypit 总装"]
    COMPOSE --> OUT
    A1 --> OUT["统一回流 video-workbench (资产入库 + 溯源 + 费用台账)"]
    B1 --> OUT
    OUT --> QA["产线内技术质检与 G2 逐版审核"]
    QA -->|"按时间点或镜头留反馈"| REV["对应产线局部返修，输出新版本"]
    REV --> OUT
    QA -->|"选定通过的版本"| PUB["发布中心 · G3 确认计划"]
```

### 2.2 两条产线的三种引擎执行方式

| 维度 | 轨 A：FFmpeg 混剪填槽 | 轨 B-1：Hypit 爆款复刻 | 轨 B-2：Wan 镜头替换 + Hypit 总装 |
| --- | --- | --- | --- |
| **典型场景** | 纯自有实拍片段拼接、对排版字幕要求常规、需导出手机端二次精修 | 复用爆款结构、换配音/多语言、动态卡拉 OK 字幕、B-roll 与商品卡片批量变体 | 在已有授权底片中将出镜人物或展示物品替换为指定对象，再统一套字幕音轨 |
| **核心引擎** | Python + FFmpeg / FFprobe | Hypit CLI + WhisperX + HyperFrames | 预处理(SAM2/DWPose) + 开源 Wan + Hypit 总装 |
| **算力依赖** | 轻量 CPU 节点 | 高内存 CPU 节点（控制 Chromium 并发） | 独立 GPU 推理节点（单镜重绘） + CPU 总装 |
| **手机草稿兼容** | **支持**（可保留分轨结构供外部客户端工具桥接） | **不支持**（Chromium 直接渲染为成品画面，改版通过 SVML 重编译） | **不支持**（总装阶段走 Hypit 成片渲染） |
| **失败/风险降级** | 时长或素材不足时暂停并列出缺口。补料后重检，或由用户另开 B 线任务 | 生成槽位受阻时强制回退至本地已授权实拍片段 | 复杂手部操作或 Logo 严重失真时，降级为 `fallback_real_clip`（换用实拍镜头） |

### 2.3 与 `MVP.md` 四层架构对齐

本拓展完全沿用 [MVP v0.3](MVP.md) 第 3.1 节的四层职责划分，不新增独立业务数据库或第二套审批流：

- **Web 工作台（`apps/web/`）**：承担链接登记、MP4 上传、版权范围勾选、生产路线选择、成片预览与**按时间点/镜头提交反馈**。
- **Agent 与流程层（`backend/app/modules/`）**：由既有 `research`、`creative`、`production`、`reviews` 驱动固定编排、关键镜头先验暂停和 `v1 -> v2` 返修流转。
- **Harness 能力支撑（`backend/app/harness/`）**：装配商品事实快照、受控素材子集与 Skill 规范，执行原子预算预留与费用汇总，不让制作工具直接扫描全量本地磁盘。
- **数据与资产层（PostgreSQL + `StorageAdapter`）**：所有参考 MP4、单镜头重绘产物、SVML 工程包、成品 MP4 及其 `asset_links` 均由后端统一签发对象键和版本。

---

## 3. 端到端业务流程与 v1→v2 局部返修闭环

### 3.1 参考视频就绪检查（链接 + 手动上传 MP4）

对齐 [MVP v0.3](MVP.md) 第 2 节及第 5.2 节规定，参考链接本身不能替代媒体文件：

1. 创建调研条目时可先登记 `reference_url`。进行视听拆解或制作前，通过标准上传接口绑定对应的获准 `MP4` 文件。
2. 仅保存链接、未完成上传和 FFprobe 可解码性校验前，条目状态保持资料不足，对应 `skill_run` 停在 `waiting_input`，界面不得显示“已完成视频分析”或下发 Hypit/Wan 任务。
3. 入库时强制标注来源授权范围（`usage_scope`），从流程和权限上隔离参考池与商用素材池：
   - `reference_only`：**仅用于结构拆解与节奏参考**（如外部平台采集的爆款链接视频）。可用于轨 B-1 学习骨架，但**严禁**进入混剪实拍素材池，且**严禁**作为轨 B-2 元素替换的直接底片保留原达人肖像或声纹。
   - `licensed_editable`：**已获肖像与二创授权的达人/外采视频**。可作为轨 B-2 元素替换底片，允许保留合法授权的动作骨架并替换人物或商品。
   - `internal_original`：**公司自有实拍或完全自有历史成片**。可同时用于混剪填槽、爆款翻新与元素替换。

### 3.2 能力 1 流程：爆款视频复刻（`hypit-viral-clone`）

1. **输入校验与打包。** Harness 读取已确认的拆解、锁定的原创脚本与分镜、商品卖点与禁词约束、参考 MP4（仅取结构）及获准的素材版本，组装受控 `JobManifest`。
2. **结构编译与资产替换。** 按锁定分镜和参考节奏编译初版 SVML，B-roll 槽位优先填入已授权的本地实拍片段。按 G1 确认的音频方案制作静音审核片或使用获准配音和音乐。参考原声仅供分析时不得进入成片。
3. **编译渲染与产物归档**：HyperFrames 渲染出 `v1.mp4`，同时将完整可编辑工程包 `v1.svml`（含对齐时间戳与样式配置）一并上传对象存储作为资产版本留存，并将每个槽位引用的素材 ID 与外部模型用量写入 `asset_links` 和 `cost_entries`。

### 3.3 能力 2 流程：镜头级元素替换（`video-element-swap`）

1. **拆镜与策略分级**：先通过 FFprobe/场景切分与拆解表将已授权底片按物理镜头切段，由创意/制作环节为每个镜头分配处理策略：
   - `keep_or_real_clip`：无需替换，直接沿用原底片或替换为自家已有实拍片段；
   - `swap_character`：保留动作节奏，将出镜人物替换为目标人物参考图（纯口播镜头优先评估数字人/口播方案，全身或半身动作镜头交 Wan-Animate）；
   - `swap_object`：将画面中的特定物品替换为目标商品参考图（交 Wan VACE 或“首帧精修 + 图生视频”流水线）；
   - `fallback_real_clip`：对**复杂手部交互、精细功能操作、多小字特写**等 AI 极易穿帮的镜头，在拆镜阶段即标记优先降级为自有实拍填槽。
2. **关键镜头先验与高风险确认**。底片先按所属项目和授权范围校验。选中 `reference_only` 时红框阻断提交，提供携带项目和参考素材的一键结构复刻入口。对可编辑底片按下表执行，只有 `swap_object` 和 `swap_character` 计入 Wan 替换镜数。

   | 触发条件 | 决定与预算 |
   | --- | --- |
   | 多镜头，默认开启先验 | 按风险由高到低取 1–2 镜，每镜 3–5 秒。先预留样片预算，生成后暂停于 `waiting_review`，释放 Worker。对比原片与无字幕样片，核实商品、Logo、手指与人物边缘。放行或一键降级实拍时记录决定，复核剩余预算后总装。降级保留试跑用量。 |
   | 仅 1 个替换镜头 | 单次运行后直接总装，免二次暂停。若该镜仍属高风险，提交前照常二次确认。0 个替换镜头只做实拍编排与总装。 |
   | 编辑或管理员勾选“跳过先验直接总装” | 服务端复核角色，按全部替换镜和总装一次预留，记录项目、操作者、时间、镜头策略与跳过决定。普通成员不可跳过。 |
   | 高风险镜头仍选 Wan，或勾选跳过先验 | 提交前用 Ant Design Modal 确认。选择“将高风险镜降级实拍”会设为 `fallback_real_clip`，撤销跳过并重算镜数、先验和预算。选择“确认强行试跑并写审计记录”按已选策略执行。关闭弹窗取消提交。 |

   四镜样例中，03 为复杂手部交互，默认降级实拍。01、02 默认替换物品，优先试跑风险较高的 02。若 03 改选 Wan 且确认试跑，优先审阅 03。审阅台显示原画面与开源 Wan VACE 720p 无字幕样片，人物替换对应 Wan Animate。示例用量 `94.5 gpu_seconds · pending` 表示算力单价待核实。
3. **其余镜头执行与 Hypit 总装**：全部替换镜头均导出为**无烧录字幕的干净片段**并入库为 `swapped_shot_clip`；随后统一送入 Hypit SVML 轨道，与其余实拍片段、新配音、BGM 及 WhisperX 逐词字幕总装渲染为最终 `v1.mp4`。

### 3.4 “生成初稿 → 第 3 秒留反馈 → Agent 改出第二版”闭环与 Studio 边界

为保障多人协作可追溯，标准返修流程全部收敛在 `video-workbench` 内部完成：

1. **初稿交付预览**：服务端将 `v1.mp4` 写入对象存储并生成预览访问链接，同事直接通过工作台内置播放器看片，无需连接渲染主机本地端口。
2. **定点反馈与局部返修建单**：同事定位到 `00:03`（或指定 `shot_id`）填写结构化反馈（例如“00:03 画面换为产品特写镜头 / 该处字幕文案改短 / 第 2 镜换物品重绘”），通过工作台审核/质检记录提交。后端依据该记录创建绑定同一 `root_delivery_task_id` 的局部返修任务，并锁定引用的 `v1.svml` 版本。
3. **增量修改与双版本留存**：
   - 若反馈属于**版式、字幕、文案、替换素材槽位**调整：Agent 读取 `v1.svml`，仅修改第 3 秒对应的语义锚点或资产引用，**尽量复用未变动片段的音频、对齐数据与镜头缓存**后重新编译；
   - 若反馈属于**替换镜头画面穿帮**：仅对对应单镜头重新调用 `ElementSwapAdapter` 产出生效新片段，再交 Hypit 重新总装；
   - 产出 **`v2.mp4` 与 `v2.svml`** 作为全新不可变资产版本入库，**完整保留 `v1.mp4 / v1.svml` 及其审核与费用记录**，不允许覆盖原文件。
4. **Hypit Studio 边界控制**：
   - 服务端不直接暴露 Studio 端口。项目编辑及以上在 v1 和 v2 的预览面板均可直接看到“下载工程包供本机 Studio 精修”，下载前由后端复核项目权限和工程版本并签发短期链接。
   - 入口旁明确提示“本机微调后须作为新版本回传工作台质检审核”。本机生成的 MP4 与新 SVML 经标准上传接口回传，沿用交付链并新增版本（如 `v3`），保留原版本及审核记录。

---

## 4. 模块、适配器、数据契约与 API 对齐

本节严格对齐 [MVP v0.3](MVP.md) 第 5、6、9 章的模块边界与扩展约定。

### 4.1 后端适配器设计（`backend/app/integrations/video/`）

在现有 `backend/app/integrations/` 下新增 `video/` 子包，将编排引擎与像素重绘引擎彻底接口化：

| 文件路径 | 核心抽象/类 | 职责说明 |
| --- | --- | --- |
| `backend/app/integrations/video/base.py` | `VideoCompilerAdapter`、`ElementSwapAdapter` | 定义异步提交、状态查询、取消、日志与产物拉取、原始用量/算力耗时证据采集协议；上层服务只依赖这两个抽象接口 |
| `backend/app/integrations/video/hypit.py` | `HypitAdapter` | 实现 `VideoCompilerAdapter`：为单次运行创建隔离临时工作区，写入 `JobManifest`，锁定允许调用的外部 Provider 白名单与 HyperFrames 并发上限，执行 CLI 编译渲染并回收 MP4、SVML 包及溯源用量 |
| `backend/app/integrations/video/wan_swap.py` | `WanElementSwapAdapter` | 实现 `ElementSwapAdapter`：对接独立 GPU 节点上封装好的开源 Wan 服务接口（支持 VACE / Wan-Animate 与 SAM2/DWPose 预处理），提交单镜头重绘任务、保存外部任务号、轮询结果并映射标准错误码。未来引入 Kling/Runway 等模型时只需新增对应适配器并切换配置 |

### 4.2 数据模型复用与最小扩展

优先复用 [MVP v0.3](MVP.md) 第 6 章既有表结构，仅补充少量枚举值与受 Pydantic/JSON Schema 校验的元数据字段，不打破原有核心外键关系：

| 已有表 | 复用方式 | 拓展补充要点 |
| --- | --- | --- |
| `research_items` / `research_versions` | 保存参考链接、上传的参考 MP4 资产关联及时间段拆解结果 | 增加 `usage_scope`（`reference_only` / `licensed_editable` / `internal_original`），校验无可用 MP4 时不得标记为已拆解 |
| `production_tasks` | 记录交付任务、实验组/批次、`root_delivery_task_id`、选定成片版本 | 细化生产执行路线标识 `engine_mode`（`ffmpeg_mashup` / `hypit_clone` / `wan_swap_hypit_compose`）及关键镜头先验标记 |
| `jobs` / `job_attempts` | 调度并追踪 Hypit 编译与 Wan GPU 推理后台任务 | 支持 `waiting_external` 与 `needs_reconciliation` 状态，保存外部推理任务号、渲染节点标识与实际执行耗时 |
| `assets` / `asset_versions` / `asset_links` | 存储并追溯参考视频、实拍切片、替换镜头、SVML 包与成片版本 | 资产类型扩充 `svml_bundle`（工程源码压缩包）与 `swapped_shot_clip`（替换后无字幕单镜头）；`asset_links` 记录成片/SVML 与输入素材及替换镜头的逐镜对应关系 |
| `skill_runs` | 关联本轮运行的 Skill 版本哈希、固定输入快照、检查点与人工等待原因 | 关键镜头待人工确认、缺参考 MP4 时使用 `waiting_review` / `waiting_input`，返修关联上一运行记录 |
| `quality_checks` / `reviews` | 保存程序质检问题与同事在某时间点（如 `00:03`）留下的返修意见 | 沿用按 `shot_id` 与时间区间（`start_ms` / `end_ms`）定位问题的结构，直接作为下轮局部返修任务输入 |
| `cost_entries` / `cost_rate_versions` | 统一记录 LLM 改写、TTS 配音、第三方 API 与自建 GPU 算力成本 | 为开源 Wan GPU 节点在 `cost_rate_versions` 中配置按秒/按算力单价的内部核算规则；若 GPU 成本单价尚未确定，标记为 `pending`（待核实），不记零费用 |

### 4.3 核心数据契约草案

以下为后端调度层与适配器之间的受控数据结构示意（所有文件引用均对应经过权限校验的 `asset_version_id` 与服务端签发的隔离路径）：

**1. Hypit 执行输入清单（`JobManifest`）**

```json
{
  "run_id": "sr_20261213_001",
  "project_id": "proj_lamp_01",
  "engine_mode": "hypit_clone",
  "base_svml_asset_version_id": null,
  "reference_video": {
    "asset_version_id": "av_ref_901",
    "usage_scope": "reference_only",
    "local_path": "/work/sr_001/inputs/ref.mp4"
  },
  "product_facts": {
    "product_id": "prod_desk_lamp",
    "key_claims": ["无频闪护眼光源", "三档触控调光"],
    "forbidden_words": ["100%治近视", "医疗级护眼"]
  },
  "allowed_assets": [
    {
      "asset_version_id": "av_clip_102",
      "shot_type": "close_up",
      "subject": "desk_lamp_switch",
      "duration_sec": 3.4,
      "usage_scope": "internal_original",
      "local_path": "/work/sr_001/assets/clip_102.mp4"
    }
  ],
  "feedback_patch": {
    "target_timestamp_sec": 3.0,
    "target_shot_id": "shot_02",
    "instruction": "第3秒切入台灯触控开关特写，字幕缩短为两行"
  },
  "constraints": {
    "max_chromium_concurrency": 1,
    "allow_external_video_gen": false,
    "reuse_cached_audio": true
  }
}
```

**2. 开源 Wan 单镜头元素替换请求（`ElementSwapShotRequest`）**

```json
{
  "job_attempt_id": "ja_swap_007",
  "provider": "wan_vace_local",
  "swap_type": "swap_object",
  "is_pilot_key_shot": true,
  "source_clip": {
    "asset_version_id": "av_licensed_04",
    "usage_scope": "licensed_editable",
    "shot_id": "shot_02",
    "start_sec": 2.8,
    "end_sec": 6.2,
    "local_path": "/work/swap_007/shot_02.mp4"
  },
  "target_reference_images": [
    {
      "asset_version_id": "av_prod_img_01",
      "role": "target_object",
      "local_path": "/work/swap_007/product_front.png"
    }
  ],
  "target_resolution": "720p",
  "preserve_audio": false,
  "timeout_sec": 600
}
```

**3. 适配器统一回流清单（`ExecutionOutputManifest`）**

```json
{
  "status": "succeeded",
  "outputs": {
    "rendered_video_path": "/work/sr_001/outputs/v2.mp4",
    "svml_bundle_path": "/work/sr_001/outputs/v2_svml.tar.gz"
  },
  "used_asset_version_ids": ["av_clip_102", "av_swapped_007"],
  "cache_reused": true,
  "usage_events": [
    {
      "idempotency_key": "sr_001_tts_01",
      "provider": "tts_provider_x",
      "usage_quantity": 185,
      "usage_unit": "chars",
      "billing_status": "confirmed"
    },
    {
      "idempotency_key": "ja_swap_007_gpu",
      "provider": "wan_vace_local",
      "usage_quantity": 94.5,
      "usage_unit": "gpu_seconds",
      "billing_status": "pending"
    }
  ]
}
```

### 4.4 Skill 规范落位（`skills/`）

按 [MVP v0.3](MVP.md) 第 11 章与 `skills/README.md` 约定，Skill 规范作为代码仓库内受版本控制的包维护（不放在数据库在线热改）：

- 在 `skills/` 下新增或作为 `video-production` 子规范维护：
  - `skills/hypit-viral-clone/`（`SKILL.md`、`schemas/`、`examples/`）
  - `skills/video-element-swap/`（`SKILL.md`、`schemas/`、`examples/`）
- 在 `skills/registry.yaml` 中将上述能力映射到后端执行适配器，运行 `skill_runs` 时记录代码版本哈希、输入快照和输出检查结果，输出必须通过结构校验与合规检查，不得仅由 Agent 自评宣布成功。

### 4.5 API 对齐（`/api/v1`）

优先复用 [MVP v0.3](MVP.md) 第 9 章既有端点，不另起一套平行接口：

| 既有接口 | 在本拓展中的承接方式 |
| --- | --- |
| `POST /projects/{id}/research-items` 与 `POST /uploads` | 提交参考链接并上传 MP4，传入并持久化 `usage_scope`；未上传可用 MP4 时拒绝触发制作 |
| `POST /production-tasks` | 创建制作任务时指定 `engine_mode`（`ffmpeg_mashup` / `hypit_clone` / `wan_swap_hypit_compose`），写入输入快照 |
| `POST /skill-runs/{id}/resume` | 关键镜头样片确认或补充 MP4 后，经权限与版本校验幂等恢复执行 |
| `POST /reviews` | 提交按 `start_ms / end_ms` 或 `shot_id` 锚定的反馈意见（如“第 3 秒修改”） |
| `POST /production-tasks/{id}/revisions` | 基于 `reviews` 记录与原 `root_delivery_task_id` 创建局部返修任务，触发 Agent 修改 `v1.svml` 生成 `v2` |
| `GET /projects/{id}/cost-summary` | 汇总同一交付链下所有尝试、单镜重试与自建 GPU 计价成本，标记待核实笔数 |

### 4.6 前端集成与协作边界（给接入同事）

首页待办直达所属任务和版本。B 线在制作页保留分镜确认、样片核对、成片选版与返修复审。下表的两条路由继续支持直接访问，元素替换从具体镜头进入。获准跳过单镜头先验时，仍须完成整片 G2 审核。发布中心只接收已选定的通过版本，首期用模拟回执验证交接。

工具布局、导航和样式在 `apps/web/src/app/tools/`，页面逻辑在 `features/viral-clone/`、`features/element-swap/`，共享状态和数据适配在 `features/video-tools/`。保留 SSR 健康探针和原有项目权限检查。

| 路由 | Query 与行为 |
| --- | --- |
| `/tools/viral-clone` | 可传 `projectId` 与 `refAssetId`。例如 `/tools/viral-clone?projectId=proj_lamp_01&refAssetId=proj_lamp_01-ref`。根据项目内的逻辑素材 ID 解析来源链接和可用 MP4 版本，绑定为结构参考。 |
| `/tools/element-swap` | 可传 `projectId`。例如 `/tools/element-swap?projectId=proj_cup_01`。未授权底片只提供阻断提示与上述复刻链接，使用 URL 编码传递两个 ID。 |

无项目时先选择或快速新建，未知或越权项目须重选。顶栏切换工具沿用项目，切换项目清除旧引用与表单。跨项目、无效或未就绪的参考文件进入 `waiting_input`，补齐后才可提交。Query 只用于预选，不能授予权限。链接、密钥、文件路径和签名下载地址均不通过 Query 传递。

**TypeScript 契约**以 [types.ts](../apps/web/src/features/video-tools/types.ts) 为准。接入时在 [host-adapter.ts](../apps/web/src/features/video-tools/host-adapter.ts) 实现同一 `VideoToolsHost`，在 `VideoToolsProvider` 替换工厂。以下方法均返回 Promise，路径相对 `/api/v1`，业务端点为后续接入约定。

| 方法及返回值 | 宿主 API 与校验 |
| --- | --- |
| `load(): Promise<WorkspaceData>` | 聚合授权范围内的 `GET /projects`、项目详情、`/assets`、`/projects/{id}/cost-summary` 及任务、运行详情。按项目和工具恢复待审与历史结果，运行中每 3 秒轮询，离页停止。 |
| `createProject(name: string, product: Product): Promise<Project>` | `POST /projects` 绑定真实商品 ID，返回项目角色、事实、禁词、可用预算和素材。正式生产要求已确认脚本版本。 |
| `bindReference(projectId: string, url: string, file: File): Promise<Asset>` | `POST /uploads` → 直传 → `POST /uploads/{id}/complete` → 校验解码与入库状态 → 关联 `POST /projects/{id}/research-items`。逻辑 ID 用于导航，制作只传固定的 `versionId`。 |
| `submit(input: Submission): Promise<Run>` | `POST /production-tasks`。可辨识联合 `CloneInput | SwapInput` 共用 `projectId`、`scriptVersionId`、`idempotencyKey`。复刻映射 `hypit_clone`，提交来源、参考版本和有序槽位版本。替换映射 `wan_swap_hypit_compose`，提交底片版本、逐镜策略、`skipPilot` 和确认决定。 |
| `review(input: ReviewInput): Promise<Run>` | 按项目与运行定位样片，先 `POST /reviews` 记录 `approve` 或 `fallback`，再按审核记录 `POST /skill-runs/{id}/resume`。重复恢复须复用原结果。 |
| `revise(input: RevisionInput): Promise<Run>` | `POST /reviews` 绑定 `baseVersionId`、`startMs=3000` 与反馈，再 `POST /production-tasks/{id}/revisions`。沿用 `rootDeliveryTaskId`，追加独立 MP4 和工程版本。 |
| `getBundle(projectId: string, bundleVersionId: string): Promise<Blob>` | `POST /asset-versions/{id}/download-url` 校验编辑权后获取所选版本工程包。真实下载使用服务端文件名与媒体类型。 |

适配器负责将前端 camelCase 映射为 API snake_case。项目由 `Project` 提供成员角色、可用余额（示例人民币分）、商品事实与 `Asset[]`。素材 `scope` 映射至 `usage_scope`。后端重新校验权限、资产版本、风险与预算，强制隔离参考视频、关闭原声继承并限制 HyperFrames 并发为 1。每次业务意图在重试时复用幂等键，原子预留和费用事件均关联项目。由服务端写入 `AuditEvent`（项目、运行、操作者、时间、动作），客户端展示 `Run.audit`，不能自行签发权限和记账结果。

**样例边界**。台灯项目模拟编辑，随行杯项目模拟普通制作成员。新项目按所选虚构商品生成演示上下文。当前 `/tools/*` 共享内存数据，刷新或离开工具布局后重置。上传只在浏览器绑定文件名与来源，画面使用 SVG，下载为所选版本的 JSON 示例清单。真实工程包、MP4 解码、推理、数据库审计和结算由后续宿主接口提供。预留值与待核实算力仅供演示。

---

## 5. 算力、部署拓扑与可靠性

### 5.1 三类执行队列隔离

主工作台（Next.js、FastAPI、PostgreSQL、Redis）保持 [MVP v0.3](MVP.md) 第 10.2 节的纯 CPU 部署形态；通过 Celery 队列路由把不同资源特征的媒体任务隔离开，防止渲染或推理把 API 和轻量任务拖死：

| 队列名 | 宿主机形态 | 建议并发度 | 承载任务 |
| --- | --- | --- | --- |
| `media_light` | 现有 CPU Worker（4 vCPU / 8–16 GB 起始） | 按 CPU 核心控制 | FFprobe 元数据、缩略图、预览转码、轨 A FFmpeg 混剪、技术质检 |
| `hypit_render` | 高内存 CPU Worker（建议独立内存上限保护） | **首版严格设为 `1`** | Hypit SVML 编译、WhisperX 对齐、HyperFrames Chromium 并发渲染（同步限制 Chromium 子进程数防 OOM） |
| `wan_gpu` | 独立 GPU 推理节点（通过 HTTP/队列与主栈解耦） | 单卡并发 `1` | 开源 Wan（VACE / Animate）及 SAM2 / DWPose 预处理；任务以 3–5 秒单镜头为粒度 |

### 5.2 开源 Wan 节点硬件分层参考

基于开源 Wan2.1/Wan2.2（14B VACE / Animate）加上 SAM2/DWPose 预处理与 T5 编码器的公开显存特征，GPU 节点按用途分级评估（**实际耗时与稳定帧率须在阶段 0 实测记录，不作预设承诺**）：

| 硬件配置档位 | 量化与运行策略 | 适用范围与局限 |
| --- | --- | --- |
| **24 GB 显存**（如 RTX 3090 / 4090） + 32–64 GB 系统内存 | 14B FP8 / GGUF 权重 + T5 卸载至内存 + 预处理上下文分时释放 | **单镜头元素替换实用起步配置**，可跑通 720p 约 5 秒（~81 帧）单镜头验证 |
| **16 GB 显存**（如 RTX 4080 / 4060 Ti 16G） + 32 GB+ 内存 | GGUF 量化 + 激进 Block Swapping / CPU Offload | 仅建议用于 480p 或短帧数功能测试，复杂 VACE 管线易触发 OOM 且推理较慢 |
| **80 GB+ 显存**（如 A100 / H100） | 全精度 FP16 原生推理 | 适合高保真要求或高吞吐批量队列，单卡采购或云主机租金成本显著上升 |

> **可逆演进设计**：主 CPU 服务只通过 `WanElementSwapAdapter` 调用该 GPU 节点；当后续实测发现自建 GPU 性价比或手部/商品保真度不满足业务时，仅替换适配器实现即可切换为按量付费商业 API，无需改动数据库表和前端交互。

### 5.3 可靠性与预算控制（对齐 `MVP.md` 第 8 章）

- **状态恢复与对账**：GPU 单镜头推理发出后，Worker 记录外部推理任务号并将任务置为 `waiting_external`；若发生网络超时或节点失联导致响应不明，任务进入 `needs_reconciliation`，重启或人工恢复前先核对远端任务状态，**不盲目重发产生重复算力消耗**。
- **临时空间清理**：Hypit 每次执行都在独立任务工作目录运行，成功产物复制到受控对象存储、失败保留必要排错日志后，由清理策略回收 Chromium 缓存和中间帧文件，防止磁盘打满。
- **预算与算力计费一致**：提交付费 TTS/LLM 或 GPU 重绘前在数据库事务内执行原子预算预留；自建 GPU 节点记录 `gpu_seconds` 原始用量，按 `cost_rate_versions` 折算成本或显式标为 `pending`，不将自建算力按“零成本”隐瞒，确保单条合格成片成本可与商业 API 公平对比。

---

## 6. 合规、版权与商品事实红线

1. **素材池物理与逻辑双隔离**：`reference_only` 爆款参考视频仅允许读取其节奏与结构元数据，适配器打包 `JobManifest` 时由服务端强校验过滤，禁止任何 `reference_only` 资产进入混剪片段列表或元素替换底片池。
2. **功能 2 的肖像与版权底线**：严禁对外部未授权达人视频做“仅换掉手里商品、保留原达人面部和声音”的替换发布；元素替换默认限定用于 `internal_original` 或 `licensed_editable` 底片。
3. **商品事实强约束**：爆款复刻生成台词与字幕前，必须注入 `products` 表中已确认的规格、卖点和禁用词清单；生成脚本与成片需经 `quality` 与人工审核确认无虚假宣传、画面与商品实体一致后，才允许进入最终发布流转。
4. **声音与 BGM 去重**：复刻视频禁止直接剥离原爆款未经授权的商用音乐或他人人声直接拼装，必须使用新生成配音及具备商用授权的音频资产。

---

## 7. 分阶段验证与验收计划

结合 [bootstrap-report.md](bootstrap-report.md) 的现有进度，建议按“先独立内核 PoC、再接工作台服务、最后横向扩量”的顺序推进：

| 阶段 | 对应目标 | 具体验证动作 | 量化验收通过标准 |
| --- | --- | --- | --- |
| **阶段 0-A：Hypit 最小复刻闭环 PoC**（不改业务代码） | 验证能力 1 与 `v1 -> 第3秒反馈 -> v2` 机制 | 准备 1 个虚构/已授权商品、1 条 15–30s 参考 MP4、5 条授权实拍片段，本地跑通 `v1 -> 00:03 反馈 -> v2` | 1）v1 与 v2（MP4 + SVML）完整双留存，不覆盖旧版；2）第 3 秒修改后后续逐词字幕与节奏无错位；3）实测并记录 v1/v2 单条耗时、Chromium 内存峰值及音频/片段缓存复用率 |
| **阶段 0-B：开源 Wan 单镜头替换 PoC**（独立 GPU 测试） | 验证能力 2 画质底线与降级边界 | 在目标 GPU 卡上跑通 1 条 3–5s 换人物镜头 + 1 条换物品镜头（720p），并试接 Hypit 总装 | 1）实测显存峰值、预处理+推理总耗时；2）评估商品 Logo/外观保真度与人物边缘自然度，明确哪些动作类型必须走 `fallback_real_clip` 实拍降级 |
| **阶段 1：工作台服务端接驳**（衔接 M1–M3） | 解决远程协作预览与闭环入库 | 在 `video-workbench` 中接入 `HypitAdapter` 与 `WanElementSwapAdapter`，跑通“同事上传 MP4 → 服务端渲染回传 → 同事浏览器预览并提交第 3 秒反馈 → 自动出 v2” | 1）全程在工作台浏览器完成预览与返修，**不对外暴露 Hypit Studio**；2）关键镜头先验可正常暂停于 `waiting_review`；3）`asset_links` 完整追溯成片到素材/SVML，`cost_entries` 无遗漏、无重复记账 |
| **阶段 2：批量变体与模型演进** | 规模化复用与成本优化 | 基于同一 SVML 模板批量替换标题/钩子/多语言；对照台账评估 Wan 返修率与单镜成本 | 若自建 Wan 返修率或人工兜底成本过高，通过新增 `ElementSwapAdapter` 实现平滑接入商业模型并做同基线对照 |
