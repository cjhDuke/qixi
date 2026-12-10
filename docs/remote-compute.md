# 棋习远程算力（自有或租用的 Linux GPU 主机）

三种任务可独立选择本机或 SSH 主机。对局和自对弈默认在本机离线运行；官方贡献无论使用哪台机器都要联网。选择远程以后，工作站没有配置好会报错，不会悄悄改用本机。界面仍在 Windows，棋谱保存在 Windows，本项目不提供算力套餐或自动租用服务。

| 任务 | GPU 主机运行什么 | 传输的数据 |
| --- | --- | --- |
| 围棋对局、分析 | KataGo analysis，使用默认权重或已同步的自选权重 | 当前局面的走法、搜索参数及分析结果；自选权重按文件名和 SHA-256 匹配 |
| 五子棋对局、分析 | PyTorch 推理和搜索；9 路和 15 路均支持 | 局面及相同 SHA-256 的权重标识，权重文件需提前同步 |
| 五子棋自训练 | 同一个自我对弈训练程序；CUDA 可用时使用 CUDA | 轮数、过程棋盘、样本和损失；产物保留在主机 app/runs/local-training，不会自动启用 |
| KataGo 远程贡献 | 远端原版 KataGo contribute | 用户本次输入的官方账号和密码经 SSH 发给已信任主机，运行日志和棋盘回传；官方上传由远端客户端完成 |

## 安装一次

1. 在租用平台控制台或远程管理员处核对 Linux 主机 SSH 指纹，再通过正常 OpenSSH 流程信任它。Windows 用户目录 .ssh/config 中配置别名，例如（用自己的配置替换）：

       Host qixi-gpu
           HostName gpu.example.net
           Port 22
           User qixi
           IdentityFile ~/.ssh/id_ed25519

   用已经配置的公钥（或本机 SSH Agent）登录。连接本身不向远端转发 SSH Agent、X11 或端口。棋习不会自动接受新指纹，也不接受 SSH 密码。不需要把任何密钥复制到服务器。

2. 在远端普通用户的 ~/qixi 放置与 Windows 同一版本的 app/ 和 tools/remote_worker.py。仅同步代码、配置和公开权重，不要同步棋谱、凭据或本机日志。不要以 root 运行，不需要开放除 SSH 外的入站端口。Python 需 3.12 或更新，训练与五子棋推理安装符合 GPU 驱动的 PyTorch 和 NumPy。建议使用 ~/qixi/.venv；worker 自动使用其中的 Python，否则使用远端 python3。PyTorch 是纯 CPU 版或没检测到 CUDA 时，远程五子棋仍运行在远端 CPU。

3. 围棋使用与本机版本一致（当前 v1.16.3）并支持该主机的 GPU KataGo，放在 ~/qixi/bin/katago-analysis，或使用 PATH 上的 katago。同步 Windows 的 app/models/katago/ 下默认 .bin.gz 权重及 app/go_analysis.cfg，分析配置按需调主机的搜索线程/设备。五子棋同步 app/models/gomoku-checkpoints/ 和需要用的 app/models/gomoku/ 权重；按原文件名和 SHA-256 匹配。实验档的本地临时模型不由远程适配器接管。

   使用自选权重时，还需将本机 `app/models/katago/custom/` 或 `app/models/gomoku-custom/` 中相应文件同步到远端相同目录，保持文件名及内容一致；棋习不会自动上传权重。导入围棋权重时先在本机校验，需要本机 KataGo 可用。更新 Windows 端后，也应同步更新远端的 `app/` 和 `tools/remote_worker.py`，以支持自选权重及完整搜索设置。

4. 官方贡献客户端放在 ~/qixi/bin/katago-contribute，或使用 PATH 上支持 contribute 且支持 logGamesAsJson 的官方 KataGo。选与主机实际安装一致的后端（AMD/Intel 一般为 OpenCL；NVIDIA 可使用受支持的 CUDA/TensorRT 版本）。服务器从官方站拿任务、下载网络、生成并上传数据，产生的缓存位于远端 ~/qixi/contribution-data；不要在两台机器间共享这个运行目录。凭据经 SSH 加密后在远端通过 Linux 匿名文件描述符交给 KataGo，不写普通配置文件、不放命令行。远端主机管理员仍能在运行期间访问该主机上的进程数据，请只在你信任的机器上运行。

5. Windows PowerShell 中先检查连通性和依赖，然后在棋习顶栏「远程算力」里填 SSH 别名 qixi-gpu。也可在弹窗里用「测试连接」。留空继续用本机：

       ssh -o BatchMode=yes -o StrictHostKeyChecking=yes qixi-gpu python3 -u ~/qixi/tools/remote_worker.py check

   返回协议版本 1 以及 analysis、contribution、gomoku、training、cuda 的布尔值。true 表示所需的基础文件/依赖可见，并不替代实际启动验证；cuda:false 不代表 KataGo OpenCL 不可用。

SSH 断开不会把任务迁移回本机，也不支持断线后接管该次训练。停止操作发给对应 SSH 会话；关闭或失联后，worker 退出并停止对应任务。已保存的远端训练 checkpoint 与官方已上传棋局不会因此删除。
