# GitHub 仓库设置

本指南供维护者建立和管理棋习仓库。建议在课程组织或维护者的个人账号下创建私有仓库 `qixi`。公开仓库前，需要团队确认源码授权、已跟踪权重与训练报告的发布范围，以及 Git 历史中的个人信息。

## 创建仓库和首次推送

1. 在 GitHub 选择所有者和 **Private**，创建空仓库。新仓库已有本地 Git 历史作为起点，创建时跳过 GitHub 的 README、许可证和 `.gitignore` 初始化选项。若课程需要长期分工，可先在 GitHub 创建 Organization，再由组织管理仓库和团队。
2. 确认已获得暂存、提交、配置远程地址和推送的授权。在仓库根目录核对当前分支、工作区和拟发布文件。本项目已有 `main`，首发协作文件可以单独提交。

```powershell
git status --short --branch
git diff --check
git add -- .gitignore .gitattributes .editorconfig .env.example README.md CONTRIBUTING.md AGENTS.md CHANGELOG.md requirements.txt requirements-cuda.txt
git add -- .github/workflows/ci.yml .github/ISSUE_TEMPLATE/feature.yml .github/ISSUE_TEMPLATE/bug.yml .github/ISSUE_TEMPLATE/task.yml .github/pull_request_template.md
git add -- docs/ai/INDEX.md docs/architecture.md docs/development.md docs/api.md docs/roadmap.md docs/github-setup.md docs/releases/v0.1.0.md
git diff --cached --check
git diff --cached --stat
git commit -m "chore(repo): prepare GitHub collaboration and first release"
```

3. 登录有仓库权限的 GitHub 账号，核对仓库所有者。以下命令适用于新仓库且本地还没有 `origin` 的情况。若已有 `origin`，请先核对地址并按实际情况决定是否变更。

```powershell
gh auth status
$owner = Read-Host 'GitHub 用户名或组织名'
$repoName = 'qixi'
git remote -v
git remote add origin "https://github.com/$owner/$repoName.git"
git remote -v
git push -u origin main
```

4. 在仓库 **Actions** 中打开首次 `main` 推送触发的 CI。确认 `Windows checks` 通过后，可将该检查设为合并门槛。若首次运行失败，先修复或记录原因再推进发布。

## 邀请成员与保护 main

- 在仓库 **Settings → Collaborators** 或 **Collaborators and teams** 邀请已核实的 GitHub 用户。组织仓库优先把同学加入课程团队，再按职责授权。日常协作者通常只需 Write，只读成员可用 Read，管理规则及权限的维护者才需要 Admin。个人仓库按 GitHub 提供的协作者权限配置。
- 为 `main` 启用通过 PR 合并、要求 `Windows checks` 通过、要求解决全部审查讨论，并禁止强制推送和删除 `main`。这些规则适用于所有人。
- 需要用 GitHub 强制执行审批时，在 **Settings → Rules → Rulesets** 将至少一位同伴批准单独设为一条规则集。若能将绕过权限限定为仓库拥有者，可只在审批规则集中为其设为 **For pull requests only**。拥有者仅在审查自己提交的 PR 时使用此例外，并将审查结论和验证结果留在 PR 中。其他协作者照常由不同的同伴批准。若无法单独识别拥有者，按贡献指南人工核对评审，不扩大绕过范围。[规则集配置](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/creating-rulesets-for-a-repository)
- 在 **Settings → General** 启用 **Allow squash merging** 和 **Automatically delete head branches**。团队通常只保留 Squash 合并选项，详见[贡献指南](../CONTRIBUTING.md)。

GitHub Free 支持公开仓库的分支保护和规则集。私有仓库需使用支持该功能的 GitHub Pro、Team 或 Enterprise 套餐。若课程要求使用 Free 私有仓库，仍通过 PR 更新 `main`。合并者按贡献指南核对拥有者自审记录或同伴批准，并确认 CI 和讨论状态。强制执行能力取决于所用套餐。[分支保护规则](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-protected-branches/about-protected-branches) · [可用规则集规则](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/available-rules-for-rulesets)

## Issues 和 Projects

