<div align="center">

# 棋习 · Qixi

**离线 Windows 围棋与五子棋 AI 陪练、渐进式教练与可解释复盘桌面应用**

[![Platform](https://img.shields.io/badge/Platform-Windows%2010%2F11%20x64-0078D6?logo=windows&logoColor=white)](https://github.com/cjhDuke/qixi/releases)
[![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](docs/development.md)
[![PyTorch](https://img.shields.io/badge/PyTorch-CPU%20%2F%20CUDA-EE4C2C?logo=pytorch&logoColor=white)](docs/architecture.md)
[![Engine](https://img.shields.io/badge/Go%20Engine-KataGo-2E7D32)](docs/development.md)
[![Release](https://img.shields.io/badge/Release-v0.7.0-9C4D34)](docs/releases/v0.7.0.md)
[![Tests](https://img.shields.io/badge/Tests-340%2B%20passing-2EA44F)](tests/)

[界面一览](#-界面一览) · [核心特性](#-核心特性) · [系统架构](#-系统架构) · [快速上手](#-快速上手) · [开发与测试](#-开发与测试) · [版本记录](#-版本记录)

</div>

---

**棋习（Qixi）** 是一款专为课程学习、算法演示与棋类训练打造的 **Windows x64 桌面应用**。它将 **人机对弈**、**实时双胜率追踪**、**渐进式 AI 教练**、**复盘候选热力图** 与 **本地棋谱库** 整合在同一个温润宣纸风格的 Liquid Glass 窗口中，首次补齐 PyTorch 依赖后即可**无需联网、无需 API Key** 使用完整功能。

## 🖼 界面一览

### 1. 对局室 · 15 路原生 FCN 五子棋、实时胜率与沉浸/调试入口
> 全新顶栏集成 **「启动/关闭 AI」状态指示开关**、**「远程算力」**、**「残局练习」与「错题本」** 入口；标题栏提供 **「进入沉浸」** 放大棋盘与 **「模型调试」** 参数/权重面板；右侧支持实时胜率开关、纯离线 Web Audio 音效与 **5 套材质棋盘样式**（本榧金纹 / 古韵红木 / 青花釉瓷 / 鎏金汉白玉 / 大漆描金），底部工具栏支持悔棋、手数编号与统一 SGF 导出。

<p align="center">
  <img src="docs/images/play-live-winrate.png" alt="棋习 v0.7.0 对局室：15路原生FCN五子棋、顶栏AI开关、远程算力、沉浸模式与多材质棋盘" width="92%">
</p>

### 2. 棋谱复盘 · 推荐变化、独立试下、持续分析与关键手收录
> 切入复盘模式后，除整局胜率曲线与 **AI 候选点热力图** 外，新增 **「推荐变化」**（1–6 个候选着法调节、悬停预览、点击固定变化）、**「持续分析」** 流式采样与 **直接点击棋盘独立试下**（不修改原谱）；支持一键「收录当前手」进入错题本或「从此处重下」保存分支。

<p align="center">
  <img src="docs/images/review-heatmap.png" alt="棋习 v0.7.0 棋谱复盘：推荐变化、持续分析、关键手收录与实体复盘导航" width="92%">
</p>

### 3. 远程算力 · SSH 密码直连、指纹校验与按需环境准备
> 点击顶栏「远程算力」以 Liquid Glass 锚定展开动效打开配置弹窗：支持直接粘贴 **SSH 命令 + 密码** 连接远端 GPU 主机，首次及变更均核对 **SHA-256 主机指纹**；按任务独立勾选「对局与分析 / 自对弈训练 / 官方贡献」，自动检测并按需安装 CUDA / OpenCL / ROCm 远端依赖，同时保留已有 SSH 别名模式。

<p align="center">
  <img src="docs/images/remote-compute.png" alt="棋习 v0.7.0 远程算力毛玻璃弹窗：SSH命令密码直连、任务勾选与依赖检查" width="92%">
</p>

### 4. 训练室 · 围棋远程贡献与五子棋自对弈训练流水线
> 统一承载 **「围棋 · 远程贡献（KataGo 官方分布式训练）」** 与 **「五子棋 · 本地自对弈训练」**：内置 01–08 强化学习阶段导航、实时 KPI 指标、强化学习流水线进度、算力监控、换色评估与训练历史追踪，并支持将新训练权重一键导入对局室试玩。

<p align="center">
  <img src="docs/images/training-room.png" alt="棋习 v0.7.0 训练室：围棋远程贡献、五子棋本地训练与强化学习流水线" width="92%">
</p>

### 5. 残局练习与错题本 · 多棋种题库与自定义题包导入导出
> 内置 9/15 路五子棋与 9/19 路围棋精选残局题库，顶部实时统计各棋种通关进度，支持按棋种/难度/进度筛选与 **自定义题包 JSON 导入导出**；对局与复盘中可自动或手动收录错题至「错题本」反复巩固。

<p align="center">
  <img src="docs/images/puzzle-bank.png" alt="棋习 v0.7.0 残局练习题库弹窗：多棋种进度胶囊、难度筛选与自定义题包导入导出" width="92%">
</p>

### 6. 训练报告 · 损失曲线与评测档案
> 展示五子棋自对弈任务逐轮结果、策略/价值损失走势、换色评测与历史交叉对弈档案。

<p align="center">
  <img src="docs/ui-preview/03-training.png" alt="棋习训练报告：策略损失、价值损失曲线与分档权重评测" width="92%">
</p>

---

## ✨ 核心特性

| 模块 | 功能亮点 |
| --- | --- |
| **围棋（9 路 / 19 路）** | 支持本地双人与 **KataGo** 离线陪练；连续停着后支持标记死子与面积数子（白贴 7.5 目）；人机对局直接复用 KataGo 返回胜率，零额外开销同步绘制实时双胜率曲线。 |
| **五子棋（9 路 / 15 路）** | 内置三档五子棋权重升级为 **原生多尺寸 FCN 神经网络（第 20 / 80 / 200 轮）**，9 路和 15 路均使用神经网络和全合法点 MCTS 搜索；支持连珠禁手（关闭/仅黑棋/双方）、开局悔棋次数限制、纯离线 Web Audio 音效与 5 套差异化棋盘材质。 |
| **实时 & 复盘双胜率曲线** | 黑白双方互补胜率同屏对称展示；五子棋中途退出再续下时自动单次批量补全前半盘曲线；复盘曲线标出红色关键手，支持**点击任意手数直接跳转**与持续分析流式采样。 |
| **复盘推荐与持续分析** | 复盘支持 1–6 个推荐变化、悬停预览与点击棋盘独立试下；支持 AI 候选热力图、编号变化图（PV）与持续分析流式采样。 |
| **训练室与 SSH 远程算力** | 新增「训练室」承载围棋 KataGo 官方远程贡献与五子棋本地自对弈训练/评测；「远程算力」支持 SSH 密码直连（SHA-256 指纹校验）、按需按任务安装 CUDA/OpenCL/ROCm 远端依赖。 |
| **残局练习与错题本** | 内置 9/15 路五子棋与 9/19 路围棋残局题库（支持自定义题包导入导出）与错题本自动/手动收录。 |
| **统一 SGF 与 AI 开关** | 围棋与五子棋统一支持 SGF（GM[1]/GM[4]）导入导出；顶栏新增「启动/关闭 AI」快捷开关、沉浸模式与「模型调试」参数面板。 |

---

## 🏗 系统架构

棋习采用 **Python 核心逻辑 + 本机安全环回服务 + Edge 应用窗口** 的轻量桌面架构；若系统未安装 Edge，自动回退至内置 Tkinter 界面。

```mermaid
flowchart LR
  subgraph UI["前端呈现层 (Edge App 窗口 / app/ui)"]
    A["Canvas 棋盘引擎<br/>离屏精灵 + 热力图 + PV 编号"]
    B["Glisse / React 控件<br/>弹窗、分段栏、棋谱管理"]
    C["SVG 实时/复盘双胜率曲线<br/>支持点击跳手"]
  end

  subgraph Bridge["本机安全桥接层 (127.0.0.1)"]
    D["web_host.py<br/>随机端口 + Session Token + CSP"]
    E["web_desk.py<br/>状态快照 & 动作分发"]
  end

  subgraph Core["Python 核心与 AI 推理 (Tk 主线程 + 后台工作线程)"]
    F["desk.py / game_library.py<br/>对局状态、存档、分支管理"]
    G["rules.py / coach.py<br/>棋规判定、渐进教练、批量胜率"]
    H["az.py (PyTorch CPU)<br/>9×9 / 15×15 五子棋 MCTS"]
    I["engines.py (KataGo)<br/>9×9 / 19×19 围棋引擎"]
  end

  UI <-->|"HTTP + JSON (仅环回)"| Bridge
  Bridge <--> Core
  G --> H
  G --> I
```

- 详见 [系统架构](docs/architecture.md)、[内部界面接口](docs/api.md) 与 [界面组件说明](docs/ui-components.md)。

---

## 🚀 快速上手

### 方式一：直接运行 Windows 发布包（推荐）

1. 前往 [GitHub Releases](https://github.com/cjhDuke/qixi/releases) 下载最新版本的 Windows x64 发布包（若当次为源码发布，请按下方方式二运行）：
   - `棋习-Windows-x64-CPU版.zip`：适合没有 NVIDIA 显卡或不需要 CUDA 运行库的电脑，缺失时自动准备 CPU 版 PyTorch；已有的兼容 PyTorch 环境会直接复用。
   - `棋习-Windows-x64-NVIDIA版.zip`：适合有 NVIDIA 显卡的电脑，优先复用本机已有的兼容 CUDA 环境，缺失时自动准备 CUDA 版 PyTorch。
   两个包都内置轻量 CPython 3.12（含 Tcl/Tk、venv、ensurepip 与 pip 引导）、KataGo CPU Eigen、围棋网络、三档五子棋权重、题库、已编译界面，以及锁定的 Paramiko 及传递依赖离线 wheel；不打包 PyTorch、CUDA/cuDNN 大运行库。
2. 将压缩包**完整解压**到任意本地目录（保持启动脚本、`app/`、`runtime/` 与同目录资源相对位置不变）。
3. 首次双击 **`启动棋习.vbs`**：先显示环境检测窗口。当前选定环境（包括项目 `.venv`、Conda、uv、PATH 等）已有版本兼容且能实际导入的 Python 3.12、PyTorch、NumPy、Paramiko 及依赖时直接复用，不重复安装。Paramiko 缺失、版本不兼容或导入失败时，从随包离线 wheel 安装到项目 `.venv`，不访问网络并显示逐文件安装进度；如果外部环境已有兼容 NumPy/PyTorch，则通过项目 `.venv` 中的受控环境层只读复用，不修改外部环境。安装后会实际导入验证目标 `.venv`，失败时用随包完整 SSH 依赖栈强制覆盖。缺少 PyTorch 时才需要联网（CPU 版约 200 MB，CUDA 版约 2.34 GB）。NVIDIA 版在未检测到显卡或驱动不可用时，会提示改用 CPU 版或选择 CPU 模式继续。
4. 首次启动或安装成功后写入 `.qixi-launcher.txt`，之后双击启动会直接打开棋习，不再重复检测。若要重新检测环境，把 `.qixi-launcher.txt` 移到 Windows 回收站后再启动。系统禁用 Windows Script Host 时，可双击 **`备用启动.cmd`**。
5. 更多说明见根目录 [先读我.txt](先读我.txt)。

### 方式二：从源码运行

**环境要求**：Windows 10/11 x64、Python 3.12（含 Tcl/Tk）；若需修改 React/Glisse 前端源码，另需 Node.js 24 与 npm。

```powershell
git clone https://github.com/cjhDuke/qixi.git
Set-Location qixi

py -3.12 -B -X utf8 tools/check_env.py
py -3.12 -B -X utf8 tools/check_env.py --install
```

> **提示**
> - 仓库只提交轻量、项目专用的资产：题库与许可、已打包的界面组件、配置、依赖锁文件和三档内置五子棋权重。Python 虚拟环境、PyTorch/CUDA、`node_modules`、KataGo、随包 `runtime/` 与 `dist/` 不进入 Git。
> - `tools/first_run.py` 是发布包首次启动的图形引导：检测已有 Python 3.12/PyTorch/Paramiko 环境，版本兼容且实际可导入时直接复用，缺失、不兼容或导入失败时自动安装到项目 `.venv`，提供下载与离线安装进度、导入验证、失败覆盖重试与 `.qixi-launcher.txt` 就绪标记。两个发布包均携带 `requirements-paramiko.txt` 锁定的离线 wheel 作为兜底。`tools/check_env.py` 提供同一套发现与安装计划，也支持 `--python 路径` 或 `QIXI_PYTHON` 指定环境；外部 Conda、uv、PATH 环境不会被写入依赖。
> - 检查通过后双击 `启动棋习.vbs`，或使用检测结果选中的解释器运行 `app\desk.py`。需要补齐依赖时脚本会创建项目 `.venv`，之后可用 `.\.venv\Scripts\python.exe -B -X utf8 app\desk.py`。
> - 首次启用围棋 KataGo AI 或排查 OpenCL/CPU 引擎问题，请参阅 [开发指南](docs/development.md)。
> - 如需调试传统 Tkinter 界面，可参考 [.env.example](.env.example) 设置 `QIXI_LEGACY_UI=1`。

### 使用 SSH 远程算力

1. 在棋习顶栏打开「远程算力」，粘贴服务商提供的 SSH 命令并输入登录密码。首次连接时，先核对界面显示的主机 SHA-256 指纹，再继续连接。
2. 只参与 KataGo 官方贡献时，保留「官方贡献」，取消「对局与分析」。已经能通过 CUDA 正常贡献的主机不需要另外安装 OpenCL；官方贡献和围棋分析使用两套独立的 KataGo。
3. 远程下围棋或复盘时，保留「对局与分析」。分析引擎的自动模式仅在 CUDA 12.8/cuDNN 9.8、CUDA 12.5/cuDNN 8.9 或 CUDA 12.1/cuDNN 8.9 完全匹配时选择对应官方包；无法确认时会停止并提示，不会自动回退到 OpenCL。Intel、AMD 或明确需要通用后端的机器可手动选择 OpenCL。
4. 需要五子棋训练时，可选择 CPU、NVIDIA CUDA 12.4 或 AMD ROCm 6.2 环境；Intel XPU 训练尚未接入。各安装项均需用户点击后才开始下载，驱动和 SSH 服务仍需服务器预先提供。

完整的远端准备条件、数据位置和故障排查见 [远程算力说明](docs/remote-compute.md)。

---

## 🛠 开发与测试

```powershell
# 1. 前端组件依赖安装与打包（仅修改 app/ui/components.jsx 后执行；运行已提交界面不需要）
npm.cmd --prefix app/ui ci
npm.cmd --prefix app/ui run build
node --test tests/*.js

# 2. 运行全部 Python 回归测试（260+ 项）
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -v

# 3. 构建 CPU 版与 NVIDIA 版发布包（需备齐轻量 runtime/ 与 CPU Eigen KataGo）
py -3.12 -B tools\build_offline_zip.py --variant all
```

---

## 📂 项目结构

| 路径 | 职责说明 |
| --- | --- |
| `启动棋习.vbs` / `备用启动.cmd` | Windows 一键启动入口；首次运行环境引导，之后按就绪标记直接启动 |
| `app/desk.py`、`app/web_host.py`、`app/web_desk.py` | 桌面主控、本机安全环回服务与前后端桥接 |
| `app/rules.py`、`app/engines.py`、`app/az.py`、`app/coach.py`、`app/sgf.py` | 围棋/五子棋（含连珠禁手）规则、KataGo 适配、原生多尺寸 FCN + MCTS 搜索、教练分析与统一 SGF |
| `app/training*.py`、`app/cloud_training.py`、`app/remote_*.py`、`app/ssh_password.py` | 训练室、KataGo 官方贡献、SSH 远程算力直连与远端依赖自动准备 |
| `app/puzzles.py`、`app/mistakes.py`、`app/game_library.py` | 残局题库（含自定义题包）、错题本与本地棋谱库 |
| `app/ui/` | 页面布局、Liquid Glass 暖白玻璃样式、Canvas 多材质棋盘、Web Audio 音效与 React/Glisse 打包产物 |
| `app/models/gomoku-checkpoints/`、`app/runs/` | 内置三档原生 FCN15 五子棋权重（20/80/200 轮）与训练评测报告数据 |
| `tests/`、`tools/` | Python / Node.js 自动化回归测试、首次环境引导、远程算力 worker 与发布 ZIP 打包脚本 |
| `docs/` | 架构设计、接口文档、开发指南、发布说明与界面截图 |

---

## 📌 版本记录

- **最新版本**：[v0.7.0 发布说明](docs/releases/v0.7.0.md) — 原生多尺寸 FCN 五子棋引擎与 20/80/200 轮新权重、训练室与 SSH 远程算力协同、复盘推荐变化/独立试下/持续分析、残局练习与错题本、统一 SGF、5 套棋盘材质与全景 Liquid Glass 统一
- **历史版本**：[v0.6.0](docs/releases/v0.6.0.md) · [v0.5.1](docs/releases/v0.5.1.md) · [v0.5.0](docs/releases/v0.5.0.md) · [v0.4.0](docs/releases/v0.4.0.md) · [v0.3.0](docs/releases/v0.3.0.md) · [v0.2.0](docs/releases/v0.2.0.md) · [v0.1.0](docs/releases/v0.1.0.md)
- **后续规划**：详见 [路线图](docs/roadmap.md)

---

## 🤝 参与协作与致谢

- 协作流程、分支命名与提交规范见 [贡献指南](CONTRIBUTING.md) 与 [GitHub 设置指南](docs/github-setup.md)；AI 协作约定见 [AGENTS.md](AGENTS.md)。
- 第三方组件与开源许可声明见 [离线组件说明](app/第三方说明.txt) 及 [界面许可声明](app/ui/THIRD-PARTY-NOTICES.txt)。
