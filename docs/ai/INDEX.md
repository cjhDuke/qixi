# 棋习代码索引

五子棋新训练统一使用连续混训，本机 CPU、本机 CUDA 与远程 CPU/CUDA 共用同一链路。阶段与数据卡片见 `app/ui/training-room.js`，网络训练与报告见 `app/ui/training.js`。

五子棋连续混训由 `app/ui/training.js` 发起，本机经 `web_host.py` 和 `Training._run_continuous`、远程经 `tools/remote_worker.py` 调用 `app/training_continuous.py`。快速模拟只降低自对弈访问预算。Colab 的 `run` 仍检查运行环境和 1750 起点。内置第 44 轮为 EMA 候选，详见 `app/models/gomoku-checkpoints/manifest.json`。测试见 `tests/test_continuous.py`、`tests/test_training_api.py` 和 `tests/test_training_ui.js`。

Windows 本机 CUDA 训练入口为 `启动棋习-GPU.vbs`，随 NVIDIA 版发布。`app/training_resume.py` 负责完整断点及回放打包，CPU 版与 NVIDIA 版均提供；`app/triton_fcn.py` 提供推理融合与训练批次的 D4 变换，随两版提供并在远端 Linux CUDA 工作端验证后自动启用。`app/parallel_search.py` 在 Windows 显式设置并行进程数时使用 spawn。详细范围见[本机训练](../local-training.md)。

源码环境、前端构建和离线打包的准备步骤见[开发指南](../development.md)。桌面调度和棋规边界见[系统架构](../architecture.md)及[内部界面接口](../api.md)。

