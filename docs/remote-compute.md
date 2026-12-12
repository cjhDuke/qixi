# 棋习远程算力

棋习窗口和棋谱仍在 Windows 本机；对局与分析、五子棋自对弈训练、KataGo 官方贡献可分别使用可信的 Linux 主机。切换只影响之后启动的任务，不会迁移正在运行的任务。

远程算力入口位于 Edge 桌面界面；Edge 不可用时的 Tk 备用界面尚无远程算力设置。

## 直接用 SSH 命令和密码连接

1. 在棋习顶栏点击「远程算力」，粘贴服务商提供的命令，例如 `ssh -p 2222 user@example.com`，并填写 SSH 登录密码。支持 `ssh user@example.com -p 2222` 或 `ssh -l user -p 2222 example.com`；命令中其他 SSH 选项和远程命令不能直接粘贴。已有 SSH 别名、公钥或跳板机的用户仍可展开「使用已配置的 SSH 别名」。
2. 点击「连接并检查」。首次连接先显示服务器 SHA-256 主机指纹，必须与服务商控制台或服务器管理员提供的指纹核对，确认一致后点击「已核对指纹，继续连接」。棋习在发送密码前核对指纹，之后在当前工作树记录该主机指纹；指纹变化时会暂停连接，显示新旧指纹。
3. 棋习通过 SFTP 自动将工作代码和模型清单上传到远端 `~/.qixi/workers/` 下的版本目录，连接时显示阶段和传送进度。本机默认围棋模型约 83 MiB，只在实际使用围棋分析时自动同步；如果本机模型缺失，可提前点击准备并上传。五子棋和自选模型在实际使用时同步。仅做官方贡献不需要上传这些对局模型。已有目录或用户文件不会被覆盖；棋谱及本机日志不会上传。关闭连接窗口会取消正在进行的连接。
4. 勾选需要远程运行的任务，并在「对局依赖检查与准备」中选择围棋、五子棋。连接和重新检查只探测所选项目；连接后调整勾选会自动重新检查。对局算力仍统一应用于两种棋，棋种勾选仅决定本次准备哪些依赖。
   选择「准备所需缺失项」会依次安装所选任务缺少的组件，每项完成后重新检查；也可单独点击各组件的安装按钮。围棋会自动检查 GPU、运行库和驱动；自动模式仅匹配官方包的 CUDA 主次版本及 cuDNN 完整版本。没有匹配组合或运行失败时，点击准备后会询问是否下载独立运行库。取消即停止本次准备。CUDA 方案失败后，仅在检测到 OpenCL GPU 并确认下载时才尝试 OpenCL；实际使用 OpenCL 会显示在检查结果中，速度可能较慢。没有可用后端时继续准备其他缺失项并说明原因；单次一键准备不会无限重复下载。
   重新检查和安装会按当前棋习程序重新准备 worker 目录；旧版本目录保留不动，已完成的训练产物和模型仍可从原目录读取。
5. 所选检查通过后点击「使用这台主机」。未勾选的任务保留原设置；「全部使用本机」切回本机。五子棋会执行一次小规模网络运算，选择训练时还检查反向传播；围棋引擎和默认模型齐备后会执行一次简短推理。官方贡献只检查引擎版本、memfd 和官网 443 端口连通性，不登录账号，也不提交任务；不能代替实际贡献验证。

SSH 密码只保存在本次棋习进程内存中，通过加密 SSH 连接验证，不写入配置文件、进程命令行或状态快照。关闭棋习后需要重新输入。选择「官方贡献」时，KataGo 账号和密码也经 SSH 发送给该可信主机，并由远端 KataGo 连接官网；远程主机管理员可能访问运行中的进程数据。

## 远程机器需要准备什么

