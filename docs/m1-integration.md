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

分别在两个终端运行以下两条命令。端口或域名变更时同步更新两个来源地址。

```sh
WEB_ORIGIN=http://127.0.0.1:3000 ./scripts/dev.sh api
API_BASE_URL=http://127.0.0.1:8000 VIDEO_TOOLS_API_ORIGIN=http://127.0.0.1:8000 ./scripts/dev.sh web
```

打开 [爆款复刻](http://127.0.0.1:3000/tools/viral-clone) 或 [元素替换](http://127.0.0.1:3000/tools/element-swap)。首次登录后点击加号创建项目，选用台灯或随行杯示例商品。在“项目素材与预算”中设置上限、登记自有实拍并预览。展开“费用明细与凭据”可查看费用来源，项目编辑可登记，管理员可核实或更正。复刻页的参考上传需填写来源 URL，绑定的 MP4 只供结构参考。来源 URL 不会触发远端抓取。

`VIDEO_TOOLS_API_ORIGIN` 是由部署者配置、浏览器可访问的可信 API 服务地址，不带路径或末尾斜杠。删除该变量后重启 Web 即可恢复内存演示。服务端 SSR 健康探针独立使用 `API_BASE_URL`。真实模式禁用制作、返修和工程包下载。示例舞台与估算仍供界面预览，真实 MP4 从项目面板查看。

## 接口与权限

完整字段见 [OpenAPI](../contracts/openapi.json)。本地可用 [FastAPI 文档](http://127.0.0.1:8000/docs) 调用。路径均相对 `/api/v1`。

- `POST /auth/login` 接收 username、password。其余业务调用通过 Authorize 提供登录返回的访问令牌。另有 `GET /auth/me` 和 `POST /auth/logout`。
- `GET/POST /projects` 和 `GET /projects/{id}` 按登录成员过滤。创建者为项目管理员。管理员通过 `PUT /projects/{id}/members` 传入 `{"username":"demo_member","role":"member"}`，可将角色改为 editor。移除使用 `DELETE /projects/{id}/members/{username}`，下次业务请求重新核验成员关系。
- 申请 `POST /uploads` 后，向 `PUT /uploads/{id}/content` 发送原始 video/mp4 请求体，再 `POST /uploads/{id}/complete`。上传票据限申请人、1 小时、单文件 32 MiB。确认时检查 SHA-256、视频流、时长上限 5 分钟并实际解码。最终文件写入本地独立版本键，成功后清理暂存文件。重复确认返回同一版本。
- 普通成员可登记 reference_only。editor 与 admin 可登记 internal_original 或 licensed_editable。成员可用 `GET /assets?project_id=…`、`GET /assets/{id}` 和 `GET /asset-versions/{id}/content`。不得把仅参考素材用作成片或可编辑底片。
- `GET/PUT /projects/{id}/cost-budget` 使用整数分。新项目上限为零。编辑及以上可改预算，不能降至已确认及预留合计以下。`GET /projects/{id}/cost-summary` 分列已确认、已预留、待核实笔数与可用额度。预留仅由后端服务调用，项目行锁与请求键共同控制并发和重试。
- `GET/POST /projects/{id}/cost-entries` 支持成员查询、编辑及以上人工登记。提交 event_key、tool、evidence 和可选的 amount_cents。金额未知时省略或填 null，零费用须在凭据中说明依据。外部已发生支出可以超过预算。
- `reported_cents` 保存首次申报。编辑登记的金额和管理员登记的未知金额均为 pending。只有管理员输入的明确金额计入已确认消费。待核实期间暂停新增付费预留，已有请求键重试不重复占用。
- 管理员通过 `POST /cost-entries/{entry_id}/reconcile` 核实及更正。提交 request_key、expected_revision、核实后的总额 amount_cents 和 reason。核实与预算变更共用项目预算行锁，变更前后金额、差额、理由、操作者和时间写入 audit_events。原申报和同一核实请求重试均返回当前记录，键冲突或版本过期返回 409。
- 迁移链为 `0001_baseline → 0002_m1 → 0003_cost_review`。0003 为已有记录保留申报金额并设置初始版本。回退 0003 会丢失申报快照和核实请求键。回退 0002 会移除业务表。仅在空白测试库执行往返验证。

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
