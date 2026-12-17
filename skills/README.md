# 工作台业务 Skill

每个一级子目录提供一项能力声明。查看 [Harness 接入约定](../backend/app/harness/README.md) 了解权限、扫描、上下文和运行边界。清单只描述能力，工作台仍通过原有业务服务运行。

| 名称 | 产线 | 能力槽 | 交接关口 |
| --- | --- | --- | --- |
| [video-analysis](video-analysis/SKILL.md) | `b` | `vision_analyst` | `G1` |
| [script-storyboard](script-storyboard/SKILL.md) | `b` | `creative_copy` | `G1` |
| [hypit-viral-clone](hypit-viral-clone/SKILL.md) | `b` | `fast_utility` | `G2` |
| [track-a-decode](track-a-decode/SKILL.md) | `a` | `vision_analyst` | `G1` |
| [title-rewrite](title-rewrite/SKILL.md) | `shared` | `creative_copy` | `G3` |
| [asset-tagging](asset-tagging/SKILL.md) | `shared` | `vision_analyst` | `none` |
| [audio-production](audio-production/SKILL.md) | `shared` | `creative_copy` | `none` |
| [ugc-image-text](ugc-image-text/SKILL.md) | `shared` | `creative_copy` | `G3` |
| [content-analytics](content-analytics/SKILL.md) | `shared` | `orchestrator` | `none` |

镜像构建与 Compose 冒烟都检查九个内置包。登录后可用 `GET /api/v1/harness/skills` 查看能力列表。新增能力的参考资料见 [编排原则](../docs/harness/orchestrator-principles.md) 和 [B 线预评估](../docs/harness/trend-validation-gate.md)。

## 声明契约

每包提供 `manifest.yaml`、提示文件和输入输出 JSON。可用同一文件中的两个片段。只有 `references` 可以省略，默认空列表。拒绝重复名称、重复字段、未知字段及类型转换。

| 字段 | 取值 |
| --- | --- |
| `name` | 全局唯一，匹配 `^[a-z0-9][a-z0-9_-]{1,63}$` |
| `version` | 三段数字，匹配 `^\d+\.\d+\.\d+$` |
| `description` | 4–500 字符的公开说明 |
| `track` | `a`、`b`、`shared` |
| `model_slot` | `orchestrator`、`vision_analyst`、`creative_copy`、`fast_utility` |
| `requires_gate` | `none`、`G1`、`G2`、`G3` |
| `input_schema`、`output_schema` | 包内 JSON 文件，可加 JSON Pointer。示例见 [A 线清单](track-a-decode/manifest.yaml) |
| `prompt_file` | 包内提示文件的相对路径 |
| `references` | 包内辅助文件相对路径的字符串列表 |

所有声明的路径都相对于本包目录，文件必须存在。禁止绝对路径、反斜杠、上级目录和越界软链接。指针可用 `~0` 表示波浪线、`~1` 表示斜杠。片段须指向对象或布尔型 JSON Schema。

角色和类目由各项目的 `pack_config.extensions` 定义。通用声明不内置行业词表或商品编号。新增包进入部署前先在独立目录运行只读校验，完成评审后再随镜像交付。
