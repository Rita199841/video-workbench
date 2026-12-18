# 轨 B · 从锁定分镜到 Hypit 审核片

## 在工作台制作

1. 在 Live 工作台的「爆款复刻」选择项目和已绑定的参考 MP4。点「打开拆解与分镜」，从已确认的拆解进入[原创分镜](storyboard.md)。查看记录不发起模型请求。
2. 编辑或管理员逐镜核对实拍授权、字幕、可用画面时长和横竖构图，先锁定最新分镜。制作使用锁定版本里的素材与时间。槽位试配和预检不会修改锁稿。
3. 在最新锁定版的「Hypit 审核片」点「生成审核片」，确认分镜版本，选择默认静音或[上传配音、商用音乐和逐词时间码](hypit-audio.md)。关闭窗口后任务仍执行。重新打开同一分镜即可刷新、切换制作记录。网络中断后先核对记录。
4. 出片后状态为 `waiting_review`。项目成员可以预览或下载 MP4，编辑和管理员还能下载 SVML 和包含自有素材的 ZIP。**人工验片前不得发布**。本机 Studio 修改后须另存新版本并重新质检审核。审核与局部返修见下文。暂不支持精修版回传或发布，不在服务器开放 Studio。

当前支持 9:16 授权实拍填槽，每镜从源片开头取画面，以铺满方式裁切。源片一律去声。静音版使用整镜字幕，有声版使用新配音、商用音乐与逐词字幕。暂不制作生成式替换镜头。不调用外部模型，不修改上游台账或预留。硬件与存储成本未计价。

## 成片审核与单镜返修

**分镜版本和成片版本独立编号。** 锁定的分镜 v2 可以生成多条独立交付，每条从成片 v1 开始。要沿用同一交付历史，选中原成片点「预览审核片」，在退回记录内发起返修。再次点「生成审核片」会新建一条交付。

1. 项目成员可以在播放器暂停后点「批注当前帧」，也可用「定位 00:03」。时间点精确到毫秒，按导出帧边界定位镜头，切镜时刻属于后一镜。选择建议、需修改或阻断并填写意见。点选历史批注可跳回原位置。
2. 编辑或管理员复核画面、商品事实、字幕和技术规格后填写说明，决定通过或退回。退回前须先有时间点批注。若仍有阻断或需修改项，只有管理员逐项复核并说明例外理由后才能通过。确认时如新增阻断或需修改项，请刷新后重新核对。通过前服务端复核成片文件完整性。通过只选定交付版本，不会发布。
3. 退回后本版意见只读。编辑或管理员可用[时间线编辑与画面修复](track-b-integration.md)另存草稿，调整字幕排版、静音版切点和单镜画面。也可以沿用快捷返修，选一条批注，改该镜的字幕或替换为同次锁稿素材池内可用的授权素材，明确确认后提交。快捷返修保留镜头时长和其他镜头。两种方式都保留原分镜。服务端检查上版 SVML 指纹、授权、时长、原创性和禁词，按修改后的镜头清单重新编译、渲染整片并复检。素材或字幕图层发生变化时，SVML 的相对路径可能仍然相同。每版独立保存 MP4、SVML 和工程依赖。
4. 新版重新待审，保留其他尚未处理的需修改或阻断批注，标为「上版待处理」。上版的审核决定不继承。可通过「查看前版」或「查看返修版」往返核对。每版最多有一个在途或成功后继。失败后核对原因再手动重提。

### 数据与权限

