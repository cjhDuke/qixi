# 棋习

棋习是一款面向课程学习和演示的 Windows 离线围棋与五子棋陪练。项目把对局、AI 提示和棋谱复盘放在同一个桌面窗口，完成安装后可断网使用。

## 已实现的功能

| 模块 | 当前功能 |
| --- | --- |
| 围棋 | 9 路和 19 路，本地双人及 KataGo 陪练，连续停着后可标记死子并数子。 |
| 五子棋 | 9 路和 15 路自由规则，本地双人及初、中、高三档陪练。内置三档来自第 50、125、200 轮训练。 |
| 提示与复盘 | 获取逐步提示。选中关键手后，从「从此处重下」进入练习，先自己下一手，再查看对手应手、实战讲解和参考变化。 |
| 棋谱与训练报告 | 在应用内棋谱库中筛选、打开、重命名和删除棋谱，管理复盘分支；首页可继续上局或打开最近棋谱，也可识别手动放入 `app/games/` 的 JSON。 |

Windows 桌面版是当前维护目标。v0.5.1 优化了页面切换、弹窗动效与复盘控件。参见[界面组件](docs/ui-components.md)和[路线图](docs/roadmap.md)。

围棋和五子棋均支持关键手练习。点击「保存为分支」可在棋谱里保留自己的走法。详见 [v0.3.0 发布说明](docs/releases/v0.3.0.md)。

## 直接运行 Windows 离线版

使用 Windows 10 或 11 的 x64 电脑。取得项目的 Windows 离线 ZIP 后，完整解压并双击 `启动棋习.vbs`。保留启动脚本、`app/` 和 `runtime/` 的相对位置。系统禁用了 Windows Script Host 时可试用同目录的 `备用启动.cmd`。Edge 不可用时，应用会尝试回退到 Tk 界面。详细说明见[离线版使用说明](先读我.txt)。

请在 [GitHub Releases](https://github.com/cjhDuke/qixi/releases) 查看已发布版本与下载内容。GitHub 自动生成的源码压缩包包含仓库文件。若有可直接运行的 Windows 离线 ZIP，将列为独立附件。最新版本见 [v0.5.1 发布说明](docs/releases/v0.5.1.md)。历史版本见 [v0.5.0](docs/releases/v0.5.0.md)、[v0.4.0](docs/releases/v0.4.0.md)、[v0.3.0](docs/releases/v0.3.0.md)、[v0.2.0](docs/releases/v0.2.0.md) 和 [v0.1.0](docs/releases/v0.1.0.md)。

## 从源码开始开发

准备 Git、64 位 CPython 3.12（包含 Tcl/Tk），以及用于前端构建的 Node.js 24 和 npm。在 GitHub 仓库页面选择 **Code**，复制 HTTPS 地址。若已有本地副本，可直接在仓库根目录打开 PowerShell。

```powershell
$repoUrl = Read-Host '仓库的 HTTPS 克隆地址'
git clone $repoUrl qixi
Set-Location qixi
```

在仓库根目录执行以下命令。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -B -X utf8 app/desk.py
```

- 源码包含五子棋内置权重和已构建的界面组件。首次设置围棋 AI 或遇到显卡驱动与 OpenCL 问题时，按[开发指南](docs/development.md)准备 KataGo。五子棋和本地双人对局可先用于验证。
- 应用无需设置 API Key。若要调试 Tk 界面，可按 [环境变量示例](.env.example) 设置进程变量 `QIXI_LEGACY_UI=1`。
- 打包版的 Python 位于 `runtime/`。源码开发中的 `.venv/` 和离线包的 `runtime/` 各自有独立用途。

## 构建与测试

```powershell
npm.cmd --prefix app/ui ci
npm.cmd --prefix app/ui run build
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -v
```

前端构建更新 `app/ui/glisse-controls.js`，正式界面直接加载该文件。修改 JSX 时一起更新生成文件。Windows CI 在针对 `main` 的 PR 和 `main` 更新时运行前端构建、核对生成文件并执行 Python 单元测试。

需要重建完整离线包时，先按[开发指南](docs/development.md)准备嵌入式运行时和 CPU 版 KataGo，再从仓库根目录运行 `.\runtime\python.exe -B tools\build_offline_zip.py`。产物位于 `dist/`。

## 技术栈与项目结构

桌面核心使用 Python 3.12、Tkinter、CPU 版 PyTorch 和 NumPy。界面使用 HTML、CSS、JavaScript 和 React，Glisse 组件由 esbuild 打包。Python 的本机 HTTP 服务将 Edge 窗口的操作转交给 Tk 主线程，后者调用棋规、教练逻辑和本地引擎。详见[系统架构](docs/architecture.md)及[内部界面接口](docs/api.md)。

| 路径 | 职责 |
| --- | --- |
| `app/desk.py`、`app/web_host.py`、`app/web_desk.py` | 桌面入口、环回服务和界面桥接。 |
| `app/rules.py`、`app/engines.py`、`app/az.py`、`app/coach.py` | 棋规、引擎集成、五子棋推理和复盘提示。 |
| `app/ui/` | 桌面界面、组件源码、打包产物和 npm 锁文件。 |
| `app/models/gomoku-checkpoints/`、`app/runs/` | 内置三档权重和随项目维护的训练报告。 |
| `tests/`、`tools/` | 回归测试和 Windows 离线包构建工具。 |
| `docs/`、`.github/` | 开发文档、协作模板和 CI。 |

## 团队协作

从 Issue 认领一项工作，从最新 `main` 创建短期分支，通过 PR 提交测试结果及相关截图。仓库拥有者可自行审查自己提交的 PR，并在 PR 留下审查记录。其他协作者须获得至少一位同伴批准。检查通过、讨论解决后使用 Squash 合并。详细命令和规则见[贡献指南](CONTRIBUTING.md)，仓库管理员见 [GitHub 设置指南](docs/github-setup.md)，使用 AI 编程工具的成员见 [AGENTS.md](AGENTS.md)。

第三方组件来源见[离线组件说明](app/第三方说明.txt)和[界面许可声明](app/ui/THIRD-PARTY-NOTICES.txt)。项目自身的授权方式由团队决定。
