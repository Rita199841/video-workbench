# V1.2 本机演示指南

可选的 macOS 单人体验见 [SUNSORT 本机免登录](sunsort-local-entry.md)。以下 Compose 流程继续使用常规账号登录。

目标是在 1440 × 984 桌面上演示查询、记忆复核和 B 线建单，停在 G1。以下命令从 V1.2 独立工作树根目录运行。默认演示仅使用本地规则、合成项目与示例链接，费用为零。会话和记忆对同项目成员可见。

## 提前准备一次

准备 Docker Compose 和可用的本机端口 3000、8000、55432、56379。在可以拉取镜像时执行以下命令。演示项目名固定为 `vw-v12-demo`，用独立命名卷保存数据。保持原工作树和业务库不动。若端口冲突，先协调演示端口，不要停止其他项目的服务。

```sh
docker compose --env-file /dev/null -p vw-v12-demo -f infra/compose.yaml up -d --build --wait
docker compose --env-file /dev/null -p vw-v12-demo -f infra/compose.yaml exec api alembic current
docker compose --env-file /dev/null -p vw-v12-demo -f infra/compose.yaml exec api python -m app.auth demo_editor
```

确认数据库版本为 `0024_agent_chat_memory`。创建账号时按提示输入两次演示专用密码，至少 12 个字符。已有账号可跳过创建命令。首次启动请使用干净的终端环境，清除已导出的业务库、远程服务和模型配置。默认 Compose 无需分析覆盖文件。

