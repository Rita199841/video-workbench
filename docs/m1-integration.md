# M1 首批接口联调

本分支从 PR #2 合并后的 `995bcfc` 开始。首批面向本地开发，覆盖项目权限、MP4 入库和人民币预算。前端默认继续使用内存示例，不调用付费模型。

## 本地试用

使用 [README](../README.md) 的锁定环境。另需在后端进程的 PATH 中提供 `ffmpeg` 和 `ffprobe`。准备独立的 PostgreSQL 开发库并通过环境变量或根目录 `.env` 配置连接。请勿将测试命令指向共享库。

```sh
pnpm --dir apps/web install --frozen-lockfile
uv sync --directory backend --locked
uv run --directory backend --locked alembic upgrade head
uv run --directory backend --locked python -m app.auth demo_editor
uv run --directory backend --locked python -m app.auth demo_member
```

在管理终端交互设置两个不同密码。仅在本地测试时使用上述虚构账号名。应用不提供公开注册。每次登录返回 8 小时 Bearer 会话，浏览器只在工具布局内存保留令牌。刷新或离开后需重新登录。退出登录会撤销当前令牌。

主机管理员可在管理终端按用户名吊销全部会话或停用账号。两个操作在同一事务内清除目标账号的会话。提交后，旧令牌和绑定旧会话的签名预览链接在下一次请求时失效。已经下载的内容无法撤回。仅吊销会话时允许重新登录。停用账号会拒绝后续登录。项目角色没有全站账号管理接口。

```sh
uv run --directory backend --locked python -m app.auth --revoke-sessions demo_editor
uv run --directory backend --locked python -m app.auth --disable demo_member
```

分别在两个终端运行以下两条命令。端口或域名变更时同步更新两个来源地址。

```sh
WEB_ORIGIN=http://127.0.0.1:3000 ./scripts/dev.sh api
API_BASE_URL=http://127.0.0.1:8000 VIDEO_TOOLS_API_ORIGIN=http://127.0.0.1:8000 ./scripts/dev.sh web
```

