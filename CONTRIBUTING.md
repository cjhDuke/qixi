# 参与棋习开发

欢迎通过 Issue、Pull Request（PR）和同伴评审参与课程学习与演示项目。开始前请阅读 [GitHub 协作设置](docs/github-setup.md) 和 [路线图](docs/roadmap.md)。仓库建议名为 `qixi`。仓库所有者尚未确定，以下命令中的所有者、Issue 编号和个人信息均须替换为真实值。

## 协作原则

- `main` 是唯一长期分支，保持可构建、可运行。没有长期存在的 `dev` 分支。
- 每项工作先关联 Issue，再从最新 `origin/main` 建立一个短期分支。完成后通过 PR 合并回 `main`。
- 分支使用小写英文和短描述：`feat/42-save-game`、`fix/57-review-selection`、`refactor/61-rules-api`、`docs/68-setup-guide`、`test/72-web-review`、`chore/75-ci-workflow`、`experiment/80-search-window`。前缀只能是 `feat`、`fix`、`refactor`、`docs`、`test`、`chore` 或 `experiment`，后接关联 Issue 编号和简短主题。实验同样需要 Issue、评审和检查。若结果要保留，走 PR。若放弃，说明原因后关闭 Issue 并删除分支。
- 一次 PR 聚焦一个 Issue 和一件可评审的工作。开始实现前，在 Issue 留言认领。若已有同学认领或正在修改相同模块，先留言协调文件范围和接口，避免并行覆盖。
- 讨论行为和方案用 Issue。提交代码与文档用 PR。新功能、缺陷、文档、重构、测试、阻塞状态和优先级使用仓库标签，详见 [设置指南](docs/github-setup.md)。

## 完整 GitHub Flow

以下命令适用于 Windows PowerShell。先安装 Git for Windows 和 GitHub CLI，再运行 `gh auth login` 登录 GitHub。将示例变量替换为真实值。克隆时将 `你的所有者` 换成个人用户名或组织名。若仓库是私有的，先确认已有访问权限。

### 1. 克隆与同步

```powershell
$OWNER = "你的所有者"
$REPO = "qixi"
git clone "https://github.com/$OWNER/$REPO.git"
Set-Location $REPO
git switch main
git pull --ff-only origin main
git status --short
```

`git status --short` 应显示为空。若有自己未提交的改动，先保存到自己的分支或提交，不要用重置命令清除。

### 2. 认领 Issue 并创建短期分支

在 GitHub Issue 下留言认领，记录 Issue 编号。以下 `42` 和主题仅为示例，应换成真实 Issue 及简短主题：

```powershell
$ISSUE = 42
git switch main
git pull --ff-only origin main
git switch -c "feat/$ISSUE-save-game"
```

每次开始一个新任务都从最新 `main` 创建新分支，不要把上一个功能分支长期当作基础分支。

### 3. 实现、检查与提交

按[开发指南](docs/development.md)准备环境，再按改动范围运行检查。

```powershell
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -v
```

离线包内的 Python 也可用：

```powershell
.\runtime\python.exe -B -m unittest discover -s tests -v
```

若改动界面组件源 `app/ui/components.jsx`，在 Windows 上运行依赖安装和构建：

```powershell
npm.cmd --prefix app/ui ci
npm.cmd --prefix app/ui run build
```

仓库已配置 Windows CI（检查名 `Windows checks`），首次实际运行待推送触发。以上是本地检查。不要在 PR 中宣称 CI 已运行，除非检查页面确实显示结果。若测试无法运行，记录命令、环境和完整错误摘要，并在 PR 中说明。

先检查改动，再按 Conventional Commits 格式提交：

```powershell
git status --short
git diff --check
git diff
# 将示例文件换成本次实际改动的文件。
git add -- app/desk.py
git commit -m "feat(game): save active game"
```

提交类型使用 `feat`、`fix`、`docs`、`refactor`、`test`、`chore`、`perf`、`style`、`ci` 或 `build`，格式为 `type(scope): description`。scope 指定改动所在模块，例如 `game`、`review`、`rules`、`ui`、`docs` 或 `ci`。description 用简洁动词短语写清改动。

- `feat(game): save active game`
- `fix(review): select the first key move`
- `docs(setup): explain offline startup`
- `refactor(rules): share board size checks`
- `test(web): cover modal owner cleanup`
- `chore(models): update checkpoint manifest`
- `perf(search): limit candidate positions`
- `style(ui): align training cards`
- `ci(windows): run unit tests`
- `build(ui): bundle glass controls`

提交只包含本任务的文件。应用直接加载已跟踪的 `app/ui/glisse-controls.js`，修改组件源码时应随 PR 更新它。个人配置、密钥、缓存、离线 ZIP 和其他同学的改动应留在工作区。

### 4. 同步、推送并创建 PR

