# Harness

按 MVP 为业务步骤提供 Skill 注册、上下文装配、执行、人工暂停与恢复接口。
实现时复用任务、权限、预算和审核服务，并记录输入与 Skill 版本。
[视频拆解](../../../skills/video-analysis/SKILL.md) 由 `video_analysis.py` 调度，`analysis_schema.py` 校验报告与人工确认稿。
[原创分镜](../../../skills/script-storyboard/SKILL.md) 由 `storyboard.py` 读取锁定拆解，`story_schema.py` 校验授权素材、逐镜内容和版本。

[标题创意改写](../../../docs/title-library.md#ai-创意改写) 由 `title_rewrite.py` 装配获授权的文本上下文，沿用成片选版、事实校验和人工留版。
三项任务通过 `paid.py` 共享项目互斥、外发前检查、单次执行、费用记录与超时恢复。
[静音审核片](../../../docs/hypit-render.md) 由 `renders.py` 校验锁稿与授权，专用 Worker 通过 `integrations/hypit.py` 编译和渲染，按成片版本归档。
目前使用固定入口。通用 Skill 注册与跨步骤调度仍待接入。
