# Video Workbench

面向内部团队的短视频创意与生产工作台。两条生产线的分工、资源共享、审核与联调见[视频工作台架构与协作规范 v0.2](docs/workbench-integration.md)。产品范围与分阶段验收见 [MVP v0.3](docs/MVP.md)，初始化验收见[启动报告](docs/bootstrap-report.md)。

进入[项目首页](http://127.0.0.1:3000)后，使用侧栏切换项目，打开编排台、生产工作区、标题库或发布中心。首次创建账号见 [M1 联调](docs/m1-integration.md)。[PR-8 操作与验收](docs/harness/phase2-pr8.md)说明门禁、成本口径与部署变量。

[桌面排期与双段回执](docs/publish-schedule-draftpilot.md)介绍发布中心、离线 ZIP 和可选的 DraftPilot 设备配置。见 [V1.1-B 验收记录](docs/publish-schedule-draftpilot-acceptance.md)。

## 环境与版本

| 用途 | 版本 |
| --- | --- |
| 前端 | Node.js 24.24.0 LTS、pnpm 11.25.0、Next.js 16.5.1、React 19.3.1、TypeScript 5.9.3、Ant Design 6.7.3 |
| 后端 | Python 3.13.18、uv 0.13.14、FastAPI 0.166.0、Pydantic 2.14.4、SQLAlchemy 2.1.10、Alembic 1.20.1 |
| 数据库与任务 | PostgreSQL 17.12、Celery 5.7.0、Redis Server 7.4.11 |
| 媒体与文件 | Worker 镜像通过 Debian Trixie 安装 FFmpeg/FFprobe 7.1 系列，开发存储使用本地 StorageAdapter |
| 部署 | Docker Engine 和支持 `up --wait` 的 Docker Compose。生产代理配置预留在 `infra/nginx/` |

前端依赖由 `apps/web/pnpm-lock.yaml` 锁定。后端依赖由 `backend/uv.lock` 锁定，uv 在 `backend/.venv` 创建独立环境。

## 用 Compose 启动

同事接受仓库邀请后执行：

```sh
git clone https://github.com/Rita199841/video-workbench.git
cd video-workbench
cp .env.example .env
docker compose --env-file .env -f infra/compose.yaml up -d --build --wait
docker compose --env-file .env -f infra/compose.yaml exec -T api \
  python -m app.smoke --api-url http://127.0.0.1:8000 --web-url http://web:3000
```

- 工作台 [http://127.0.0.1:3000](http://127.0.0.1:3000)
- API 健康 [http://127.0.0.1:8000/api/v1/health](http://127.0.0.1:8000/api/v1/health)
- OpenAPI 文档 [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs)

Compose 先等待 PostgreSQL，再运行一次 Alembic 迁移，迁移成功后启动 API 和 Worker。数据库与本地素材使用命名卷。Redis 保存开发队列的临时消息和结果。用 `docker compose --env-file .env -f infra/compose.yaml down` 停止服务并保留命名卷。

## Skill 清单与项目上下文

登录后访问 `GET /api/v1/harness/skills` 获取内置能力的只读摘要。详见 [清单字段](skills/README.md) 和 [Harness 接入说明](backend/app/harness/README.md)。后端镜像需要同时包含 `backend/` 和 `skills/`，手动构建时在仓库根目录运行 `docker build -f backend/Dockerfile -t video-workbench-backend:local .`。Compose 已使用相同的构建上下文。

## 每日备料与审批

项目默认关闭定时备料。进入「主 Agent 编排台 → 每日自动化」设置时间、查询词、配额和降级策略。首页晨报可查看今日入池、代理和待审批数量。定时任务只生成免费的趋势证据卡，付费与发布仍需人工确认。详见[配置、操作与排障](docs/daily-automation.md)。

## 任务队列和大文件

| 默认服务 | 消费队列 | 工作范围 |
| --- | --- | --- |
| `worker-ai` | `video-workbench` | 分析、分镜、标题改写、每日扫描与备料、五类恢复检查，并发 2 |
| `worker-mix` | `track_a_mix` | A 线 FFmpeg 混剪及 720p 代理，并发 1 |
| `beat` | 仅调度 | 每 60 秒触发每日扫描及分析、分镜、改写、混剪和渲染恢复任务 |
| 可选 `worker-hypit` | `hypit_render` | [B 线专用渲染环境](docs/hypit-render.md)，默认关闭新渲染 |

恢复检查只重新派发尚未领取且符合条件的任务。分析覆盖配置复用默认 Beat。升级前先暂停接单并排空旧队列，停止旧 `worker` 和 `analysis-scheduler`，备份数据库与素材，再运行迁移并启动新版。检查 `docker compose -f infra/compose.yaml logs beat worker-ai worker-mix`，确认每个恢复任务都有成功记录。源码命令 `worker` 兼容映射至 `worker-ai`。

[素材与磁盘规划](docs/media-folder.md)说明上传、代理及交付限制。[发布包](docs/publishing.md)按原确认快照重建。配置变更要同步到 API 和所有生产 Worker。

## 本地源码开发

使用上表中的 Node.js、pnpm 和 uv。uv 会按 `backend/.python-version` 选择 Python。首次安装：

```sh
cp -n .env.example .env
pnpm --dir apps/web install --frozen-lockfile
uv sync --directory backend --locked
./scripts/dev.sh infra
./scripts/dev.sh migrate
```

每个进程在独立终端运行，Beat 只启动一个实例。

```sh
./scripts/dev.sh api
./scripts/dev.sh worker-ai
./scripts/dev.sh worker-mix
./scripts/dev.sh beat
./scripts/dev.sh web
```

访问地址与 Compose 相同。仓库根目录运行 `./scripts/smoke.sh`，依次检查 API、首页的服务端 API 调用、PostgreSQL 当前迁移、Redis 和真实 Celery 任务往返。执行样例无需模型密钥。

已有本机 PostgreSQL 和 Redis 时，可以配置根目录 `.env`，然后从迁移步骤开始。默认地址为 `127.0.0.1:55432` 和 `127.0.0.1:56379`。开发阶段在本机直接执行媒体命令时，另装 FFmpeg 和 FFprobe。

## 提交前检查

```sh
pnpm --dir apps/web test
pnpm --dir apps/web typecheck
pnpm --dir apps/web build
uv run --directory backend --locked ruff check .
uv run --directory backend --locked pytest
uv run --directory backend --locked python -m app.export_openapi --check
uv run --directory backend --locked alembic upgrade head --sql
docker compose --env-file .env -f infra/compose.yaml config --quiet
```

API 契约、分支和评审规范见 [贡献指南](CONTRIBUTING.md)。

## 常见问题

- 页面显示 API 暂不可达时，先请求健康接口，再检查 API 进程。源码模式下由 Next.js 服务端读取 shell 中的 `API_BASE_URL`，默认访问 `127.0.0.1:8000`。容器内使用 `http://api:8000`。
- 数据库连接失败时，核对 `POSTGRES_*`、已创建的账号和数据库。已有 PostgreSQL 卷的初始化密码不会因修改 `.env` 自动更新。
- 队列超时时，检查 Redis、Worker 日志及 broker 和结果后端地址。运行源码模式和全容器模式时任选其一，避免端口冲突和多个 Worker 消费同一开发队列。
- Compose 无法连接引擎时，启动本机 Docker Desktop 或兼容的 Docker Engine，并用 `docker compose version` 与 `docker info` 检查。
- `.env.example` 中的值用于本地开发。真实凭据、业务媒体和数据库转储保存在受控环境。