打开 [爆款复刻](http://127.0.0.1:3000/tools/viral-clone) 或 [元素替换](http://127.0.0.1:3000/tools/element-swap)。首次登录后点击加号创建项目，填写实际商品或自定义品类。在“项目素材与预算”中设置上限、登记自有实拍并预览。展开“费用明细与凭据”可查看费用来源，项目编辑可登记，管理员可核实或更正。复刻页的参考上传需填写来源 URL，绑定的 MP4 只供结构参考。来源 URL 不会触发远端抓取。

`VIDEO_TOOLS_API_ORIGIN` 是由部署者配置、浏览器可访问的可信 API 服务地址，不带路径或末尾斜杠。删除该变量后重启 Web 即可恢复内存演示。服务端 SSR 健康探针独立使用 `API_BASE_URL`。真实模式禁用制作、返修和工程包下载。示例舞台与估算仍供界面预览，真实 MP4 从项目面板查看。

## 接口与权限

完整字段见 [OpenAPI](../contracts/openapi.json)。本地可用 [FastAPI 文档](http://127.0.0.1:8000/docs) 调用。路径均相对 `/api/v1`。

- `POST /auth/login` 接收 username、password。其余业务调用通过 Authorize 提供登录返回的访问令牌。另有 `GET /auth/me` 和 `POST /auth/logout`。
- `GET/POST /projects` 和 `GET /projects/{id}` 按登录成员过滤。创建者为项目管理员。管理员通过 `PUT /projects/{id}/members` 传入 `{"username":"demo_member","role":"member"}`，可将角色改为 editor。移除使用 `DELETE /projects/{id}/members/{username}`，下次业务请求重新核验成员关系。
- 申请 `POST /uploads` 后，向 `PUT /uploads/{id}/content` 发送原始 video/mp4 请求体，再 `POST /uploads/{id}/complete`。上传票据限申请人、1 小时、单文件默认 2048 MiB（`MAX_UPLOAD_MB`）。确认时检查 SHA-256、视频流、时长上限 5 分钟并实际解码。最终文件写入本地独立版本键，成功后清理暂存文件。重复确认返回同一版本。
- 仅 editor 与 admin 可登记来源或上传任何范围的 MP4。创建、传输与完成上传均检查权限。普通成员可用 `GET /projects/{id}/research-items?asset_version_id=…` 查询已绑定参考。成员可用 `GET /assets?project_id=…`、`GET /assets/{id}` 和 `GET /asset-versions/{id}/content`。不得把仅参考素材用作成片或可编辑底片。
- `GET/PUT /projects/{id}/cost-budget` 使用整数分。新项目上限为零。仅项目管理员可改预算，不能降至已确认、预估及预留合计以下。`GET /projects/{id}/cost-summary` 从同一个数据库快照返回已确认、预估、已预留、待核实笔数、按类型分组的待核笔数和可用额度。读取不加行锁，变更余额时继续使用项目预算行锁和请求键。
- `GET/POST /projects/{id}/cost-entries` 支持成员查询、编辑及以上人工登记。提交 event_key、tool、evidence 和可选的 amount_cents。金额未知时省略或填 null，零费用须在凭据中说明依据。外部已发生支出可以超过预算。
- `reported_cents` 保存首次申报。编辑登记的金额和管理员登记的未知金额均为 pending。人工费用须经管理员确认后计入已确认消费。手工待核不阻断自动任务，已有请求键重试不重复占用。
- 管理员通过 `POST /cost-entries/{entry_id}/reconcile` 核实及更正。提交 request_key、expected_revision、核实后的总额 amount_cents 和 reason。核实与预算变更共用项目预算行锁，变更前后金额、差额、理由、操作者和时间写入 audit_events。原申报和同一核实请求重试均返回当前记录，键冲突或版本过期返回 409。
- 自动任务的 `run_kind` 从注册表取值。未知类型拒绝核账。原始人工费用的类型为空，外部单号可含冒号。

## 自动核销与预算

拆解、分镜、标题改写共用人民币预算，分别检查 `pending_by_kind` 中的 `analysis`、`storyboard`、`title_rewrite`。每类同一时间只允许一笔排队或执行中的任务。异常待核只暂停同类。所有未释放的预留仍占用项目可用额度。项目可用额度为预算上限扣除已确认、预估和未释放预留，最低显示零。

| 可信服务端回执 | 处理 |
| --- | --- |
| 明确的人民币整数分 `amount_cents`，或明确零美元 | 记已确认，释放预留。即使结果字段不合格、实付超过预留，也保留真实支出。 |
| 明确的 `estimated_cents` | 记预估并释放预留。 |
| 正美元金额且已配置 `CREATIVE_USD_CNY_RATE` | 按每美元对应人民币元数折算，向上取整到分。保留美元和汇率依据，记为预估。 |
| 有正用量或正美元回执，缺少可直接使用的人民币价格 | 以用户确认的本次预留额作为单次估算，单列在 `estimated_cents`。可用额度不重复扣减。 |
| 无有效回执、请求超时或 Worker 中断后恢复 | 保留预留，标为 `needs_reconciliation`。仅有请求编号、HTTP 状态或零 Token 无法证明免费。 |
| 确定未外发 | 释放预留，不记支出。 |

当前适配器采集美元与 Token。汇率默认留空，按团队核准的折算规则设置，不联网取价。管理员可用原费用条目核实或更正预估，原始金额和审计记录保留。缺少回执而已保存内容的任务，核实后恢复人工审核。没有可用结果的任务转为失败，不自动重发。

### 数据库升级

备份后执行 `uv run --directory backend --locked alembic upgrade head`。`0017_paid_settlement` 接续 `0016_phase1_foundation`，为费用增加 `run_kind` 和 `estimated`，按已有任务的费用外键回填类型。原待核记录保留。存在未核实的预估时禁止降级，以免旧版将估算当成实付。

- 早期迁移链为 `0001_baseline → 0002_m1 → 0003_cost_review`。0003 为已有记录保留申报金额并设置初始版本。回退 0003 会丢失申报快照和核实请求键。回退 0002 会移除业务表。仅在空白测试库执行往返验证。

## 复核与后续

```sh
pnpm --dir apps/web typecheck
pnpm --dir apps/web build
uv run --directory backend --locked ruff check .
uv run --directory backend --locked pytest
uv run --directory backend --locked python -m app.export_openapi --check
uv run --directory backend --locked alembic check
```

默认 M1 用例使用临时 SQLite。复核迁移时，先配置名称以 `_test` 结尾的专用 PostgreSQL 库并迁移到 head，再运行 `M1_TEST_POSTGRES=1 uv run --directory backend --locked pytest`。MP4 测试依赖 FFmpeg 和 FFprobe，缺失时该用例会显示跳过。

此版本仅供本机受控验证。当前采用浏览器内存 Bearer，会话方案尚未切到 MVP 第 9 节的安全 Cookie 和 CSRF 防护。费用按人工凭据直接登记人民币分。列表暂未分页。仍需生产级会话与上传限流、失败暂存清理、异步媒体处理、图片音频、完整商品目录、跨币种及积分计价版本、预算结算释放、制作任务与真实审核。当前不启动 Hypit 或 Wan。
