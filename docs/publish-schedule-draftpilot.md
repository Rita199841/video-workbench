# V1.1-B 桌面排期与 DraftPilot 运维说明

[验收记录](publish-schedule-draftpilot-acceptance.md) · [发布排期 API](../backend/app/publish_schedule.py) · [可选 Compose 配置](../infra/compose.draftpilot.yaml)

## 交接流程

**排期用于团队协调。到点不会触发推送或公开发布。** 编辑或管理员在 G3 确认后手动交接。手机返回保存草稿成功后，运营人员仍需亲自发布、核对作品，再在桌面登记回执。

1. 从项目首页或左侧「发布中心」进入 `/publish?projectId=…`。默认显示北京时间周一开始的 7 天，也可切换至 14 天、前后翻周或筛选账号。
2. 右侧列出已过 G2、已选定标题、可用且尚无当前计划的成片。点「排入排期」，或从标题库点「用此标题建计划」带入预选版本。填写账号、带时区的未来时间、HTTPS 商品链接、文案和标签。
3. 看板按账号与日期排布当前版本。项目每日缺口为每日规则 `daily_video_quota` 减当天计划数，最低为 0。筛选账号时仍显示项目总配额。相同账号忽略大小写，间隔小于两小时会提示冲突，包括跨午夜和跨周的相邻项。冲突只提示，不自动改期。
4. 点卡片预览冻结成片，核对视频、账号、文案、标签、商品链接及排期六项后通过 G3。修订会生成新版并重新进行 G3。旧版与已有交接保留在「全部计划与历史版本」和批次中。
5. 在「手机推送 & 交接批次」选设备并检测连通性。**逐批核对手机上实际登录的账号**，按账号分批选择 1–10 条计划。设备不会自动切换账号。确认推送后立即按行号串行存草稿。也可导出离线 ZIP，历史 ZIP 可重新下载。
6. 有排队或推送中的记录时，前端每 3 秒刷新，隐藏页面时暂停。点「查看报错截图」通过项目鉴权查看私有图片。人工发布后点「确认已发」，可填 HTTPS 作品链接、平台视频 ID 和备注。发布时间记录的是操作者确认时间，系统不向外部平台查询或代发。
7. 只读成员可以看排期、计划、槽位、交接状态和错误截图。新建、修订、确认、推送、导出和核实均需编辑或管理员权限。

## 可选部署

默认设备列表为 `[]`。默认 Compose 继续使用离线交接。开启设备交接前，备份数据库和私有存储，执行项目迁移至 `0023_draftpilot_schedule`。迁移继承 `0022_daily_automation`，旧尝试默认标为 `offline_zip`。存在设备作业、新状态或新回执字段时会拒绝降级，避免丢失历史数据。

服务端示例仅用于本地模拟，端口为示意值。实际地址仅由运维在受控环境设置。不要把真实地址写入项目配置、客户端、截图、工单或版本库。

```sh
export DRAFTPILOT_DEVICES_JSON='[{"key":"desk_01","label":"演示槽位","base_url":"http://127.0.0.1:18081","project":"DraftPilotRunner"}]'
docker compose -f infra/compose.yaml -f infra/compose.draftpilot.yaml config --quiet
docker compose -f infra/compose.yaml -f infra/compose.draftpilot.yaml up -d --build
```

- 容器内回环只指向该容器。实际部署须保证 API 和 Worker 均能访问同一受信任的局域网端点。HTTP 为明文传输，限定在隔离网络内，并限制网络出口和设备访问来源。Compose 完整配置输出可能包含地址，日常校验请用 `--quiet`。
- 每项必填 `key`、`label`、`base_url`。键名限 1–40 位英文字母、数字、下划线或连字符。标签只写用途。项目名默认 `DraftPilotRunner`。只支持 HTTP 回环、localhost 和 RFC1918 IPv4 字面量。拒绝凭据、路径、公网、元数据地址和重定向。保持一机一槽，不要用别名重复登记或在队列未清空时改绑。
- API 通过覆盖文件中的 `DRAFTPILOT_PROBE_SLOTS_JSON` 读取同一槽位配置，仅用于列出元数据及只读探活。API 容器需要看到探活地址，浏览器只收到槽位名、标签、项目名与可选在线状态。专用 Worker 使用 `DRAFTPILOT_DEVICES_JSON`。其他 Worker 不注入该配置。
- 默认 API 和专用 Worker 共用 `media` 卷。若配置了 `MEDIA_DIRECTORY`，同时叠加 `infra/compose.folder.yaml` 并提供 `MEDIA_KEY_FILE`，保证两端 `/srv/storage` 指向同一私有目录。保留现有其他覆盖文件。核对两端的 `MAX_MIX_OUTPUT_MB` 一致，默认 2048。
- `worker-draftpilot` 单独消费 `draftpilot_push`，并发为 1。若使用本地进程，在相同数据库、Redis 和存储配置下执行以下命令。不要把此队列加入 AI、混剪或渲染 Worker。

