# 轨 B · 从已确认的参考拆解生成原创分镜

从 [Live 工作台](http://127.0.0.1:3000/tools/viral-clone) 的「AI 智能拆解」打开已锁定记录，点击「原创分镜」。参考播放器与分镜表在同一窗口，选择「返回拆解」即可回看报告。打开窗口、查看历史、人工另存和锁稿均不会调用模型。

## 操作与权限

1. 先按[视频拆解](video-analysis.md)逐镜核实并锁定。仅有链接、人工笔记或未确认的 AI 原稿时不能启动。原有人工笔记仍可单独编辑。项目成员能读分镜，编辑和管理员能新建、改稿和锁稿，管理员负责核账。
2. 复核项目商品、卖点和禁词。填写受众、语言与目标时长（1 至 60 整秒），选择 UGC 分享、口播或产品演示，画幅固定为 9:16。选择 1 至 24 个本项目的自有或授权可编辑实拍版本。结构参考片及其相同字节的副本不可选作成片素材。
3. 点击「生成原创分镜」，分别确认商品信息和本次外发费用。检查文件名与 Brief 中有无个人资料、敏感信息或无权提供的内容。用量以供应商回执为准，**实际费用可能超过预留**。关闭面板不会取消已提交任务。
4. 返回任务列表查看待审 v1。逐镜回看结构参考，点「预览实拍素材」核对原片动作、时长及字幕占位。模型只读素材索引，不曾观看这些实拍片。修改时长、动作、素材绑定、口播、字幕、卖点或验收条件，必要时复制或移除镜头。离开前点「另存新版本」，未保存的修改只在当前页面有效。
5. 处理所有问题，人工复核后选「锁定分镜」。锁稿只固定当前任务最新的已存版本。原稿与历史修订可切换只读查看。确认人和时间随任务保存。锁稿不会自动制作。进入最新锁定版，按[静音审核片操作说明](hypit-render.md)单独确认，使用授权实拍素材编译 SVML、渲染和预览。当前不生成替换镜头、配音或发布。

## 服务端部署

复用[拆解部署配置](video-analysis.md#部署)的私有凭据、PostgreSQL、Redis 和素材目录。升级前备份数据库和媒体。用 `./scripts/dev.sh migrate` 将数据库从 `0005_video_analysis` 升级到 `0006_storyboard`，新增 `storyboard_runs` 和 `script_versions`。存在分镜任务时禁止降级删除历史，需恢复配套备份。

| 参数 | 行为 |
| --- | --- |
| `SWANYO_SCRIPT_MODEL` | 默认 `gpt-6.2-astra`。使用 Swanyo 的 `POST /v1/responses`，结构化文本输出，不自动换模型。 |
| `CREATIVE_SCRIPT_RESERVE_CENTS` | 默认 0，停用分镜生成。批准后独立配置人民币整数分。拆解的预留参数不会启用分镜。 |
| `SWANYO_API_KEY_FILE` | 原生部署与拆解共用服务端凭据。Compose 由宿主机 `ANALYSIS_KEY_FILE` 指定文件，只读挂载给 API 和 Worker。 |
| `VIDEO_TOOLS_API_ORIGIN` | Web 应指向实际 API。默认开发脚本指向本机服务。 |

API 和 Worker 需采用相同配置与代码。迁移后启动或重启这两个进程、单实例 Celery Beat 和 Web。容器部署沿用 [Compose 覆盖文件](../infra/compose.analysis.yaml)。模型密钥不得注入浏览器、写进镜像或与媒体签名密钥共用。

## 调用与费用

- 生成请求只发送商品 Brief、参考镜号和时间、归一化结构作用、选定素材的文件名、版本 ID 和时长，另附创作指令与输出结构。不会附带 MP4、参考链接、原台词、原字幕或项目其他素材。素材预览由当前用户另行鉴权读取。
- 拆解和分镜共用项目预算锁。同项目内拆解与分镜可独立排队。分镜类费用待核时仅暂停新增分镜调用，仍可审核和改稿。API 先记录授权和预留，队列仅传任务 ID。Worker 外发前复核权限、预算、配置、商品资料及选定素材的版本与范围。
- 排队超过一分钟可重新投递未领取任务，满 15 分钟未执行则过期。确定未发出请求时释放预留。外发后不自动重试。有效回执按[费用规则](m1-integration.md#自动核销与预算)结算。费用回执缺失或运行超过 5 分钟未返回时保留待核记录。管理员从「项目素材与预算」核实对应费用，首次核实释放预留。无可用草稿的任务从 `needs_reconciliation` 转为 `failed`。
- 成功生成后进入 `waiting_review`，同样需要核账。美元回执不自动折算。确认费用与确认脚本各自独立。断网后先刷新并核对任务与账目，避免再次创建付费请求。

## 接口

下表路径统一以 `/api/v1` 开头。字段见 [OpenAPI](../contracts/openapi.json)，校验细节见 [script-storyboard@1](../skills/script-storyboard/SKILL.md)。

| 路径 | 用途 |
| --- | --- |
| `/video-analysis/{analysis_id}/storyboards` | GET 分页读取模型、报价、预算与任务。POST 提交 Brief、授权素材版本、模型报价、两项确认和 `request_key`，202 返回任务。 |
| `/storyboards/{run_id}/versions` | GET 倒序读取历史版本。POST 提交 `previous_version`、完整 `shots` 与新 `request_key`，只从待审的最新版本追加。 |
| `/storyboards/{run_id}/confirm` | POST 提交 `version_id` 及 `confirmed=true`。服务端重新校验通过后转为 `confirmed`。 |

拆解和分镜的任务响应均返回 `request_key`，便于提交响应丢失后查询。相同请求键与相同内容重复提交返回原记录，使用旧版本改稿或改变同一请求的授权内容返回 409。刷新后核对其他成员的修改再继续。

## 离线复核

```sh
uv run --directory backend --locked pytest tests/test_storyboard.py tests/test_storyboard_provider.py tests/test_video_analysis.py
uv run --directory backend --locked python -m app.export_openapi --check
pnpm --dir apps/web typecheck
pnpm --dir apps/web build
```

测试替换模型响应。真实账号可用性、结构化输出兼容性、质量与账单需在单独授权后实测。
