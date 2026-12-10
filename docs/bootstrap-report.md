# 初始化验收记录

日期 2026-12-11（北京时间）。工作目录及 Git 根目录均为 `/Users/rita/video-workbench`。

## 基线与交付

初始化前已有 Git 元目录，`main` 无提交且没有远端。未发现适用的 `AGENTS.md`。现有根目录 MVP v0.3 原文件保留在本机，内容原样纳入 [MVP.md](MVP.md)，由该路径作为仓库内的需求基线。后端业务模块将按 MVP 分阶段进入。

| 路径 | 当前交付 |
| --- | --- |
| `apps/web/` | 工作台首页、虚构台灯演示项目、实时服务端 API 健康状态、依赖锁和容器构建 |
| `backend/app/` | FastAPI 健康接口、配置、SQLAlchemy 数据连接、OpenAPI 导出与冒烟入口 |
| `backend/app/harness/` | Skill 执行支撑职责和实施边界 |
| `backend/app/integrations/` | StorageAdapter 二进制流契约与本地目录实现 |
| `backend/app/workers/` | Celery Worker 和无业务副作用的 echo 示例任务 |
| `backend/migrations/`、`backend/tests/` | Alembic 基线、真实 PostgreSQL 迁移机制、健康和文件存储测试 |
| `contracts/`、`docs/` | 生成的 OpenAPI、MVP 与初始化记录 |
| `infra/`、`scripts/` | 开发 Compose、预留 Nginx 配置、本地启动及冒烟命令 |
| `skills/`、`evals/` | 四项业务 Skill 与合成/授权样例的后续规范 |
| `.github/` | PR 模板及 Web、后端和 Compose 三项 CI 检查 |

## 技术版本

| 组件 | 锁定或实测版本 |
| --- | --- |
| 本机 Git / GitHub CLI / Docker Compose CLI | 2.54.0 / 2.106.1 / 5.8.1 |
| 前端运行时 | Node.js 24.24.0 LTS，pnpm 11.25.0 |
| 前端依赖 | Next.js 16.5.1，React 19.3.1，TypeScript 5.9.3，Ant Design 6.7.3 |
| 后端运行时 | Python 3.13.18，uv 0.13.14 |
| 后端依赖 | FastAPI 0.166.0，Pydantic 2.14.4，pydantic-settings 2.16.4，SQLAlchemy 2.1.10，Alembic 1.20.1，psycopg 3.3.10，Uvicorn 0.56.0 |
| 数据与任务 | PostgreSQL 17.12，Redis Server 7.4.11，Celery 5.7.0，redis-py 8.2.0 |
| 媒体 | 本机 FFmpeg/FFprobe 7.1.1，容器构建使用 Debian Trixie 的 FFmpeg 7.1 系列 |
| 代理 | Nginx 站点配置已预留，开发 Compose 直接暴露本机端口 |

两份依赖锁文件分别为 `apps/web/pnpm-lock.yaml` 与 `backend/uv.lock`。本机验收工具位于忽略目录 `.tools/`，后端依赖位于 `backend/.venv`。前端保持源码严格类型检查，使用 `skipLibCheck` 处理 Next.js 与 Ant Design 传递依赖的声明类型问题。

## 实际验证

| 项目 | 结果与证据 |
| --- | --- |
| 前端依赖、类型、构建 | 通过冻结锁安装、TypeScript 检查和 Next.js 生产构建，使用 standalone 入口启动产物 |
| HTTP 链路 | 通过。API 离线时首页输出 `unavailable`，API 启动后返回 `ok`。健康接口返回 HTTP 200 和约定的 JSON |
| 后端静态与测试 | Ruff、OpenAPI 一致性、Alembic 离线 SQL 通过。Pytest 8 项通过，覆盖健康接口和本地读写、非法键及越界符号链接 |
| PostgreSQL 与 Alembic | 在本项目专用的 PostgreSQL 17.12 上完成 `SELECT 1`、`upgrade head → downgrade base → upgrade head`，最终版本为 `0001_baseline`。`alembic check` 无未迁移变更。基线建立迁移历史，业务表随 M1 增加 |
| Redis 与 Celery | 通过。broker 和结果后端均收到 PING 响应。独立 Worker 消费 echo 任务并回传相同随机标识，任务编号 `e6a12003-13a2-4c3d-a09c-45acaf32598f` |
| 媒体 | FFmpeg 生成 64×64 H.264 合成样片，FFprobe 读回编码和尺寸 |
| Compose | 本机 Compose 5.8.1 的配置检查通过，运行需要本机 Docker 引擎。GitHub Runner 已构建并启动完整容器栈，验证 HTTP、PostgreSQL 迁移、Redis、Celery 任务往返和 Worker 中的 FFmpeg/FFprobe |
| GitHub Actions | `actionlint 1.7.12` 检查通过。首次 `main` 推送的 `Web checks`、`Backend checks` 和 `Compose smoke` 均成功。[首次 CI 运行](https://github.com/Rita199841/video-workbench/actions/runs/48593761390) |
| 凭据与数据 | 验证使用虚构数据与本机服务，未使用模型密钥。环境文件、依赖、构建产物、工具和样例媒体均由 Git 忽略 |

## 仓库与同事接入

- GitHub CLI 已授权为 `Rita199841`。已创建私有仓库 [Rita199841/video-workbench](https://github.com/Rita199841/video-workbench)，默认分支为 `main`，本地 `main` 跟踪 `origin/main`。
- 已核对远端 `main` 的首次提交是 `665b1defc2882c16238cd28f0647d76ab7740cd4`。本地 Git 使用仓库级 `Rita199841` 署名和 GitHub 隐私邮箱。
- GitHub 的分支保护和规则集接口均返回 HTTP 403，当前套餐不支持为该私有仓库强制要求 PR 或 CI。已核实当前仅仓库所有者有写权限。团队按贡献指南执行 PR 和评审流程，待套餐及评审成员到位后配置强制规则。[GitHub 分支保护文档](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-protected-branches/about-protected-branches)
- 成员邀请路径、PR 与评审约定见 [贡献指南](../CONTRIBUTING.md)。同事接受邀请后 clone，复制 `.env.example` 并执行 [README 启动命令](../README.md)。
- 本机访问工作台 [http://localhost:3000](http://localhost:3000)、健康接口 [http://localhost:8000/api/v1/health](http://localhost:8000/api/v1/health) 和 API 文档 [http://localhost:8000/docs](http://localhost:8000/docs)。

## 下一阶段

先完成 M0 的一次手工交接试跑。选择一个虚构或已授权商品、三条参考和两个脚本版本，确认分镜任务单、证据与人工审核点，以及未知费用的登记口径。随后实施 M1 的账号与项目权限、商品和素材入库、费用台账及对应数据库迁移。
