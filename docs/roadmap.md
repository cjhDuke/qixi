# 项目路线图

路线图区分已存在的能力和可供团队讨论的后续 Issue。后续项目均为**建议**，并非已承诺开发或已创建的 GitHub Issue。管理员建立 Issue 后再分配真实编号、负责人、优先级和时间。依据是当前应用说明、[代码索引](ai/INDEX.md)、现有测试与仓库文件，不推测课程期限或用户需求。

## 当前已有能力

- **离线 Windows 启动**：`启动棋习.vbs`、`备用启动.cmd` 调用 `app/desk.py`。随包 Python/Tk、界面与模型，优先用本机 Edge 应用窗口，不可用时回退 Tk。启动和使用方式见 `先读我.txt`。
- **围棋与五子棋对局**：围棋支持 19 路和 9 路，五子棋支持 9 路和 15 路。五子棋使用自由规则，15 路通过重叠窗口预测与全盘搜索复用 9 路训练权重。核心逻辑在 `app/rules.py`、`app/az.py` 和 `app/desk.py`。
- **棋谱和复盘**：自动保存、打开棋谱、分析提示、关键手复盘、复盘分支以及未完成旧棋谱回到原局继续对弈。Web/Tk 窗口和本机接口见索引。
- **内置模型和报告**：五子棋第 50、125、200 轮模型。围棋使用随包 CPU KataGo 与模型。训练记录及对局报告位于 `app/runs/`。
- **现有自动化测试**：`tests/test_web_review.py`、`tests/test_web_modal.py`、`tests/test_model_upgrade.py`、`tests/test_gomoku_15.py`、`tests/test_desktop_gomoku_15.py` 覆盖复盘选择、弹窗 owner 生命周期、模型迁移及 9/15 路规则和桌面流程。运行：

```powershell
python -B -m unittest discover -s tests -v
```

- **界面组件构建**：`app/ui/package.json` 提供 esbuild bundle 命令，锁文件为 `app/ui/package-lock.json`。Windows 上运行：

```powershell
npm.cmd --prefix app/ui ci
npm.cmd --prefix app/ui run build
```

已配置 [Windows CI](../.github/workflows/ci.yml)、[Issue 表单](../.github/ISSUE_TEMPLATE/)和 [PR 模板](../.github/pull_request_template.md)。`Windows checks` 的首次运行会在推送后触发，标签和看板由管理员配置。

## 建议的首批 Issues

以下按建议优先级列出，具体排序由团队在 Project 看板讨论。创建后添加类别和 `priority: high/medium/low` 标签，并把对应 Issue 编号写入分支名和 PR。

建议先处理 PyTorch 升级、棋谱保存失败和离线流程验收。关键手练习、继续上局、最近棋谱和应用内棋谱库已实现；后续优先级以本路线图中尚未完成的事项为准。

2026-12-04 用随包 `runtime\python.exe -B -X utf8 -m unittest discover -s tests -v` 运行了现有 19 项单元测试，全部通过。真实 Edge、Tk 窗口和干净 Windows 环境的断网验收仍待验证。

### 高优先级任务

