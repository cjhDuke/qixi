# feat(training): 将五子棋训练逻辑改为 9–15 路混训并统一综合评级

## 关联信息

- 基线：`main` @ `190d6be`
- 分支：`feat/gomoku-mixed-size-training`
- 提交：12 个（含本次收尾提交）
- 关联 Issue：无
- 规模：38 个文件，约 +4.2k / −0.7k

## 目的

核心是训练逻辑变更：把五子棋从“固定 9 路或 15 路、按尺寸分开训练”改为“单模型在 9–15 路混训”，并让训练室、训练报告、模型评估和远程训练围绕同一套综合评分工作。界面调整是这次训练逻辑变更的配套呈现，不是只改前端。

## 训练逻辑变化

| 维度 | main | 本分支 |
| --- | --- | --- |
| 棋盘尺寸 | 固定 9 路或 15 路 | 每轮按固定权重从 9–15 路抽样，单模型覆盖全部尺寸 |
| 自对弈 | 单尺寸批量推进 | 按尺寸分组推进；观察局跟到终局后再切换尺寸 |
| 回放与组批 | 单尺寸样本 | 全尺寸共享回放，按尺寸分桶，每批尺寸唯一 |
| 网络推理 | 9 路或 15 路两套路径 | 原生多尺寸 FCN，统一权重直接推理 9–15 路 |
| 晋级与评级 | 分尺寸或相对评分 | 统一综合 Elo；v3 混评 12 局/36 局 |
| 权重格式 | `boardSize` / `freestyle-9` / `freestyle-15` | `formatVersion=2`、`trainedSizes`、`gamesBySize` |

用户可以观察到：

- 训练室不再选择 9/15 路，而是启动 `gomoku-mixed-v1`；每轮按固定权重抽取 100 局不同尺寸。
- 训练中的棋盘跟随当前观察局，按快照 `boardSize` 绘制 9–15 路，不再假定整个任务只有一个尺寸。
- 训练报告展示混训范围、各尺寸累计局数、综合 Elo 和逐轮换色战绩。
- 模型目录合并同一权重文件，模型名称不再带 `9 路` / `15 路` 后缀，统一显示“模型名称 · 综合 Elo”。
- 模型评估使用综合评级 v3，报告和结果文件按 v3 写入，旧 v2 / 旧评级文件仍可读取。
- 训练室右侧显示当前局面的下一手候选、搜索先验、访问次数和落子概率；旧远端工作端的上一手快照仍可兼容显示。
- 开始训练、停止训练、提交模型评估和导入权重时立即显示忙碌反馈，不再像卡死。
- 训练报告删除自对弈“偏斜”判定和字段，只保留黑白胜负、和棋与平均手数。

## 相对 main 的主要改动

### 1. 训练方案与自对弈

- 新增 `app/training_profile.py`，冻结混训参数：`PROFILE_ID=gomoku-mixed-v1`、`TRAINING_SIZES=9..15`、`PLAYABLE_SIZES=[9,15]`、尺寸抽样权重、CPU/GPU 访问预算和探索手数。
- 新增 `app/training_selfplay.py`，每轮生成固定尺寸、开局种子和走子种子的任务表，按尺寸分组推进搜索；观察局跟到终局后再切换到另一尺寸的活跃棋局。
- 新增 `app/training_update.py`，实现跨尺寸回放、分尺寸组批和参数更新；历史样本全尺寸合计上限 4096，每批最多 64 条且尺寸唯一。
- 新增 `app/training_rating.py`，实现综合晋级对局、内置参考基准和随机落子基准。首批 12 局为 4 局 9 路加 8 局 15 路，加赛 24 局为 8 局 9 路加 16 局 15 路。
- `app/az.py` 支持 v2 混训权重、原生多尺寸 FCN 推理和 15 路专用前向路径；搜索继续保留全部合法点，不加入固定走法或必防点策略集。

### 2. 训练调度、权重与报告

- `app/training.py` 接受 `profileId`，按尺寸汇总样本、观察局、进度和 `gamesBySize`；每轮完成回放、更新、门禁和 v2 权重保存。
- v2 权重不再写单一 `boardSize`，改为 `formatVersion=2`、`rules="freestyle"`、`profileId`、`trainedSizes`、`gamesBySize` 和 `weights`；旧 `freestyle-9` / `freestyle-15` 权重继续可读。
- 混训只接受 FCN 作为起始权重；从零训练建立 `FCNNetwork(width=32, blocks=2)`。
- 训练报告写入 `profileId`、`trainingSizes`、`gamesBySize`，不再写单一 `boardSize`；旧报告缺字段时按 9 路兼容。

### 3. 综合评级与模型目录

- `RATING_VERSION` 提升到 3，评估结果为 `RUNID-rating-v3.json` / `RUNID-rN-rating-v3.json`。
- 综合评级对内置第 200 轮和随机落子基准各下同一套 12 局组合，候选与基准交换黑白；4～8 分时加赛 24 局。
- 模型目录按文件 sha256 合并同源记录，保留 `sources[]`；同一权重只显示一个综合 Elo，模型名称不带路数后缀。
- v2、旧 `rating` 和 `evaluation` 结果仍可读取，不覆盖也不改写。

### 4. 远端训练

- `app/remote_compute.py` 下发 `profileId`、`trainingSizes` 和随机种子，逐帧按该帧 `boardSize` 校验棋盘、末手和候选坐标。
- 工作端新增 `mixedTraining: true` 能力标记；旧工作端没有该标记时，开始混训前直接拒绝并提示更新。
- `tools/remote_worker.py` 执行混训时复用同一个 `Training`，返回混训 telemetry 和逐帧观察局。
- 密码型 SSH 连接会先上传起始权重；SSH 别名连接不能上传文件，只允许从零训练。

