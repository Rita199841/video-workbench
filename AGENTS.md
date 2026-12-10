# video-workbench 项目约定

## 范围

在修改前阅读 [MVP](docs/MVP.md) 和对应实现。每个 PR 以当前阶段的验收项为边界。开发样例使用虚构或已授权数据。
任何付费外部工具调用、平台发布、真实素材导入须依据本次任务的明确授权。

## 目录

- `apps/web/` 负责 Next.js 工作台和页面交互。
- `backend/app/` 负责 API 与共享业务逻辑。路由、权限和业务状态由后端管理。
- `backend/app/harness/` 定义 Skill 执行、上下文装配和人工交接。执行器复用共享业务服务。
- `backend/app/integrations/` 隔离工具和存储供应商。Worker 入口在 `backend/app/workers/`。
- `backend/migrations/` 维护 Alembic 历史。`backend/tests/` 保存可执行的后端验证。
- `contracts/` 保存从 FastAPI 生成的 OpenAPI。`docs/` 保存 MVP、部署说明和验收记录。
- `infra/` 保存 Compose 和代理配置。`scripts/` 提供开发命令。
- `skills/` 保存业务 Skill 规范。`evals/` 保存可重复评测的样例和检查点。

## 开发与验证

- 安装用 `pnpm --dir apps/web install --frozen-lockfile` 和 `uv sync --directory backend --locked`。
- 用 `./scripts/dev.sh infra`、`./scripts/dev.sh migrate` 准备数据服务，用 `./scripts/dev.sh {api,worker,web}` 分别启动三种进程。全容器命令见 [README](README.md)。
- 前端运行 `pnpm --dir apps/web typecheck` 和 `pnpm --dir apps/web build`。后端运行 `uv run --directory backend --locked ruff check .` 和 `uv run --directory backend --locked pytest`。
- 修改 API 后更新生成的 OpenAPI。新增业务表时将模型元数据与迁移放在同一个 PR，并在独立开发库验证迁移。
- 修改启动、数据库或队列链路时运行 `./scripts/smoke.sh` 或等价的 Compose 冒烟验证，记录通过项和未执行项。
- 真实密钥、环境文件、原始媒体、运行数据、日志和本地依赖保存在忽略路径。配置示例仅使用开发占位值。
- 首次初始化可提交 `main`。后续遵循 [贡献指南](CONTRIBUTING.md) 的分支、PR 和评审规则。