- 迁移至 `0008_render_review` 会把存量成片设为各自交付的 v1。新表 `render_reviews` 按实际成片版本留存批注与决定。已有审核或返修历史时拒绝降级。上线前备份文件与数据库，先停旧 Worker，再同步迁移并重启服务。
- `GET /api/v1/renders/{rid}/review` 返回该版镜头、审核历史及后继任务。同路径 POST 提交批注。通过和退回统一使用 `POST /api/v1/reviews?rid={rid}`，原路径的写入也复用相同的审核、权限和幂等检查。`POST /api/v1/renders/{rid}/revisions` 使用同版批注、字幕和素材版本创建返修任务。两类写操作须携带 `output_version_id` 和 `request_key`。重复请求复用原记录，不能把其他版本的批注带入当前版。
- `status` 记录制作任务结果，产物就绪后以 `review_status` 区分待审、退回和通过。`root_delivery_task_id` 归集交付，`parent_render_id` 关联前版，`selected_output_version_id` 仅在通过后指向选定的成片。返修不增加交付数或上游模型费用。
- 复核命令为 `uv run --directory backend --locked pytest tests/test_render_reviews.py tests/test_renders.py`。使用独立测试数据，避免用测试意见替代实际业务审核。

## 本机部署

先按 [开发环境](../README.md) 准备项目依赖、数据库和 Redis。API、普通 Worker、专用 Worker 和 Beat 使用同一版本、数据库和消息服务，API 与专用 Worker 共享[私有素材目录](media-folder.md)。备份数据库和文件夹后执行迁移。`0007_render` 新增 `render_runs`。已有制作记录时降级会被拒绝，回退须恢复匹配的备份。

- 默认 `HYPIT_RENDER_ENABLED=0`，历史仍可读。API 和专用 Worker 均须设为 `1` 才能制作。接口的 `enabled` 是配置开关，不能代替队列健康检查。只渲染已有锁稿时，模型预留可保持为 0。
- 专用 Worker 需要 macOS 或 Linux、Node.js、本地 Hypit CLI 及配套本地运行时、Chrome 或 Chromium、FFmpeg（含 libass）和 FFprobe。此次在 macOS 上使用 Hypit 0.3.8。字体使用 Hiragino Sans GB 或 Noto Sans CJK SC，请核实目标语言覆盖。默认 Compose 镜像未打包此运行时。
- 将命令加入 Worker 的 PATH。需要指定路径时在 Worker **进程环境**中导出 `HYPIT_BIN` 和 `HYPIT_CHROME`。CLI 子进程使用临时 HOME，不继承模型密钥。保证临时目录可写、路径较短并有足够空间。只启动一个渲染 Worker，队列为 `hypit_render`，并发 1。不要对公网开放存储目录或调试端口。

专用容器需要自行准备与 API 同一提交的镜像，包含上述工具、字体和后端依赖。将镜像名设置为 `HYPIT_WORKER_IMAGE`，在仓库根目录运行以下命令。默认共享命名卷，使用私有文件夹时同时叠加 `compose.folder.yaml`，让 API 和各 Worker 共用 `MEDIA_DIRECTORY`。仅使用命名卷时请取消设置该变量。

```sh
docker compose --env-file .env -f infra/compose.yaml -f infra/compose.hypit.yaml config --quiet
docker compose --env-file .env -f infra/compose.yaml -f infra/compose.hypit.yaml up -d --build --wait
docker compose --env-file .env -f infra/compose.yaml -f infra/compose.hypit.yaml logs worker-hypit
```

确认专用 Worker 日志已就绪并订阅 `hypit_render`。默认 API 镜像无需 Chrome 或 Hypit。B 线使用 `HYPIT_OUTPUT_WIDTH` 控制 9∶16 输出，默认 720，可选 1080 或 2160。MP4 上限与 A 线共用 `MAX_MIX_OUTPUT_MB`。工程包含完整素材，下载前请核对磁盘空间。

