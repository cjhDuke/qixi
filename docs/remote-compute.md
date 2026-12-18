# 棋习远程算力

远程任务统一使用 [AutoDL · lightvector/KataGo 1.18.2](https://www.autodl.art/i/lightvector/KataGo/1.18.2)。本机引擎、模型和显卡设置保持独立。

## 连接

1. 打开棋习顶栏「远程算力」，点击镜像链接，选择 NVIDIA 显卡并以有卡模式开机。已有该镜像实例可直接使用。
2. 复制 AutoDL 控制台的 SSH 命令和 SSH 密码，勾选任务，点击「连接并检查」。命令形如 `ssh -p 2222 root@example.com`。
3. 首次连接或主机密钥变化时，先核对 SHA-256 指纹。可在 AutoDL 实例终端运行以下命令查看主机公钥指纹。

```bash
for key in /etc/ssh/ssh_host_*_key.pub; do [ -f "$key" ] && ssh-keygen -lf "$key" -E sha256; done
```

4. 棋习通过 SFTP 检查镜像文件，在 `~/.qixi/workers/` 下准备版本化工作目录。若出现「补齐缺失依赖」，点击后等待安装和复检。任务勾选变化会自动复检。
5. 全部所选检查通过后点击「使用这台主机」。未勾选的任务保留原设置。点击「全部使用本机」恢复本机。切换不迁移运行中的训练或贡献。

## 镜像和依赖

围棋分析使用 `/root/work/data/bins/CUDA`。预装配置为 `configs/default_gtp.cfg`，权重为 `weights/b11c768nbttf.bin.gz`（界面显示为 `KataGo · Transformer 11B`），均位于同一个 data 目录。若基础文件缺失或版本不符，请按上方链接创建完整实例。显卡驱动和设备挂载由实例提供。无卡时先切换为有卡模式。

官方贡献单独使用 [KataGo 官方 v1.18.2 Linux CUDA 13.2 发行包](https://github.com/lightvector/KataGo/releases/tag/v1.18.2)。镜像构建 d91ea855110dae53 在分配任务时收到 HTTP 400，服务器未启用该构建。首次连接时勾选「围棋官方贡献」，点击「补齐缺失依赖」，安装包约 51 MB。棋习校验压缩包和可执行文件的 SHA-256，核对 Git 提交 fd0723fdbc0e9d82，并实测显卡加载。后续启动时复核该引擎，不回退到镜像构建。若再遇到版本被拒，棋习会终止重试并显示服务器报告的构建标识。

棋习优先复用 `/root/miniconda3/bin/python` 和已验证的独立环境。缺失时可从棋习准备 Python 3.12、NumPy 1.26.4 和 PyTorch 2.12.1+cu130。补装使用 `~/.qixi/managed/` 下的独立目录，需联网和数 GB 可用空间。服务器探测下载源，官方源不可用时尝试清华 PyPI 和阿里云 PyTorch 镜像。安装完成后用实际任务重新检查，失败时显示原因，避免循环下载。已有可用环境不需要重装。

## 任务验证

- 对局与分析同时启用两种棋。围棋先执行简短推理，启动时复核引擎、配置和模型摘要。镜像 GTP 配置只覆盖 numSearchThreads，避免分析线程参数冲突。默认权重直接使用镜像文件；自选围棋权重和五子棋权重按需同步并校验。对局和复盘留在本机。
- 五子棋检查 CUDA 运算，训练还检查反向传播。远端与 CPU、本机 CUDA 使用同一套连续混训，9～15 路固定配额执行自对弈、难例复搜、回放更新、EMA 和晋级评估。远端工作端以 `continuousTraining` 声明能力；密码连接按需同步所选起始权重，SSH 别名使用远端 `~/qixi` 仓库的内置权重。草稿完成后回传末轮 EMA 和本机报告，不自动激活。
- 远端 Linux CUDA 训练会先探测 PyTorch／Triton；探针通过后自动启用 Triton 融合推理、CUDA Graph 与 GPU 端 D4 样本变换，并把 PyTorch CPU 线程数设为 1，与 Windows 本机 CUDA 训练保持一致。Triton 不可用或探针失败时自动回退到 `torch.compile`／融合 FP16 路径，训练室和报告会显示实际 `inferenceBackend` 与 `ratingGraphs`。显式设置 `QIXI_TRITON=0` 可关闭优化，并行搜索仍由工作端按 Linux CPU 配额自动选择。
- 官方贡献检查 CUDA 模型加载、Linux memfd 和官网 443 端口。在训练室填写已验证邮箱的 katagotraining.org 用户名和密码。HTTP 401 时核对官网账号，403 时检查账号状态或远端网络，429 时稍后重试。官网分配任务和模型，最终上传记录以官网为准。

## 算力监控

进入「训练室」，选择正在贡献或训练的棋种，再打开「算力监控」。远程任务通过独立 SSH 通道采样，不需要安装额外服务。CPU 优先按 Linux 容器的实际 CPU 时间和核数配额计算，无配额信息时标为远程整机。GPU 利用率取 nvidia-smi 报告的可见显卡最大值，包含同设备其他任务的负载。断线时显示不可用并重试。切换下次算力不会迁移或改变本次监控。

## 凭据与退出

仅连接可信实例。SSH 密码仅保存在本次进程内存中，主机指纹记录在当前工作树。贡献凭据通过 SSH 和远端 memfd 传递，远程管理员可能访问进程数据。断连后不会自动切回本机。关闭棋习不等于关闭 AutoDL 实例，请在平台控制台管理实例计费。