```sh
uv run --directory backend --locked celery -A app.workers.celery_app:celery_app worker -Q draftpilot_push --concurrency=1 --hostname='draftpilot@%h' --loglevel=INFO
```

## 设备协议与故障处理

手机侧须事先安装并核验兼容的 AScript 存草稿脚本。客户端可创建项目容器，但不会分发脚本。探活仅表示 Web IDE 可响应，不能证明脚本已安装、手机账号正确或存稿成功。

- 推送前复查权限、G3、计划版本、排期、私有键、文件大小、视频和文案 SHA-256。用受限内存流将私有文件复制到独立临时目录，预留至少一个成片大小的临时磁盘空间。通过 ffprobe 获取时长，按 64 KiB 分块计算摘要并发送带精确 Content-Length 的 multipart。
- 写入 `job.json`，字段为 `job_id`、`video_file`、`caption_b64`、`expected_duration`。初始化 `result.json` 为 pending，执行 stop 和一次 run。默认每 2 秒读取结果，最多等 240 秒，仅接受同一 `job_id`。时长单位为秒。
- 执行结果追加到不可变回执中。失败截图只允许来自设备项目目录，限制 10 MiB，检查 PNG 或 JPEG 文件头，写入对应项目的私有存储。截图缺失时仍保留失败回执。截图可能包含账号信息，按私有素材管理。
- 数据库部分唯一索引限制每槽位最多一条 running 作业，范围跨项目。队列消息只唤醒该槽位。Worker 在执行前及定时清理时检查过期租约，清理间隔 60 秒，运行租约 20 分钟，任务硬上限 18 分钟。超过 2 小时尚未启动的排队任务按未执行失败收口。Worker 停机时需先恢复服务再检查队列。

| 结果 | 交接状态 | 处理方式 |
| --- | --- | --- |
| 成功存入草稿箱 | `draft_saved` | 手机人工公开发布，再登记第二段回执 |
| 离线包已交付 | `exported` | 可在实际公开发布后登记第二段回执 |
| 上传失败、明确拒绝启动或脚本返回失败 | `failed` | 检查错误与截图，排障后人工发起新交接 |
| 启动结果不明、执行中断网、结果轮询超时或运行租约过期 | `needs_review` | 同设备暂停后续交接。核实脚本已停止，逐项检查草稿箱和公开作品，使用「人工核实」结案 |
| 人工核实未发且可重试 | `retry_allowed` | 确认不存在重复草稿风险后，人工发起新交接 |
| 已核实公开发布 | `confirmed_sent` | 保留原始设备回执和人工结论，可查看已登记的作品链接 |

未知结果不自动重推。结案会唤醒同设备后续已排队的任务。若实际只存了草稿，请先核实并处理该草稿，避免重复存稿。若消息投递结果不明确，先检查批次、Worker 和 Redis。不要通过直接改库或重放启动请求来恢复。

## API 速查

以下路径均以 `/api/v1/projects/{project_id}/publishing` 为前缀。写请求使用 UUID 格式的 `request_id`。重放相同请求返回原记录，同键不同参数返回 409。

| 操作 | 接口 |
| --- | --- |
| 设备及可选探活，单次探活超时 3 秒 | `GET /devices?probe=true` |
| 北京时间看板，天数 1–14，默认 7 | `GET /schedule?start=2026-12-14&days=7` |
| 手动提交已通过 G3 的计划，返回 202 | `POST /draftpilot/push`，传入 `device_key` 与有序的 `plan_ids` |
| 登记公开发布 | `POST /attempts/{id}/confirm-published`，可选无凭据 HTTPS 链接、最长 128 字符的视频 ID、最长 500 字符的备注 |
| 私有截图 | `GET /attempts/{id}/screenshot`，无可用截图时返回 404 |
| 既有人工核实 | `POST /attempts/{id}/resolve`，填写结论与核实依据 |

首页 `/overview` 的 `publishing.attempts` 使用当前状态计数。草稿确认公开发布后从 `draft_saved` 转入 `confirmed_sent`，保留原始回执。
