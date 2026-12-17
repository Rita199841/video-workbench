# 阶段 2 · PR-6 插件接入与验收

基线为合并 #20 后的 `main`（`1152788`）。沿用 `0019_large_media` 的代理元数据和现有审计表，无新迁移。没有新增 Python 依赖或模型密钥。注册清单只描述能力，不会触发 Agent 循环、自动外发、扣费、平台发布或首页改版。

## 能力与边界

| Skill | 后端模块 | 合成数据验收 |
| --- | --- | --- |
| asset-tagging | `app.integrations.media_prep` | FFmpeg 识别四段硬切，过滤黑屏，输出代理、缩略图和联系表，按原片分辨率切段。Astra video_read、Gemini、OpenAI 兼容网关使用模拟传输 |
| audio-production | `app.integrations.audio_kit` | 三种程序化 BGM，定时语音槽位，侧链压低，混音与口播时长误差不超过 2 ms，清权清单 |
| ugc-image-text | `app.integrations.image_gen` | 模拟 DashScope、OpenAI 及本地 Mock，校验商业关系、AI 披露及项目禁词，生成 DraftPilot 四列 CSV 与 ZIP |
| content-analytics | `app.integrations.analytics` | UTF-8、GB18030 和 JSON 输入，缺失与 0 分开，按合格交付数计算净成本均摊，分母为 0 时保留未知 |

原有五项继续使用原入口。九项声明见 [Skill 目录](../../skills/README.md)。[编排原则](orchestrator-principles.md) 与 [趋势预评估](trend-validation-gate.md) 供后续设计使用。音频清单与图文预审仍需人工确认。测试未验证供应商线上可用性、实际报价或外部授权。

## 代理与费用

1. 编辑或管理员按[媒体目录说明](../media-folder.md)提交指定版本的代理任务。通过已有 `track_a_mix` 队列交给 `worker-mix`。队列和转码各有 20 分钟重试窗口。失败可以立即重新提交。重复投递与被新请求取代的任务不能覆盖新结果。
2. 真实 FFmpeg 将合成竖屏 1080×1920 素材转换为 720×1280。签名预览切换至代理，旧签名失效。断言原片摘要不变、下载内容相同，A 线渲染器接收原片。只读成员、跨项目访问、权限撤销、原片或代理损坏、写后校验失败和队列故障均有覆盖。
3. 插件将 `CostReport` 交给 `app.harness.plugin_billing.to_paid_usage`。调用方只可把返回值交给已获授权的付费任务。禁止直接将插件的 `amount_cents` 当人民币分入账。不要用模型生成的文案推算费用。
4. 合成测试中 37 美分转为 `amount_usd="0.37"`，通过 `paid._settlement` 在测试汇率 7.21 下向上取整得 267 人民币分。人民币实付和预估分别进入 `amount_cents`、`estimated_cents`。零费用可直接结算，缺失回执、明确待核及正数美元缺少汇率时保留预留并待核。通过原分析任务模拟回执核对项目费用汇总和余额。三种原有付费任务仍按显式注册表查找。

## 复验

先配置独立且以 `_test` 结尾的 PostgreSQL 测试库，迁移至最新版本，并安装 FFmpeg / FFprobe。外部包的 31 个原始测试函数都已迁入 `backend/tests/plugins`。插件和两个对接点共 58 个测试用例，另有注册表、鉴权与既有流程回归。以下命令在仓库根目录运行。

```sh
uv run --directory backend --locked pytest tests/plugins tests/test_media_proxy.py tests/test_plugin_billing.py tests/test_skill_registry.py
uv run --directory backend --locked ruff check .
uv run --directory backend --locked python -m app.export_openapi --check
uv run --directory backend --locked alembic check
uv run --directory backend --locked pytest
M1_TEST_POSTGRES=1 uv run --directory backend --locked pytest
pnpm --dir apps/web typecheck
pnpm --dir apps/web build
docker compose -f infra/compose.yaml up -d --build --wait --wait-timeout 120
docker compose -f infra/compose.yaml exec -T api python -m app.smoke --web-url http://web:3000
```

镜像以运行用户检查 `/srv/skills` 中全部内置清单和 schema 指针。Compose 冒烟再次打印注册名，并验证默认队列与混剪队列往返。接口测试模拟消息投递，实际执行 Celery 任务函数、FFmpeg、私有存储和签名读取。本地 SQLite 通过 620 项，跳过 1 项仅适用于 PostgreSQL 的迁移测试。PostgreSQL 通过 621 项。两套数据库各通过 20 项子测试。Ruff、OpenAPI 一致性、Alembic 检查与离线升级 SQL、前端 8 项测试、类型检查、生产构建和 Compose 配置校验通过。实际容器冒烟与对应提交的 CI 链接见 PR 验收记录。
