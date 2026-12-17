# PR-7 主 Agent 编排接口与验收

本次从 PR #21 的 `da6175f` 开发。查询接口继续支持旧记录。只读成员可查看本项目，写入需要编辑或管理员权限。发布中心和生产审核页仍分别负责业务确认。编排器不会自动向平台发布，也不会自动导出文件。

## 从请求到下一步

下表路径以 `/api/v1/projects/{project_id}/orchestrator/runs` 为根。所有写请求使用项目内唯一的 `request_id`，长度 1 至 128，可用字母、数字、点、下划线、冒号和连字符。网络重试沿用原键和原请求体。相同操作者重放会返回当前详情，不重复派发。改参数、换操作或换操作者须用新键，否则返回 409。

| 请求 | 用途 |
| --- | --- |
| GET 根路径、GET `/{run_id}` | 读列表和详情。读取不会触发任务 |
| POST 根路径 | 创建，默认仅规划。返回 201 及输入体检、快照和有序步骤 |
| POST `/{run_id}/advance` | 推进一个就绪步骤，或检查已派发的任务。请求体只含 `request_id` |
| POST `/{run_id}/gates/resolve` | 处理当前门禁，可带 `note`、`step_id` 及本步骤的 `inputs` |
| POST `/{run_id}/cancel` | 停止后续调度。请求体只含 `request_id` |

已登录时可用以下合成请求测试。先把示例 UUID 换成项目中实际登记的研究条目编号。

```json
{
  "request_id": "pilot-01",
  "goal": "核对参考片并制作一个试验版本",
  "track": "b",
  "research_item_id": "00000000-0000-4000-8000-000000000001",
  "auto_advance": true,
  "inputs": {
    "trend": {
      "start": "2026-11-01",
      "end": "2026-11-08",
      "market": "US",
      "independent_creators": 3,
      "commerce_signal": "weak",
      "attention": true,
      "evidence": "三位独立创作者，尚无可核对的订单。"
    }
  }
}
```

`track` 省略时为 `auto`。已绑定研究条目优先走 B 线，独立素材或项目已有可剪辑素材时走 A 线，其余情况先收集 B 线输入。需要混剪参考片时明确指定 `a`。创建可同时指定 `asset_version_id`。来源或原片不一致时不会继续。未提供 `auto_advance` 时首次推进需单独 POST。即便开启也只尝试首步，不递归调用。

查看 `context_json.initial`、`input_check`、`source`、`models`、`plan`、`waiting` 和 `history`。初始检查与项目配置快照保留，补充证据另记。服务端会重新检查当前项目、来源、模型报价、执行权限及下游状态。前端可以轮询 GET，按需使用新的请求键调用 advance 同步实际任务进度。等待门禁时直接推进返回 409。

## 两条产线

- B 线两种来源均依据[预评估规范](trend-validation-gate.md)生成 `context_json.trend_validation`。市场、观察窗、去重创作者数与成交信号来自人工提供的证据。无外部抓取。过时、不适配、纯猎奇或预计交付晚于窗口判为 `SKIP`。只有注意力证据时判为 `HOOK_INSPIRATION_ONLY`。完整多日观察、至少两位独立创作者、商品匹配和有凭据的成交信号才建议 `GO_PILOT`。其余 `HOLD_NEED_DATA`。未知值不填 0，不外推月销量。
- G1 可提交 `{"request_id":"pilot-02","gate":"G1","decision":"approve","note":"只试一个版本"}`。只想跳过候选时加 `"skip":true`，后续步骤记为跳过。判为 SKIP 时须跳过、拒绝或修订。需更正证据时使用 `revise` 和 `inputs.trend`，再推进重新评估。
- B 线依次调用视频分析、分镜、渲染。付费前逐步授权，分析和分镜产出后仍需在对应业务页人工锁定，再回到 G1 确认。分镜使用 `inputs.storyboard` 的 brief、可编辑素材版本列表及明确确认。渲染使用 `inputs.render` 的锁定脚本版本和制作确认。Hypit 需原有专用 Worker。
- A 线按需生成并校验代理，随后在混剪队列使用原片本地切镜。切镜结果不自动成为素材授权或归因证据。`inputs.preflight` 需要人工归因 segments 和可剪辑库存 inventory，复用 A 线预检。缺料不能确认走 A 线。修订须指定上一预检编号 previous_run_id。G1 通过后用 `inputs.mix` 指定逐段配片及音频确认。参考片永不进入剪辑池。
- G2 只接受审核通过且已选用的同一交付版本。返修在业务页发起，`revise` 时可通过 `replacement_job_id` 承接直接返修任务。创建时选用 `rewrite_title:true` 才会增加标题改写，使用 `inputs.title_rewrite` 传 candidate_id、direction 和摘要 digest，仍需付费授权、采纳与手动选用。
- G3 最后提交 `inputs.publish_plan_id`。计划须经发布中心人工确认，成片版本须一致，并复核快照摘要、大小、存储键及文件 SHA-256。编排器只保存确认引用和摘要。详情中 `completed` 不表示平台已发。

