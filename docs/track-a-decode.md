# A 线归因拆解与库存预检

对应 [MVP 第 13 节](MVP.md)和[协作规范第 8 节](workbench-integration.md)。首期复用项目和既有素材版本，不引入商品库。预检只检查分类和时长。通过后仍需人工核对素材、替代方案、原声和使用范围。

## 来源与边界

从本地交付包 v0.4 移植 `pipeline/tools/viral_decode.py`、`build_tables.py` 及离线测试。交付清单标注 `feature/viral-decode@8c1b902ced7c20c516c165fd483614a5181554f2`。来源按随包 Git 文件校验表复核。已移除个人目录和默认业务素材路径，保留六份合成样例。后续更新分别比对上游规则和工作台验收用例。

- `request` 根据已有句界、音频转写、分类表和可选库存索引生成分析请求。人或分析工具另行给出归因判断，效果假设不能作为实测表现。
- `build` 以句界重建口播和时间轴，校验来源、时长、段序和证据，写出草稿、三张表、库存预检和可读报告。有创意卡时另存一行。输出必须使用新位置。CLI 只供可信的本地工作区使用。
- 在线入口复用 `adapter.preflight`，传入人工核对的口播段、参考版本和已过滤的库存时长。每段一个画面，至少需要段长的 75%，向上取整至毫秒。CTA 可按 STP、BBY、SET、SCN 顺序提出替代。替代原因必须展示。
- 命令行建表要求有效库存文件。工作台若确认可用素材为零，直接保留缺料结果。两种入口都不下载、不调模型、不触发渲染、发布或扣费。

## 从仓库根目录离线复验

```bash
uv run --directory backend --locked pytest tests/test_track_a_decode.py tests/test_track_a_adapter.py
DEMO="$PWD/backend/tests/fixtures/track_a"
OUT="$(mktemp -d)"
TOOL="$PWD/backend/app/integrations/track_a/viral_decode.py"
uv run --directory backend --locked python -B "$TOOL" request \
  --src "$DEMO" --source-id demo --duration 4 --category-map "$DEMO/category_map.csv" \
  --asset-index "$DEMO/asset_index.csv" --out "$OUT/request.json"
uv run --directory backend --locked python -B "$TOOL" build \
  --src "$DEMO" --source-id demo --duration 4 --category-map "$DEMO/category_map.csv" \
  --asset-index "$DEMO/asset_index.csv" --input "$DEMO/viral_segments.json" --out "$OUT/trial"
```

| build 返回码 | 合成验收条件 | 后续处理 |
| --- | --- | --- |
| 0 | 两段均有足够的同类或可替代素材 | 进入 G1，展示替代依据 |
| 3 | 将第一段 SCN 素材时长改成 0.1 秒 | 保存归因及缺口，暂停 A 线，可补料或另选 B 线 |
| 2 | 来源不符、句界异常或输入损坏 | 不生成有效结果，保留原记录 |

合成样例只验证工具协议。示例媒体名仅为占位，授权标记不构成实际入库许可。

## 工作台操作

按 [M1 首批接口联调](m1-integration.md) 配置独立开发库并启动 API 和前端。前端须设置 `VIDEO_TOOLS_API_ORIGIN` 并登录。内存示例模式没有持久化的预检入口。沿用已有项目和示例商品，不需要建立商品库。

1. 进入「爆款复刻」，在「参考视频」里选择与来源链接匹配的参考 MP4，打开「归因拆解与分流」。只有链接时先补齐文件。
2. 管理员或项目编辑填写 1 至 60 段口播。首段起点为 0 毫秒，其余起点递增，末段自动延伸至片尾。可从当前播放位置添加段落。逐段核对原文、画面、角色、分类、手法、依据和效果假设。已有完整且连续的人工标注可预填观察与假设，口播仍由人核对。
3. 从本项目的自有或可编辑授权素材中选择至多 100 个版本，填写与段落相应的分类编码。可留空查看缺口。服务端从已登记的版本获取时长，排除跨项目、参考片和内容重复的候选。预检逐段判断，尚未分配或预留具体镜头。
4. 点击「保存拆解并预检」，回看各段、缺口和替代依据。已保存记录对项目成员可见。重新打开同一参考可恢复最近结果。修改后重新预检会保留旧版本，只有最新版本可以选线。

| 选择 | 条件 | 下一步 |
| --- | --- | --- |
| A · 本地素材混剪 | 全部段落预检通过 | 保存选线，停在 G1 待人工确认配片、替代镜头与原声。此步不会出片。 |
| B · 爆款视频复刻 | 拆解已保存，允许存在缺料 | 确认选线后打开现有智能拆解页，对照归因逐段回看。仍须单独发起分析、核对并锁定报告。 |

## 接口与版本

在仓库根目录运行 `uv run --directory backend --locked alembic upgrade head`。迁移 `0009_track_a` 新建 `track_a_runs`。仅空表可降回 `0008_render_review`，有记录时迁移会拒绝删表。未增加环境变量。

- `GET /api/v1/research-items/{item_id}/track-a` 返回最新预检，无数据时返回 `null`。
- 同路径 `POST` 提交参考版本、请求编号、上一预检 ID（首次为 `null`）、口播归因和选定库存。快照包含工具版本、输入摘要、素材摘要、分类和逐段结果。相同操作者对最新请求的相同重试返回原记录。
- `POST /api/v1/research-items/{item_id}/track-a/{run_id}/route` 记录一次选线，写入审计。已选择同一产线时重试返回原结果。旧版本、冲突选线或分流前发现素材摘要变化返回 409。选线不会预扣预算或启动下游任务。

## 首轮合成验收记录

命令行用上方 4 秒样例，工作台用 FFmpeg 生成的不同颜色的 1 秒 MP4。分别验证工具返回码和工作台处理方式。

| 情况 | 命令行输入与实测结果 | 工作台输入与实测结果 |
| --- | --- | --- |
| 齐料 | 原始样例 SCN、CTA 各 3 秒，返回 0 | 1 秒 SCN 口播配 1 秒同类素材，需要 750 毫秒，预检通过并可选 A |
| 缺料 | SCN 改为 0.1 秒，CTA 保留 3 秒，返回 3 | 清空候选后保留归因，A 按钮禁用，强制请求 A 返回 409，可选 B |
| 证据错误 | 将来源 ID 改为 `other`，返回 2 | 错误参考版本返回 409，段落越界或口播缺失返回 422，均不创建预检 |

浏览器联调覆盖补料、选 A、重新登录恢复、放弃编辑、重检后转 B 与查看归因。执行以下命令可复验接口和数据库行为。测试仅使用合成素材。

```bash
uv run --directory backend --locked pytest tests/test_track_a_flow.py
uv run --directory backend --locked python -m app.export_openapi --check
```