1. **升级 PyTorch 并验证权重导入**（`bug`／`testing`）
   - 当前行为：[开发依赖](../requirements.txt)固定 `2.5.0+cpu`，本机随包运行时也实测为 `2.5.0+cpu`。该版本受 CVE-2025-32434 影响。 [PyTorch 官方安全公告](https://github.com/pytorch/pytorch/security/advisories/GHSA-53q9-r3pm-6pq6)
   - 实现入口：同步更新开发依赖和 Windows x64 离线 CPU 运行时。权重加载见 [`az.load_net`](../app/az.py)，导入入口见 [`Desk.import_models`](../app/desk.py)。
   - 完成条件：两套环境均加载现有三档内置权重并通过回归测试，覆盖旧棋谱进入复盘及另存续下、受信任的权重样例导入。发布前同步随包许可声明，重建并验收离线 ZIP。 [模型迁移测试](../tests/test_model_upgrade.py) · [离线构建说明](development.md)
2. **处理棋谱自动保存失败**（`bug`／`testing`）
   - 已复现：给 `Desk.append_move` 的保存步骤模拟 `PermissionError` 后，本手已追加到内存棋谱，棋盘刷新和 AI 应手调度均未执行。`Desk.save` 先写同目录的 `.tmp`，再替换原 JSON。 [桌面实现](../app/desk.py)
   - 实现入口：先检查 `Desk.save`、`Desk.append_move` 和开新局、打开棋谱、关闭窗口等保存调用点。沿用 Python 的棋谱写入逻辑，由 Web 和 Tk 呈现保存状态。 [桌面实现](../app/desk.py) · [Web 界面适配](../app/web_desk.py)
   - 完成条件：写入或替换失败时，最后成功写入的棋谱仍可打开，内存棋局和界面保持一致。用户可以看到尚未保存的状态，并重试或另存。切换棋局或关闭前提示待保存内容。回归用例模拟写入失败及恢复，检查重试成功后棋谱可重开、落子记录无重复、AI 应手正常。
3. **验证 Windows CI 首次运行并启用保护**（`testing`）
   - 推送已配置的 `.github/workflows/ci.yml` 后，检查 Windows runner 是否完成 Python unittest、UI 依赖安装和构建。
   - 检查名为 `Windows checks`。首次成功后由管理员设为 `main` 必需检查。
   - 完成条件：PR 能看到检查结果。失败时工作流返回失败。文档准确说明检查范围。
   - 工作流文件已存在，首次运行和保护规则启用尚待完成。
4. **补齐关键用户流程回归测试**（`testing`）
   - 优先串起「开局 → 首手落子 → 保存 → 重开 → 回放与分支 → 返回原局」，核对每一步的落子记录、当前局面和原局是否保留。桌面动作入口见[内部界面接口](api.md)。
   - 已有覆盖包括关键手选中、文件弹窗归属窗口、15 路首手与重开，可在这些用例的基础上补齐缺口。 [复盘测试](../tests/test_web_review.py) · [弹窗测试](../tests/test_web_modal.py) · [15 路桌面测试](../tests/test_desktop_gomoku_15.py)
   - 完成条件：关键状态流转有稳定的回归用例并通过 Windows 单元测试。真实窗口交互由后面的干净 Windows 离线验收覆盖。
5. **核对并完成 v0.1.0 发布**（`documentation`）
   - 发布说明草稿位于 [`releases/v0.1.0.md`](releases/v0.1.0.md)。按实际 Windows 离线 ZIP、首次 CI 结果和已知限制核验。
   - 完成条件：确认发布资产及再分发依据，将准确说明发布到 GitHub Release。不得把草稿当成已发布版本。

### 学习体验

6. **把复盘关键手做成可重练的题目**（`enhancement`）
   - 当前行为：选中关键手会回到该手之前，「从此处重下」允许替双方试走，并可和原局对照。分阶段提示已支持棋盘标记与参考变化。 [复盘与提示实现](../app/desk.py)
   - 首版范围：从五子棋明确的「漏挡一步成五」局面开始。先让用户自己下一手，再展示对手应手与参考变化，说明哪一个成五点必须挡。复用 `Desk.select_lesson`、`Desk.retry` 及 `coach.gomoku_lesson`，合法性和战术判定沿用 Python。 [桌面实现](../app/desk.py) · [教练逻辑](../app/coach.py) · [棋规](../app/rules.py)
   - 完成条件：用一个只有唯一防点的局面验证正确防守和漏挡均有对应反馈，用户可再试一次并返回原局，原始落子记录完整保留。覆盖 9 路和 15 路的坐标及战术判定。
7. **棋谱入口与管理**（`enhancement`，已在 v0.5.0 完成）
   - 首页提供「继续上局」和「最近棋谱」；应用内棋谱库支持按棋种和状态筛选、打开外部 JSON、识别手动放入 `app/games/` 的棋谱、重命名对局、删除对局及删除复盘分支。
   - 重下分支支持 AI 陪下；切换分支、对照实战或回到原局时，过期的后台应手会被丢弃。继续上局按钮保持单行，棋谱库菜单和复盘页签布局问题已修复。
   - 相关实现见[代码索引](ai/INDEX.md)、[棋谱库界面](ui-components.md)和[内部界面接口](api.md)。回归覆盖见 `tests/test_game_library.py`、`tests/test_recent_records.py`、`tests/test_branch_ai.py`、`tests/test_recycle_bin.py` 和 `tests/test_web_modal.py`。

### 优先级中：降低维护和使用成本

8. **核对 CPU版／NVIDIA版发布包资源清单与再分发依据**（`documentation` / `enhancement`）
   - 对照 `tools/build_offline_zip.py`、`app/第三方说明.txt`、`app/ui/THIRD-PARTY-NOTICES.txt`、`runtime` 许可证和实际打包内容，逐项记录来源、版本、许可及再分发结论。
   - 完成条件：清单与包内容一致。任何无法确认再分发权限的可选资源先排除，并向维护者标明待核实项。不可仅凭现有说明推断所有二进制和模型均可再分发。
9. **在干净 Windows 环境验收 CPU版与 NVIDIA版发布包**（`testing`）
   - 按[开发指南](development.md)解压待发布 ZIP，分别验证首次环境检测、仅缺 Paramiko 时随包离线安装与逐文件进度、外部 PyTorch 只读复用层、缺少 PyTorch 时联网安装动态进度、失败恢复、免检测二次启动，以及 Edge 和 Tk 的启动、棋盘首手落子、AI 应手、保存重开、关键手复盘、分支和返回原局。至少实测一局五子棋内置权重和一次围棋 KataGo CPU 分析。
   - 完成条件：记录 Windows 版本、应用版本、断网条件、两种窗口的检查结果及失败步骤，供其他同学复现。日常迭代可直接验证可运行目录，发布验收使用待发布 ZIP。
10. **收集失败启动与错误信息**（`enhancement`）
   - 先在 Issue 收集可复现情形，检查 `app/web_host.py`、`app/desk.py` 的错误路径和现有说明，再决定是否增加面向学生的诊断信息。
   - 完成条件：错误信息能指出下一步排查方向，同时不泄露本机路径以外的敏感内容、不上传棋谱或系统信息。

### 优先级低：经过证据支持的实验

11. **整理五子棋搜索性能基线**（`testing`）
   - 依据 `app/runs/gomoku-v2-50-125-200/` 现有对局报告和 `app/az.py` 搜索实现，提出可复现的 9 路、15 路 CPU 测量方案。
   - 完成条件：记录硬件、权重、访问次数、局面与测量方式。报告耗时与质量权衡。没有重复测量前不把单次结果写成性能结论，也不以性能目标为由默认改变棋力行为。

## 提议与维护方式

新建议先开 Issue，描述当前行为、具体问题、可观察的完成条件和影响模块。标注一个工作类别与优先级。涉及规则、棋谱格式、本机接口、共享界面状态或随包资源时，先请维护者和相关同学评审方案，再创建实现分支。路线图只保留有依据、仍有价值的方向。合并、关闭或已不适用的建议应及时更新对应 Issue 与看板。


相关文档：[贡献指南](../CONTRIBUTING.md)、[GitHub 设置指南](github-setup.md)、[v0.1.0 发布说明](releases/v0.1.0.md)。
