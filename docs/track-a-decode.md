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
