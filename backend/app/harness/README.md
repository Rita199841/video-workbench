# Harness

## 阶段 1 的边界

[注册表](registry.py) 只读发现业务 Skill，[上下文拼装器](context_builder.py) 只读汇总现有项目。两者均不会导入插件代码、执行提示词、创建任务、联系模型或更改审核状态。阶段 1 的编排记录仍使用已有的只读查询接口。

### Skill Registry

从仓库根目录的 `skills/*/manifest.yaml` 加载，在容器内对应 `/srv/skills`。字段说明和九项声明见 [Skill 目录](../../../skills/README.md)。

- `load_registry(root)` 执行独立扫描，返回按名称排序的只读映射。使用安全 YAML 加载、重复键检测和 Pydantic 严格字段校验。清单错误、重名、越界、引用文件缺失或 JSON Pointer 无法定位时整次加载失败。错误指明包名，禁止忽略坏包后继续。
- `registered_skills()` 在每个进程第一次读取时加载并缓存。新增或更新声明后重启相应进程，容器部署需重新构建镜像。加载另一目录做兼容检查时显式传入 `load_registry(root)`，不会修改默认目录或缓存。
- 校验清单所指 JSON 文件与片段的结构，不递归解析外部 `$ref`，不请求网络。具体业务数据仍由各执行器的输入输出校验负责。
- 登录后使用 `GET /api/v1/harness/skills`，未登录或失效会话返回 401。响应为数组，仅含 `name`、`version`、`description`、`track`、`model_slot`、`requires_gate`。不提供文件、提示词、项目详情或执行接口。

从仓库根目录验证本地声明和容器打包。

```sh
uv run --directory backend --locked python -c 'from app.harness.registry import load_registry; print(sorted(load_registry()))'
uv run --directory backend --locked pytest tests/test_skill_registry.py tests/test_context_builder.py
docker build -f backend/Dockerfile -t video-workbench-backend:local .
docker compose -f infra/compose.yaml config --quiet
```

后端镜像从仓库根目录构建。`backend/Dockerfile.dockerignore` 限定打包范围。构建时切换至运行用户读取清单，容器冒烟再确认内置九项齐全。

### Context Builder

`build_project_context(db, project_id)` 为内部函数。调用方先用现有项目成员校验取得可信的项目 ID。只有登录态时不能直接构建任意项目上下文。函数使用调用方的 Session，只执行查询，不主动刷新、加行锁、提交或创建快照。项目不存在时抛出 `NoResultFound`。

```python
from app.harness.context_builder import build_project_context
from app.harness.registry import registered_skills

# member 已由当前项目的 Access 依赖验证
skill = registered_skills()["track-a-decode"]
context = build_project_context(db, member.project_id)
snapshot = context.model_dump(mode="json")
```

返回对象和嵌套数据均只读。导出 JSON 获得独立副本，调用方的修改不会写回项目。统计口径如下。

| 字段 | 口径 |
| --- | --- |
| `project_id`、`name`、`product`、`claims`、`pack_config`、`banned_words` | 沿用项目资料，合并原有禁词与配置禁词，保序去重 |
| `assets_by_scope`、`editable_assets` | 按素材计数，不因版本或代理增加而重复。仅自有和授权可编辑两类计入可剪辑数量，参考片单列 |
| `track_a` | 每个参考条目只统计最新且仍匹配当前原片的预检，区分 A、B、待分流和缺料。混剪按版本统计，已选版本独立计数，不因新预检消失 |
| `track_b` | 分析、分镜和渲染按任务状态统计。两线成片优先显示实际审核决定，B 线按根交付计数已选版本 |
| `publishing` | 复用发布中心对草稿、已确认、已过期或失效、已替换的判断。交接尝试按状态汇总，批次与计划都须属于当前项目。导出、模拟与实际核实分开 |

未出现的状态按零计。统计不含存储键、账号、令牌、素材正文和费用明细。项目自定义字段仍是业务数据，外发前必须按任务挑选最小必要的字段。

### 阶段 2 编排入口

1. 主 Agent 先验证项目权限，按名称定位清单，记录所选版本，按项目读取当时的上下文。创建时冻结到 `orchestrator_runs.pack_snapshot` 和 `context_json`。既有无请求键的旧记录保持只读。
2. 按任务补充已核验的素材、脚本、成片版本和证据引用。数量不能证明某段素材足够或已获授权。项目词表从 `pack_config.extensions.roles` 和 `category_codes` 读取。清单版本不改写既有执行器的历史版本标识。
3. `model_slot` 仅说明能力偏好，`requires_gate` 标识产物交接关联的人工关口。不得据此调用模型、授权付款、选片或发布。现有任务继续经固定入口复核预算、权限、审核、幂等和版本。
4. 只把经校验的结果引用交给下一步。接入新 Skill 前单独审核执行器和外发范围，避免从清单、提示词或用户数据导入代码。

## 阶段 2 的插件接入

- 四个插件均放在 `app.integrations`。素材标注从项目的 `pack_config.extensions.shot_categories` 读取动态分类，`governance.min_tag_confidence` 可设最低置信度。通用字段复用 `app.projects.PackConfig`。加载单包与扫描全目录共用清单和 JSON Pointer 校验。
- 预览代理由编辑或管理员按 [媒体目录说明](../../../docs/media-folder.md) 触发。编排器复用相同的票据、权限与派发服务。工作台的上传、A/B 线、标题和发布入口仍由原服务执行。
- 插件回执交给 `plugin_billing.to_paid_usage(report)`，再由已获授权的付费任务走 `paid.py`。适配器不创建费用、不换汇、不申请预算。新增任务类型必须先登记到 `PAID_RUN_REGISTRY`，在原三类基础上增加独立的 `planner` 计费类型。缺失回执或正数美元金额缺少有效汇率时待核，不以预留金额代替插件实际费用。
- [验收与对接说明](../../../docs/harness/phase2-pr6.md) 列出插件入口、验证方法和当前边界。

## PR-7 主 Agent

[状态机](orchestrator.py) 通过[受限的业务调用](orchestration_services.py)推进 A、B 线。[路由器](model_router.py)只接受服务端配置的别名。默认本地规则规划，外部建议须单次授权并经 [planner](planner.py) 和 [paid](paid.py) 结算。代理与切镜走 `track_a_mix`，付费规划走默认 AI 队列。等待人工期间没有常驻任务。

[API 示例、状态与复验](../../../docs/harness/phase2-pr7.md) · [编排原则](../../../docs/harness/orchestrator-principles.md) · [B 线预评估](../../../docs/harness/trend-validation-gate.md)

## 既有固定入口

| 业务 | 业务实现 |
| --- | --- |
| A 线预检与混剪 | [预检](track_a.py)、[混剪](track_a_mix.py)、[审核](track_a_review.py) |
| B 线参考拆解 | [视频分析](video_analysis.py)、[报告校验](analysis_schema.py) |
| 脚本分镜 | [原创分镜](storyboard.py)、[锁稿校验](story_schema.py) |
| B 线制作和返修 | [渲染](renders.py)、[专用适配器](../integrations/hypit.py) |
| 标题和发布 | [创意改写](title_rewrite.py)、[共享费用服务](paid.py)、[发布计划](../publishing.py) |
