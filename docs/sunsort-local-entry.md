# SUNSORT 本机演示免登录

仅适用于单人 macOS 演示实例。默认启动方式和 Compose 都保留账号密码登录。开启后，当前 macOS 用户的浏览器可以进入管理员视角并切换到只读视角。能使用这个系统账号的人或程序也可能取得演示权限。使用独立演示库，避免共享系统账号，离开时锁屏。

## 启用

1. 准备本机原生开发环境和独立 PostgreSQL 库。演示专用库固定为 127.0.0.1:55433 上的 sunsort，按现有部署配置设置 POSTGRES_USER、POSTGRES_PASSWORD、Redis、私有存储与签名文件。API、迁移和后台任务使用相同的演示环境。确认没有连接正式业务库。
2. 在 backend 目录执行以下命令。已存在的账号无需重建。通过正常项目成员管理授予 demo_viewer 只读权限，由 demo_admin 管理演示项目。视角切换不会修改项目权限。

   ```sh
   export POSTGRES_HOST=127.0.0.1 POSTGRES_PORT=55433 POSTGRES_DB=sunsort
   export WEB_ORIGIN=http://127.0.0.1:3010
   uv sync --locked
   uv run --locked alembic upgrade head
   uv run --locked python -m app.auth demo_admin
   uv run --locked python -m app.auth demo_viewer
   ```

3. 在仓库根目录的 `.run/secrets/accounts.json` 保存 JSON 对象。键为 `demo_admin` 和 `demo_viewer`，值为各自在本机设置的演示口令。可通过 API 进程的 SUNSORT_ACCOUNTS_FILE 指定其他本机绝对路径。文件应由当前用户拥有，权限 600，不能是符号链接或放到素材目录内。禁止提交此文件。
4. 在同一 backend 终端启动专用入口。启用开关必须显式传给进程。若使用 Swanyo 密钥文件，需额外设置 `SUNSORT_SWANYO_ENTRY=1`。不接受内联密钥或手机设备配置。模型报价、预算、授权、审核和账本沿用原有流程。

   ```sh
   SUNSORT_LOCAL_ENTRY=1 uv run --locked python -m app.local_demo
   ```

5. 另开终端，从仓库根目录启动前端。已构建的 standalone 也可在启动 Node 进程时提供同样的三个环境变量，固定监听 127.0.0.1:3010。

   ```sh
   pnpm --dir apps/web install --frozen-lockfile
   SUNSORT_LOCAL_ENTRY=1 API_BASE_URL=http://127.0.0.1:8010 \
     VIDEO_TOOLS_API_ORIGIN=http://127.0.0.1:8010 \
     pnpm --dir apps/web dev --hostname 127.0.0.1 --port 3010
   ```

6. 访问 [本机工作台](http://127.0.0.1:3010/?cover=0)，从侧栏底部切换视角，刷新后同一标签页保留选择。只有视角偏好进入 sessionStorage，令牌留在内存。切换时先注销当前会话，再申请新会话。

## 校验与关闭

仅专用进程注册 POST /api/v1/demo/enter，使用标准登录、停用与会话校验。入口限制浏览器来源、主机、请求格式和实际回环连接，通过 macOS 自带 lsof 检查浏览器端套接字的用户归属。代理、非本机来源、无法确认归属或配置不符合要求时拒绝。不要使用转发、隧道或公网监听。

停止这两个演示进程，去掉免登录环境变量。切换到普通登录、手机推送或其他使用场景前，在同一演示库清理演示会话，再按原有方式启动 `app.main:app` 和 Web。

```sh
uv run --locked python -m app.auth demo_admin --revoke-sessions
uv run --locked python -m app.auth demo_viewer --revoke-sessions
```

常规 API 不加载本模块，公开 OpenAPI 和数据库结构均无变化。
