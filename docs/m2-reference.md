# M2 参考视频登记与人工逐镜拆解

本批交付 [MVP 第 5.2 节](MVP.md) 中的来源、时间证据与人工观察版本。入口位于当前主线的「爆款复刻」页面，沿用 M1 的项目、登录、访问控制和 MP4 入库能力。[轨 B 已选定的统一时间线制作台](viral-clone-poc-report.md) 将在后续批次接入。面板中的 v1、v2 表示拆解记录的版本，与脚本和成片各自独立。

## 本地联调

1. 按 [M1 联调说明](m1-integration.md) 准备账号和独立开发库。执行 `uv run --directory backend --locked alembic upgrade head`。当前迁移 `0004_research` 在 `0003_cost_review` 之后新增 `research_items` 和 `research_versions`，不改写已有素材、项目和预算。回退会删除两张新表及全部人工记录，只在隔离测试库演练。
2. 配置 `WEB_ORIGIN`、`API_BASE_URL` 和 `VIDEO_TOOLS_API_ORIGIN` 并启动 API 与 Web。浏览器进入 [爆款复刻](http://127.0.0.1:3000/tools/viral-clone)，登录并选定所属项目。未配置 `VIDEO_TOOLS_API_ORIGIN` 时保持原有演示模式，不写入真实拆解记录。
3. 填写可公开分享的 HTTP 或 HTTPS 来源，例如 `https://example.org/demo`。不要粘贴含登录信息、签名或令牌的链接。点击「保存参考链接」，不上传文件时显示 `waiting_input`。重新登录后可在「待补充 MP4」列表中找回链接。后台不请求该地址，不触发模型或费用。待补片链接需能直接用于 M1 上传。若转义后超过 2083 个字符，请改用较短的公开来源。已有原片仍可按原始版本绑定。
4. 上传有权用于分析的 MP4，或选中同项目、同来源的既有参考片。文件须符合 M1 的限制，默认最大 2048 MiB、最长 5 分钟，外部模型分析限 32 MiB。上传完成自动绑定原片版本。此前已入库的参考片可在打开面板时登记。相同来源换用另一原片版本会保留独立历史，原记录仍关联原片。
5. 点击「打开逐镜拆解」。首段默认覆盖开头 3 秒，短片取实际时长。按毫秒填写互不重叠的时间段。把能在视频中核对的内容写入「观察事实」，将可能的营销解释写入「创意假设」。有疑问时勾选「存在不确定内容，需复核」。可点「定位回看」核对每段开头。浏览器无法解码时，面板提示下载已授权访问的原片，可用本机播放器核对。
6. 保存 v1，修改后保存 v2。重新登录并选择同一原片，检查历史版本只读、时间和事实可回看。编辑时关闭或切换版本会提示放弃修改，刷新浏览器不会保留未保存的内容。保存记录不代表已完成人工审核。

## 接口与权限

路径相对 `/api/v1`，类型见 [OpenAPI](../contracts/openapi.json)。

| 操作 | 规则 |
| --- | --- |
| `GET /projects/{project_id}/research-items` | 项目成员可查看。使用 `waiting_only=true` 筛选待补文件的来源。 |
| `POST /projects/{project_id}/research-items` | 项目成员可提交 `source_url` 和可选的 `asset_version_id`。同链接重复登记不会重复创建空记录。只允许绑定本项目、来源匹配的 `reference_only` 版本。这些素材仍不能用于成片填槽。 |
| `GET /research-items/{item_id}/versions` | 项目成员可按版本倒序查看。可用 `before_version` 加载更早版本。两个列表均支持 `limit` 和 `offset`。 |
| `POST /research-items/{item_id}/versions` | 编辑和管理员可保存。需要已绑定的 MP4、`previous_version`、UUID 格式的 `request_key` 和 1 至 100 段 `segments`。每段须满足 `0 ≤ start_ms < end_ms ≤ 原片时长`。 |

同一作者原样重试返回已保存的版本。更换作者、前版或内容后复用请求键会返回 409。多人基于同一前版保存不同稿件时，只有先落库的一稿生效。收到 409 时先保留手头的修改，再重新打开面板核对最新版本。审计事件记录来源登记、原片绑定、拆解作者与版本。

## 合入检查

- 用 SQLite 和专用 PostgreSQL 测试库分别运行后端测试，复核跨项目拒绝、成员撤权、换片隔离、时间范围和重试。前端执行类型检查及生产构建。
- 合并其他并行模块后，通过 `uv run --directory backend --locked python -m app.export_openapi` 重新生成契约，再加 `--check` 核对。
- 本批迁移独立于标题库。若两个分支都已从同一个父迁移派生，合入后一个分支时应先在集成分支核对实际迁移头，补合并迁移并验证两个起点都能升级到同一个 head。不要重写已执行过的迁移。
