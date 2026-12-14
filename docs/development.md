# 开发环境

本文面向从源码开始工作的 Windows 成员。仓库只保存轻量、项目专用的资产：源码、题库与许可、已编译的 `app/ui/glisse-controls.js`、配置、依赖锁文件和三档内置五子棋权重（约 28 MB）。Python 虚拟环境、PyTorch、`node_modules`、KataGo 引擎与围棋网络、离线 runtime、`dist/`、训练产物、日志和缓存不进入 Git，由环境检查脚本按需安装或由 Release/离线包补齐。

`requirements.txt` 固定 NumPy 1.26.4、PyTorch 2.5.0+cpu 和 Paramiko 5.1.0；`requirements-cuda.txt` 在相同版本上改用 PyTorch 2.5.0+cu121，供检测到 NVIDIA 显卡的本机使用。

## 环境与启动

- Windows 10/11 x64
- CPython 3.12 x64，安装时包含 Tcl/Tk（`app/desk.py` 使用 Tk）
- Node.js 24（含 npm，仅修改前端源码时需要）

在仓库根目录执行：

```powershell
py -3.12 -B -X utf8 tools/check_env.py
py -3.12 -B -X utf8 tools/check_env.py --install
```

`tools/check_env.py` 会依次复用项目 `.venv`、离线 `runtime` 和当前 CPython 3.12，默认只报告缺失项；加 `--install` 或按提示确认后，仅在需要补齐 Python 依赖时创建或更新项目 `.venv`，不修改全局 Python。未检测到 NVIDIA 显卡时使用 `requirements.txt` 的 CPU 版 PyTorch；检测到 NVIDIA 显卡但当前只有 CPU 版 PyTorch 时提示安装 `requirements-cuda.txt` 的 CUDA 版（首次下载约 2.34 GB）；已有可用 CUDA 版与显卡驱动时直接复用。NVIDIA 驱动异常时提示更新驱动，可加 `--cpu` 强制按 CPU 检测。仓库内已提交的 `app/ui/glisse-controls.js` 可直接运行，不需要先安装 `node_modules`。

检查通过后双击 `启动棋习.vbs`，或按检查结果使用对应解释器运行 `app\desk.py`。`启动棋习.vbs` 按离线 `runtime`、项目 `.venv`、本机 Python 3.12 的顺序复用可用环境；都不可用时提示运行 `py -3.12 -B -X utf8 tools/check_env.py --install`。应用先尝试打开 Edge 的本机窗口，启动失败时使用 Tk。只有修改 `app/ui/components.jsx` 或共享动效源码时，才需要在仓库根目录执行 `npm.cmd --prefix app/ui ci` 安装依赖，再用 `npm.cmd --prefix app/ui run build` 重新生成界面组件。`-B` 禁止写入 `.pyc`，`-X utf8` 启用 Python UTF-8 模式。

## 配置、测试和调试

程序读取操作系统进程环境变量。仓库代码不加载 dotenv，也不会自动读取 `.env` 文件。`QIXI_LEGACY_UI=1` 是可选的开发进程环境开关，会跳过 Edge Web 窗口并使用 Tk 旧界面，不是必需配置。例如仅对当前 PowerShell 会话设置：

```powershell
$env:QIXI_LEGACY_UI = '1'
.\.venv\Scripts\python.exe -B -X utf8 app/desk.py
Remove-Item Env:QIXI_LEGACY_UI
```

运行现有单元测试（测试用例和命令保持不变）：

```powershell
.\.venv\Scripts\python.exe -B -X utf8 -m unittest discover -s tests -v
```

若复用本机 Python 3.12 且没有项目 `.venv`，将上方命令中的解释器替换为 `py -3.12`。单元测试覆盖业务逻辑和部分界面交互。手动冒烟时，从仓库根启动，依次检查 Edge/Tk 窗口、开新局、双方落子或 AI 应答、提示、保存和打开棋谱、复盘及关闭清理。可以设置上述环境变量来单独检查 Tk。VS Code 或 PyCharm 的解释器设为 `.venv\Scripts\python.exe`（或本机 Python 3.12），工作目录设为仓库根，入口设为 `app\desk.py`，参数设为 `-B -X utf8`。断点可放在 `Desk` 的动作处理或 `WebDesk.dispatch`。

胜率曲线的界面回归检查使用 Node.js，无需安装前端依赖：

```powershell
node --test tests/test_compute_ui.js tests/test_winrate_chart.js
```

### 模型文件来源

