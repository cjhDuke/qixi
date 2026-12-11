# 开发环境

本文面向从源码开始工作的 Windows 成员。根目录 `requirements.txt` 固定 NumPy 1.26.4、PyTorch 2.5.0+cpu 和用于密码 SSH 的 Paramiko，并配置 PyTorch 官方 CPU wheel 索引。

## 环境与启动

- Windows 10/11 x64
- CPython 3.12 x64，安装时包含 Tcl/Tk（`app/desk.py` 使用 Tk）
- Node.js 24（含 npm）

在仓库根目录执行：

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
npm.cmd --prefix app/ui ci
npm.cmd --prefix app/ui run build
.\.venv\Scripts\python.exe -B -X utf8 app/desk.py
```

UI 构建生成 `app/ui/glisse-controls.js`。应用先尝试打开 Edge 的本机窗口，启动失败时使用 Tk。修改组件源码后，在仓库根目录用 `npm.cmd --prefix app/ui run build` 重新生成界面组件。`-B` 禁止写入 `.pyc`，`-X utf8` 启用 Python UTF-8 模式。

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

单元测试覆盖业务逻辑和部分界面交互。手动冒烟时，从仓库根启动，依次检查 Edge/Tk 窗口、开新局、双方落子或 AI 应答、提示、保存和打开棋谱、复盘及关闭清理。可以设置上述环境变量来单独检查 Tk。VS Code 或 PyCharm 的解释器设为 `.venv\Scripts\python.exe`，工作目录设为仓库根，入口设为 `app\desk.py`，参数设为 `-B -X utf8`。断点可放在 `Desk` 的动作处理或 `WebDesk.dispatch`。

胜率曲线的界面回归检查使用 Node.js，无需安装前端依赖：

```powershell
node --test tests/test_compute_ui.js tests/test_winrate_chart.js
```

### 模型文件来源

当前开发依赖和离线运行时使用 PyTorch 2.5.0。该版本受 CVE-2025-32434 影响。评测及应用导入功能只应读取团队确认来源的权重。上游在 2.6.0 修复了此问题，升级时应同步验证开发依赖、离线运行时及现有权重。 [PyTorch 官方安全公告](https://github.com/pytorch/pytorch/security/advisories/GHSA-53q9-r3pm-6pq6)

## KataGo 与离线包

`app/setup_katago.py` 面向开发环境，下载 KataGo OpenCL Windows x64 发布包和围棋网络。它不是离线包资源生成流程，OpenCL 结果不等同于离线包所需 CPU Eigen 版本。五子棋本地双人及其他无需围棋 AI 的流程不要求安装/使用 KataGo。使用围棋 AI 才需要对应引擎和网络。

仅在开发环境确实要用 OpenCL 时，从仓库根目录运行：

```powershell
.\.venv\Scripts\python.exe -B -X utf8 app/setup_katago.py
```

该脚本会将下载的文件解压到 `app/models/katago/`。如果那里已有 CPU 包，请勿运行以免覆盖同名引擎文件。离线包要求的 CPU Eigen 官方发布链接记录在 [第三方说明](../app/第三方说明.txt)，请按该记录准备独立资源。首发素材清单见 [首发发布说明](releases/v0.1.0.md)。

离线包构建器 `tools/build_offline_zip.py` 要求源码树已备齐 CPU Eigen KataGo 及 DLL、预训练网络、三档五子棋权重与 manifest、CPython runtime、Tcl/Tk、CPU PyTorch、Paramiko 及其依赖和报告等清单文件。仅克隆 Git 仓库不代表这些第三方/运行时资源都已存在。按照 `app/第三方说明.txt`、构建器的 `_required_files()` 和 `app/models/gomoku-checkpoints/manifest.json` 核对输入，再运行：

```powershell
.\runtime\python.exe -B tools/build_offline_zip.py
```

构建器会检查必需文件、权重轮次、ZIP CRC 和包内路径。输出为 `dist/棋习-Windows-x64-离线版.zip`。包烟测应在干净 Windows 环境解压后启动，分别检查本地双人五子棋、五子棋权重可用性、围棋 KataGo CPU 分析、棋谱存取及报告。单元测试不能代替此烟测。项目协作流程见 [贡献指南](../CONTRIBUTING.md)，源码入口见根目录 [README](../README.md)。`.env.example` 是供人参考的示例文本，程序不会加载 dotenv 或据此自动配置进程环境。界面约定见 [UI 组件](ui-components.md)，模块地图见 [代码索引](ai/INDEX.md)。

## 常见问题

- `py -3.12` 找不到解释器：安装 64 位 CPython 3.12 并确认 Python Launcher 可见。重新创建虚拟环境。
- `tkinter` 导入失败或初始化报 Tcl 错误：检查 Python 安装是否包含 Tcl/Tk。源码开发无需复制离线版 `runtime`。
- pip 找不到 PyTorch CPU 轮子或装入 CUDA 版：确认使用 64 位 CPython 3.12，并按项目依赖清单指定的 PyTorch 官方 CPU 安装源安装。离线包内自带的 CPU runtime 是独立产物。
- `npm.cmd` 不存在或 UI 构建找不到依赖：安装 Node 24，先在 `app/ui` 执行锁文件安装，再运行 `build`。检查 `npm.cmd --prefix app/ui ci` 是否成功。
- 浏览器提示未授权或服务无法连接：从 `app/desk.py` 启动正式应用，不要直接双击 `index.html`。本机页面依赖启动时注入的会话令牌和环回服务。
- `QIXI_LEGACY_UI` 设置后仍开 Edge：确保变量设置在启动 Python 的同一个进程环境中，且值精确为 `1`。
- 缺少 KataGo、DLL 或网络：核实资源文件与版本。开发安装脚本的 OpenCL 产物不可替代离线包清单里的 CPU Eigen 产物。
- 离线 ZIP 构建报告缺文件或 manifest 错误：查看构建器打印的相对路径，补齐对应发布资源并校验 manifest 的 50/125/200 轮次。不要把 `runtime` 的缺失当成 Git 克隆失败。
