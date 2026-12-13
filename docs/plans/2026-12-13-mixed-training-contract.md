# 五子棋多路数混训接口契约（P0 冻结）

2026-12-13 · 依据 `02-棋习多路数混训实施方案` · 所有 `codex/mix-*` 分支基于本文件所在提交拉出。

本文件只冻结跨工作树的接口与口径；实现细节由各工作树自行决定。任何契约变更必须先修改本文件并在 `maincopy` 提交，再通知相关分支 rebase。

## 1. 训练方案

| 配置 | 值 |
| --- | --- |
| `profileId` | `gomoku-mixed-v1` |
| `trainingSizes` | `[9, 10, 11, 12, 13, 14, 15]` |
| `playableSizes` | `[9, 15]` |
| 抽样权重 | 15:50、14:11、13:7、12:5、11:4、10:3、9:20 |
| `gamesPerRound` | 100（独立、有放回） |
| `batchSize` | 64（同尺寸） |
| `replayRounds` | 8 |
| `replaySamples` | 4096（全尺寸合计） |
| GPU 访问预算 | 15 路 320、9 路 192，其余按尺寸线性插值 |
| CPU 访问预算 | 统一 32 |
| 探索手数 | 15 路 8、9 路 4，其余按尺寸线性插值 |
| 训练棋规 | `freestyle`（五连及以上获胜） |

## 2. 尺寸抽样与开局

- 每轮开始时一次性生成 100 局任务表；每局固定尺寸、开局随机种子和走子随机种子。
- 任务表结构：

```python
{"gameId": "3-74", "size": 13, "openingSeed": 123456, "moveSeed": 987654}
```

- 开局模板仍使用 `RATING_OPENINGS` / `EXTRA_OPENINGS` 的 9 路坐标，按 `divmod(point, 9)` 还原行列后整体平移。
- `gap = size - 9`：奇数路偏移 `gap // 2`；偶数路在 `gap // 2` 与 `gap // 2 + 1` 中分别选择行列偏移。同一开局的全部棋子共用同一组偏移。
- 平移后按真实边长 `N` 做旋转/镜像；搜索从真实轮到的一方开始。

## 3. 权重文件 v2

```json
{
  "formatVersion": 2,
  "rules": "freestyle",
  "config": {"arch": "fcn", "width": 32, "blocks": 2},
  "round": 1,
  "profileId": "gomoku-mixed-v1",
  "trainedSizes": [9, 11, 12, 13, 14, 15],
  "gamesBySize": {"9": 22, "10": 0, "11": 2, "12": 6, "13": 8, "14": 9, "15": 53},
  "weights": {}
}
```

- 新格式不写 `boardSize`；`load_net` 返回的 `net.board_size` 为 `None`。
- `trainedSizes` 为本次任务已产生样本的尺寸，`gamesBySize` 为截至该权重完成的自对弈局数。
- 旧格式 `freestyle-9`、`freestyle-15`、`boardSize` 与旧 `Network` 继续可读。
- 新训练只接受 FCN 作为起始权重；从零训练使用 `FCNNetwork(width=32, blocks=2)`。

## 4. 训练状态与报告

状态新增或统一字段：

```text
profileId, trainingSizes, playableSizes, rounds, games, samples, metrics,
round, completedInRound, gameId, boardSize, ply, gamesBySize,
board, last, checkpoint, elapsed, learning, learner
```

- `trainingSizes` 表示整个任务；`boardSize` 只表示当前观察棋局。
- 训练报告写 `profileId`、`trainingSizes`、`gamesBySize`；新报告不写单一 `boardSize`，旧报告缺字段按 9 路兼容。
- 检查点、报告、评级的解析必须共用 `load_net` / 统一解析函数。

## 5. 内部模块契约

### 5.1 `app/training_profile.py`

```python
PROFILE_ID = "gomoku-mixed-v1"
TRAINING_SIZES = (9, 10, 11, 12, 13, 14, 15)
PLAYABLE_SIZES = (9, 15)

def sample_sizes(rng, count=100) -> list[int]: ...
def search_visits(net, size) -> int: ...
def move_temperature(plies, size) -> float: ...
def make_board(size) -> tuple[int, ...]: ...
def openings_for(size) -> tuple[tuple, tuple]: ...
def transform_opening(opening, size, symmetry) -> tuple[int, ...]: ...
```

