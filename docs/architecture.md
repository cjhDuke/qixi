# 架构概览

棋习是 Windows 桌面程序。`app/desk.py` 创建 Tk 根窗口与 `Desk`，负责棋局生命周期、棋谱、复盘、训练权重导入和工作线程。`app/rules.py` 实现围棋/五子棋规则与棋谱回放，`app/engines.py` 管理 KataGo 子进程及五子棋 checkpoint，`app/az.py` 提供五子棋推理，`app/coach.py` 生成教练提示和复盘变化。界面资源位于 `app/ui/`。

## 界面与线程边界

正常启动时，`app/web_host.py` 在 `127.0.0.1` 的系统分配端口启动仅供本机使用的 HTTP 服务，创建隔离的临时 Edge profile 并打开应用窗口。Edge 不可用或启动失败则回退 Tk。`QIXI_LEGACY_UI=1` 也显式选择 Tk 旧界面。服务生命周期与窗口关闭绑定。

浏览器的 `app/ui/desk.js` 轮询状态并提交动作。`web_host` 的 HTTP 处理线程做输入校验后将请求排队。Tk 主线程定时 drain 队列，`app/web_desk.py` 的 `WebDesk.dispatch` 在主线程调用继承自 `Desk` 的业务操作并发布只读快照。耗时推理由 `Desk` 工作线程处理，结果经 Tk 的轮询机制回到主线程，再更新快照。Tk/文件对话框及界面状态不得由 HTTP 或引擎工作线程直接操作。

五子棋 9 路和 15 路界面使用同一套后端和规则模块。棋谱记录实际尺寸，旧五子棋棋谱缺少尺寸时按 9 路处理。围棋 AI 使用 KataGo 的 analysis JSON 协议。`app/engines.py` 向子进程的 stdin 写入 JSON 行，从 stdout 读取响应。五子棋 AI 从本地 checkpoint 加载权重，本地双人无需 AI 模型。

## 训练、贡献和远程算力

`app/training.py` 运行五子棋自对弈训练，`app/ui/training.js` 轮询局面和训练指标。`app/cloud_training.py` 启动官方 KataGo `contribute`，`app/contribution_boards.py` 从官方逐手输出构造贡献棋盘。训练与贡献拥有独立任务状态，切换页面不会停止任务；退出应用时会停止。

`app/remote_compute.py` 保留系统 OpenSSH 别名模式，`app/ssh_password.py` 提供 SSH 命令和密码直连、主机指纹校验、SFTP 部署及本机 SSH 桥进程。直连先把所需代码部署到远端独立版本目录，对局权重按需同步，再由 `tools/remote_worker.py` 运行对局、训练或贡献。SSH 密码只留在内存和本机进程管道中，不进入命令行、配置文件或状态快照。认证及部署在 HTTP 后台线程进行，Tk 主线程只应用已准备好的会话。

`app/remote_install.py` 在用户选择后后台安装缺失组件，并返回可轮询的进度；Python 包由本机校验后上传，KataGo 优先由服务器从固定来源下载并校验，失败时回退本机下载上传。五子棋依赖在远端隔离环境中安装。安装完成后重新检查，系统级驱动和 SSH 服务仍由服务器提供。

## 数据与打包

- 源码仓库只保留轻量、项目专用资产：源码、题库与许可、已编译的 `app/ui/glisse-controls.js`、配置、锁文件和三档内置五子棋权重。`tools/check_env.py` 按优先级发现项目 `.venv`、随包 `runtime`、当前解释器、`py` 启动器、Conda、uv 与 PATH 中的兼容 Python 3.12；外部环境只读复用兼容 NumPy/PyTorch 以及版本匹配且实际导入成功的 Paramiko，不满足时项目 `.venv` 通过受控环境层复用核心依赖，并从随包离线 wheel 安装 Paramiko、做实际导入验证与失败覆盖重试。按是否存在 NVIDIA 显卡选择 CPU 或 CUDA 版 PyTorch 安装清单，并检查 Tcl/Tk、venv/ensurepip、Node/npm、权重、已编译界面与 KataGo。PyTorch/CUDA、虚拟环境、随包 runtime 与第三方引擎不进入 Git。
- 用户棋谱 JSON 存放于 `app/games/`。读入时验证棋种规则、落子回放、分支起点和死子坐标。复盘分支与原对局数据分开维护。
- 内置五子棋权重与清单在 `app/models/gomoku-checkpoints/`。训练/评测报告位于 `app/runs/`。Web 报告只通过主机允许名单中的静态文件提供。
- Web 会话状态是从 `Desk` 生成的内存快照。棋谱和模型等文件各自仍由业务层管理，本机 HTTP 服务只用于桌面界面。用户可选配 SSH 算力运行对弈、分析或训练；`app/remote_compute.py` 与 `tools/remote_worker.py` 负责远程通信，棋谱仍留在 Windows。
- `app/training.py` 管理五子棋自对弈训练，`app/cloud_training.py` 管理官方 KataGo 贡献客户端；两者与对局界面和模型分析分别管理，贡献客户端需要联网。
- `tools/build_offline_zip.py` 支持 `cpu` 与 `nvidia` 两个完整功能版：两包共用源码、预编译界面、题库、三档权重、启动脚本、首次引导、依赖锁文件、CPU Eigen KataGo、薄 `runtime/`（CPython 3.12、Tcl/Tk、venv、ensurepip 与 pip wheel，不含 PyTorch/CUDA）和锁定的 Paramiko 离线 wheel；仅通过包内 `release-profile.json` 区分安装目标。首次启动由 `tools/first_run.py` 检测并复用兼容可导入的环境；NumPy/PyTorch 可只读复用，Paramiko 及依赖不满足时从随包离线 wheel 安装到 `.venv` 并验证导入，缺少 PyTorch 时才联网安装；成功后写入 `.qixi-launcher.txt`，后续双击直接启动、不再检测。源码仓库本身不保证这些第三方二进制均随 Git 克隆提供。

开发 KataGo 安装脚本 `app/setup_katago.py` 下载 OpenCL 包。离线分发清单使用 Eigen CPU KataGo，二者用途和产物不同，官方 CPU 发布链接见 [第三方说明](../app/第三方说明.txt)。源码开发与离线构建命令见[开发指南](development.md)，界面组件约定见 [UI 组件](ui-components.md)，关键文件导航见 [代码索引](ai/INDEX.md)。