仓库文件提供 [Issue 表单](../.github/ISSUE_TEMPLATE/)、[PR 模板](../.github/pull_request_template.md)和 [Windows CI](../.github/workflows/ci.yml)。推送后 GitHub 会读取这些文件。成员、权限、分支规则、合并设置、标签和看板由管理员在网页设置，或通过拥有对应权限的 GitHub CLI/API 配置。团队明确模块负责人后，可按实际账号补充 CODEOWNERS。

在 **Issues → Labels** 建议配置以下标签。

| 标签 | 用途 |
| --- | --- |
| `feature`、`enhancement` | 分别用于新增功能和改进现有功能。 |
| `bug` | 用户可复现的缺陷。 |
| `documentation` | 使用、开发和发布文档。 |
| `refactor` | 内部结构维护。 |
| `testing` | 自动化检查和手动验收任务。 |
| `blocked` | 等待其他任务或外部条件，和工作类别标签合用。 |
| `priority: high`、`priority: medium`、`priority: low` | 分别用于影响近期交付、正常排期和可延后任务。 |

从个人账号或课程组织的 **Projects** 创建项目，连接仓库，在 Board 中按 **Status** 分组并设置 **Backlog → Todo → In Progress → In Review → Done**。收到新 Issue 时放入 Backlog，排期后移至 Todo，领取后进入 In Progress。提交 PR 后进入 In Review，合并并关闭关联 Issue 后进入 Done。首批候选任务见[路线图](roadmap.md)。

## Windows CI 和 Secrets

`Windows checks` 在针对 `main` 的 PR 和 `main` 推送上触发。它使用 Python 3.12 安装 `requirements.txt` 后运行现有 unittest，再用 Node.js 24 按 npm 锁文件构建界面，并检查生成文件与 Git 中的版本一致。工作流只读仓库内容，使用 pip 与 npm 缓存。CI 使用本地单元测试和锁定的公开依赖，当前无必需的 GitHub Actions Secrets。日后如需配置凭据，在 **Settings → Secrets and variables → Actions** 使用最小权限的凭据，并记录用途及轮换责任。

## 发布 v0.1.0

首次 CI 通过后，核对 [README](../README.md)、[更新日志](../CHANGELOG.md)和 [v0.1.0 发布说明](releases/v0.1.0.md)，确认本地 `main` 的提交就是网页上已推送并通过检查的提交。获得发布授权后，可从同一 PowerShell 会话执行以下命令，创建源码 Release。

```powershell
$releaseCommit = git rev-parse --verify main
gh release create v0.1.0 --repo "$owner/$repoName" --target $releaseCommit --title "棋习 v0.1.0" --notes-file docs/releases/v0.1.0.md
```

Windows 发布包分为 `棋习-Windows-x64-CPU版.zip` 与 `棋习-Windows-x64-NVIDIA版.zip`，作为独立附件上传。两包都携带轻量 CPython/Tcl/Tk/venv/ensurepip runtime、CPU Eigen KataGo、围棋网络、内置五子棋权重、锁定的 Paramiko 离线 wheel 与首次环境引导，不携带 PyTorch/CUDA 大运行库、`.venv`、KataGo 个人运行数据或本机 `.qixi-launcher.txt`。构建器会校验 7 个 wheel 的版本、Windows x64/CPython 3.12 兼容性和锁文件；缺包、版本不符或未锁定 wheel 都会拒绝构建。上传前核对 Python 运行时、KataGo、模型和随附 DLL 的来源及再分发条款，重点核对 Visual C++ runtime DLL。按[路线图](roadmap.md)处理 PyTorch 更新，并在干净 Windows 环境分别验证兼容可导入环境的直接复用、仅缺 Paramiko 或导入失败时离线安装与逐文件进度、外部 PyTorch 只读复用层、缺少 PyTorch 时联网安装、安装后导入校验与强制覆盖重试、失败恢复与免检测二次启动。外部环境始终只读，不写入依赖。 [Microsoft Visual C++ 分发文档](https://learn.microsoft.com/cpp/windows/redistributing-visual-cpp-files) · [GitHub CLI Release 文档](https://cli.github.com/manual/gh_release_create)
