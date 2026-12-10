# 团队协作

## 分支、提交与评审

1. 从最新的 `main` 新建短期分支。示例 `feature/project-brief`、`fix/worker-timeout`、`docs/review-standards`。
2. 使用自己的 GitHub 账号和本机 Git 署名。提交前检查 `git diff --cached`，每次提交说明一个完整变更。依赖变更同时更新锁文件。
3. 向 `main` 提交 PR，填写变更范围、对应 MVP 或任务、验证证据、迁移和配置影响。
4. 合并前确认 `Web checks`、`Backend checks`、`Compose smoke` 的结果并完成约定评审。团队确定可用评审人后配置实际审批数。
5. 首次初始化可以直接提交 `main`。此后通过 PR 合并。权限可用时要求 PR 和三个 CI 检查，并维持禁止强推和删除受保护分支的默认行为。

## 邀请成员与设置规则

有管理员权限的成员打开 **Settings → Collaborators → Add people**，输入已确认的账号，按角色授予最小权限。成员接受后 clone 仓库，再按 [README](README.md) 启动。组织仓库可优先用团队授权。

首次 Actions 运行产生检查名称后，管理员在 **Settings → Rules → Rulesets** 或 **Settings → Branches** 为 `main` 配置 PR 和所需状态检查。评审人数按已接受邀请且具备写权限的成员设定。私有仓库分支保护能力取决于套餐与权限。无可用保护规则时，成员仍按本指南通过 PR 和 CI 评审。参见 [GitHub 分支保护文档](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-protected-branches/about-protected-branches)。
