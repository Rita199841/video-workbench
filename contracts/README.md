# API 契约

`openapi.json` 来源于 FastAPI。修改接口后，在仓库根目录执行：

```sh
uv run --directory backend --locked python -m app.export_openapi
uv run --directory backend --locked python -m app.export_openapi --check
```
