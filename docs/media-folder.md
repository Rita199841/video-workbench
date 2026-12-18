# 轨 B 素材文件夹与限时访问

对应 [MVP §7.2、§10.3 和 §10.4](MVP.md)。本批为公司服务器提供项目内 MP4 预览。可与[参考视频登记和人工拆解](m2-reference.md)一起使用。没有开放公网入口、模型取片或自动下载，无需付费账号、数据库迁移或修改已有版本键。

## 现在存在哪里

`STORAGE_ROOT` 指向 API 和 Worker 所在主机的同一个持久目录。相对路径按仓库根目录解析，默认是 `.run/storage`。开发机休眠或关机时，依赖该机的服务和文件也会离线。要独立运行，需在常在线的服务器上部署工作台、数据库、队列与制作工具，并把素材目录放到该服务器的持久磁盘或共享文件系统。

请在登录模式的项目中上传已授权的 MP4。直接往目录拖文件不会创建项目归属、版权范围、版本或校验记录。原型模式的数据仍然只在浏览器内存里。

## 初始化和自检

先按 [M1 联调指引](m1-integration.md) 准备依赖、独立数据库和账号。在仓库根目录执行。

```sh
uv run --directory backend --locked python -m app.media_folder init
uv run --directory backend --locked python -m app.media_folder check
```

- `init` 在目录不存在时创建它，默认权限为 `0700`。首次生成 32 字节随机密钥，以十六进制写到 `.run/secrets/media-signing.key`，权限为 `0600`。再次运行保留现有密钥，遇到无效文件会失败。两条命令均只用随机临时文件验证写入、读取、删除，不扫描或搬移原片。
- 要指定其他位置，在 API、Worker 和以上命令中统一设置 `STORAGE_ROOT`，在 API 和初始化命令中设置 `TRACK_B_MEDIA_SIGNING_KEY_FILE`。密钥必须单独保存于素材目录外，不能是符号链接。自检拒绝组或其他用户可写的素材目录。已有部署显式提供的 `TRACK_B_MEDIA_SIGNING_KEY` 优先于文件。请勿复用模型密钥。
- 开发默认目录和密钥均已被 Git 忽略。删除 worktree 前先迁出持久数据并检查备份。不要把生产数据唯一副本留在临时工作区中。

本机开发分别在三个终端运行，数据库及 Redis 需已启动。

```sh
WEB_ORIGIN=http://127.0.0.1:3000 ./scripts/dev.sh api
./scripts/dev.sh worker-ai
./scripts/dev.sh worker-mix
./scripts/dev.sh beat
API_BASE_URL=http://127.0.0.1:8000 VIDEO_TOOLS_API_ORIGIN=http://127.0.0.1:8000 ./scripts/dev.sh web
```

