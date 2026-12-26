# pstack 上游更新

[运行记录与手动检查](https://github.com/Xan-WH1Te/pstack/actions/workflows/pstack-sync.yml) · [待审 PR](https://github.com/Xan-WH1Te/pstack/pulls?q=is%3Apr+is%3Aopen+base%3Acodex-quality) · [Codex 安装说明](https://github.com/Xan-WH1Te/pstack/tree/codex-quality/pstack/codex)

GitHub Actions 每天 01:23 UTC（香港时间 09:23）检查 `cursor/plugins:main`。工作流保存在默认分支 `main`，更新 PR 指向本仓库的 `codex-quality`。日常检查无需本机在线，也无需模型密钥。GitHub 可能延迟计划任务。公开仓库若连续 60 天没有活动，请检查工作流是否需要重新启用。

## 收到 PR 后

1. 打开 PR 的 Files changed 和检查日志。着重检查技能指令、脚本及其权限变化。离线测试覆盖 Codex 安装、角色设置、备份和回滚，不能验证模型输出。
2. 仅在检查通过且人工确认后合并到 `codex-quality`。如有额外的 GitHub CI 等待批准，请先审查相关脚本。机器人不批准、不合并、不安装到个人电脑。
3. 合并后按需拉取 `codex-quality` 并按安装说明更新本机。不要用覆盖式同步重置 `main`，以免移除定时工作流。

## 同步边界

- 只对比 `pstack/` 和配套的 `harness/pstack/`。起点为首次适配的上游提交 `21fd23b`，后续从已合并的 `.github/pstack-upstream` 读取起点。三方应用增量，保留本地改动。不同步上游工作流。
- 同一轮未合并的 PR 复用同一机器人分支。无变化不提交。手动关闭的同一版本不会反复打开。不要手改机器人分支，脚本发现陌生提交会停止。
- 上游碰到 `pstack/codex/`、出现不支持的链接或内容冲突时，只生成包含诊断的草稿，不推进同步位置。请勿合并诊断文件。可先在目标分支手动解决差异，再重新检查。
- 适配测试失败或超时时，待审更新保留为草稿。后续正常检查通过后可恢复为可审阅状态。若同步工具本身异常或鉴权失败，查看 Actions 的失败日志。

## 手动运行

在 Actions 选择 **pstack upstream PR → Run workflow**，分支选 `main`。保留测试选项未勾选即可立即检查。勾选 `smoke` 会创建一条标有 TEST 的临时 PR，演练去重、转草稿和恢复，最后关闭该 PR 并清理临时分支。请勿合并测试 PR。

仓库应允许 Actions 创建 PR。GitHub 将创建和批准权限放在同一开关内，工作流只使用创建和维护 PR 所需操作。默认令牌权限保留为只读，发布步骤使用仓库自带的短期令牌。
