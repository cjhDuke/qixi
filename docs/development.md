# 开发环境

本文面向从源码开始工作的 Windows 成员。仓库只保存轻量、项目专用的资产：源码、题库与许可、已编译的 `app/ui/glisse-controls.js`、配置、依赖锁文件和内置五子棋权重（约 38 MB）。Python 虚拟环境、PyTorch/CUDA、`node_modules`、KataGo 引擎与围棋网络、随包 `runtime/`、`dist/`、训练产物、日志和缓存不进入 Git，由环境检查脚本按需安装或由 Release 发布包补齐。

`requirements.txt` 固定 NumPy 1.26.4、PyTorch 2.5.0+cpu，并通过 `-r requirements-paramiko.txt` 引用 Paramiko 5.1.0 及其锁定依赖（bcrypt 5.1.0、cryptography 51.0.1、invoke 3.0.3、PyNaCl 1.6.2、cffi 2.1.1、pycparser 3.12）；`requirements-cuda.txt` 在相同版本上仅把 PyTorch 改为 2.5.0+cu121。环境检测允许只读复用外部兼容的 Python 3.12、PyTorch 2.5.x、NumPy 1.26.4+ 或 2.0.x；Paramiko 及其传递依赖采用锁定版本，在当前选定环境中版本完全匹配且实际导入成功时直接复用，缺失、版本不兼容或导入失败时，不修改外部环境，从随包离线 wheel 安装到项目 `.venv`。外部环境已有兼容 NumPy/PyTorch 时，项目 `.venv` 通过受控的 `qixi_runtime_layer.py` 只读追加外部 site-packages 与 DLL 搜索目录，再把锁定 Paramiko wheel 离线安装到 `.venv`。安装后用目标 `.venv` 实际导入验证，失败时以随包完整 SSH 依赖栈强制覆盖并再次验证。

## 环境与启动

- Windows 10/11 x64
- CPython 3.12 x64，安装时包含 Tcl/Tk（`app/desk.py` 使用 Tk）
- Node.js 24（含 npm，仅修改前端源码时需要）

在仓库根目录执行：

```powershell
py -3.12 -B -X utf8 tools/check_env.py
py -3.12 -B -X utf8 tools/check_env.py --install
```

`tools/check_env.py` 按显式指定（`--python` 或 `QIXI_PYTHON`）、项目 `.venv`、随包 `runtime`、当前解释器、`py --list-paths`、Conda 环境、uv 环境和 PATH/常见安装位置的顺序发现 Python 3.12。外部环境只读检测和复用，不会向 Conda 或全局 Python 安装包；默认只报告缺失项，加 `--install` 或按提示确认后才在项目 `.venv` 补齐 Python 依赖。仓库存在 `runtime/wheelhouse/paramiko/` 时，Paramiko 及传递依赖使用 `pip --no-index --find-links runtime/wheelhouse/paramiko` 离线安装到 `.venv`；发布包缺少或不匹配锁定 wheel 会直接报错，不会回退到联网安装。选定环境中 Paramiko 及依赖版本兼容且实际可导入时直接复用；缺失、版本不兼容或导入失败时离线安装到 `.venv`，安装后验证实际导入，失败则以完整随包 SSH 依赖栈强制覆盖。未检测到 NVIDIA 显卡时使用 `requirements.txt` 的 CPU 版 PyTorch；检测到 NVIDIA 显卡但当前只有 CPU 版 PyTorch 时提示安装 `requirements-cuda.txt` 的 CUDA 版（首次下载约 2.34 GB）；已有可用 CUDA 版与显卡驱动时只读复用。NVIDIA 驱动异常时提示更新驱动，可加 `--cpu` 强制按 CPU 检测。Paramiko 不可用时不会写就绪标记直接进入应用。仓库内已提交的 `app/ui/glisse-controls.js` 可直接运行，不需要先安装 `node_modules`。

发布包首次启动由 `tools/first_run.py` 负责图形引导：窗口按屏幕大小居中显示，操作按钮固定在底部，检测说明较长时在内部滚动；环境探测子进程在 Windows 下通过 `CREATE_NO_WINDOW` 隐藏控制台。引导显示检测进度，复用本机可用且兼容的 Python/PyTorch/Paramiko 环境；缺少依赖时展示缺失项、安装位置和预计下载量，用户确认后自动在项目 `.venv` 安装，并通过 pip 的 raw 进度输出动态显示当前文件进度、阶段进度与离线 wheel 准备情况。仅缺 Paramiko 时整条安装链路不访问网络；只缺 PyTorch 时才联网。安装完成后会先对目标 `.venv` 实际导入验证 Paramiko 及依赖，失败时用随包完整 SSH 依赖栈强制覆盖并重新验证，再验证 Python 与 PyTorch；成功写入 UTF-16 编码的 `.qixi-launcher.txt`（解释器路径、`runtime-tcl` 或 `default` 模式、版本标识）。`启动棋习.vbs` 与 `备用启动.cmd` 在标记有效时直接启动 `app/desk.py`，不再执行任何环境检测；标记不存在或解释器路径失效时才重新进入首次引导。