源码方式请在仓库根目录迁移，分别在独立终端启动以下服务。已有普通 Worker 和单实例 Beat 时复用它们。浏览器使用 [127.0.0.1](http://127.0.0.1:3000/tools/viral-clone) 或 HTTPS，视频校验需要 Web Crypto。

```sh
./scripts/dev.sh migrate
WEB_ORIGIN=http://127.0.0.1:3000 HYPIT_RENDER_ENABLED=1 ./scripts/dev.sh api
./scripts/dev.sh worker-ai
HYPIT_RENDER_ENABLED=1 ./scripts/dev.sh render-worker
./scripts/dev.sh beat
API_BASE_URL=http://127.0.0.1:8000 VIDEO_TOOLS_API_ORIGIN=http://127.0.0.1:8000 ./scripts/dev.sh web
```

## 工作流与接口

接口前缀为 `/api/v1`。见 [OpenAPI](../contracts/openapi.json)。

| 方法和路径 | 行为 |
| --- | --- |
| GET `/storyboards/{run_id}/renders` | 按创建时间倒序分页，返回开关、状态、成片版本、帧数、用时和 MP4 校验信息。 |
| POST `/storyboards/{run_id}/renders` | 必填 UUID 格式的 `script_version_id`、`request_key` 和 `confirmed=true`，有声版另附 `soundtrack`，返回 202。同人同分镜同版本同键返回原任务。该分镜已有排队或运行任务时拒绝新请求。 |
| GET `/renders/{rid}/video` | 受保护的 H.264 MP4，支持单区间读取。 |
| GET `/renders/{rid}/svml`、`/renders/{rid}/project` | 下载编排文本或可移植工程。工程包含相对路径、去声源片、字幕图层及镜头映射，不含运行时配置。 |

- 提交、领取和出片时复核项目角色、锁定版本、商品约束与素材。只接受本项目的 `internal_original` 或 `licensed_editable`，拒绝参考原片及相同指纹的副本。队列只传任务 ID。Worker 校验字节、去声并复核画面流时长，同源多镜按最长使用时长校验。
- 由服务端编译 `hypit-silent@1` 或 `hypit-voiced@1`。按累计毫秒取整到 30 fps，字幕由本地 FFmpeg 绘制为透明图层。只接受生成的相对路径。通过 Hypit check 和 plan，确认目标为 `final.video`、外部请求数为 0，再启动本地 build 和 get。
- 经过规格检查、完整解码及存储回读后，MP4、SVML 和工程包共同关联独立的 `output_version_id`，保留输入快照与审计记录。成片不进入原始素材池。下载复核项目权限与文件指纹。工程包包含实际使用的完整去声源片，只在授权范围内交接。
- 状态依次为 `queued → running → waiting_review`。Beat 每分钟调度恢复检查，仅重新投递超过一分钟未领取的任务。排队满 15 分钟、执行满 30 分钟或校验失败会进入 `failed`，已领取任务不自动重跑。请先核对队列、权限、可用空间和渲染进程。失败后可人工确认新请求，历史记录保留。

## 验收

```sh
uv run --directory backend --locked pytest tests/test_hypit.py tests/test_renders.py tests/test_render_reviews.py
uv run --directory backend --locked python -m app.export_openapi --check
pnpm --dir apps/web typecheck
pnpm --dir apps/web build
```

自动化测试使用替代渲染器或本地短样片。实机验收另需已确认分镜和授权素材。核对每镜第一帧、最后一帧和字幕，检查静音版无音轨、有声版恰有一条有效 AAC 混音、工程可离线校验、重新登录能找回相同成片且费用记录不变。

2026-12-16 的独立台灯验收使用三段自制素材和锁定分镜 v2，原稿 v1 保留。单次队列实测产出 720 × 1280、30 fps、9 秒、270 帧的静音审核片。Worker 从领取后准备素材到归档校验耗时 39.208 秒。计划有 9 个本地请求、0 个供应商请求。第 90、180 帧与字幕同步切镜（从第 0 帧起算）。浏览器回看及三类文件下载均与接口产物一致。补充画面时长校验后重新编译，工程内 11 个文件逐字节相同。以上为一条样片的技术验收，成片仍待人工审核。

第 6 批在全新数据库与隔离素材副本中验证了存量 v1 迁移、浏览器第 3 秒批注、退回、第二镜字幕返修、单并发 Hypit 总装、重登回看与模拟通过。两版各 270 帧，工程包仅镜头清单和第二镜字幕图变化。原验收库及其待审记录未变动。