### 5. 训练室与报告界面

- `app/ui/training.js` 去掉路数选择，按快照 `boardSize` 绘制 9–15 路棋盘，并随 `gameId` 重置棋盘缓存、动画和悬停状态。
- 训练室右侧改为“下一手搜索快照”：观察局每落一手后，对当前局面补一次展示用 MCTS 根搜索，展示最多 5 个候选的搜索先验、访问次数和访问占比。
- 预览搜索使用与自对弈相同的网络和访问预算，但不注入 Dirichlet 噪声，也不消耗自对弈随机数；实际落子仍由自对弈搜索决定。
- 旧远端工作端只返回上一手搜索时，界面退回“本轮搜索快照”并继续显示，不阻塞训练。
- 开始训练、停止训练、提交评估、停止评估和导入权重时，按钮立即进入禁用/忙碌状态，状态区同步提示等待服务响应。
- 删除自对弈“偏斜”判定及 `healthy` 字段；报告只显示黑白胜负、和棋与平均手数。
- 修复从主导航进入训练报告时仍停留在上次历史任务的问题，默认跟随当前训练。

### 6. 文档与回归

- 更新 `docs/api.md`、`docs/rl-visualization.md`、`docs/ui-components.md`、`docs/ai/INDEX.md` 和 `docs/plans/2026-12-13-mixed-training-contract.md`。
- 新增 `tests/test_training_profile.py`、`tests/test_training_selfplay.py`、`tests/test_training_update.py`、`tests/test_training_rating.py`、`tests/test_training_mixed.py`、`tests/test_training_api.py`、`tests/test_training_eval_ui.js`。
- 更新训练、成长、评估、远端和训练室前端测试，覆盖 v2 权重、v3 评级、混训 API、逐帧校验和下一手候选。

## 接口与兼容性

- `POST /api/training` 新请求使用 `profileId=gomoku-mixed-v1`；旧 `boardSize` 只作为兼容字段接受，不影响新任务。
- 实时快照新增或统一 `profileId`、`trainingSizes`、`playableSizes`、`round`、`completedInRound`、`gameId`、`ply`、`gamesBySize` 和 `learning.example`。
- `learning.example` 新格式为 `kind="next"`、`move=null`、`ply`、`turn`（待走方）、`value`、`target=null`、`visits` 和最多 5 个 `candidates`；旧格式（`move` 为实际末手）继续兼容。
- 旧权重、旧棋谱、旧报告和旧评级文件保持可读；新训练权重使用 v2 格式。
- 旧远端工作端仍可执行旧任务，但混训需要带 `mixedTraining` 标记的新工作端。

## 检查结果

以下为本分支收尾前实际执行的定向检查，不是全仓 `unittest discover`：

```powershell
.\.venv\Scripts\python.exe -B -X utf8 -m unittest tests.test_training tests.test_training_selfplay tests.test_training_mixed tests.test_training_api tests.test_remote_compute -v
# 54 项通过

.\.venv\Scripts\python.exe -B -X utf8 -m unittest tests.test_training_evaluation tests.test_training_growth -v
# 30 项通过

node tests/test_training_ui.js
node tests/test_training_eval_ui.js
node tests/test_training_room.js
# 11 + 3 + 4 = 18 项通过

git diff --check
# 无输出
```

尚未覆盖：

- 未触发 GitHub `Windows checks`（本分支尚未推送）。
- 未做真实 GPU 远端混训端到端；已通过本地 CPU worker 往返测试和远端 payload/帧校验测试。
- 未在最终版本上做 Edge 手工点测；训练室与评估交互由 Node 结构测试和现场截图需求驱动。

## 风险与回滚

- 远端代码必须同步：混训需要更新后的 `app/training_profile.py`、`app/training_selfplay.py`、`app/training_update.py`、`app/training_rating.py`、`app/training.py` 和 `tools/remote_worker.py`；旧工作端会在能力检查阶段被拒绝。
- 下一手预览是观察局的额外展示搜索，不改变训练样本、随机数或落子轨迹，但会增加少量搜索开销。
- 混训起始权重必须是 FCN；旧普通卷积权重只能继续用于旧 9/15 路任务，不能作为混训起点。
- 回滚可直接还原本 PR 的合并提交；旧权重、旧报告和旧评级文件不迁移，仍可读取。

## 审查重点

- 训练逻辑：每轮尺寸抽样、按尺寸自对弈、分尺寸回放/组批和统一 FCN 推理是否正确。
- `app/training.py` 的混训调度、回放/更新、门禁回滚和 v2 权重保存。
- `app/training_rating.py` 与 `app/training_evaluation.py` 的 v3 综合评级口径、12/36 局组合和旧结果兼容。
- `app/remote_compute.py` 的混训能力标记、逐帧 `boardSize` 校验和旧工作端拒绝逻辑。
- `app/ui/training.js` 的下一手候选语义：访问占比是策略目标，实际落子仍由自对弈搜索决定。
- 旧权重、旧报告、旧评级文件和旧远端快照的兼容路径。

## 检查清单

- [x] 训练、评估、远端和训练室相关定向测试通过
- [x] 接口、界面和混训契约文档已同步
- [x] 旧权重、旧报告和旧评级文件保持可读
- [x] 未包含密钥、个人路径或运行数据
- [ ] GitHub CI（尚未推送）
- [ ] 真实 GPU 远端混训端到端（未执行）
