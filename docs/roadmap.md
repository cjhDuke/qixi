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

建议先处理 PyTorch 升级、棋谱保存失败和离线流程验收。用户功能优先做关键手重练，其次是「继续上局」和「最近棋谱」。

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
7. **增加「继续上局」和「最近棋谱」**（`enhancement`）
   - 首版在首页列出最近保存的六盘棋，显示棋种、路数、手数和状态。可继续最近可恢复对局或回到待数子局面，已结束对局在末手打开复盘。 [Issue #5](https://github.com/cjhDuke/qixi/issues/5) · [桌面棋谱入口](../app/desk.py) · [Web 界面](../app/ui/desk.js)
   - 完成条件：退出重开后能经列表打开棋谱，从最后一手续下或查看已结束对局。旧档沿用现有兼容与续下逻辑。缺失、损坏或旧版权重的单条记录有明确反馈，其他棋谱仍可浏览。复用 `read_record` 和现有打开流程。
   - 第一阶段验收暂时通过。第二阶段合并实现以下两项，待验收。
     1. **顶栏「继续上局」保持单行。** 检查三按钮布局、Glisse 按钮的文字样式和顶栏可用宽度。先给完整标签保留宽度，窄窗口允许整组按钮换行。用真实 Edge 验证「打开棋谱」「继续上局」「新开一局」同时可见时，在常用窗口宽度及 100%、125%、150% 缩放下文字完整，无重叠和横向溢出。 [顶栏布局](../app/ui/layout.css) · [玻璃控件样式](../app/ui/glass.css)
     2. **重下分支加入 AI 陪下。** 新建或打开可继续的重下分支时，沿用原棋谱的执子、对手和权重版本判断。轮到 AI 就用分支局面计算一手，双方着手只存入当前分支。本地双人仍可双方落子，旧权重或缺权重给出明确提示。复用后台任务编号，在切换分支、对照实战或返回原局时丢弃旧应手，并校验 AI 回合的玩家落子和停着。验收覆盖 15 路五子棋、围棋停着和终局、新建及重开已有分支、切换时丢弃旧应手、原局存档和关键手练习回归。 [分支和引擎调度](../app/desk.py) · [本机界面接口](api.md)

   - 第三阶段将「打开棋谱」改为应用内棋谱库。验收覆盖 Edge 的两个入口、Tk 备用界面、按棋种和状态筛选、手动复制和改名 JSON、重复编号及外部文件选择。 [棋谱库界面](ui-components.md) · [本机界面接口](api.md)

### 优先级中：降低维护和使用成本

8. **核对离线包资源清单与再分发依据**（`documentation` / `enhancement`）
   - 对照 `tools/build_offline_zip.py`、`app/第三方说明.txt`、`app/ui/THIRD-PARTY-NOTICES.txt`、`runtime` 许可证和实际打包内容，逐项记录来源、版本、许可及再分发结论。
   - 完成条件：清单与包内容一致。任何无法确认再分发权限的可选资源先排除，并向维护者标明待核实项。不可仅凭现有说明推断所有二进制和模型均可再分发。
9. **在干净 Windows 环境验收离线包**（`testing`）
   - 按[开发指南](development.md)解压待发布 ZIP，断网分别验证 Edge 和 Tk 的启动、棋盘首手落子、AI 应手、保存重开、关键手复盘、分支和返回原局。至少实测一局五子棋内置权重和一次围棋 KataGo CPU 分析。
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
