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

### 高优先级任务

1. **升级 PyTorch 并验证权重导入**（`bug`／`testing`）
   - CVE-2025-32434 影响当前使用的 PyTorch 2.5.0。开发依赖和离线运行时都需要升级到包含修复的版本。 [PyTorch 官方安全公告](https://github.com/pytorch/pytorch/security/advisories/GHSA-53q9-r3pm-6pq6)
   - 完成条件：用现有三档权重通过回归测试，验证旧棋谱和受信任的导入样例。更新依赖清单及随包许可声明，重建 ZIP。
2. **验证 Windows CI 首次运行并启用保护**（`testing`）
   - 推送已配置的 `.github/workflows/ci.yml` 后，检查 Windows runner 是否完成 Python unittest、UI 依赖安装和构建。
   - 检查名为 `Windows checks`。首次成功后由管理员设为 `main` 必需检查。
   - 完成条件：PR 能看到检查结果。失败时工作流返回失败。文档准确说明检查范围。
   - 工作流文件已存在，首次运行和保护规则启用尚待完成。
3. **补齐关键用户流程回归测试**（`testing`）
   - 依据 `docs/ai/INDEX.md` 中的关键界面流程：首手落子、回放、复盘分支、返回原局及开局弹窗选择。分别明确可自动化覆盖的边界。
   - 不重复已有覆盖：关键手选择已有 `test_web_review.py`，弹窗临时 owner 已有 `test_web_modal.py`，15 路记录及落子已有 `test_desktop_gomoku_15.py`。
   - 完成条件：提出具体缺口、增加稳定回归用例、在 Windows 单元测试命令通过。需要真实 GUI 才能验证的部分需明确标成手动步骤。
4. **核对并完成 v0.1.0 发布**（`documentation`）
   - 发布说明草稿位于 [`releases/v0.1.0.md`](releases/v0.1.0.md)。按实际 Windows 离线 ZIP、首次 CI 结果和已知限制核验。
   - 完成条件：确认发布资产及再分发依据，将准确说明发布到 GitHub Release。不得把草稿当成已发布版本。

### 优先级中：降低维护和使用成本

5. **核对离线包资源清单与再分发依据**（`documentation` / `enhancement`）
   - 对照 `tools/build_offline_zip.py`、`app/第三方说明.txt`、`app/ui/THIRD-PARTY-NOTICES.txt`、`runtime` 许可证和实际打包内容，逐项记录来源、版本、许可及再分发结论。
   - 完成条件：清单与包内容一致。任何无法确认再分发权限的可选资源先排除，并向维护者标明待核实项。不可仅凭现有说明推断所有二进制和模型均可再分发。
6. **在干净 Windows 环境验收离线包**（`testing`）
   - 按[开发指南](development.md)从 ZIP 解压，断网验证 Edge 和 Tk 启动、开局、棋谱保存和重开。
   - 完成条件：另一位同学根据步骤复现检查并记录 Windows 版本和结果。
7. **收集失败启动与错误信息**（`enhancement`）
   - 先在 Issue 收集可复现情形，检查 `app/web_host.py`、`app/desk.py` 的错误路径和现有说明，再决定是否增加面向学生的诊断信息。
   - 完成条件：错误信息能指出下一步排查方向，同时不泄露本机路径以外的敏感内容、不上传棋谱或系统信息。

### 优先级低：经过证据支持的实验

8. **整理五子棋搜索性能基线**（`testing`）
   - 依据 `app/runs/gomoku-v2-50-125-200/` 现有对局报告和 `app/az.py` 搜索实现，提出可复现的 9 路、15 路 CPU 测量方案。
   - 完成条件：记录硬件、权重、访问次数、局面与测量方式。报告耗时与质量权衡。没有重复测量前不把单次结果写成性能结论，也不以性能目标为由默认改变棋力行为。

## 提议与维护方式

新建议先开 Issue，描述当前行为、具体问题、可观察的完成条件和影响模块。标注一个工作类别与优先级。涉及规则、棋谱格式、本机接口、共享界面状态或随包资源时，先请维护者和相关同学评审方案，再创建实现分支。路线图只保留有依据、仍有价值的方向。合并、关闭或已不适用的建议应及时更新对应 Issue 与看板。


相关文档：[贡献指南](../CONTRIBUTING.md)、[GitHub 设置指南](github-setup.md)、[v0.1.0 发布说明](releases/v0.1.0.md)。
