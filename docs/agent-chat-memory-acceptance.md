# V1.2 对话编排台与项目记忆验收

2026-12-19 · 本地待复核 · 分支 `feat/v12-agent-chat-memory`

V1.1-B 由 [PR #26](https://github.com/Rita199841/video-workbench/pull/26) 合入主线。开发基线为 `7c821ca43bde05b4c47368b2c864b1ecc08d4c89`，包含 `0023_draftpilot_schedule`。本轮仅在独立工作树交付，未推送、未发起新 PR。演示步骤见[本机演示指南](local-demo-runbook.md)。

## 使用边界

- 默认进入 `/orchestrator` 对话编排台。原运行控制台使用 `?tab=runs`，每日自动化使用 `?tab=daily`。带 `runId` 或 `source` 时优先打开运行控制台并保留项目。
- 本地规则大脑可查项目概览、可剪辑素材与代理、爆款参考池、活跃编排单、未来七天排期和项目记忆。每次记录工具名称、参数和结果。可展开查看。对话只产生建单草案、记忆提议或跳转卡。
- 确认创建编排单复用现有 `apply`。B 线仅自动执行趋势预评估，后续由运行控制台处理门禁。A 线等候人工推进。对话没有手机操作、发布确认、绕过门禁或直接调用生产执行器的工具。
- 编辑及管理员可操作。只读成员可看同项目会话、工具、记忆与关联任务。项目中的所有会话均为项目成员共享，不适合保存私人资料。
- 对话提议和外部导入默认均为 `proposed`。手工新增由用户明确确认生效。界面复核提议时带最近更新时间，期间若被其他人编辑会返回 409 并刷新，需重新核对。

## 实现与复核入口

| 范围 | 代码 | 复核重点 |
| --- | --- | --- |
| 数据 | [迁移 0024](../backend/migrations/versions/0024_agent_chat_memory.py)、[模型](../backend/app/models.py) | 会话、消息、项目记忆三张表。会话内序号唯一，非空发送键部分唯一。仅对话账单可无编排步骤，避免伪造运行 |
| 对话 | [API](../backend/app/agent.py)、[工具与上下文](../backend/app/harness/agent_chat.py) | L0 基础项目事实，L1 最近 16 条与摘要，L2 项目统计、最近 5 单及门禁，L3 置顶优先、最多 12 条生效记忆 |
| 长期记忆 | [记忆接口](../backend/app/agent_memory.py) | JSON 和 Markdown、项目内标题或正文去重、分类筛选、置顶、编辑、批量采纳或归档，删除保留审计 |
| 规划与费用 | [路由](../backend/app/harness/model_router.py)、[规划器](../backend/app/harness/planner.py)、[对话计费](../backend/app/harness/agent_brain.py) | 本地默认，保留 OpenAI 路由。Swanyo 严格结构化回复，每条消息需单独授权，最多两轮补查，每次独立预留并通过原账本结算 |
| 前端 | [对话工作区](../apps/web/src/features/workbench/AgentChat.tsx)、[记忆面板](../apps/web/src/features/workbench/MemoryPanel.tsx)、[客户端](../apps/web/src/features/workbench/agent.ts) | 项目隔离、丢失响应后同键重试、只读模式、费用确认和关联任务 |
| 测试 | [后端](../backend/tests/test_agent_chat.py)、[前端](../apps/web/tests/agent.test.mjs) | 两种数据库、模拟网关、权限、幂等与回归 |

消息超过 24 条后，将移出最近窗口的轮次按序压缩为最多 2400 字符的摘录，原始消息仍可查。每条旧消息在当前窗口内最多使用 480 字符，单条 L3 记忆取前 650 字符，完整正文保留在项目记忆中。本地模式使用意图规则和摘录，不依赖外部模型做语义总结。

## 验收记录

| 检查 | 结果 |
| --- | --- |
| SQLite 全量 | 726 项及 20 个子测试通过，跳过 8 项 PostgreSQL 专属迁移测试，耗时 233.35 秒 |
| PostgreSQL 全量 | 734 项及 20 个子测试通过，无跳过，耗时 253.05 秒 |
| Alembic | PostgreSQL 和 SQLite 均完成 0023 → 0024 → 0023 → 0024。PostgreSQL 分别验证会话、带父会话的消息、记忆有数据时拒绝降级。SQLite 在浏览器验收库的内存副本验证拒绝降级，保留 6 条记忆 |
| 后端质量与契约 | Ruff、OpenAPI 导出一致性检查通过。与基线逐项对比，原 86 路径的 103 项操作定义无变化。新增 9 条路径、12 项操作，合计 95 路径、115 项操作 |
| 前端 | 39 项测试通过。TypeScript 和 Next.js 生产构建通过 |
| Compose | 默认配置和分析覆盖文件解析通过。核对两个规划变量只下发到 API 与 worker-ai。未启动整套 Compose 容器 |
| Chrome | 正式 Next.js 构建、真实 FastAPI、隔离 SQLite、回环 HTTP 模拟服务。暗黑和白色各 13 张 1440 × 984 截图，控制台错误、警告、Hydration 异常均为 0，页面宽度未溢出 |

后端用 `uv run --locked pytest`，PostgreSQL 模式设置 `M1_TEST_POSTGRES=1` 并指向隔离测试库。运行 `ruff check .`、`python -m app.export_openapi --check` 和前端 `pnpm --dir apps/web` 的 `test`、`typecheck`、`build`。验收使用合成数据和模拟响应，未调用真实付费模型，未连接设备或发布平台，未做移动端验收。

## 桌面复核脚本与证据

截图保存在仓库外的本机验收目录 `$HOME/.codex/visualizations/2026/12/16/01a27e66-958c-79b0-8d07-492c4af88293/v12-agent-chat-memory/`。以下文件名均有 `dark-`、`light-` 两个前缀。

| 场景 | 核对结果 | 文件名 |
| --- | --- | --- |
| 项目与新会话 | 首页显示记忆数，进入默认三栏对话视图 | `home.png`、`chat.png` |
| 项目与排期查询 | 展开两项工具，查看项目统计和排期数据 | `tools.png` |
| 项目偏好 | 提议先待确认，采纳后可置顶 | `proposal.png` |
| JSON 导入 | 新增 3 条待采纳，原有 1 条生效。全部采纳后共 4 条 | `import.png`、`review.png` |
| 第二个会话 | 载入 4 条，置顶优先。回环服务也核对实际请求上下文 | `memory.png` |
| 费用确认 | 勾选前不可发送，发送后重置。每种主题仅一次模拟请求，演示账本按授权估算 40 分 | `authorization.png` |
| B 线建单 | 二次确认前无运行，确认后仅建 1 单，趋势预评估停在 G1 | `draft.png`、`gate.png` |
| 旧视图 | 进入对应运行查看趋势证据卡，再切每日规则 | `runs.png`、`daily.png` |
| 只读 | 会话、轨迹、记忆可浏览，不能发送、建单或改记忆 | `member.png` |

另用无模型密钥的独立副本验证 Swanyo 置灰、本地快捷查询和原有两个视图，控制台错误和警告均为 0。

另用本地 Markdown 文件导入 2 条并批量忽略。最终隔离库有 2 个会话、11 条消息、1 个待 G1 确认的运行。记忆中 1 条对话提议和 3 条导入已生效，2 条导入已归档。

## 额外保护验证

- 模拟服务测试覆盖错误报价、未授权、余额不足、原始凭据回显、响应含未知字段、重复发送、两轮补查上限和费用预留释放。规划器在 BUDGET 授权前没有调用模型。
- 同键冲突返回 409。删除已生效记忆要求先归档。无权限项目和跨项目会话不可读。可剪辑素材不会被当作 B 线参考，参考素材不会出现在可剪辑库存。
- 首轮浏览器验证发现旧演示库缺少新约束。最终验证在隔离副本上实际执行迁移后重跑双主题。部署时必须先升级数据库，单独创建新表不足以兼容对话账单。