待优化事项的优先级、当前行为、源码入口和验收条件见[项目路线图](../roadmap.md#建议的首批-issues)。

GitHub 的 `Windows checks` 在针对 `main` 的 PR 和 `main` 更新时运行前端构建、核对生成文件并执行现有 Python 单元测试与全部前端交互测试。首次建库和设置审查门槛见 [GitHub 设置指南](../github-setup.md)。

| 模块 | 入口与约定 |
| --- | --- |
| 开发环境 | `tools/check_env.py` 发现显式路径、项目 `.venv`、随包 `runtime`、当前解释器、`py` 启动器、Conda、uv 与 PATH。已有 Python 3.10+ 环境通过内置权重推理后可复用 PyTorch 和 NumPy。SSH 依赖单独核验，缺失时可选择本地模式。自动安装与只读外部依赖层限定 Python 3.12。`tools/paramiko_wheels.py` 校验随包 wheel；安装后实际导入验证，失败则以完整 SSH 依赖栈强制覆盖重试。按 NVIDIA 显卡区分 CPU/CUDA 版 PyTorch 依赖，检查 Tcl/Tk、venv/ensurepip、五子棋权重、已编译界面、Node/npm 与 KataGo。Windows 下探测子进程统一通过 `run_hidden` 使用 `CREATE_NO_WINDOW`，避免首次启动时连续弹出控制台黑框。`tools/first_run.py` 与 `tools/first_run_web.py` 提供首次启动引导：优先通过纯标准库环回 HTTP 宿主启动 Edge 应用窗口加载 `app/ui/first-run.html`、`first-run.css`、`first-run.js` 及 `glisse-controls.js`（`FirstRunView`），复用项目既有的 Glisse Liquid Glass UI 规范，手动选择解释器经隐藏 Tk 主线程弹出置顶原生文件框，Edge 不可用或设置 `QIXI_LEGACY_UI=1` 时回退到 Tk `FirstRunApp`；支持异步检测、`SetupPlan` 提示、pip raw 动态进度与离线逐文件进度、导入验证与重试、写入 UTF-16 的 `.qixi-launcher.txt` 并启动应用。`tests/test_check_env.py` 与 `tests/test_first_run.py` 覆盖检测、复用、导入失败回退、只读复用层、进度解析、Web 宿主鉴权与启动标记。 |
| Windows 启动 | `启动棋习.vbs` 与 `启动棋习-GPU.vbs` 通过 `tools/first_run.py` 复验上次的环境，`备用启动.cmd` 打开环境选择。项目内路径相对保存，外部路径绝对保存。支持 `QIXI_PYTHON`，GPU 入口优先使用 `QIXI_CUDA_PYTHONW`。通过检测后启动 `app/desk.py`，优先使用 Edge，必要时回退到 Tk。 |
| 桌面界面 | `app/ui/index.html`、`desk.js`（含复盘胜率视角切换）、`board.js` 和 `sound.js`。`components.jsx` 和共享动效 `reveal.js` 打包到随软件分发的 `glisse-controls.js`。支持 5 套差异化材质棋盘样式（本榧金纹 / 古韵红木 / 青花釉瓷 / 鎏金汉白玉 / 大漆描金，`qixi.boardStyle`）、纯离线 Web Audio 落子/提子/禁手/终局音效（`qixi.soundMuted`）、开局可选次数限制的悔棋（`Ctrl+Z` 及实体按钮）与复盘实体导航按钮。主题约定和构建命令见 [界面组件](../ui-components.md)。 |
| 本机连接 | `app/web_host.py` 负责环回 HTTP、会话鉴权和窗口生命周期，`app/web_desk.py` 将界面操作交给 `Desk`。浏览器请求经队列交到 Tk 主线程，异步引擎结束后同步状态。Edge 棋谱库内的「打开外部 JSON…」文件框使用临时置顶父窗口，选择或取消后释放。 |
| 对局与文件 | `app/desk.py` 管理开局、棋谱保存、复盘分支和权重导入。围棋与五子棋棋谱通过 `app/sgf.py` 统一导入导出 SGF（GM[1]/GM[4]），保留贴点、结果与姓名元数据。`app/game_library.py` 校验 `app/games/` 中的 JSON，并缓存按最后保存时间排序的摘要。围棋和五子棋局面由 `app/rules.py` 回放。Web 模式 `gomoku` 和 `gomoku15` 分别表示 9 路、15 路，棋谱用 `game=gomoku`、`size` 与对应的 `freestyle-9`/`freestyle-15` 或禁手规则 `renju-9`/`renju-15` 区分（开局可选禁手，默认关闭；黑棋三三/四四/长连拦截并提示具体原因）。旧棋谱缺省尺寸为 9。 |
| 引擎与训练报告 | `app/engines.py` 接 KataGo 和五子棋权重。内置五子棋权重位于 `app/models/gomoku-checkpoints/`，包括第 20、80、200 轮和自训第 3 轮（2026-12-15 00:38，1594 Elo）、第 98 轮（1694 Elo）；五子棋对弈默认选择第 3 轮。模型名称由 `app/model_labels.py` 统一生成：五子棋为「自训 完成时间 · Elo」，没有准确时间时使用「自训 第 N 轮 · Elo」，围棋使用简短权重名（本机默认 `b20c256x2`，远程镜像默认 `Transformer 11B`），不改动权重文件名。`app/coach.py` 生成提示，棋谱分析和复盘默认使用当前所选最强权重。原版训练数据在 `app/runs/local-4060/`，新版权重的对局记录在 `app/runs/gomoku-v2-50-125-200/`。 |
| KataGo 云端训练 | `app/cloud_training.py` 下载校验官方 OpenCL 客户端，管理 `contribute` 子进程及本机管道凭据；Web 和 Tk 共用该管理器。`docs/cloud-training.md` 记录参与方式、显卡与停止语义；`tests/test_cloud_training.py` 验证凭据、安装校验和动作。 |
| 远程算力 | Edge 入口仅使用 AutoDL lightvector/KataGo 1.18.2。`app/ssh_password.py` 处理主机指纹、SSH、SFTP、镜像检查和权重同步。`app/remote_install.py` 按需补齐独立的官方 CUDA 贡献引擎、Python 和 CUDA 版 PyTorch 环境。`tools/remote_worker.py` 验证镜像原生引擎、配置、模型哈希、真实推理和贡献后端，执行五子棋搜索与混训，并以 `mixedTraining` 标记混训能力。`app/remote_compute.py` 封装任务协议，按帧 `boardSize` 校验混训输出。棋谱按 `KataGo/<版本>/<模型摘要>/preinstalled` 绑定续下。详见 `docs/remote-compute.md` 和 `tests/test_compute_ui.js`、`tests/test_remote_install.py`、`tests/test_ssh_password.py`。 |
| 发布打包 | 运行 `tools/build_offline_zip.py --variant cpu`、`--variant nvidia` 或 `--variant all`：输出 `dist/棋习-Windows-x64-CPU版.zip` 与 `dist/棋习-Windows-x64-NVIDIA版.zip`。两包都包含轻量 `runtime/`（Python 3.12/Tcl/Tk/venv/ensurepip/pip wheel）、锁定的 7 个 Paramiko 离线 wheel、`requirements-paramiko.txt`、`tools/paramiko_wheels.py`、CPU Eigen KataGo、围棋网络、界面、权重、两代报告与首次引导；NVIDIA 版额外包含 CUDA KataGo 引擎。构建器强制校验 wheel 版本、平台兼容性与锁文件一致性。包内 `release-profile.json` 区分版本，禁止混入 PyTorch/CUDA、`.venv`、启动标记和缓存。`tests/test_build_release.py` 校验清单覆盖、双包内容、发布标识、离线 wheel、KataGo 引擎分配与缓存排除。 |

### 五子棋混训

| 模块 | 职责与入口 |
| --- | --- |
| `app/training_profile.py` | 冻结 `gomoku-mixed-v1` 方案：`PROFILE_ID`、`TRAINING_SIZES`、`PLAYABLE_SIZES`、固定轮次配额、CPU/GPU 访问预算和探索手数。入口为 `quota_sizes`、`search_visits`、`move_temperature`、`make_board`、`openings_for`、`transform_opening`。 |
| `app/training_selfplay.py` | 每轮生成固定尺寸、固定种子的任务表（连续方案为 300 局），按尺寸分组、逐局对称采样推进纯自对弈。入口为 `plan_round`、`play_round`；返回按尺寸分桶的样本、`health` 和本轮 `gamesBySize`，记录独立与重复棋局、开局、中后盘局面和策略熵，观察局跟到终局后再换另一尺寸。 |
| `app/training_update.py` | 共享回放、分尺寸组批、验证损失和参数更新。入口为 `replay_sample`、`make_batches`、`validation_loss`、`train_batches`；历史样本全尺寸合计上限 8192，每批最多 64 条且尺寸唯一，损失按样本数加权，梯度范数上限为 2。验证损失在推理模式下计算策略交叉熵与加权价值均方误差，不改变网络模式和 BatchNorm 统计。 |
| `app/training_rating.py` | 混训晋级和综合评级对局。入口为 `gate_openings`、`evaluation_openings`、`heldout_openings`、`mixed_games`、`gate_match`、`benchmark_games`、`random_games`；晋级首批 36 局为 12 局 9 路加 24 局 15 路，均势时加赛 12 局为 4 局 9 路加 8 局 15 路，每手 64 次搜索；独立评估集为 4 局 9 路加 8 局 15 路，每手 16 次，与晋级开局完全不相交。`mixed_games` 与 `random_games` 接受可选 `on_update` 回调，逐批发布当前聚焦棋盘、末手、手数、终局结果和已完成胜负统计。`heldout_openings` 为中心 7×7 六手开局，排除全部晋级八对称开局族。 |
| `app/training.py` | 混训任务调度和对外兼容层。公开训练入口统一使用连续混训，`Training.start` 接受 `profileId`，本机调用 `_run_continuous`、远程通过 `_run_remote` 转发工作端；旧方案字段仅保留旧报告和底层断点兼容。本机 CPU 训练期间最多临时启用 8 个 PyTorch 线程并在退出时恢复，支持 `QIXI_CPU_THREADS`，训练室和报告读取 `cpuThreads`。继续导出 `Training`、`BOARD_SIZES`、`RATING_*`、`builtin_models` 等旧名字。 |
| `app/training_evaluation.py` | 综合评级 v3、统一模型目录和报告汇总。负责 `RATING_VERSION=3`、`RUNID-rating-v3.json`、按 sha256 合并同源权重、旧 v2/`rating`/`evaluation` 文件兼容及 `TrainingEvaluation.recycle`。运行态发布 `evaluationStage`、`completedGames`、`currentGame` 与实时胜负统计，持久文件格式保持不变。 |
| `app/web_host.py` | `POST /api/training` 解析 `profileId`，旧 `boardSize` 只做兼容；`training_start_options`、`training_snapshot` 和 `training_remote_error` 负责混训启动、旧快照补齐和远程能力检查。 |
| `app/remote_compute.py` | 混训远端协议。`validate_training_request`、`training_payload`、`complete_training_snapshot` 和 `clean_training_snapshot` 负责 `profileId`、`trainingSizes`、`randomSeed`、`simulationVisits`、`builtinSeed`、远端能力与逐帧 `boardSize` 校验，并保留连续混训遥测和逐轮指标。 |
| `tools/remote_worker.py` | 远端执行混训和训练 telemetry。`training` 读取连续混训 payload 后调用同一个 `Training`，支持内置起始权重和快速模拟；`check` 以 `continuousTraining` 声明连续混训能力。 |
| `app/ui/training.js` | 训练室和报告页共用逻辑：无路数选择、按 `snapshot.boardSize` 绘制 9–15 路动态棋盘、按 `gameId` 重置棋盘状态，在模型评估阶段切换为评估棋盘和实时胜负进度，展示轮次/分区局数和训练报告中的综合 Elo 榜单。 |
| `app/ui/training-eval.js` | 独立模型评估面板：显示综合评分、逐局 `size` 结果，并提供导入、评估、续训和对弈入口；运行中显示总进度、实时胜和负盘数、当前阶段、对局信息和逐手 SVG 盘面。 |
| `app/ui/training-room.js` | 共用训练室适配层：把混训快照映射为任务、当前棋局、模型评估进度、样本、阶段、损失曲线和综合榜单，保留棋盘尺寸与当前观察局，并区分本机 CPU、本机 CUDA、远程 CPU 与远程 CUDA。 |

混训回归索引：`tests/test_training_profile.py`、`tests/test_training_selfplay.py`、`tests/test_training_update.py`、`tests/test_training_rating.py`、`tests/test_training_mixed.py`、`tests/test_training_api.py`、`tests/test_training_evaluation.py`、`tests/test_training_growth.py`、`tests/test_training_ui.js`、`tests/test_training_eval_ui.js`、`tests/test_training_room.js`。其中 `test_training_mixed.py` 覆盖任务表、v2 权重与报告兼容，`test_training_api.py` 覆盖启动白名单、远端 payload 和逐帧校验，`test_training_eval_ui.js` 覆盖 v3 逐局尺寸。

改界面时，第 1 手落子、回放、分支、原局返回以及开局弹窗的选择都应通过本机接口验证。底图缓存在绘制层，棋规由 Python 后端执行。界面资源和模板均可离线加载。

复盘的「推荐变化」由 `Desk.analyze_variations` 为当前局面异步调用 `coach.position_variations`，持续模式调用 `coach.stream_position_variations`。围棋使用 KataGo 的候选及搜索采样，五子棋从搜索树采样；分析层给出当前行棋方候选胜率，快照另换算 `blackWinrate`。棋盘选点和候选列表按当前行棋方显示胜率，`blackWinrate` 供胜率图与黑方视角换算。`coach.variation_preview` 按棋规回放各候选并记录每手棋盘变化，快照缓存预览；Web 支持悬停预览、滚轮逐手查看和在列表固定变化，再次点击同一候选可退出固定，点击棋盘则临时试下。悬停和固定变化会冻结当时的线路快照并隐藏其他胜率点，持续分析更新不会替换正在查看的线路。结果按棋谱、完整着法和模型绑定，模型关闭或切换后失效。

`Desk.set_continuous_analysis` 仅采样当前局面，实际黑方胜率按手数写入 `review_curve`，界面绘制散点并连线；`variation_cache` 最多保留 64 个局面的候选，切换手数或试下取消旧任务并采样当前局面。`Desk.cancel` 对围棋会立即发送 KataGo `terminate` 并等待旧查询最终响应，避免远端旧搜索阻塞新局面；切换复盘局面不中断远端五子棋会话，单批搜索限时 1.5 秒，避免每次试下都重连并重载权重。`review_trial` 和 `review_trial_curve` 独立保存临时试下及其胜率，返回原局不改原棋谱或原局曲线。单独的「分析关键手」仍由 `coach.analyze_review` 分析整盘。停止、离开复盘或模型切换会关闭持续状态并让旧任务编号失效。正式复盘页不再渲染重复的教练模块；对局教练首次点击给提示，第二次点击直接显示当前玩家的一手变化。对局可开启沉浸式布局。回归见 `tests/test_variation_review.py`、`tests/test_review_ui.js` 和 `tests/test_winrate_chart.js`。

手动点击关键手和分析完成后自动选中首条结果共用 `Desk.select_lesson`，都会跳到该手落子前的局面。Desk 记录选中项，Tk 更新列表控件，Web 通过快照的 `selectedLesson` 发布。`tests/test_web_review.py` 覆盖两个入口。

选中关键手后，「从此处重下」进入临时练习，学生提交一手后手动展示应手。试走、实战对照和参考变化共用 `Desk` 的练习状态，从同一个棋谱前缀开始。`coach.practice_reply` 按当前线路求应手，`practice_commentary` 从棋规、盘面变化和原分析生成讲解。切题和退出沿用任务编号丢弃旧结果，只有「保存为分支」会写入练习变化。常规重下仍走原棋谱分支。`tests/test_practice_coach.py` 和 `tests/test_web_review.py` 覆盖应手、线路、终局、取消和存档。

普通重下分支由 `Desk.retry` 和 `Desk.open_saved_branch` 进入，沿用原局的执子、对手和模型版本。`Desk.maybe_ai` 使用当前分支局面求应手，`Desk.append_move` 将双方走法写入当前分支。后台任务编号随切换分支、对照实战和返回原局失效。`tests/test_branch_ai.py` 覆盖手番、双停着、旧结果和分支存档。

旧第 1、30、100 轮实验档的五子棋棋谱打开后进入复盘。选择「回到原局」时，未结束的棋局可确认另存后用对应的新档继续对弈。新棋谱使用独立编号，重新记录 AI 权重哈希，原文件保留。

Edge 首页和 Tk 共用 `Desk.refresh_recent_records` / `open_recent_record`。从最近棋谱打开已结束的棋局会直接进入复盘。围棋双方停着但未确认数子仍可继续计分，即使原陪练权重不可用。「继续上局」选最近可续下或可继续数子的棋局。摘要在启动、成功写入或手动刷新时更新。未改动的棋谱略过写入，保留最近保存顺序。`tests/test_game_library.py` 和 `tests/test_recent_records.py` 覆盖摘要、筛选、复盘、计分、失效文件和保存失败。

`Desk.list_records` 为 Edge 棋谱库和 Tk 原生列表返回完整摘要。Web 的 `listRecords` 只在动作响应中带完整列表，常规状态只带最近六份。Web 棋谱库的「打开」和外部棋谱入口直接进入复盘；首页的「继续上局」和最近棋谱仍按原棋局状态恢复。目录扫描通过 JSON 内部编号识别自定义文件名，按文件修改时间排序并提示重复。续下和重下保留所打开的库内文件路径，使用已保存棋谱内容核对外部修改。`tests/test_game_library.py` 和 `tests/test_recent_records.py` 覆盖改名、同编号副本、外部打开和写回。

棋谱管理由 `Desk.rename_saved_record`、`delete_saved_record` 和 `delete_saved_branch` 执行。标题是 JSON 可选字段，`RecordLibrary` 管理条目版本与原子写入，`app/recycle_bin.py` 调用 Windows 回收站。删掉活动对局后重置活动棋谱及后台任务。分支列表版本只在结构或当前棋谱变化时更新，删除活动分支后回到分支起点。管理与 AI 取消回归见 `tests/test_recent_records.py` 和 `tests/test_branch_ai.py`。

五子棋推理位于 `app/az.py`：兼容旧 9×9 `Network`（15 路通过九块重叠 9×9 窗口合并）以及原生多尺寸全卷积 `FCNNetwork`（`config.arch == "fcn"`，9×9 与 15×15 均一次前向推理）。对局、自对弈和评估的搜索均保留全部合法点。自对弈从空盘开始，策略目标使用搜索访问占比。对局室对 `FCNNetwork` 15 路使用分级访问预算（初级 48 / 中级 96 / 高级 160 visits）。内置权重清单仍用 `freestyle-9` 标记旧九路训练记录，v2 混训权重写 `rules="freestyle"`；权重训练棋规与棋谱实际棋规分别校验。回归测试见 `tests/test_gomoku_15.py`。

「模型调试」为围棋和五子棋分别设置 AI 对弈的访问上限、每次搜索时间上限及搜索参数；普通重下复用同一设置。`Desk.set_model_debug_settings` 原子校验参数，`Desk.maybe_ai` 在提交任务时复制设置并在有效应手完成后记录实际耗时和访问数。围棋由 `KataGo.analyze` 传递请求参数，五子棋由 `az.searches` 在搜索迭代间检查时间。设置不影响提示与复盘，只在进程内保留。Web 状态和动作见[内部界面接口](../api.md)，回归见 `tests/test_model_debug.py`。

调试面板还可选择新对局的默认模型，或添加本地围棋与五子棋权重。`Engines.import_weight` 校验后把文件复制到各自的自选目录，不覆盖已有权重；`opponent_choices` 发布可选项。自选围棋切换时 `KataGo` 重启进程加载对应网络，自选五子棋沿用 `load_net` 和缓存。棋谱以已有对手和模型版本字段绑定实际权重，续下及普通分支仍校验版本。权重首选项不改变当前棋局，重启应用后恢复为跟随开局选择。回归见 `tests/test_model_weights.py`。

调试面板可分别关闭围棋和五子棋的 AI 对弈与模型分析；`Desk.get_lessons`、`practice_step` 传递开关，`coach.py` 的规则分支不调用模型，五子棋仍提供直接连五与唯一挡五提示。关闭时取消当前模型任务并清除旧模型分析，停止自动胜率与候选点推理，保留棋局；重新开启后可继续。对应回归见 `tests/test_model_analysis_toggle.py`。

主界面顶栏的模型分析快捷按钮由 `Desk.toggle_model_analysis` 和 `analysis_shortcut_status` 管理，Web 使用 `analysisShortcut` 快照。启动在后台执行并提示首次加载可能需要几分钟；`KataGo.is_ready` 要求引擎存活且已返回有效搜索结果，`warm_gomoku` 在五子棋网络就绪前完成真实前向推理。当前棋种的模型就绪或计算中显示绿灯；加载中显示黄灯，未加载、关闭和错误显示红灯。进程退出时 Web 主动刷新状态，失败可重试；切换棋局按任务编号丢弃旧结果。回归见 `tests/test_analysis_shortcut.py`。

验证权重升级和旧棋谱时，可用项目 `.venv\Scripts\python.exe -B -m unittest discover -s tests -v`。迁移时用相同的 9×9 搜索、每手 64 次访问，对照第 200 轮与旧第 100 轮。Python `random.Random(1605)` 抽取 40 个四手开局，各换先一次，第 200 轮执黑和执白各得 40 胜。

模型控制集中在 `Desk.selected_model`、`Desk.set_model_debug_settings` 和任务票号。分析、对弈和启动共用权重；关停会取消 AI 任务，KataGo 可重新启动，五子棋搜索在下一搜索批次响应取消。当前棋局不会重置。
训练室的主机监控由 app/cloud_training.py 和 app/training.py 按任务绑定 app/compute_metrics.py。查看算力页时，app/ui/training-room.js 按棋种和运行编号查询。远端由 app/ssh_password.py 通过独立 SSH 通道请求 tools/remote_worker.py 的 metrics 模式，按需读取 Linux cgroup 和 NVIDIA 设备计数。测试见 tests/test_compute_metrics.py 和 tests/test_training_room.js。

训练室由 `app/web_host.py` 启用手动提交，并校验 `profileId` 与远程混训能力。`Training.resolve_draft` 处理本机和 SSH 的临时结果，`tools/remote_worker.py` 仅回传最高 Elo 的晋级权重。`app/ui/training.js` 在三个报告页签共用任务选择、综合榜单和历史入口，`app/training_evaluation.py` 按保留的权重轮次查找权重并合并同源模型。`TrainingEvaluation.recycle` 根据已验证的记录回收单轮模型或整次实验，使用 `app/recycle_bin.py`。

远程贡献的逐手局面由 `app/contribution_boards.py` 从 KataGo 官方 JSON 更新棋盘（含初始摆子、提子和停着），再通过 `cloudTraining.boards` 交给训练室的围棋贡献阶段绘制。

本机训练上限为 100 轮，远程上限为 20 轮。Edge 自对弈训练由 `app/training.py` 执行，`app/ui/training.js` 只在训练页可见时轮询可视化数据；切到其他页面不暂停训练。混训不选择单一棋盘，每轮按 9～15 路固定配额 40／6／8／10／14／22／100 局计划纯自对弈，另配 40 局同比例备用局补位。普通卷积起始权重会被拒绝，从零训练自动建立 FCN。每轮从各尺寸的新样本中留出约 10% 作为未增强验证集，按尺寸分桶、每批最多 64 条训练 8 个 epoch；每 2 个 epoch 及末轮计算验证损失，并在晋级前恢复验证损失最低的网络与优化器。回放保留最近 12 个完整轮次、全尺寸合计最多 8192 个局面；未晋级轮次的数据由最近一次晋级或起始模型生成，也保留给下一轮。对上一版先下综合 36 局（12 局 9 路加 24 局 15 路，每手 64 次），得 16～20 分时再加赛 12 局（4 局 9 路加 8 局 15 路，每手 64 次），总分低于 52% 时 Elo 保持不变、保留上一晋级或起始模型并回滚网络与优化器，黑白得分率作为诊断指标。所有自对弈从空盘开始，逐手使用全合法点 PUCT 的归一化访问次数作为策略目标，主对局价值目标取自实际终局。仅自对弈的未访问节点沿用父节点均值。探索期内根先验按温度 1.2 平滑并加入按合法点数折算的 Dirichlet 噪声，探索手数从 9 路 6 手到 15 路 12 手按尺寸插值，温度按手数从 τ=0.75 连续衰减到 τ=0.15，根噪声只在开局期启用。每局逐手随机抽取八种棋盘变换，网络策略反变换回原棋盘。每手另以 2% 概率选择一个不同于主落点的网络策略旁支，整轮结束后把这些旁支局面合并成一次混合尺寸 MCTS 批次，访问分布和根价值作为辅助训练行，不改变主对局轨迹。完整棋局按八种旋转/镜像归一化，重复轨迹只计完成进度而不进入训练，报告记录独立对局、独立开局、重复中后盘局面、旁支录取量与策略熵。CPU 与 CUDA 标准自对弈均为每手 64 次访问，快速模拟仅把自对弈调到每手 8 次。晋级门禁每手 64 次，独立评级与参考模型复测每手 16 次。每轮晋级按相对上一版的换色对局做有上限 Elo 更新；有晋级赛时独立参考局仅作诊断、不重复计分，无晋级赛时才回退参考评级。续训头部学习率从 1e-4、主干从 1e-5 开始，每轮乘 0.85，最低分别为 1e-5 和 1e-6，价值损失权重为 0.5，梯度范数上限为 2；从零训练从 2e-3 降到最低 2.5e-4。Linux CUDA 默认按 cgroup CPU 配额自动启用最多 12 个 actor 的搜索池，同轮计划不少于 64 个局面时启用，活跃根不足 24 时回退串行；`QIXI_SELFPLAY_ACTORS=0` 可显式关闭。CUDA FCN 推理会折叠 BatchNorm、使用 FP16 与 `channels_last`，并优先尝试 `torch.compile`，失败自动回退到融合 FP16。完整复查流程见 [本机训练](local-training.md)。 |

个人错题本由 `app/mistakes.py`（`MistakeBook`）管理，原子写入到 `app/training/mistakes.json` 与 `app/training/settings.json`。支持复盘分析完成后自动收录玩家明显恶手（带可持久化开关，删除自动错题后记入忽略键防重复弹回）、复盘关键手/当前手手动收录，以及残局错题联动（`kind="puzzle"`、`puzzleId`、`add_puzzle_mistake`、`has_puzzle_mistake`、`get_puzzle_mistake_id`，删除后以 `puzzle:<id>` 记入 `dismissedAutoKeys` 防自动重收，手动收录可解除忽略）；`summary()` 额外提供 `puzzleCount` 与 `masteryRate`。错题重做复用 `Desk` 的 `practice` 模式（`kind="mistake"`）和内存临时棋谱，残局错题则经 `Desk.start_mistake` 直接跳转对应残局练习并在无失误通关时推进掌握度（`unmastered` → `reviewing` → `mastered`，连对 2 次掌握），绝不向 `app/games/` 写入临时文件，退出时恢复原棋谱上下文。回归测试见 `tests/test_mistakes.py` 和 `tests/test_web_mistakes.py`。

残局练习由 `app/puzzles.py`（`PuzzleBank`）管理，内置题库位于 `app/puzzles/`（`gomoku_9.json`、`gomoku_15.json`、`go_9.json`、`go_19.json` 共 4 份 24 题）。桌面入口同时加载 `app/puzzles/collections/` 下的离线扩展题库，其中 Go Game Guru 含 420 题。SGF 题包保留变招与 K/D 分级，来源和许可见 [本机说明](../local-training.md)。自定义题持久化到 `app/training/custom_puzzles.json`（标记 `builtin=False`），做题进度原子写入 `app/training/puzzle_progress.json`。支持自定义 JSON（单题/题包，冲突 ID 自动分配唯一自定义 ID）与围棋 SGF 死活题导入（`import_json_text`、`import_sgf_text`）、JSON 题包导出（`export_json_text`）及自定义题删除（`delete_custom_puzzle`），`summary()` 提供 `customCount`、`solveRate` 与 `byGame` 分类统计，并提供 `puzzle_threat_marks` 计算五子棋后续杀点。残局从摆子局面起步，使用 `app/rules.py` 的 `from_stones` 与 `replay_from` 构建并推进局面；围棋残局失败后请求应手时，经 `coach.practice_reply` 向 `app/engines.py` 的 `KataGo.analyze` 传入 `initial_stones` 与 `initial_player`（映射为 KataGo 查询的 `initialStones` 与 `initialPlayer`）。`app/desk.py` 与 `app/web_desk.py` 支持残局错题自动/手动收录联动（`addPuzzleMistake`、`puzzleInMistakes`、`canCollectPuzzle`）、自定义题包导入/导出/删除转发（`importPuzzles`、`exportPuzzles`、`deleteCustomPuzzle`）、VCF 连五及五子棋通关/演示结尾杀点 `marks` 高亮，复用内存临时棋谱并支持多步应手、提示标点、正解演示、跳转下一题与退出恢复。回归测试见 `tests/test_puzzles.py` 和 `tests/test_web_puzzles.py`。