### 5.2 `app/training_selfplay.py`

```python
def plan_round(rng, round_index) -> list[dict]: ...
def play_round(net, plan, rng, cancel, publish) -> dict: ...
```

- 返回：

```python
{
  "samples": {9: [(planes, policy, value), ...], ...},
  "health": {"blackWins": int, "whiteWins": int, "draws": int,
             "averagePlies": float},
  "gamesBySize": {9: int, ...},
}
```

- `publish` 接受部分状态字典（`board`、`boardSize`、`gameId`、`ply`、`last`、`learning`、`gamesBySize`），由 `training.py` 合并发布。
- 观察局优先跟到终局，再切换到另一尺寸的活跃棋局。

### 5.3 `app/training_update.py`

```python
def replay_sample(data, replay, rng) -> tuple[dict[int, list], int]: ...
def make_batches(data, rng, batch_size=64) -> list[tuple[int, list]]: ...
def train_batches(net, optimizer, batches, rng, on_batch=None, cancel=None) -> tuple[float, float]: ...
```

- `data` / 返回值均为 `{size: [sample, ...]}`，`sample` 为 `(planes, policy, value)`。
- 返回的损失为按样本数加权的 `(policy_total, value_total)`。
- 批次跨尺寸打乱；每批内尺寸唯一。

### 5.4 `app/training_rating.py`

```python
def gate_openings() -> tuple[list, list]: ...
def mixed_games(candidate, baseline, pairs, visits_for, cancel) -> list[dict]: ...
def gate_match(candidate, previous, cancel) -> str | None: ...
def benchmark_games(net, reference, cancel) -> str: ...
def random_games(net, cancel) -> list[dict]: ...
```

- `pairs` 为 `[(size, opening), ...]`。
- 对局结果至少含 `opening`、`side`、`result`、`plies`、`size`。
- 晋级首批 12 局 = 4 局 9 路 + 8 局 15 路；加赛再 24 局 = 8 局 9 路 + 16 局 15 路。

## 6. 综合评级

- `RATING_VERSION = 3`。
- 评估与晋级使用同一 12 局组合；随机基准也使用同一组合。
- 评估结果 JSON：

```json
{
  "version": 3,
  "runId": "abcdef123456",
  "rounds": 3,
  "elapsed": 12.5,
  "visitsPerMove": 16,
  "trainingSizes": [9, 15],
  "results": [{"opening": 1, "side": "black", "result": "win", "plies": 30, "size": 9}],
  "randomResults": []
}
```

- 同一模型文件按 sha256 合并来源，只保留一个综合 Elo；无成绩显示“待评级”。
- 模型名称不追加 `9路` / `15路` 等后缀，统一使用“模型名称 · 综合 Elo”。

## 7. API 与前端

- 启动：`{"action":"start","rounds":10,"profileId":"gomoku-mixed-v1","builtin":200}`；`boardSize` 只作为旧请求兼容字段接受，不影响新任务。
- 训练页不传 `boardSize`；棋盘读当前帧 `boardSize`，任务范围读 `trainingSizes`，进度读 `round`、`completedInRound`、`gamesBySize`。
- 模型榜单只有一套排序；对弈入口沿用最近一次正式五子棋尺寸，首次默认 15 路。
- 对弈、提示、复盘都按当前棋盘真实尺寸推理，不从训练报告取尺寸。

## 8. 远端

- 任务下发：`profileId`、`rounds`、`seed`、`seedName`、`seedRating`、`trainingSizes`、随机种子。
- 帧校验按每帧自己的 `boardSize`：棋盘长度 `N²`，末手和候选坐标落在当前棋盘内。混训 `learning.example` 优先表示下一手预览：`kind="next"`、`move=null`，候选必须是当前棋盘空点；旧工作端的上一手格式（`move` 为实际末手）继续兼容。
- 工作端能力标记 `mixedTraining: true`；旧工作端没有标记时拒绝启动并提示更新。

## 9. 兼容与边界

- `freestyle-9` / `freestyle-15` 旧权重、旧棋谱、旧报告继续可读。
- 正式对弈仍只开放 9 路与 15 路；训练开放 9–15 路。
- `app/training.py` 继续对外导出旧名字（`Training`、`BOARD_SIZES`、`RATING_*`、`builtin_models`、`paired_games` 等），外部导入路径不变。
