<div align="center">

# 棋习 · Qixi

**Windows x64 离线围棋与五子棋 AI 陪练、可视化训练与可解释复盘桌面应用**

[![Platform](https://img.shields.io/badge/Platform-Windows%2010%2F11%20x64-0078D6?logo=windows&logoColor=white)](https://github.com/cjhDuke/qixi/releases)
[![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](docs/development.md)
[![PyTorch](https://img.shields.io/badge/PyTorch-CPU%20%2F%20NVIDIA-EE4C2C?logo=pytorch&logoColor=white)](docs/development.md)
[![Engine](https://img.shields.io/badge/Go%20Engine-KataGo-2E7D32)](docs/development.md)
[![Release](https://img.shields.io/badge/Release-v1.1.0-9C4D34)](https://github.com/cjhDuke/qixi/releases/tag/v1.1.0)
[![Tests](https://img.shields.io/badge/Tests-614%20tests-2EA44F?logoColor=white)](tests/)

[界面一览](#-界面一览) · [核心特性](#-核心特性) · [系统架构](#-系统架构) · [快速上手](#-快速上手) · [开发与测试](#-开发与测试) · [版本记录](#-版本记录)

</div>

---

**棋习（Qixi）** 是一款面向 Windows x64 的离线围棋与五子棋桌面应用。它把 **人机对弈、实时胜率、可解释复盘、残局练习、错题本、棋谱库、五子棋可视化训练室** 整合在同一个温润宣纸风格的 Liquid Glass 窗口中。既可以完全使用本地模型和 KataGo 离线陪练，也可以在兼容 NVIDIA 显卡上启用 **本机 CUDA 加速训练与断点续训**，或通过 **SSH 密码直连远程 GPU** 完成对局分析、五子棋自对弈训练、实时模型评估与围棋 KataGo 官方贡献；提供 **CPU 版 / NVIDIA 版** 两个发布包，首次启动自动检测环境并按需引导安装。

## 🖼 界面一览

### 1. 对局室 · 多尺寸五子棋、围棋陪练与实时胜率
> 顶栏集成 **「启动/关闭 AI」**、**「远程算力」**、**「残局练习」** 与 **「错题本」**；支持离线本地模型与远程 GPU，围棋接 KataGo，五子棋使用多尺寸 FCN + MCTS。截图中为使用自选 `4854cc…` 模型的 15 路对局，右侧同步显示最近分析胜率、棋种/模型/执子信息与离线音效、棋盘材质；底部支持悔棋、手数编号和 SGF 导出。

<p align="center">
  <img src="docs/images/play.png" alt="棋习对局室：使用自选 4854cc 模型的 15 路五子棋，实时胜率 42% 与远程算力已连接" width="92%">
</p>

### 2. 棋谱复盘 · 推荐变化、热力图与鼠标悬停变化图
> 复盘模式支持整局胜率曲线、AI 候选热力图、1–6 个推荐变化与「持续分析」。**鼠标悬停在右侧任意候选点上，棋盘会立即叠加带编号的 1–6 手变化图（PV）**，离开即恢复原局；点击可固定变化，也可以直接在棋盘独立试下、收录关键手或从此处重下。

<p align="center">
  <img src="docs/images/review.png" alt="棋习棋谱复盘：第 8 手胜率曲线、AI 热力图与 6 个推荐变化" width="92%">
</p>

<p align="center">
  <img src="docs/images/review-variation.png" alt="鼠标悬停 G10 候选点后，棋盘直接叠加编号 1-6 的推荐变化图" width="92%">
</p>

### 3. 训练室 · 五子棋 9–15 路混训可视化
> 训练室包含 **运行概览、自我对弈、模型推理、数据管理、网络训练、模型评估、算力监控、历史记录** 八个阶段。运行概览展示当前模型、累计对局/样本、批次损失、晋级评分、Elo、重复局面与 RL 流水线；训练进行时各阶段会实时刷新，并可随时停止。

<p align="center">
  <img src="docs/images/training-room.png" alt="棋习训练室运行概览：9-15 路混训、当前 1614 Elo、远程 GPU 与训练流水线" width="92%">
</p>

<p align="center">
  <img src="docs/images/training-selfplay.png" alt="自我对弈阶段：棋盘随当前观察局在 9-15 路间切换并显示落子候选概率" width="92%">
</p>

<p align="center">
  <img src="docs/images/training-inference.png" alt="模型推理阶段：下一手搜索快照，展示搜索先验、访问次数与访问占比" width="92%">
</p>

<p align="center">
  <img src="docs/images/training-monitor.png" alt="算力监控：区分本地 CPU 与远程 GPU CUDA，显示推理路径、并行度、局面吞吐与 GPU 利用率" width="92%">
</p>

### 4. 训练报告 · 逐轮 Elo、换色战绩与分尺寸诊断
> 每轮训练都会记录 **综合 Elo、对起始模型与上一版的胜和负、随机落子基准、独立开局数、重复局面、平均手数、损失曲线和分尺寸统计**。每轮按尺寸留出约 10% 新样本做中途验证并采用验证损失最佳的 epoch；对上一版先下 36 局，接近均势时加赛 12 局，得分率不低于 52% 才晋级；Elo 不保证每轮单调上升，报告按轮展示各轮是否晋级及其与上一版的直接交手结果。训练完成后在这里核对并提交，只保留最强权重和完整训练记录。

<p align="center">
  <img src="docs/images/training-report.png" alt="棋习训练报告：9-15 路混训 1594 到 1614 Elo、逐轮结果与训练诊断" width="92%">
</p>

### 5. 模型与 Elo · 模型列表、独立评估与对弈切换
> 训练室模型列表汇总内置权重、自训权重和随机落子基准，显示综合 Elo 与评分依据，并支持重新评估、设为起始模型、加入对弈与权重导入。CPU 与远程 GPU 执行的任务都会在界面中标明当前计算设备和推理路径。

<p align="center">
  <img src="docs/images/model-eval.png" alt="棋习模型列表与综合 Elo：内置权重、自训模型与随机落子基准" width="92%">
</p>

### 6. 远程算力 · SSH 密码直连与按需环境准备
> 点击「远程算力」粘贴 SSH 命令和密码即可连接远端 GPU，首次及变更连接都会核对 SHA-256 主机指纹；可分别勾选 **对局与分析、五子棋训练、围棋官方贡献**，按需检测并准备 CUDA / OpenCL / ROCm 环境。远程训练结束后仍可继续使用远程分析，或一键切回本机。

<p align="center">
  <img src="docs/images/remote-compute.png" alt="棋习远程算力弹窗：SSH 命令与密码直连、主机指纹、任务勾选与按需依赖准备" width="92%">
</p>

### 7. 残局练习、错题本与棋谱库
> 内置 9/15 路五子棋与 9/19 路围棋残局题库，支持自定义题包 JSON 导入导出和通关筛选；错题本可自动或手动收录、重做与掌握标记；棋谱库统一管理围棋和五子棋对局，支持按棋种/状态筛选、继续对局、复盘和分支管理。

<table>
<tr>
<td width="33%"><img src="docs/images/puzzle-bank.png" alt="残局练习题库：多棋种、难度与进度筛选" width="100%"></td>
<td width="33%"><img src="docs/images/mistakes.png" alt="错题本：自动收录、状态筛选与重做" width="100%"></td>
<td width="33%"><img src="docs/images/game-library.png" alt="棋谱库：对局记录、模型信息、打开与复盘" width="100%"></td>
</tr>
</table>

---

## ✨ 核心特性

| 模块 | 功能亮点 |
| --- | --- |
| **围棋（9 路 / 19 路）** | 本地双人、KataGo 离线陪练与远程分析；连续停着后可标记死子并按面积数子（白贴 7.5 目）；实时复用引擎胜率绘制黑/白双胜率曲线。 |
| **五子棋（9–15 路）** | 内置 1694 Elo 最强自训权重（第 98 轮）与第 3 / 20 / 80 / 200 轮多尺寸 FCN 权重，支持单模型 9–15 路混训与自选权重；统一多尺寸 FCN + MCTS，支持连珠禁手、开局悔棋次数限制、离线 Web Audio 音效和 5 套棋盘材质。 |
| **对弈与实时胜率** | 黑白互补胜率同屏展示，支持中途续下自动补全曲线、AI 开关、沉浸模式、模型选择、悔棋、手数编号与统一 SGF 导出。 |
| **复盘与悬停变化图** | 1–6 个推荐变化、候选热力图、**鼠标悬停即时叠加编号变化图**、点击固定变化、持续分析流式采样、棋盘独立试下、关键手收录和分支重下。 |
| **训练室与训练报告** | 8 个训练阶段可视化、自对弈动态棋盘、下一手搜索快照、网络损失/批次进度、模型推理与评估、算力监控和历史记录；评估阶段实时显示当前棋盘、局数、胜和负与进度，报告展示逐轮 Elo、胜和负、重复局面、开局多样性、损失曲线与分尺寸统计。 |
| **9–15 路混训与综合 Elo** | 单模型覆盖 9–15 路，按尺寸分组自对弈与组批；每轮 8 个 epoch、约 10% 留出验证和中途选优；综合 Elo 同时与随机落子、内置基准、起始模型和上一版对比，对上一版得分率不低于 52% 才晋级，并保留旁支搜索、未晋级轮次回放和回滚等诊断。 |
| **本机 CUDA 训练** | 本机最高支持 100 轮混训与断点续训；可选 Triton 融合推理、CUDA Graph、4 个搜索 actor、GPU 端样本变换和 FP32 参数更新，训练室显示推理路径、更新精度与预计完成时间。 |
| **CPU / NVIDIA 双版本** | 提供 CPU 版与 NVIDIA 版两个 Windows 离线发布包；首次启动自动检测 Python、PyTorch、NumPy 与 Paramiko，能复用就复用，不兼容或缺失时请确认后安装到项目 `.venv` 并显示动态进度，成功后不再重复检测。 |
| **远程算力** | SSH 命令 + 密码直连、SHA-256 主机指纹校验、任务独立勾选；按需准备 CUDA / OpenCL / ROCm，支持远端五子棋混训、对局分析、KataGo 官方贡献；兼容 SSH 别名。 |
| **残局练习与错题本** | 9/15 路五子棋与 9/19 路围棋题库、自定义题包 JSON 导入导出、进度筛选、错题自动/手动收录、重做与掌握状态。 |
| **棋谱库与统一 SGF** | 统一管理围棋和五子棋对局，支持筛选、打开、复盘、分支与模型信息；SGF 支持 GM[1]/GM[4] 导入导出。 |

---

## 🏗 系统架构

棋习采用 **Python 核心逻辑 + 本机安全环回服务 + Edge 应用窗口** 的轻量桌面架构；若系统未安装 Edge，自动回退至内置 Tkinter 界面。训练、对弈分析与官方贡献都在同一套界面中呈现，本地 CPU 与远端 GPU 的差异会直接显示在训练室和算力监控中。

```mermaid
flowchart LR
  subgraph UI["前端呈现层 · Edge App 窗口 / app/ui"]
    A["Canvas 棋盘引擎<br/>热力图 + 悬停变化图 + 自对弈棋盘"]
    B["Glisse / React 控件<br/>对局、复盘、题库、训练室与报告"]
    C["SVG 图表<br/>实时/复盘胜率、Elo 与训练损失"]
  end

  subgraph Bridge["本机安全桥接层 · 127.0.0.1"]
    D["web_host.py<br/>随机端口 + Session Token + CSP"]
    E["web_desk.py<br/>状态快照与动作分发"]
  end

  subgraph Core["Python 核心与 AI 推理"]
    F["desk.py / game_library.py<br/>对局状态、存档、分支与模型管理"]
    G["rules.py / coach.py<br/>棋规判定、教练提示与复盘分析"]
    H["az.py<br/>多尺寸 FCN + MCTS · CPU / CUDA"]
    I["engines.py<br/>KataGo 9×9 / 19×19 围棋引擎"]
    J["training*.py<br/>9–15 路混训、综合 Elo 与训练报告"]
  end

  subgraph Remote["可选 · 远程 GPU 主机（SSH）"]
    K["remote_worker.py<br/>对局分析 / 五子棋混训 / 官方贡献"]
  end

  UI <-->|"HTTP + JSON（仅环回）"| Bridge
  Bridge <--> Core
  G --> H
  G --> I
  J --> H
  Core <-->|"SSH 命令 + 密码直连"| K
```

- 训练与评测口径详见 [本机训练说明](docs/local-training.md)、[强化学习可视化](docs/rl-visualization.md) 与 [远程算力说明](docs/remote-compute.md)。
- 代码结构详见 [系统架构](docs/architecture.md)、[内部界面接口](docs/api.md) 与 [界面组件说明](docs/ui-components.md)。

---

## 🚀 快速上手

### 方式一：直接运行 Windows 发布包（推荐）

从 [棋习 v1.1.0 Release](https://github.com/cjhDuke/qixi/releases/tag/v1.1.0) 按电脑配置选择一个压缩包：

| 版本 | 附件 | 适用场景 |
| --- | --- | --- |
| **CPU 版** | `qixi-v1.1.0-windows-x64-cpu.zip` | 没有 NVIDIA 显卡或不需要 CUDA 的电脑；缺失时自动准备 CPU 版 PyTorch，已有的兼容 PyTorch 环境会直接复用 |
| **NVIDIA 版** | `qixi-v1.1.0-windows-x64-nvidia.zip` | 有 NVIDIA 显卡的电脑；优先复用本机已有的兼容 CUDA 环境，缺失时自动准备 CUDA 版 PyTorch |

CPU 版不携带 CUDA 依赖锁、GPU 启动器、续训模块、CUDA KataGo 与 `runtime/gpu-*`；这些 NVIDIA 专用文件只放入 NVIDIA 版。两版都包含普通启动器、共享模型、界面、远程算力支持、CUDA/CPU KataGo 回退能力，以及用于远端 GPU 训练上传的 `app/triton_fcn.py`。

1. 将压缩包**完整解压**到任意本地目录（保持 `启动棋习.vbs`、`app/`、`runtime/` 与同目录资源相对位置不变）。
2. 首次双击 **`启动棋习.vbs`**：先显示环境检测窗口，窗口会按屏幕自适应，说明区可滚动并固定底部操作按钮；Windows 环境探测不再弹出黑色控制台窗口。当前选定环境（包括项目 `.venv`、Conda、uv、PATH 等）已有版本兼容且能实际导入的 Python 3.12、PyTorch、NumPy、Paramiko 及依赖时直接复用，不重复安装。Paramiko 缺失、版本不兼容或导入失败时，从随包离线 wheel 安装到项目 `.venv`，不访问网络并显示逐文件安装进度；如果外部环境已有兼容 NumPy/PyTorch，则通过项目 `.venv` 中的受控环境层只读复用，不修改外部环境。安装后会实际导入验证目标 `.venv`，失败时用随包完整 SSH 依赖栈强制覆盖。缺少 PyTorch 时才需要联网（CPU 版约 200 MB，CUDA 版约 2.34 GB）。NVIDIA 版在未检测到显卡或驱动不可用时，会提示改用 CPU 版或选择 CPU 模式继续。
3. 首次启动或安装成功后写入 `.qixi-launcher.txt`，之后双击启动会直接打开棋习，不再重复检测。若要重新检测环境，把 `.qixi-launcher.txt` 移到 Windows 回收站后再启动。系统禁用 Windows Script Host 时，可双击 **`备用启动.cmd`**。两个包均内置轻量 CPython 3.12（含 Tcl/Tk、venv、ensurepip 与 pip 引导）、KataGo CPU Eigen、围棋网络、内置五子棋权重、题库、已编译界面和锁定的 Paramiko 及传递依赖离线 wheel，不打包 PyTorch/CUDA/cuDNN 大运行库。
4. 普通启动器在 CUDA 版 PyTorch 就绪时会自动使用本机 CUDA；已有独立 CUDA 环境时可使用 NVIDIA 版的 **`启动棋习-GPU.vbs`** 指定环境，并在配套 Triton 存在时启用融合加速。本机 KataGo 会在 NVIDIA CUDA 可用时优先使用 `katago-cuda.exe`，启动或首次查询失败时自动回退 CPU；远程连接仍使用镜像自带 KataGo。第 98 轮权重已加入内置模型列表，`app/runs/gomoku-98-500/` 同时保留 500 局独立评测记录。
5. 更多说明见根目录 [先读我.txt](先读我.txt) 与 [开发指南](docs/development.md)。

### 方式二：从源码运行

**环境要求**：Windows 10/11 x64、Python 3.12（含 Tcl/Tk）；若需修改 React/Glisse 前端源码，另需 Node.js 24 与 npm。

```powershell
git clone https://github.com/cjhDuke/qixi.git
Set-Location qixi

py -3.12 -B -X utf8 tools/check_env.py
py -3.12 -B -X utf8 tools/check_env.py --install
```

> **提示**
> - 仓库只提交轻量、项目专用的资产：题库与许可、已打包的界面组件、配置、依赖锁文件和内置五子棋权重。Python 虚拟环境、PyTorch/CUDA、`node_modules`、KataGo、随包 `runtime/` 与 `dist/` 不进入 Git。
> - `tools/first_run.py` 是发布包首次启动的图形引导：检测已有 Python 3.12/PyTorch/Paramiko 环境，版本兼容且实际可导入时直接复用，缺失、不兼容或导入失败时自动安装到项目 `.venv`，提供下载与离线安装进度、导入验证、失败覆盖重试与 `.qixi-launcher.txt` 就绪标记。两个发布包均携带 `requirements-paramiko.txt` 锁定的离线 wheel 作为兜底。`tools/check_env.py` 提供同一套发现与安装计划，也支持 `--python 路径` 或 `QIXI_PYTHON` 指定环境；外部 Conda、uv、PATH 环境不会被写入依赖。
> - 检查通过后双击 `启动棋习.vbs`，或使用检测结果选中的解释器运行 `app\desk.py`。需要补齐依赖时脚本会创建项目 `.venv`，之后可用 `.\.venv\Scripts\python.exe -B -X utf8 app\desk.py`。
> - 首次启用围棋 KataGo AI 或排查 OpenCL/CPU 引擎问题，请参阅 [开发指南](docs/development.md)。
> - 如需调试传统 Tkinter 界面，可参考 [.env.example](.env.example) 设置 `QIXI_LEGACY_UI=1`。

### 方式三：连接 SSH 远程算力

1. 在棋习顶栏打开「远程算力」，粘贴服务商提供的 SSH 命令并输入登录密码。首次连接或主机变更时，先核对界面显示的 SHA-256 主机指纹，再继续连接。
2. 按用途勾选 **对局与分析、五子棋训练、围棋官方贡献**；未勾选的任务保持原有设置，正在运行的任务不会自动迁移。
3. 只参与 KataGo 官方贡献时可取消「对局与分析」，已经能通过 CUDA 正常贡献的主机不需要额外安装 OpenCL；远程围棋分析需要自动模式时，仅在 CUDA/cuDNN 官方包完全匹配时选择对应版本，无法确认时停止并提示，不会擅自回退到 OpenCL。
4. 五子棋远程混训可选择 CPU、NVIDIA CUDA 12.4 或 AMD ROCm 6.2 环境；Intel XPU 训练尚未接入。所有下载和安装均需用户确认后开始，服务器驱动与 SSH 服务需预先提供。
5. 远程训练使用当前工作端协议并校验 `mixedTraining` 与每帧 `boardSize`，旧工作端会被拒绝并提示更新。关闭棋习不会关闭计费实例，请及时在云平台释放资源。

完整的远端准备条件、数据位置与故障排查见 [远程算力说明](docs/remote-compute.md)。

---

## 🛠 开发与测试

```powershell
# 1. 前端组件依赖安装与打包（仅修改 app/ui/components.jsx 后执行；运行已提交界面不需要）
npm.cmd --prefix app/ui ci
npm.cmd --prefix app/ui run build
node --test tests/*.js

# 2. 运行全部 Python 回归测试
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -v

# 3. 构建 CPU 版与 NVIDIA 版发布包（需备齐轻量 runtime/ 与 CPU Eigen KataGo）
py -3.12 -B tools\build_offline_zip.py --variant all
```

- 发布时完整 Python 回归为 **614 项通过、8 项跳过**；前端 Node 交互测试 **107 项通过**。
- 两个离线包通过构建校验：必需文件、发布标识、权重轮次、7 个 Paramiko wheel、CRC 完整性，以及不携带 PyTorch/CUDA 与运行数据。
- 日常验收使用 `.\.venv\Scripts\python.exe -B -X utf8 app\desk.py` 打开 Edge Web 界面；不要在每次验收时都构建 ZIP。

---

## 📂 项目结构

| 路径 | 职责说明 |
| --- | --- |
| `启动棋习.vbs` / `启动棋习-GPU.vbs` / `备用启动.cmd` | Windows 一键启动入口；普通环境引导与本机 CUDA 训练（GPU 启动器仅随 NVIDIA 版提供） |
| `app/desk.py`、`app/web_host.py`、`app/web_desk.py` | 桌面主控、本机安全环回服务与前后端桥接 |
| `app/rules.py`、`app/engines.py`、`app/az.py`、`app/coach.py`、`app/sgf.py` | 围棋/五子棋（含连珠禁手）规则、KataGo 适配、原生多尺寸 FCN + MCTS 搜索、教练分析与统一 SGF |
| `app/training*.py`、`app/cloud_training.py`、`app/remote_*.py`、`app/ssh_password.py` | 训练室、KataGo 官方贡献、SSH 远程算力直连与远端依赖自动准备 |
| `app/puzzles.py`、`app/mistakes.py`、`app/game_library.py` | 残局题库（含自定义题包）、错题本与本地棋谱库 |
| `app/ui/` | 页面布局、Liquid Glass 暖白玻璃样式、Canvas 多材质棋盘、Web Audio 音效与 React/Glisse 打包产物 |
| `app/models/gomoku-checkpoints/`、`app/runs/` | 内置多尺寸 FCN 五子棋权重（含附带的最强自训权重）与训练评测报告数据 |
| `tests/`、`tools/` | Python / Node.js 自动化回归测试、首次环境引导、远程算力 worker 与发布 ZIP 打包脚本 |
| `docs/`、`docs/images/` | 架构设计、接口文档、开发指南、发布说明与真实界面截图 |

---

## 📌 版本记录

- **最新版本**：[v1.1.0 发布说明](docs/releases/v1.1.0.md) — 与 v1.0.0 相比：
  - **远端混训继续提速与稳定化**：每轮 8 个 epoch、留出验证选优、未晋级回放保留，统一 64 次搜索，晋级赛扩展到 36 局首测与最多 48 局加赛；远端三轮实测 Elo 从 1694 连续提升到 1703、1723。
  - **评估过程全程可视化**：模型评估和训练阶段实时显示当前棋盘、局数、执色和胜负统计；训练室不再重复展示模型列表。
  - **CPU / CUDA 执行优化**：本机 CPU 训练最多使用 8 个 PyTorch 线程，CPU 推理使用 BatchNorm 融合副本；远端 CUDA 加速、并行搜索与推理路径监控同步增强。
  - **启动与引擎修复**：修复 `启动棋习.vbs` 的 Tcl/Tk 环境变量问题；本机 KataGo 在 CUDA 可用时优先使用 GPU 并在失败时回退 CPU。
- **历史版本**：[v1.0.0](https://github.com/cjhDuke/qixi/releases/tag/v1.0.0) · [v0.10.0](https://github.com/cjhDuke/qixi/releases/tag/v0.10.0) · [v0.9.1](https://github.com/cjhDuke/qixi/releases/tag/v0.9.1) · [v0.9.0](https://github.com/cjhDuke/qixi/releases/tag/v0.9.0) · [v0.8.0](https://github.com/cjhDuke/qixi/releases/tag/v0.8.0) · [v0.7.0（发布说明）](docs/releases/v0.7.0.md) · [v0.6.0](docs/releases/v0.6.0.md) · [v0.5.1](docs/releases/v0.5.1.md) · [v0.5.0](docs/releases/v0.5.0.md) · [v0.4.0](docs/releases/v0.4.0.md) · [v0.3.0](docs/releases/v0.3.0.md) · [v0.2.0](docs/releases/v0.2.0.md) · [v0.1.0](docs/releases/v0.1.0.md)
- **完整差异**：[v1.0.0...v1.1.0](https://github.com/cjhDuke/qixi/compare/v1.0.0...v1.1.0)
- **后续规划**：详见 [路线图](docs/roadmap.md)

---

## 🤝 参与协作与致谢

- 协作流程、分支命名与提交规范见 [贡献指南](CONTRIBUTING.md) 与 [GitHub 设置指南](docs/github-setup.md)；AI 协作约定见 [AGENTS.md](AGENTS.md)。
- 第三方组件与开源许可声明见 [离线组件说明](app/第三方说明.txt) 及 [界面许可声明](app/ui/THIRD-PARTY-NOTICES.txt)。
