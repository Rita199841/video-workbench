# V1.1-B 桌面排期与 DraftPilot 验收记录

2026-12-19 · 本地分支 `feat/v11b-publish-schedule-draftpilot` · 基线 `main` 的 `95f7303c4789c8182a79c5f6f3280f7f4a340eee`

**本地验收通过，等待复核。** 本轮仅验证合成素材和回环 HTTP 模拟服务。没有连接真实手机、登录外部平台、公开发布、调用付费模型或运行 GitHub Actions。未进行移动端适配。实际设备的脚本、系统权限、网络和账号行为尚未经真机验证。

## 最终检查

| 项目 | 结果 |
| --- | --- |
| SQLite 全量 | 718 项通过，5 项 PostgreSQL 专用测试跳过，20 个子测试通过 |
| PostgreSQL 全量 | 723 项通过，20 个子测试通过 |
| Ruff 和 OpenAPI | `ruff check .`、`python -m app.export_openapi --check` 均通过 |
| 契约兼容性 | 对比基线，原 81 条路径中的 98 个操作定义全部一致。新增 5 个操作，合计 86 条路径、103 个操作。原模型保留，Item 追加交接元数据，State 保留旧枚举并追加 3 个状态 |
| Web | 35 项单测通过，TypeScript 检查和 Next.js 生产构建通过，构建路由含 `/publish` |
| Compose | 默认、单独叠加 DraftPilot 及分析、目录挂载、渲染、DraftPilot 组合的配置均解析成功。专用 Worker 独占设备执行配置，API 只有探活配置。未启动整套容器 |
| Chrome | 使用最终 standalone 构建，暗黑、白色各 14 个场景，均为 1440 × 984。每轮 console.error、warning、Hydration 警告均为 0。28 张截图已逐张校验尺寸，无页面级横向溢出 |

## 重点回归

- **迁移与兼容**　PostgreSQL 实测 `0022_daily_automation → 0023_draftpilot_schedule → 0022_daily_automation → 0023_draftpilot_schedule`。含手机作业的数据库拒绝降级。另用 PostgreSQL 临时表分别验证仅有三种新增状态中的任一种、仅有人工回执字段、仅有作业记录时均拒绝降级。SQLite batch 保留旧导出行，默认通道为 `offline_zip`，新增状态受降级保护。
- **门禁与权限**　未通过 G3、未知槽位、客户端附加设备地址、重复交接、成片篡改均被拦截。成员可查看设备和批次，跨项目不可获取截图，写请求被拒绝。已交接版本仍使用冻结快照。旧 ZIP 导出、过期后重下、字节一致性及下载权限回归通过。
- **设备协议**　33 MiB 稀疏文件通过 528 个 64 KiB 数据块发送。测试禁用整文件读取并核对 multipart 长度。模拟服务校验收到的视频 SHA-256、文案、时长和 job_id。校验回环与局域网准入、公网及元数据地址拒绝、重定向拒绝、截图越界与大小和魔数限制。没有执行 2 GiB 真实设备吞吐压测。
- **串行与异常**　两条并发数据库会话争抢同一槽位只有一条取得执行权，数据库唯一索引阻止第二条 running 作业。明确上传失败和脚本拒绝启动按失败处理。启动时网关超时、执行中断网、轮询超时或孤儿租约均进入人工核实。后续作业暂停，结案后只允许推进尚未执行的行。
- **双段回执**　首段保留作业号、槽位、时长和错误信息。已存草稿和已导出两类交接均可追加公开发布回执。重复请求返回原记录，同键不同参数被拒绝。不接受非 HTTPS、含凭据或脚本链接。人工确认后仍可追溯首段结果。
- **排期**　覆盖北京时间、7 和 14 天切换、跨午夜冲突、项目配额缺口、候选带入、已排成片退出待排队列。活动任务每 3 秒轮询，空闲和页面隐藏时停止的逻辑通过前端单测。

## 桌面实测

本机启动真实 FastAPI、独立 SQLite 合成项目、Redis、单并发 Celery Worker 和回环 AScript HTTP 模拟服务。Worker 运行正式任务与 HTTP 客户端，仅在验收进程里将轮询超时缩短到 2 秒、轮询间隔缩短到 0.15 秒。部署默认值分别为 240 秒和 2 秒。

两个主题均从首页进入发布中心，初始 6 条排期、2 条冲突、10 个配额空档和 3 条待排成片。用待排成片新建计划，逐项完成 G3 后勾选同一账号的 3 条计划。每轮模拟服务只收到 **3 次** run，各作业一次。第一条存入草稿，第二条返回失败和模拟错误图，第三条持续 pending 后进入需核实。首条在桌面登记演示作品链接、ID 和备注，首页显示已存草稿 0、已发布 1、需核实 1。第三条保持待核，没有自动重试。

另从标题库选择已过审成片，经带 `candidateId` 的链接核实预选标题正确带入。切换只读成员复核看板、交接、截图和写操作隐藏。截图里的发布状态仅表示模拟场景下的人工登记。

### 仓库外截图索引

随本机交付提供 `v11b-publish-schedule-draftpilot/index.html`，支持双主题并排浏览。下列每个文件名分别加 `dark-` 和 `light-` 前缀。原图和浏览器运行记录不进入 Git。

| 文件名 | 画面 | 复核要点 |
| --- | --- | --- |
| `home.png` | 项目首页 | 发布中心卡片和当前状态计数 |
| `board.png` | 周排期看板 | 配额空档、同账号冲突、右侧待排期队列 |
| `plan.png` | 创建计划 | 从待排成片带入文案和标签 |
| `g3.png` | G3 确认 | 预览成片并逐项完成六项核对 |
| `push.png` | 确认提交 | 选择设备与本次交接的三条计划 |
| `receipts.png` | 存稿回执 | 同批成功、明确失败、结果未知 |
| `error.png` | 失败截图 | 通过鉴权加载本机模拟服务返回的诊断图 |
| `confirm.png` | 确认已发 | 填写演示链接、作品 ID 和备注 |
| `published.png` | 双段回执 | 存稿结果与人工公开发布记录同时保留 |
| `unknown.png` | 人工核实 | 检查草稿和公开作品后才能结案 |
| `board-after.png` | 交接后看板 | 卡片显示当前交接状态 |
| `title-link.png` | 标题库跳转 | 候选标题带入建计划弹窗 |
| `member.png` | 只读看板 | 可读排期，无计划写操作 |
| `member-receipts.png` | 只读批次 | 可看报错截图，无推送、导出或确认入口 |

## 回归入口

在独立开发库中按[运维说明](publish-schedule-draftpilot.md)准备环境。PostgreSQL 测试仅使用隔离的测试库。测试不需要设备地址或外部账号。

```sh
uv run --directory backend --locked pytest -q -rs
M1_TEST_POSTGRES=1 uv run --directory backend --locked pytest -q
uv run --directory backend --locked ruff check .
uv run --directory backend --locked python -m app.export_openapi --check
pnpm --dir apps/web test
pnpm --dir apps/web typecheck
pnpm --dir apps/web build
docker compose -f infra/compose.yaml config --quiet
docker compose -f infra/compose.yaml -f infra/compose.draftpilot.yaml config --quiet
```