## 模型与费用

`pack_config.governance.model_slots` 仅接受项目选择的别名。不得传入模型凭证、主机、报价或自定义执行器。现有服务在实际提交和 Worker 认领时继续验证权限、配置与报价。

| 槽位 | 服务端来源与默认行为 |
| --- | --- |
| orchestrator | 默认 rules。可选显式启用的服务端规划别名 |
| vision_analyst | analysis 复用服务端视频分析配置。无配置时 manual |
| creative_copy | 分镜走 storyboard，改写走 title_rewrite。各自使用现有凭证和报价，无配置时 manual |
| fast_utility | ffmpeg，本地零费用 |

外部规划默认关闭。仅在 API 与 worker-ai 的服务端环境同时配置 `ORCHESTRATOR_MODELS` 与 `ORCHESTRATOR_API_KEY`，再由项目选择匹配别名时启用。密钥由私有环境注入，不进入仓库、前端、快照或 CLI 参数。以下仅示意白名单结构，模型名和报价为假值。

```json
{"pilot":{"provider":"openai","model":"example-model","reserve_cents":50}}
```

选择 `{"governance":{"model_slots":{"orchestrator":"pilot"}}}` 会插入建议步骤。请求只包含目标、产线、可剪辑素材计数和步骤名称。不要将隐私或令牌写进目标。外部返回值只接受 continue、hold、skip 建议和 focus 文本，没有工具权限，均需人工复核。只提供 Token 的回执不当作实付金额，需人工核账。

每个付费步骤先停在 BUDGET。操作者需检查 `waiting.quote` 与外发内容。授权时回传当前步骤 UUID 及人民币预留分。以下值仅为格式示例。

```json
{
  "request_id": "pilot-04",
  "gate": "BUDGET",
  "decision": "approve",
  "authorization": {
    "step_id": "00000000-0000-4000-8000-000000000002",
    "reserve_cents": 50,
    "allow_external": true
  }
}
```

未配置、余额不足、授权或报价不匹配时不发起付费调用。对账等待时先在原费用台账核实，再提交不带 authorization 的 BUDGET 确认。禁止重复下单。取消仅释放仍在队列且能证明未发出的本次付费请求。已提交的费用和待核记录保留，进行中的独立任务可能继续完成。取消不会触发退款。

## 运行与复验

升级至 `0020_orchestrator_runtime`。保持主 API、worker-ai、worker-mix 与 Beat 同版本。切镜使用 `track_a_mix`，规划使用 `video-workbench`。规划的超时与失联复用分析恢复调度。门禁持久化后立即返回。无轮询 Worker，无自动续费。旧的无请求键运行仅供查询。若存在新运行、规划回执或费用引用，迁移会拒绝降级以防数据丢失。

```sh
uv run --directory backend --locked alembic upgrade head
uv run --directory backend --locked pytest tests/test_orchestrator.py tests/test_orchestrator_runtime.py
M1_TEST_POSTGRES=1 uv run --directory backend --locked pytest tests/test_orchestrator.py tests/test_orchestrator_runtime.py
```

仅使用独立测试库。覆盖双入口、人工继续及拒绝、真实 FFmpeg 代理与切镜、归因及混剪、模拟外部规划和付费服务、模拟 Hypit、逐版审核、标题改写、冻结的计划、并发冲突、取消以及保护性降级。详见 [编排原则](orchestrator-principles.md) 和 PR 验收记录。