推送前将 `main` 的最新变更合入自己的短期分支。若有冲突，按后文处理。

```powershell
git fetch origin
git merge origin/main
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -v
# 改动界面组件源时，再运行前述 npm.cmd 安装和构建命令。
git push -u origin (git branch --show-current)
```

到 GitHub 创建以 `main` 为目标分支的 PR。也可先检查 `gh` 登录状态，再从当前分支创建：

```powershell
gh auth status
gh pr create --base main --title "feat(game): save active game" --body "Closes #42`n`n- 实现：<说明用户可观察到的变化>`n- 检查：<已运行的命令及结果>`n- 文档/接口/通知：<影响及处理。无影响写‘无’>"
```

`Closes #42` 必须指向本次实际 Issue。标题遵循 Conventional Commit 格式。PR 说明须写清目的和用户可观察行为、实现摘要、真实检查结果。若改变接口、文档或需要通知使用者/维护者，列出变化和处理办法。不涉及也明确写“无”。关联多个 Issue 时逐一列出关闭关键词。

### 5. 评审、CI 和冲突

- **仓库拥有者提交的 PR**可以由拥有者自行审查。拥有者按同样标准核对改动、兼容性、测试、接口和文档，并在 PR 留言记录审查结论和验证结果。GitHub 不允许 PR 作者给自己的 PR 提交 **Approve**，自行审查以 PR 留言为准。[GitHub 评审说明](https://docs.github.com/en/pull-requests/how-tos/review-pull-requests/reviewing-proposed-changes-in-a-pull-request)
- **其他协作者提交的 PR**继续由与作者不同的同伴评审，至少获得一位同伴的 **Approve**。评审者检查行为和边界、兼容性、测试、接口与文档，并在行内讨论处给出可执行意见。

两类 PR 均须逐条回复并解决讨论，修改后重新运行相关本地检查并推送更新。在完成相应评审并确认 `Windows checks` 通过后，使用 Squash 合并。若 CI 尚未配置或无法在当前计划强制执行，应在 PR 中如实说明，由对应评审者核对本地检查。

同步 `main` 时如遇冲突，先查看状态和冲突文件：

```powershell
git status
git diff --name-only --diff-filter=U
```

和相关同学协商预期行为与接口后，手动编辑冲突文件，删除 `<<<<<<<`、`=======`、`>>>>>>>` 标记并保留正确内容。随后检查、运行测试、暂存明确文件并完成合并提交：

```powershell
git diff --check
git diff
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -v
# 将示例文件换成已解决的实际冲突文件。
git add -- app/desk.py
git commit
```

不要用 `git reset --hard`、强制推送或覆盖他人分支解决冲突。如无法判断哪种行为正确，先暂停该文件并在 Issue/PR 讨论，不要猜测。

### 6. Squash 合并并清理

通过 PR 页面以 **Squash and merge** 合并至 `main`，合并者确认标题仍符合 Conventional Commit，并确认 GitHub 已关闭关联 Issue。合并完成后，在本地删除已合并的短期分支：

```powershell
git switch main
git pull --ff-only origin main
git fetch --prune origin
$featureBranch = "feat/$ISSUE-save-game"
git branch -d -- $featureBranch
```

远端分支由 GitHub 在 PR 合并后自动删除，也可使用 PR 页面上的删除按钮。Squash 会把多个提交合成一个新提交，Git 有时无法据此识别本地分支已合并。若 `git branch -d` 拒绝删除，先在 PR 页面确认已合并，再检查本地分支末端是否与合并时的 PR 末端一致。两项都通过时可用下面的命令删除本地分支。

```powershell
$prNumber = Read-Host '已合并的 PR 编号'
$pr = gh pr view $prNumber --json state,headRefName,headRefOid | ConvertFrom-Json
$localHead = git rev-parse --verify "refs/heads/$featureBranch"
if ($pr.state -eq 'MERGED' -and $pr.headRefName -eq $featureBranch -and $pr.headRefOid -eq $localHead) {
    git branch -D -- $featureBranch
}
```

## 安全的历史与团队协作

- 只推送自己的短期分支。`main` 只通过 PR 更新。禁止直接向 `main` 推送、强制推送（包括 `--force-with-lease`）或删除 `main`。
- 不改写已推送且他人可能基于其工作的共享提交历史。修正请新增提交。确需整理自己的未共享提交时，先确认没有人基于该分支协作。
- 合并前同步 `origin/main`，保持变更小且易审。不要将 `main` 合并进他人的功能分支或代替作者解决语义冲突。
- 不提交密码、令牌、私钥、个人对局或未获许可的素材。发现已泄露凭据时，立即通知维护者并撤销凭据。删除文件并不能撤销泄露。
- 尊重同学的认领和评审时间。在相同接口或文件上并行工作时先在 Issue/PR 说明分工。完成后及时更新 Issue、回应评审并删除已合并的短期分支。