- 可访问的 Linux 主机、开启的 SSH/SFTP 服务、可用账号与密码、主机地址及端口，以及用户主目录的写入空间。主机应允许该账号通过密码认证；若只允许公钥，请继续使用原有 SSH 别名方式。SSH 端口需要从 Windows 端可达；连接服务无法在连接之前由棋习安装。
- 连接检查会寻找棋习已安装环境、`~/qixi/.venv`、`~/miniconda3`、`~/anaconda3`、`~/miniforge3`、`/opt/conda` 等常见位置，以及 `PATH` 中的 `python3`；候选解释器会实际运行并确认版本为 3.10 或更新。也会检查常见 Conda `envs/` 环境目录，最多比较十二个已发现的路径和 `PATH`，选择五子棋或训练时优先复用能通过运算的 GPU 环境，否则复用可运行的 CPU 环境。依赖需要安装时只用适合现有 NumPy/PyTorch 包的 Python 3.10–3.12；没有合适解释器或 venv 支持时再准备独立 Python 3.12。自动安装支持 **Linux x86_64、glibc**，远端需要 `tar`，安装在 `~/.qixi/managed/`，不使用 sudo。其他架构或缺少 `tar` 时需要先准备相应运行环境。
- 五子棋分析与训练需要 PyTorch 和 NumPy。点击安装后会准备独立 Python 环境，并在服务器上安装 NumPy 1.26.4 与所选的 PyTorch 2.5.0 CPU、CUDA 12.4 或 ROCm 6.2 构建；服务器需要可访问相关下载源并预留数 GB 空间。五子棋目前通过 `torch.cuda` 接口使用 NVIDIA CUDA 或兼容的 AMD ROCm；未检测到 GPU 时使用远端 CPU，Intel XPU 尚未接入。
- 围棋对局与分析需要 KataGo **v1.16.3** 及默认围棋权重。连接检查缺失时，可分别安装分析引擎和准备模型；模型优先使用本机已校验的文件，否则从官方源下载。分析引擎的自动模式先检查 NVIDIA 设备、驱动和系统 CUDA/cuDNN；已有匹配组合时优先使用。系统库不匹配时，对受支持的 NVIDIA 设备按驱动版本和计算能力选择 KataGo CUDA 12.1/cuDNN 8.9 或 CUDA 12.8/cuDNN 9.8，并在该引擎目录内下载固定版本的 NVIDIA 运行库；首次下载约 1–1.4 GB，需预留数 GB 空间。只有该引擎进程使用这些库，不覆盖系统 CUDA、cuDNN 或 PyTorch。其他设备需检测到支持 OpenCL 1.2 及以上且可用的 OpenCL GPU 才自动选用 OpenCL；NVIDIA 的 CUDA 方案准备或推理失败时，也仅在检测到 OpenCL GPU 后尝试。OpenCL 首次调优可能需要几分钟且运行速度可能较慢。GPU 驱动仍需服务器提供，检测到加载器本身不代表存在 OpenCL GPU。安装后必须通过一次实际围棋推理，才可将已选围棋任务应用到服务器；无法确认兼容时会显示原因。也可手动选择后端。也可以自行将引擎放在 `~/qixi/bin/katago-analysis` 或 `PATH`。版本需与当前棋谱模型标识一致。只参与官方贡献时无需安装这套分析引擎或默认围棋模型。
- 官方贡献需要支持 `contribute` 的官方 KataGo **v1.18.0 或更新版本**，放在 `~/qixi/bin/katago-contribute` 并赋予执行权限，或让符合要求的 `katago` 位于远端 `PATH`。选择与显卡和驱动匹配的 OpenCL、CUDA 或 ROCm 等版本，保留官方包运行所需的依赖；界面中的「显卡选择」可填写对应引擎类型和编号。不要使用不支持贡献的 `+bs50` 构建。主机还需要能访问 `katagotraining.org` 下载模型、获取任务并上传结果。
- `katago-contribute` 可以是 AppImage。容器或云主机没有 FUSE 时，棋习会先尝试直接运行；发现 AppImage 挂载失败后，自动执行 `--appimage-extract` 解包到 `~/.qixi/managed/appimage-<摘要>/`，再运行解包目录中的入口，不需要安装 FUSE 或使用 sudo。解包只做一次，源文件未变化时复用缓存；首次检查会多花一点时间。
- 官方贡献的临时配置通过 Linux memfd 交给 KataGo，不在磁盘留下账号密码。检查会实际创建并关闭一个 memfd；Python 未提供 `os.memfd_create` 时会调用系统 libc，因此只缺少 Python 封装不算不支持。
- 官方贡献引擎和围棋分析引擎是两套独立的 KataGo。官方贡献可按需下载 OpenCL、CUDA 12.1/cuDNN 9.8 或 ROCm 7.2.4 版本；围棋分析按前述规则自动选择、必要时准备独立 CUDA 库。已经用 CUDA 正常贡献并不表示还必须安装 OpenCL。系统显卡驱动、OpenCL/ROCm 运行库及 SSH/SFTP 服务不会自动安装；官方贡献的运行库仍由服务器提供。AppImage 不需要 FUSE，棋习会自动解包运行。如显示引擎已安装但无法运行，需先解决界面提示的系统依赖，再点击「重新检查」。只使用五子棋时不需要 KataGo；只参加官方贡献时不需要 PyTorch。

