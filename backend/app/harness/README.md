# Harness

按 MVP 为业务步骤提供 Skill 注册、上下文装配、执行、人工暂停与恢复接口。
实现时复用任务、权限、预算和审核服务，并记录输入与 Skill 版本。
[视频拆解](../../../skills/video-analysis/SKILL.md) 由 `video_analysis.py` 调度，`analysis_schema.py` 校验报告与人工确认稿。
该流程使用固定入口。通用 Skill 注册与跨步骤调度仍待接入。
