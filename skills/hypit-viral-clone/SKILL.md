---
name: hypit-viral-clone
description: 依据已登记来源的参考 MP4 拆解镜头节奏，用本项目授权素材、原创脚本和新音轨编排 Hypit SVML，制作审核片或按时间点返修并保留双版本。适用于结构复刻和已锁定工程的局部改版。
---

# 爆款结构复刻与定点返修

业务规范 v0.1.0 · 归属 `video-production` · 适配 Hypit CLI 0.3.8。按 [MVP §5.1、§5.4](../../docs/MVP.md) 和[拓展设计 §3.2、§3.4、§4.3–4.4](../../docs/hypit-extension.md) 执行。此包供人工或 Harness 调用时遵循，注册信息只供查询，调度仍由固定入口负责。像素级换物、换人转交相应工具，不能从本 Skill 自动发起。

## 1. 接单与停止条件

1. 选定项目，复核操作者角色、素材版本、可编辑期限与用途。登记参考链接，手动上传匹配的 MP4，核对摘要并完整解码。只有链接、缺片或无法解码时停在 `waiting_input`，列出缺项，不执行制作。
2. 固定目标受众、语言、画幅、时长、已确认卖点和禁词。人工核实商品事实与权利凭据。只向制作目录分发本项目的 `internal_original`、`licensed_editable` 素材。逐项查库，拒绝越权、伪造授权或路径越界。缺可用镜头时请求补拍。
3. 参考片只进入拆解区。即使声明为可编辑，也要经独立的授权素材绑定才能制作。**禁止把 `reference_only` 原片、切片、截帧、原声、BGM 或人物参考交给成片槽位、缓存或工程包。** 不复制原字幕、原台词或标识。
4. 限定尝试次数、耗时和费用上限。本地示例无远程生成。真实素材导入、外发、付费处理及发布分别需要明确授权。付费前确认项目、账号、模型、数据范围、预算与次数，先预留再执行。超限停止，不自动改用其他模型。

### 清单交接

- Harness 保留来源链接、Brief、脚本与拆解版本、授权快照、`project_id`、`run_id`、制作任务及根交付 ID、规范和代码哈希、工具版本、操作人、限制与审批记录。执行器只读本步骤所需文件，禁止信任客户端传入的路径。
- [JobManifest](schemas/job-manifest.schema.json) 根节点检查 §4.3 草案形状。**执行前必须再验证同一文档的 `#/$defs/ready`**，它包含根校验。首版父工程为 `null`，补丁省略或为 `null`。返修须同时提供锁定的父工程版本和完整补丁。设计稿中“空父版本加补丁”的示意只能用于结构测试，缺父版须暂停。
- `/work/<隔离目录>/inputs/` 只给拆解步骤，`assets/` 只装经核验的可编辑视频。服务端校验真实路径位于本次沙箱、无链接逃逸，版本、摘要和声明逐个一致。音轨、字幕、授权凭据与镜头映射另随受控工程清单留存。最小 Schema 不替代业务授权。

## 2. 拆镜、原创改写与锁稿

1. 检查帧率、时长和音轨。对隔离目录下的副本执行切点初筛。本例用合成动画提取节奏，另用自制镜头制作成片。下例阈值只针对这条参考片。

```sh
ffprobe -v error -show_streams -show_format -of json reference.mp4
ffmpeg -nostdin -v error -xerror -i reference.mp4 -map 0:v:0 -map '0:a?' -f null -
ffprobe -v error -f lavfi -i 'movie=reference.mp4,select=gt(scene\,0.12)' -show_entries frame=pts_time -of csv=p=0
```

2. 逐镜回看前三秒钩子、商品动作、台词、字幕和转场，区分画面事实与推断。闪光、渐变或同景切换需人工校正。记录稳定镜头 ID、起止帧、作用和证据。人工确认并锁定拆解。
3. 围绕自家卖点重写口播和分镜，核对禁词、语言、实拍可达性与时长。人工锁定脚本和素材版本后，用自录或获准的 TTS 新配音，另选有商用授权的音乐。无音频授权时暂停或经确认只出明确标记的静音样片。
4. 用**最终新配音**定位词组。实测样例按整句和分词录音的频谱做动态时间规整，再人工检查停顿。把词组入场、换词、退场换算到同一帧时钟。禁止沿用参考片时间戳硬套新口播。需要换词或改语速时重做相关配音和下游对齐。

## 3. 编排 SVML 与构建

[首版](examples/v1.svml) 和[返修版](examples/v2.svml) 是合成演示样例的完整文本源码。保留 `<?svml ...?>`、命名空间导入及 `{clip-1.media}` 这样的未加引号绑定，不经普通 XML 格式化器重写。用隔离工作副本运行，不向 Git 目录写媒体。

- 按模板准备 `assets/` 下五个静音镜头、一个备选特写、两条新 WAV 和 15 张透明词组图。文件名见各 `src`。没有已授权样本时只做文本走查。影像、音轨、样式、运行配置和历史缓存均不由这两个文件提供。
- 在工程根放置包含 `{"private":true,"type":"module","hypit":{"project":true}}` 的 `package.json`。样式文件 `look.svs` 如下。

```text
<?svml using="@hypit/recipe@1"?>
<sheet version="1">
  film.main { background: #101627; }
</sheet>
```