`CPU版`固定按 CPU 检测与安装 `requirements.txt`；`NVIDIA版`优先只读复用已有可用 CUDA 环境，显卡存在但只有 CPU PyTorch 时提示安装 CUDA 版，没有 NVIDIA 显卡时提示建议换 CPU 版并允许按 CPU 模式继续，CUDA 驱动不可用时提示更新驱动或切换 CPU 模式。发布包内的轻量 `runtime/` 仅提供 Bootstrap 能力：兼容且可导入的外部环境可直接复用，否则由项目 `.venv` 承载，PyTorch 安装在 `.venv` 或通过受控环境层只读复用外部环境，Paramiko 及依赖从随包 wheel 离线安装到 `.venv` 并做实际导入验证。应用先尝试打开 Edge 的本机窗口，启动失败时使用 Tk。只有修改 `app/ui/components.jsx` 或共享动效源码时，才需要在仓库根目录执行 `npm.cmd --prefix app/ui ci` 安装依赖，再用 `npm.cmd --prefix app/ui run build` 重新生成界面组件。`-B` 禁止写入 `.pyc`，`-X utf8` 启用 Python UTF-8 模式。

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

当前开发依赖和发布包按需安装的 PyTorch 使用 2.5.0。该版本受 CVE-2025-32434 影响。评测及应用导入功能只应读取团队确认来源的权重。上游在 2.6.0 修复了此问题，升级时应同步验证开发依赖、发布包依赖及现有权重。 [PyTorch 官方安全公告](https://github.com/pytorch/pytorch/security/advisories/GHSA-53q9-r3pm-6pq6)

## KataGo 与发布包

`app/setup_katago.py` 面向开发环境，下载 KataGo v1.16.3 的 CPU Eigen 与 CUDA 12.1／cuDNN 8.9.7 Windows x64 引擎以及围棋网络。CUDA 引擎保存为 `katago-cuda.exe`，CPU Eigen 保存为 `katago.exe` 并作为回退。五子棋本地双人及其他无需围棋 AI 的流程不要求安装/使用 KataGo；`py -3.12 -B -X utf8 tools/check_env.py` 会列出缺少的引擎、配置和网络，并给出安装入口。使用围棋 AI 才需要对应引擎和网络。

需要准备本机 KataGo 时，从仓库根目录运行：

```powershell
py -3.12 -B -X utf8 app/setup_katago.py
```

该脚本会将下载的文件解压到 `app/models/katago/`，并覆盖其中的同名引擎与 DLL；如目录里已有自定义版本，请先备份。运行时会先检查 NVIDIA 驱动和 CUDA 设备，条件满足且 `katago-cuda.exe` 存在时优先使用 CUDA；驱动、CUDA 运行库或引擎初始化失败时自动改用 `katago.exe` CPU 回退。CUDA 引擎需要本机可用的 CUDA 12 运行库与 cuDNN 8 运行库；程序会把随包目录和 PyTorch 的 `torch/lib` 加入子进程 DLL 搜索路径。远程连接始终使用镜像预装的 KataGo，不受此选择影响。官方发布链接和 SHA-256 记录在 `app/setup_katago.py` 与 [第三方说明](../app/第三方说明.txt)。

发布包构建器 `tools/build_offline_zip.py` 按运行环境构建两个发布版：

- `cpu`（`棋习-Windows-x64-CPU版.zip`）：包含源码、预编译界面、题库、内置五子棋权重（第 3、20、80、98、200 轮）、普通启动脚本、`tools/check_env.py`、`tools/first_run.py`、`tools/paramiko_wheels.py`、依赖锁文件、锁定的 Paramiko 离线 wheel、CPU Eigen KataGo 与围棋网络，以及轻量 CPython `runtime/`（Tcl/Tk、venv、ensurepip 与 `_bundled/pip-*.whl`）。不含 PyTorch/CUDA，不携带 `requirements-cuda.txt`、`启动棋习-GPU.vbs`、`app/training_resume.py` 或 `runtime/gpu-*`；保留 `app/triton_fcn.py` 源代码，供远程 GPU 训练自动上传。
- `nvidia`（`棋习-Windows-x64-NVIDIA版.zip`）：在 CPU 版共享资源基础上加入 CUDA 依赖锁、GPU 启动器、续训模块、`katago-cuda.exe` 及 `runtime/gpu-*`，包内 `release-profile.json` 标记为 `nvidia`，首次启动按 NVIDIA 显卡准备 CUDA 版 PyTorch。即使 CUDA 引擎不可用，包内仍保留 `katago.exe` 作为 CPU 回退。

仅克隆 Git 仓库不代表这些第三方/运行时资源都已存在。源码树需备齐 CPU Eigen KataGo 及 DLL、预训练网络、`runtime/` 与报告等清单文件。`runtime/` 需同时包含 Python 的 SSL/socket/hashlib 动态库（首次安装 PyTorch 需要 HTTPS）、Tcl/Tk 与 `_tkinter`、`Lib/venv`、`Lib/ensurepip` 与 `_bundled/pip-*.whl`。另外，`runtime/wheelhouse/paramiko/` 必须包含 `requirements-paramiko.txt` 锁定的 7 个 Windows x64 / CPython 3.12 wheel；该目录与 `runtime/` 一样不进入 Git，可先下载：

```powershell
.\.venv\Scripts\python.exe -B -m pip download --only-binary=:all: --platform win_amd64 --python-version 312 --implementation cp --abi cp312 -r requirements-paramiko.txt -d runtime\wheelhouse\paramiko
```

`runtime/Lib/site-packages` 中不得包含 `torch`、`torchgen`、`functorch`、`nvidia`、`cuda`、`triton` 等大运行库；若存在 `python312._pth`，必须列出 `Lib`、`Lib/site-packages` 与 `import site`，以便 runtime 能导入 tkinter、venv、ensurepip，并让 `.venv/Lib/site-packages` 进入 `sys.path`。构建器会拦截缺失或不匹配的 Paramiko 离线 wheel、缺失的 pip wheel、不完整 runtime、归档中的缓存、`.venv`、本地标记和个人运行数据。准备完成后运行：

```powershell
py -3.12 -B tools\build_offline_zip.py --variant all
```

只构建某一个版本时可用 `--variant cpu` 或 `--variant nvidia`。输出位于 `dist/`，两个 ZIP 的归档路径、发布标识、权重轮次、ZIP CRC、KataGo、轻量 runtime 能力与缓存排除都会在落盘前校验。包烟测应在干净 Windows 环境解压后启动，分别检查首次检测/复用/自动安装/动态进度/免检测二次启动，以及本地五子棋权重、围棋 KataGo CPU 分析、棋谱存取和报告；CPU 版与 NVIDIA 版需分别验证。单元测试不能代替此烟测。项目协作流程见 [贡献指南](../CONTRIBUTING.md)，源码入口见根目录 [README](../README.md)。`.env.example` 是供人参考的示例文本，程序不会加载 dotenv 或据此自动配置进程环境。界面约定见 [UI 组件](ui-components.md)，模块地图见 [代码索引](ai/INDEX.md)。

## 常见问题

- `py -3.12` 找不到解释器：安装 64 位 CPython 3.12 并确认 Python Launcher 可见，再运行 `py -3.12 -B -X utf8 tools/check_env.py --install` 创建项目 `.venv`。
- `tkinter` 导入失败或初始化报 Tcl 错误：检查 Python 安装是否包含 Tcl/Tk；`tools/check_env.py` 会在创建虚拟环境前报告该缺失。源码开发无需复制发布包 `runtime`。
- PyTorch 或 NumPy 缺失、版本不符，或 NVIDIA 机器仍只有 CPU 版 PyTorch：运行 `py -3.12 -B -X utf8 tools/check_env.py` 查看计划，再用 `--install` 安装到 `.venv`。没有 NVIDIA 显卡时使用 `requirements.txt`，检测到 NVIDIA 显卡时使用 `requirements-cuda.txt`；`--python PATH` 或 `QIXI_PYTHON` 可指定其他位置的 Python 环境；发布包自带的轻量 runtime 不包含 PyTorch。
- 首次启动没有再次检测或想重新选择环境：删除项目根目录的 `.qixi-launcher.txt`（移到回收站）后重新双击启动即可进入引导；已有 `.venv` 会继续被复用。
- `npm.cmd` 不存在或 UI 构建找不到依赖：只有修改前端源码时才需要安装 Node 24，然后执行 `npm.cmd --prefix app/ui ci` 与 `npm.cmd --prefix app/ui run build`。运行已提交的界面组件不需要 Node。
- 浏览器提示未授权或服务无法连接：从 `app/desk.py` 启动正式应用，不要直接双击 `index.html`。本机页面依赖启动时注入的会话令牌和环回服务。
- `QIXI_LEGACY_UI` 设置后仍开 Edge：确保变量设置在启动 Python 的同一个进程环境中，且值精确为 `1`。
- 缺少内置五子棋权重：`app/models/gomoku-checkpoints/` 的 manifest 与内置权重属于仓库文件，从 Git 恢复即可；`tools/check_env.py` 会列出缺失文件。
- 缺少 KataGo、DLL 或网络：运行 `tools/check_env.py` 查看缺失项，开发环境可用 `app/setup_katago.py`；其 OpenCL 产物不可替代发布包清单里的 CPU Eigen 产物。
- 发布 ZIP 构建报告缺文件或 manifest 错误：查看构建器打印的相对路径，补齐对应发布资源并校验 manifest 的 3/20/80/98/200 轮次。两个版本都需要具备 `Lib/venv`、`Lib/ensurepip`、`_bundled/pip-*.whl`、Tcl/Tk 与 KataGo 的轻量 `runtime`。
