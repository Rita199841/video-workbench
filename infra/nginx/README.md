# Nginx

`workbench.conf` 预留试点环境的同源代理。接入时将配置挂载至
`/etc/nginx/conf.d/default.conf`，代理与 `web`、`api` 使用同一容器网络。
试点上线前配置正式域名、HTTPS、上传限制和代理超时。开发 Compose 通过本机端口访问。