登录[工作台](http://127.0.0.1:3000/tools/viral-clone)，选择项目，再上传和预览。远程部署请使用 HTTPS。浏览器需要安全上下文来校验文件，直接访问内网 IP 的 HTTP 地址可能无法预览。

## 数据与读取权限

| 用途 | 私有目录下的对象或接口 | 访问条件 |
| --- | --- | --- |
| 暂存 | `staging/{upload_id}/source.mp4` | 仅通过现有登录上传流程写入，单文件默认上限 2048 MiB，票据有效期 1 小时 |
| 项目原片 | `projects/{project_id}/assets/{asset_id}/versions/{version_id}/original.mp4` | 按项目、素材、版本隔离，确认入库时验证解码、大小和 SHA-256 |
| 项目预览 | `GET /api/v1/asset-versions/{version_id}/access` | 当前登录的项目成员可申请，返回相对路径 `url`、`expires_in`、`sha256`、`size_bytes` |

这里的 `GET /access` 用于 M1 的 MP4 原片预览。[MVP §9](MVP.md) 的 `POST /asset-versions/{id}/download-url` 和需要编辑权限的 Studio 工程包下载留给后续交付。

工作台在每次取片时申请链接，最长 300 秒，且不超过签发会话剩余时间。预览接口只接受服务端版本标识，不接受本地路径。签名绑定会话、版本键、文件摘要、大小和到期时间。使用链接无需再发送登录令牌，**拿到完整链接的人也能在有效期内读取这一版文件**。不要转发或保存签名链接。登出、停用账号、移除项目成员、密钥轮换后，再次请求该链接将失败。已下载的数据不能远程收回。

前端使用返回的相对路径向同一 API 请求 `GET /api/v1/asset-versions/{version_id}/media`，无登录头、Cookie 或自动跳转。签名参数由服务端生成，不要自行拼接。服务端先校验权限、签名、对象键、文件长度和摘要，支持 GET、HEAD 及单段 Range（206，越界 416）。多段范围按整片返回。原有登录下载接口 `/content` 也会核验文件。前端取得摘要后验证大小和 SHA-256，再创建预览。即使请求单段 Range，也先完整核验所选预览文件。签发记录只保存项目、用户、版本和有效期等审计信息。生产接入的其他网关、监控和日志采集器也须过滤查询串。

### 大文件、磁盘和代理

- `MAX_UPLOAD_MB` 限制单个原片，`MAX_MIX_OUTPUT_MB` 限制 A、B 单个成片及其发布校验，均按 MiB 计算，默认 2048。Nginx 示例关闭请求与响应缓冲，默认请求体 2048m，超时 1800 秒。调高上传限制时同步修改网关。调低上限前检查历史最大文件，超限的历史文件也会被拒绝读取。
- 上传使用原始 MP4 请求体和增量 SHA-256。确认前复核大小、摘要、时长和画面，FFprobe 最长 45 秒，FFmpeg 解码最长 900 秒。沿用 5 分钟和 4096 × 2160 像素总量限制。外部分析使用独立的内联 JSON 接口，参考视频仍须在 32 MiB 内，超限在预留费用前返回 413。
- 预览和打包在发送响应头前写完并核验临时文件。逐块读取最多 1 MiB，再核对 EOF。读完或客户端断开时关闭。为 API 的 `TMPDIR` 选用可写的磁盘文件系统，避免内存盘。每个并发预览预留一条视频大小，每个并发导出预留整批大小加 ZIP 开销，默认 10 条最大约 20 GiB。另计原片、上传暂存、Worker 输入副本、编码中间文件和 B 线工程。磁盘不足时缩小批次或扩容后重试。
- 项目编辑或管理员可调用 `POST /api/v1/projects/{project_id}/assets/{asset_version_id}/proxy`。末段 ID 使用素材版本 ID。新建或仍在运行时返回 202 和 `queued` 或 `processing`，已有完整代理返回 200 和 `ready`。只读成员不能发起转码。队列不可用返回 503。
- `worker-mix` 从 `track_a_mix` 消费转码任务。先流式校验原片，在独立临时目录生成 H.264 代理，横屏至多 1280×720，竖屏至多 720×1280。写入同版本目录的 `proxy-720p.mp4`，核对大小和 SHA-256 后向 `asset_versions.proxy_720` 登记 `key`、`size`、`sha256`。权限撤销或校验失败均不登记。
- 审计事件为 `asset.proxy_queued`、`asset.proxy_started`、`asset.proxy_ready`、`asset.proxy_failed`。失败后可以重试。排队或执行状态超过 20 分钟仍无后续事件，可重新提交。旧任务不能再写回。没有定时轮询或上传后自动派发。
- 未登记时预览读取原片。已登记但键、长度或摘要异常时拒绝预览，重新提交可以修复。代理切换后重新请求 `/access` 获取签名，未签名时按 `proxy` 选择 `/content?preview=true`。原片下载 `/content`、生产和 G3 始终读原片。
- 迁移 `0019_large_media` 将三处大小字段扩展至 BIGINT。PostgreSQL 升级时可能重写表，请安排维护窗口。存在超过 2147483647 字节的数据或已登记的代理时拒绝降级，先备份并制定迁移方案。

仅参考素材可在项目内预览，禁止用作元素替换底片。预览签名仅供项目内使用，不能用于模型外发。Nginx 示例只做内网反向代理，素材路径直达 API，关闭代理缓存、缓冲和该路径的访问日志。Web 不直接读取素材目录。Uvicorn 访问日志会移除查询串。

## 服务器挂载

保留原有 Compose 命名卷启动方式。选用本地文件夹时叠加 `infra/compose.folder.yaml`，按[同一容器挂载目标的合并规则](https://docs.docker.com/reference/compose-file/merge/#unique-resources)将 API、Worker 的 `/srv/storage` 指向同一目录，密钥文件仅在 API 里单独只读挂载。Web 不挂载素材或密钥。

以下示例适合已初始化目录的 Linux 主机，在仓库根目录运行。宿主机预检使用 Python 3.9 或以上版本。生产环境请把两个路径换成持久盘上的绝对路径。容器使用 UID 10001，需要有权读写素材、读取独立密钥。先确认宿主机用户映射，避免放宽到全员可读。以服务账号初始化持久目录。仅渲染 Compose 配置不能证明容器可读写宿主机。服务器上的 Web 和 API 可使用同一 HTTPS 入口，把 `WEB_ORIGIN` 和 `VIDEO_TOOLS_API_ORIGIN` 设为实际站点源。按部署环境配置数据库口令和 TLS。

```sh
export MEDIA_DIRECTORY="$PWD/.run/storage"
export MEDIA_KEY_FILE="$PWD/.run/secrets/media-signing.key"
python3 - "$MEDIA_DIRECTORY" "$MEDIA_KEY_FILE" <<'PY'
from pathlib import Path
import sys

folder, key = map(Path, sys.argv[1:])
if not (folder.is_absolute() and folder.is_dir() and key.is_absolute() and key.is_file()):
    raise SystemExit("请使用已初始化的目录和密钥文件的绝对路径。")
if key.is_symlink() or key.resolve().is_relative_to(folder.resolve()):
    raise SystemExit("密钥须为素材目录外的独立文件，不能使用符号链接。")
if key.stat().st_mode & 0o077 or folder.stat().st_mode & 0o022:
    raise SystemExit("请先检查密钥和素材目录的权限。")
PY
```

宿主机预检通过后，在同一终端执行以下命令。容器只看得到挂载后的路径，无法发现宿主机上的密钥位于素材目录内。配置和自检有任何失败时停止部署。

```sh
docker compose -f infra/compose.yaml -f infra/compose.folder.yaml config --quiet
docker compose -f infra/compose.yaml -f infra/compose.folder.yaml up -d --build --wait
docker compose -f infra/compose.yaml -f infra/compose.folder.yaml exec -T api python -m app.media_folder check
```

切换挂载不会自动复制命名卷或旧目录。迁移前停止写入并备份配套数据库和完整文件树，保留相对对象键。切换后逐个核对版本数量、大小与摘要，再用虚构账号测试上传、分段读取、登出失效和 Worker 读写。确认无误之前保留原目录及原库。轮换文件密钥时重新挂载文件并重启所有相关实例。

## 公司内网试点验收

在隔离的试点环境执行，记录状态码、版本 ID 和校验结论。不要截取完整签名链接或登录凭据。

- [ ] 在两台终端用不同测试账号测试同项目预览、跨项目拒绝及撤销成员后的拒绝。验证已登录的非成员也无法签发。
- [ ] 仅用自制 MP4。检查授权读取、分段读取、退出后原链接失效、5 分钟后失效和日志脱敏。文件被挪走或替换后，预览和登录下载均应拒绝。
- [ ] 关闭开发机并重启服务器，核对项目、参考版本、拆解记录及文件摘要。按 [MVP §10.4](MVP.md) 指定备份责任人，数据库与素材均需异机备份并演练恢复。

若后续接入 Cloudflare Tunnel 和云模型，需另行完成任务授权、版权、预算和网络验收。仅为获批任务提供处理后的指定输入，使用独立的取片路径并在任务终止时撤销。严禁直接公开本批预览接口、工作台、存储目录、数据库或 Studio。

## 回归验证

在仓库根目录执行。后端专项测试使用独立密钥、临时目录和 FFmpeg 生成的合成片。PostgreSQL 复验请使用已迁移且库名以 `_test` 结尾的隔离库。

```sh
node --test apps/web/tests/asset-video.test.mjs
uv run --directory backend --locked pytest tests/test_signed_media.py
M1_TEST_POSTGRES=1 uv run --directory backend --locked pytest tests/test_signed_media.py
```

## 排查

- 没有登录界面时检查 Web 进程的 `VIDEO_TOOLS_API_ORIGIN`。登录后上传、预览跨域失败时检查后端 `WEB_ORIGIN` 和代理和 API 两边的请求体限制。
- 未配置密钥时 `/access` 返回空链接和 0 秒，仍可使用原有登录鉴权的 `/content`。老版 API 缺少 `/access` 时也兼容。密钥存在但权限或格式错误时签发返回 503，请先运行自检。
- 收到 404 时先检查登录、成员关系和链接时效，再核查是否挂载了正确的目录、文件是否存在以及摘要是否一致。签名读取失败时前端不会改用另一条路径绕过校验。