1. 打开[本机工作台](http://127.0.0.1:3000)，登录并新建一个虚构项目。项目创建者拥有管理权限。
2. 在「爆款参考池」选择「爆款收集池」，登记 `https://example.org/local-demo`，点击「保存参考链接」。只登记链接即可演示趋势预评估，无需抓取外部视频。重复链接沿用原入口，如已作为手动链接登记，请替换示例路径。
3. 预先打开一次首页，确认状态在线。结束预演可用下方停止命令保留账号和项目。演示当天若要展示全新的记忆提议，可另建一个演示项目，避免重复记忆被跳过。

## 演示当天一键启动

先启动本机 Docker 引擎。已准备好演示镜像和数据时，在独立工作树根目录运行这一行。最后的 `open` 适用于 macOS。

```sh
docker compose --env-file /dev/null -p vw-v12-demo -f infra/compose.yaml up -d --no-build --pull never --wait && open http://127.0.0.1:3000
```

| 演示 | 操作 | 预期 |
| --- | --- | --- |
| 项目全景 | 点击「主 Agent 编排台」，选择「本地规则大脑」，发送「查看项目全景与排期空档」 | 展开「已调用工具」，核对当前项目的预算、库存与未来 7 天排期 |
| 对话提议 | 发送「记住：以后所有短视频前 3 秒必须出现产品近景特写」 | 点击「采纳为长期记忆」，在右栏置顶。生效记忆增加 1 条 |
| 外部记忆 | 按下节示例导入 3 条 JSON | 导入后先核对待采纳提议，再全部采纳。确认待采纳区没有无关条目 |
| 跨会话 | 新建会话，展开「已载入」，发送「查看记忆」 | 全新演示项目中显示 4 条生效记忆，置顶优先 |
| 建单 | 发送「用爆款池最新视频创建一条 B 线复刻任务」 | 先核对草案中的参考编号。点击「确认创建编排单」后右栏切到 L2，任务停在 G1 |
| 人工交接 | 打开运行控制台查看趋势证据卡，再切到每日自动化 | 可查看证据和每日规则。演示到此停止，不批准付费或发布 |

输入框用 Enter 发送，Shift + Enter 换行。若出现 INPUT，请核查参考来源和项目。B 线使用参考条目，A 线可附带可剪辑素材。若要演示只读视角，用同一 CLI 新建第二个账号，在项目中添加为 member，再用该账号登录。

## 导入外部记忆

在右栏点击「批量导入」。先从外部助手导出经授权、已脱敏的要点。不要导入对话凭证、私人笔记、客户资料或原始聊天记录。可粘贴文本，也可在对应模式选择 UTF-8 文件。控制字符、疑似密钥、未知字段或非法分类会使请求被拒绝。

**JSON 模式**适合保留分类。单次最多 50 条，标题 1 至 120 字，正文 1 至 2000 字。可选 `pinned` 为布尔值。分类为 `preference`、`avoid`、`audience`、`workflow` 或 `retro`。

```json
[
  {"category":"preference","title":"旁白节奏","content":"旁白用短句，保留自然停顿。"},
  {"category":"avoid","title":"画面避坑","content":"避免连续快速闪切。"},
  {"category":"workflow","title":"交接顺序","content":"交接前复核字幕与封面。"}
]
```

**Markdown 模式**适合文字导出的要点。单次最多 32 KiB、50 条，默认按偏好导入。可在右栏编辑分类。

```markdown
## 环境声
保留自然环境声。

- 拍摄前清理背景
- 收音前复核底噪
```

同项目下标题或正文相同会跳过，已归档记录也参与去重。导入和对话提议只进待采纳区，置顶也不会绕过复核。可以逐条编辑、采纳或忽略，也可一次处理最多 50 条。确认时若提示内容已修改，重新核对后再提交。已生效记录要先归档才能删除。L3 每轮最多载入 12 条，按置顶、更新时间排序。

## Swanyo 可选配置与断网处理

本地默认不需要模型凭据。启用 Swanyo 需服务端配置，项目的 `governance.model_slots.orchestrator` 只选择服务端别名。保持 `rules` 即可独立演示对话。若要在运行控制台也使用 Swanyo 规划建议，需另选 `swanyo`，并保留 G1、BUDGET 等人工审批。

| 服务端变量 | 作用 |
| --- | --- |
| `SWANYO_ORCHESTRATOR_MODEL` | 填服务端已获准使用的 `gpt-*` 模型名 |
| `SWANYO_ORCHESTRATOR_RESERVE_CENTS` | 单次预留人民币分，必须为正整数，未设置或为 0 时关闭 |
| `ANALYSIS_KEY_FILE` | Compose 分析覆盖文件读取的私有密钥文件绝对路径，只读挂入 API、worker-ai。原生服务可使用 `SWANYO_API_KEY_FILE` |
| `CREATIVE_USD_CNY_RATE` | 可选的美元兑人民币核算汇率。美元回执按汇率向上取整至分并标为折算预估 |

在另行获准接入时，在服务端环境注入上述变量，使用 `-f infra/compose.yaml -f infra/compose.analysis.yaml` 组合重新创建 API 与 worker-ai。不要把密钥、地址、报价写入项目、浏览器或仓库。实际使用时，切换 Swanyo 会显示预留确认。默认一次请求，可选最多两轮补查，每次独立预留与记账。授权会外发精简项目上下文，包括最近对话、生效记忆及相关只读结果。

未配置、余额不足、断网或回执异常时，切回本地规则大脑继续查询。已发出的请求先检查「费用台账」的 planner 明细，再决定是否重试。没有人民币实付回执时可能按折算或授权金额预估，缺少有效用量和费用回执时进入待核。离线启动要求已缓存镜像，仍需本机数据库和 API 在线。可在[健康检查](http://127.0.0.1:8000/api/v1/health)及以下命令确认状态。

```sh
docker compose --env-file /dev/null -p vw-v12-demo -f infra/compose.yaml ps
docker compose --env-file /dev/null -p vw-v12-demo -f infra/compose.yaml logs --tail 40 migrate api web
```

演示结束后执行 `docker compose --env-file /dev/null -p vw-v12-demo -f infra/compose.yaml stop`，保留演示命名卷。含会话、消息、记忆或独立对话账单的数据会触发降级保护，回退前先做完整备份。