当前开发依赖和离线运行时使用 PyTorch 2.5.0。该版本受 CVE-2025-32434 影响。评测及应用导入功能只应读取团队确认来源的权重。上游在 2.6.0 修复了此问题，升级时应同步验证开发依赖、离线运行时及现有权重。 [PyTorch 官方安全公告](https://github.com/pytorch/pytorch/security/advisories/GHSA-53q9-r3pm-6pq6)

## KataGo 与离线包

`app/setup_katago.py` 面向开发环境，下载 KataGo OpenCL Windows x64 发布包和围棋网络。它不是离线包资源生成流程，OpenCL 结果不等同于离线包所需 CPU Eigen 版本。五子棋本地双人及其他无需围棋 AI 的流程不要求安装/使用 KataGo；`py -3.12 -B -X utf8 tools/check_env.py` 会列出缺少的引擎、配置和网络，并给出安装入口。使用围棋 AI 才需要对应引擎和网络。

仅在开发环境确实要用 OpenCL 时，从仓库根目录运行：

```powershell
py -3.12 -B -X utf8 app/setup_katago.py
```

该脚本会将下载的文件解压到 `app/models/katago/`。如果那里已有 CPU 包，请勿运行以免覆盖同名引擎文件。离线包要求的 CPU Eigen 官方发布链接记录在 [第三方说明](../app/第三方说明.txt)，请按该记录准备独立资源。首发素材清单见 [首发发布说明](releases/v0.1.0.md)。

离线包构建器 `tools/build_offline_zip.py` 要求源码树已备齐 CPU Eigen KataGo 及 DLL、预训练网络、三档五子棋权重与 manifest、CPython runtime、Tcl/Tk、CPU PyTorch、Paramiko 及其依赖和报告等清单文件。仅克隆 Git 仓库不代表这些第三方/运行时资源都已存在。按照 `app/第三方说明.txt`、构建器的 `_required_files()` 和 `app/models/gomoku-checkpoints/manifest.json` 核对输入，再运行：

```powershell
.\runtime\python.exe -B tools/build_offline_zip.py
```

构建器会检查必需文件、权重轮次、ZIP CRC 和包内路径。输出为 `dist/棋习-Windows-x64-离线版.zip`。包烟测应在干净 Windows 环境解压后启动，分别检查本地双人五子棋、五子棋权重可用性、围棋 KataGo CPU 分析、棋谱存取及报告。单元测试不能代替此烟测。项目协作流程见 [贡献指南](../CONTRIBUTING.md)，源码入口见根目录 [README](../README.md)。`.env.example` 是供人参考的示例文本，程序不会加载 dotenv 或据此自动配置进程环境。界面约定见 [UI 组件](ui-components.md)，模块地图见 [代码索引](ai/INDEX.md)。

## 常见问题

- `py -3.12` 找不到解释器：安装 64 位 CPython 3.12 并确认 Python Launcher 可见，再运行 `py -3.12 -B -X utf8 tools/check_env.py --install` 创建项目 `.venv`。
- `tkinter` 导入失败或初始化报 Tcl 错误：检查 Python 安装是否包含 Tcl/Tk；`tools/check_env.py` 会在创建虚拟环境前报告该缺失。源码开发无需复制离线版 `runtime`。
- PyTorch 或 NumPy 缺失、版本不符，或 NVIDIA 机器仍只有 CPU 版 PyTorch：运行 `py -3.12 -B -X utf8 tools/check_env.py` 查看计划，再用 `--install` 安装到 `.venv`。没有 NVIDIA 显卡时使用 `requirements.txt`，检测到 NVIDIA 显卡时使用 `requirements-cuda.txt`；离线包自带的 CPU runtime 是独立产物。
- `npm.cmd` 不存在或 UI 构建找不到依赖：只有修改前端源码时才需要安装 Node 24，然后执行 `npm.cmd --prefix app/ui ci` 与 `npm.cmd --prefix app/ui run build`。运行已提交的界面组件不需要 Node。
- 浏览器提示未授权或服务无法连接：从 `app/desk.py` 启动正式应用，不要直接双击 `index.html`。本机页面依赖启动时注入的会话令牌和环回服务。
- `QIXI_LEGACY_UI` 设置后仍开 Edge：确保变量设置在启动 Python 的同一个进程环境中，且值精确为 `1`。
- 缺少内置五子棋权重：`app/models/gomoku-checkpoints/` 的 manifest 与三档权重属于仓库文件，从 Git 恢复即可；`tools/check_env.py` 会列出缺失文件。
- 缺少 KataGo、DLL 或网络：运行 `tools/check_env.py` 查看缺失项，开发环境可用 `app/setup_katago.py`；其 OpenCL 产物不可替代离线包清单里的 CPU Eigen 产物。
- 离线 ZIP 构建报告缺文件或 manifest 错误：查看构建器打印的相对路径，补齐对应发布资源并校验 manifest 的 50/125/200 轮次。不要把 `runtime` 的缺失当成 Git 克隆失败。
