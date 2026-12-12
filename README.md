<div align="center">

# 棋习 · Qixi

**离线 Windows 围棋与五子棋 AI 陪练、渐进式教练与可解释复盘桌面应用**

[![Platform](https://img.shields.io/badge/Platform-Windows%2010%2F11%20x64-0078D6?logo=windows&logoColor=white)](https://github.com/cjhDuke/qixi/releases)
[![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](docs/development.md)
[![PyTorch](https://img.shields.io/badge/PyTorch-CPU%20Offline-EE4C2C?logo=pytorch&logoColor=white)](docs/architecture.md)
[![Engine](https://img.shields.io/badge/Go%20Engine-KataGo-2E7D32)](docs/development.md)
[![Release](https://img.shields.io/badge/Release-v0.7.0-9C4D34)](docs/releases/v0.7.0.md)
[![Tests](https://img.shields.io/badge/Tests-340%2B%20passing-2EA44F)](tests/)

[界面一览](#-界面一览) · [核心特性](#-核心特性) · [系统架构](#-系统架构) · [快速上手](#-快速上手) · [开发与测试](#-开发与测试) · [版本记录](#-版本记录)

</div>

---

**棋习（Qixi）** 是一款专为课程学习、算法演示与棋类训练打造的 **Windows x64 全离线桌面应用**。它将 **人机对弈**、**实时双胜率追踪**、**渐进式 AI 教练**、**复盘候选热力图** 与 **本地棋谱库** 整合在同一个温润宣纸风格的 Liquid Glass 窗口中，完成安装后**无需联网、无需 API Key** 即可畅享完整功能。

## 🖼 界面一览

### 1. 对局室 · 实时黑白胜率曲线与手数显示
> 对局中实时追踪黑/白双方胜率走势，支持半透明幽灵落子预览、一键开关手数编号，底部「最近棋谱」支持直接续下、重命名与删除管理。

<p align="center">
  <img src="docs/images/play-live-winrate.png" alt="棋习对局室：15路五子棋、手数显示与实时黑白双胜率曲线" width="92%">
</p>

### 2. 棋谱复盘 · AI 候选热力图、编号变化图与点击跳手
> 切入复盘模式后，可一键开启 **AI 候选点热力图** 与 **编号参考变化（PV）**；点击胜率曲线上任意手数即可秒切局面，选中关键手还可进入「关键手练习」先试走再对照实战。

<p align="center">
  <img src="docs/images/review-heatmap.png" alt="棋习棋谱复盘：AI候选点热力图、编号变化图与胜率曲线点击跳手" width="92%">
</p>

### 3. 训练报告 · 损失曲线与分档权重评测
> 内置五子棋 AlphaZero 风格自博弈训练曲线、策略/价值损失走势与模型评估报告，并保留历史交叉对弈评测档案。

<p align="center">
  <img src="docs/ui-preview/03-training.png" alt="棋习训练报告：策略损失、价值损失曲线与分档权重评测" width="92%">
</p>

---

## ✨ 核心特性

| 模块 | 功能亮点 |
| --- | --- |
| **围棋（9 路 / 19 路）** | 支持本地双人与 **KataGo** 离线陪练；连续停着后支持标记死子与面积数子（白贴 7.5 目）；人机对局直接复用 KataGo 返回胜率，零额外开销同步绘制实时双胜率曲线。 |
| **五子棋（9 路 / 15 路）** | 内置三档五子棋权重升级为 **原生多尺寸 FCN 神经网络（第 20 / 80 / 200 轮）**，15 路引入局部候选剪枝与 VCF（连续冲四）战术层；支持连珠禁手（关闭/仅黑棋/双方）、开局悔棋次数限制、纯离线 Web Audio 音效与 5 套差异化棋盘材质。 |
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

### 方式一：直接运行 Windows 离线版（推荐）

1. 前往 [GitHub Releases](https://github.com/cjhDuke/qixi/releases) 下载最新版本的 Windows x64 离线包 ZIP（若当次为源码发布，请按下方方式二运行）。
2. 将压缩包**完整解压**到任意本地目录（保持启动脚本、`app/` 与 `runtime/` 相对位置不变）。
3. 双击 **`启动棋习.vbs`** 即可启动（无命令行黑框）；若系统禁用了 Windows Script Host，可双击 **`备用启动.cmd`**。
4. 更多说明见根目录 [先读我.txt](先读我.txt)。

### 方式二：从源码运行

**环境要求**：Windows 10/11 x64、Python 3.12（含 Tcl/Tk）；若需修改 React/Glisse 前端源码，另需 Node.js 24 与 npm。

```powershell
git clone https://github.com/cjhDuke/qixi.git
Set-Location qixi

py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -B -X utf8 app/desk.py
```

> **提示**
> - 源码仓库已内置五子棋三档权重与已打包的界面组件，克隆后即可直接体验五子棋与本地双人对局。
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
# 1. 前端组件依赖安装与打包（修改 app/ui/components.jsx 后执行）
npm.cmd --prefix app/ui ci
npm.cmd --prefix app/ui run build
node --test tests/*.js

# 2. 运行全部 Python 回归测试（260+ 项）
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -v
# 离线包环境也可用内置运行时：
.\runtime\python.exe -B -m unittest discover -s tests -v

# 3. 构建 Windows 离线发布包（需已备齐 runtime/ 与 CPU 版 KataGo，产物输出至 dist/）
.\runtime\python.exe -B tools\build_offline_zip.py
```

---

## 📂 项目结构

| 路径 | 职责说明 |
| --- | --- |
| `启动棋习.vbs` / `备用启动.cmd` | Windows 离线版一键启动入口 |
| `app/desk.py`、`app/web_host.py`、`app/web_desk.py` | 桌面主控、本机安全环回服务与前后端桥接 |
| `app/rules.py`、`app/engines.py`、`app/az.py`、`app/coach.py` | 围棋/五子棋规则、KataGo 适配、MCTS 推理、胜率曲线与教练分析 |
| `app/ui/` | 页面布局、Liquid Glass 样式、Canvas 棋盘引擎与 React/Glisse 打包产物 |
| `app/models/gomoku-checkpoints/`、`app/runs/` | 内置三档五子棋权重与训练评测报告数据 |
| `tests/`、`tools/` | Python / Node.js 自动化回归测试、远程算力 worker 与离线 ZIP 打包脚本 |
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