- 画布 720×1280，时钟 30 fps。将五镜排成左闭右开区间，从 0 到 450 帧连续覆盖，每镜 90 帧。短片不足或关键动作被裁掉时返还选材，不静默拉伸。视频用 `op:Normalize` 设置 `audio="none"`，画面取 `media` 输出。透明图片用独立 `visual:Track` 与绝对帧窗，层级高于画面。
- 旁白和音乐分别规范化，设置 `video="none"`。各用一条 `audio:Track`，覆盖 `edit.window`。在 `film:Film` 中各挂一次画面、字幕、旁白、配乐，`html:Video id="final"` 暴露 `final.video`。
- 运行文件 `v1.svrun` 指向同版源码。v2 用独立文件，更新 `author`，复用选择见下一节。

```text
<?svml using="@hypit/markup/run@1"?>
<svrun version="1">
  <author source="./v1.svml"/>
  <target output="final.video"/>
</svrun>
```

选取独立的本地 Runtime，只启用 `media.local` 和 `html.local`，配置可执行的 FFmpeg、FFprobe 和 Chrome。两端 `defaultConcurrency=1`，HTML 端 `workers=1`、`browserCapacity=1`。按拓展设计的 HyperFrames 并发上限 1 串行调度。本版实际通过 `html.local` 执行画面渲染，勿因开了多个任务而叠加并发。以下命令假设已选定本工程 Runtime 并创建空的 `output/`。

```sh
v=v1
hypit check "$v.svrun"
hypit plan "$v.svrun" --json
```

检查 `ok=true`、`providerRequestCount=0`、`localRequestCount=requestCount`，确认目标为 `final.video`。不符合就停止。执行一次构建并记录构建 ID。

```sh
hypit build "$v.svrun" --follow --json --max-wait-ms 420000
```

将标准输出的 JSON 和标准错误的进度行分开保存，混合解析会报 `Extra data`。只在 `build.work.outcome` 与 `build.result.state` 均为 `complete` 后，把本次 `build.id` 赋给 `BUILD_ID`。目标路径存在则停止并核对历史版本。

```sh
test ! -e "output/$v.mp4" && hypit get "${BUILD_ID:?}" --output final.video --to "output/$v.mp4"
```

## 4. 在 00:03 返修

1. 归档 v1 的 MP4、SVML、SVRun、样式、实际引用的授权依赖、词表和摘要。进入 `waiting_review`，让审核人确认时间点、目标镜头和修改要求。保存旧版反馈，在同一 `root_delivery_task_id` 下新建关联运行。
2. 先通过父工程镜头表核实映射。例如业务镜号 `shot_02` 对应窗口 `scene-1`、画面 `angle-1`、规范化输出 `clip-1.media` 与视频源 `shot-1`。不得仅凭编号猜测。若补丁同时要求缩短字幕而审核意见要求保留，暂停并重新确认补丁。对本例，3.000 秒对应零基第 90 帧，命中第二镜 `scene-1` 的 `[90,180)`。反馈要求改成开关特写。只把 `shot-1` 的 `src` 从 `./assets/shot-1.mp4` 换成 `./assets/touch.mp4`。若节点被多镜共享，须为目标镜独立绑定，禁止按素材 ID 全局替换。时间点与镜头 ID 冲突时先澄清。
3. 在 `v2.svrun` 的 `</svrun>` 前为每个未变的规范化输出加入一对选择。下例替换为本地真实父构建 ID。实际六项是 `clip-0`、`clip-2`、`clip-3`、`clip-4`、`narration-media`、`score-media` 的 `.media` 输出。

```text
<build-record id="saved-clip-0" build="PARENT_BUILD_ID" output="clip-0.media"/>
<satisfy output="clip-0.media" candidate="saved-clip-0"/>
```

4. 仅在版本、授权、摘要、时钟、裁剪与规范化参数一致且缓存可读时选择。改动的 `clip-1` 必须重算。未命中则从受控源重新计算并记录。移交的便携 SVRun 移除本机缓存选择，随包提供所需授权输入。切换到 `v=v2`，重走检查、计划、构建及导出，仍需整片渲染、混音和封装。
5. 按[验收清单](../../evals/hypit-viral-clone/checklist.md)复核，生成 [ExecutionOutputManifest](schemas/execution-output-manifest.schema.json)。`used_asset_version_ids` 必须来自实际绑定并与项目授权清单相符。记录缓存命中分子和分母。按项目及幂等键去重 `usage_events`，未知费用标记 `pending`，禁止记零。失败保留已发生的费用与脱敏原因，不返回虚假成片。
6. 适配器 `succeeded` 后仍须质检与人工审核。返修保留两版及历史账目。编辑及管理员可下载对应工程包本机精修，回传后另存新版本再审。不得暴露 Studio 端口或自动发布。

## 5. 故障处理

| 现象 | 处理 |
| --- | --- |
| 样例阈值 0.20 漏掉 12 秒切点 | 对照画面复核，0.12 在本样例找齐四处。换片须重新确定 |
| `Audio Track sound already contains Clip edit.` | 同一轨的两个全长 Clip 撞标识。拆分旁白和音乐轨，确认各只混入一次 |
| `--runtime does not apply to check` | 0.3.8 的 `check` 不带此参数。按需在 `plan`、`build` 选择 Runtime |
| 便携 v2 仍有 17 个本地请求 | 独立包不依赖历史缓存。需要复用时核对父构建及六对显式选择，重新看计划 |
| 等待超时或外部结果不明 | `--max-wait-ms` 只限制观察。先用 `hypit status "$BUILD_ID" --watch` 查询原构建。付费结果不明时系统任务进入 `needs_reconciliation`，Skill 停在 `waiting_input` 并写明待核账。禁止盲目重发 |

证据、测量口径及尚未通过的门槛见[阶段报告](../../docs/viral-clone-poc-report.md)。