Python 包由本机下载并校验后经 SFTP 上传。KataGo 引擎优先由服务器直接从官方源下载并校验；如果服务器无法下载，则由本机下载后上传。KataGo 和独立 Python 安装包的镜像也会经过相同的 SHA-256 校验。围棋分析所需的 NVIDIA 运行库由服务器从固定的 PyPI 官方文件或清华、阿里云镜像下载，逐包检查大小和固定 SHA-256，只提取共享库到隔离目录；不完整的下载目录会保留以免覆盖用户文件。五子棋依赖由服务器下载，先检查源的连通性；NumPy 官方源失败时尝试清华 PyPI 镜像，PyTorch 官方源失败或下载超时后尝试阿里云对应 CPU、CUDA 或 ROCm 的 wheel 镜像，版本和后端保持固定。pip 依赖包沿用其包源校验机制，不等同于 KataGo 安装包的固定 SHA-256 校验。关闭安装弹窗不会取消已开始的单项安装，但一键准备中尚未开始的后续项目不会继续；关闭棋习可能中断安装，未完成目录会保留，不会覆盖已有用户文件。

例如，远端是 Ubuntu、已有 Python 3.12、NVIDIA 驱动兼容 CUDA 12.4，且需要五子棋 GPU 训练时，可在远程控制台执行：

```bash
mkdir -p ~/qixi
python3.12 -m venv ~/qixi/.venv
~/qixi/.venv/bin/python -m pip install numpy==1.26.4
~/qixi/.venv/bin/python -m pip install torch==2.5.0 --index-url https://download.pytorch.org/whl/cu124
~/qixi/.venv/bin/python -c "import torch; print('CUDA 可用:', torch.cuda.is_available())"
```

CUDA 12.4 只是示例：其他驱动或显卡请按 [PyTorch 官方安装说明](https://pytorch.org/get-started/locally/)选择相应构建。KataGo 从[官方发布页](https://github.com/lightvector/KataGo/releases/)下载与 Linux、显卡和驱动匹配的版本；围棋分析所需 v1.16.3 与贡献所需新版本可以同时放在上述两个不同文件名下。

截至本说明更新时，官方 v1.18.2 主要面向 NVIDIA CUDA，其他后端可查看 [v1.18.1 发布说明](https://github.com/lightvector/KataGo/releases/tag/v1.18.1)。该版 ONNX 后端尚不支持官方贡献；Intel 显卡可尝试 OpenCL，是否可用取决于设备和驱动。

下载并解压合适的官方 Linux 包后，进入含 `katago` 可执行文件的目录，可以用符号链接让棋习找到它，同时保留解压目录中的配套文件：

```bash
mkdir -p ~/qixi/bin
chmod +x ./katago
ln -s "$(pwd)/katago" ~/qixi/bin/katago-contribute
~/qixi/bin/katago-contribute version
```

如果目标链接已存在，先确认它指向的文件，不要直接覆盖；围棋分析引擎也可用相同方式链接到 `~/qixi/bin/katago-analysis`。版本检查通过不代表显卡驱动及官网连接已通过实测。

如需从服务器控制台核对各 SSH 主机密钥的 SHA-256 指纹：

```bash
for key in /etc/ssh/ssh_host_*_key.pub; do [ -f "$key" ] && ssh-keygen -lf "$key" -E sha256; done
```

对比棋习显示的指纹与其中一项，不一致时不要继续，并联系服务器提供方。

若服务商确认已更换主机密钥，且新指纹核对一致，点击「已核对，更新指纹并连接」并再次确认。登录成功后仅更新该地址和端口的记录。取消或登录失败会保留原指纹。

## 原有 SSH 别名方式

已配置 `~/.ssh/config`、公钥、SSH Agent 或 ProxyJump 的用户仍可在「使用已配置的 SSH 别名」中分别填写三项。这个模式沿用系统 OpenSSH、严格检查已信任的主机指纹，并要求远端 `~/qixi/app/` 与 `~/qixi/tools/remote_worker.py` 已准备好；不会自动上传代码或询问密码。别名配置仅在本次棋习运行期间生效。

## 数据和退出

密码直连模式的远端程序和训练产物保留在 `~/.qixi/workers/<版本目录>/`。五子棋训练 checkpoint 位于该版本目录下的 `app/runs/local-training/`，不会自动激活。官方贡献的数据由远端 KataGo 上传，运行数据在该版本目录下的 `contribution-data/`。SSH 断开不会切换回本机或接管未完成任务；关闭棋习会停止相应会话，不删除已保存的 checkpoint 或已上传棋局。
