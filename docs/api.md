# 本机 Web JSON 接口

### 五子棋连续混训（默认）

连续混训是新训练任务在 CPU、本机 CUDA 和远程 CPU/CUDA 上共用的唯一公开链路。连续混训快照的 `learner` 提供设备、各尺寸配额和价值权重 0.5。`learning` 按阶段提供实际采样、回放、学习率、批次、验证记录和换色进度。对局按组回传，`confirm` 包含首组成绩。`metrics` 保存已完成轮次的损失、验证最佳 epoch、晋级与回滚，以及有评测时的胜和负序列和区间。训练内的得分率不作为 EMA 的 Elo。

向 `POST /api/training` 发送 `{"action":"start","profileId":"gomoku-continuous-v1","builtin":44,"rounds":100}`。界面默认选择第 44 轮 FCN 权重，并允许所有计算位置勾选快速模拟；连续混训轮数须为 5 的倍数，本机支持 5～100 轮，远程支持 5～20 轮，默认 5 轮。选择权重会新建实验，从第 1 轮计数。旧 `gomoku-mixed-v1` 请求会归一化为连续混训，旧报告仍按原结构读取。

每轮 300 局，9～15 路依次为 45、6、8、10、14、22、195 局。动态搜索、难例复搜、整局划分验证集、20 轮回放、最多 10 个 epoch。每 5 轮对冠军和起点换色评测，满 100 轮追加冠军对起点的 500 局盲测。损失曲线取验证最佳 epoch。本机提交后按任务 ID 保存末轮 EMA（latest.pt，可独立评级）、晋级权重、完整断点（continuous.pt）、逐轮日志（metrics.json）和已完成的盲测（blind.json）；远程草稿回传末轮 EMA 和本机报告。断点含回放数据，可达数百 MB。关闭前未提交的草稿会丢弃。

本文描述 `app/web_host.py` 与 `app/web_desk.py` 的内部协议，仅供随桌面程序运行的 UI 和维护者使用，不是远程服务 API。宿主只绑定 `127.0.0.1` 随机端口，通过 Edge 应用窗口提供页面。端口、会话令牌和隔离 profile 在每次启动时生成。请求不得转发到外部网络或硬编码端口。

## 会话与传输

首页 `GET /` 在 HTML 中注入 `qixi-session` meta。UI 同源请求携带 `X-Qixi-Session`。JSON 状态禁止缓存。所有请求都要求正确的 `Host`（`127.0.0.1:<本次端口>`）。POST 还要求精确匹配本次 Origin 和会话令牌。状态 GET 在有 Origin 时校验其同源性，也必须携带令牌。令牌使用常量时间比较。没有登录账户或跨设备认证流程。不得把此本机信任边界当作可公开部署的鉴权方案。

POST 请求必须是 `application/json`，正文上限 64 KiB，顶层必须为对象。重复 JSON 键和 NaN/Infinity 常量均拒绝。客户端不得依赖超时来取消动作：打开棋谱等对话框动作会等待用户关闭后才响应。

## 路由

| 方法与路径 | 用途及成功响应 |
| --- | --- |
| `GET /` | 返回注入会话 meta 的 `app/ui/index.html`。 |
| `GET /ui/{name}` | 返回静态 UI 白名单文件：`index.html`、`layout.css`、`glass.css`、`desk.js`、`training.js`、`board.js`、`glisse-controls.js`、`component-template.html`。路径不接受子目录。 |
| `GET /api/state` | 返回当前状态快照 JSON。尚未初始化时返回 503 `starting`。 |
| `POST /api/action` | 正文形如 `{"action":"…","args":{…}}`。成功返回操作后的状态快照，棋谱库列表和外部文件选择可附带仅供该次调用使用的数据。 |
| `POST /api/close` | 正文必须是 `{}`。排队关闭窗口/桌面并返回当前快照。 |
| `GET /training-report/{name}` | 只提供 `head-to-head-50-125-200.json`、`head-to-head-15x15-50-125-200.json`。 |
| `GET /report-data/{name}` | 只提供旧训练报告文件 `metrics.csv`、`evaluation-1.html`、`evaluation-1.json`、`gpu-samples.csv`。 |

静态路径在解码后做白名单匹配，并拒绝根目录外或经过符号链接的文件。报告文件使用固定根目录和白名单。除此之外均为 404。

## 动作与参数

无参数动作的 `args` 必须是空对象。动作名和参数由 `WebDesk.dispatch` 严格校验，未知字段或缺字段会被拒绝。

| 动作 | 参数 | 说明 |
| --- | --- | --- |
| `newGame` | `game`、`side`、`opponent` | `game` 为 `go19`、`go9`、`gomoku`、`gomoku15`。`side` 为 `执黑`/`执白`。`opponent` 必须属于该棋种当前可用对手。 |
| `place` | `point` | 从 0 开始的线性棋盘索引，必须在当前棋盘范围内；Web 复盘时在当前局面试下，不修改原棋谱。 |
| `undoReviewTrial`、`resetReviewTrial` | 无 | 撤回一手试下或返回试下起点；切换原局手数也会退出试下。 |
| `lesson`、`branch` | `index` | 分别选择提示/复盘条目或棋谱分支，必须是有效的非负整数索引。选择分支后，如果轮到 AI，则调度分支应手。 |
| `listRecords` | 无 | 刷新本地目录，在动作响应中附加 `recordLibrary`，包含完整的 `records` 与 `warning`。每项多带 `opponent`、`savedAt`（文件修改时间，Unix 毫秒）和管理操作使用的 `revision`。 |
| `renameRecord` | `id`、`revision`、`title` | 校验列表条目版本后，原子更新棋谱的可选标题。标题去除首尾空白后最多 80 个字符，空串恢复默认标题。响应附加刷新后的 `recordLibrary` 和 `recordManageError`。 |
| `deleteRecord` | `id`、`revision` | 校验列表条目版本后，把对应的一份 JSON 移到 Windows 回收站。响应同 `renameRecord`。 |
| `deleteBranch` | `index`、`revision` | 按当前棋谱的 `branchRevision` 校验分支列表版本，只移除该分支并保存。删除活动分支会取消待处理的 AI 应手，回到原局的分支起点。响应附加 `branchDeleteError`。 |
| `openRecord` | 可选布尔值 `review` | 从棋谱库打开外部棋谱选择器，同时接受棋习 JSON 与 SGF。`review` 为 `true` 时 JSON 直接进入复盘；SGF 导入后保存为棋习 JSON 并打开复盘。围棋 SGF 的贴点须在 0 至 100 之间（含端点），非法值在切换棋局和保存前即被拒绝。响应附加 `recordOpened`（布尔值）与 `recordOpenError`（空字符串表示取消或成功）。 |
| `exportSgf` | 无 | 选择保存路径，把当前棋谱主线导出为 SGF（围棋 GM[1]、五子棋 GM[4]），保留贴点、结果与姓名元数据。响应附加 `sgfExported` 与 `sgfExportError`。 |
| `importModels` | 无 | 打开模型导入选择器。可能等待用户处理对话框。 |
| `setModelDebug` | `settings`，可选 `weights`、`analysis` | 同时设置搜索参数、对弈与分析共用的权重及 AI 开关。无效输入整体拒绝；切换当前棋种的权重或关停会取消旧任务，不重开棋局。 |
| `toggleModelAnalysis` | 无 | 启动或关闭当前棋种的 AI 对弈与分析。关闭时立即取消当前模型任务；开启后如果正轮到 AI，则使用选定权重从当前局面继续。 |
| `importModelWeight` | `game` | `game` 为 `go` 或 `gomoku`。打开本机文件选择框，异步校验并复制兼容权重；当前有后台任务时拒绝。导入结果通过 `modelDebug.importMessage` 和后续状态发布。 |
| `installCloudEngine` | 无 | 异步下载并校验官方 Windows OpenCL 训练引擎。 |
| `selectCloudEngine` | 无 | 打开本机文件选择器，选择已安装的官方 KataGo 可执行文件。 |
| `startCloudTraining` | `username`、`password`、`games`；可选 `backend`、`device` | 启动官方 `contribute` 进程。`games` 为 1–64；`backend` 为 `opencl`、`cuda`、`rocm` 或 `tensorrt`；`device` 为 0–255 或 `null`，留空时自动选择。账号不写入配置文件或进程命令行，也不进入状态快照。 |
| `stopCloudTraining`、`forceStopCloudTraining` | 无 | 前者要求引擎结束当前对局并上传，后者立即停止未完成对局；关闭桌面也会立即停止进程。 |
| `refreshRecentRecords` | 无 | 扫描应用棋谱目录，刷新最近棋谱和继续上局候选。 |
| `openRecentRecord` | `id`；可选布尔值 `review` | 以 JSON 内部编号查找应用目录中已索引的棋谱。`review` 为 `true` 时直接进入复盘；否则待数子的围棋回到数子界面，可续下的棋局回到末手，其余棋局打开复盘。 |
| `pass`、`score`、`resume`、`previous`、`next`、`play`、`review`、`analyze`、`hint`、`restart`、`compare` | 无 | 具体可用性取决于棋种、当前局面、模式和异步任务状态。无效状态按动作错误返回。 |
| `practiceStep`、`practiceReset`、`practiceExit`、`practiceSave` | 无 | 分别推进当前变化、从题目起点再试、退出到选中的关键手、保存学生试走。 |
| `practiceLine` | `line` | 切到学生走法 `trial`、实战对照 `actual` 或参考变化 `reference`。 |
| `listMistakes` | 无 | 返回错题本列表 `mistakes`（按 `updatedAt` 降序，每项含 `kind` 为 `"review"`/`"puzzle"` 与 `puzzleId` 为残局编号或 `null`）与摘要 `mistakeSummary`。 |
| `setAutoCollectMistakes` | `enabled` | 布尔值；更新并持久化「复盘自动收录恶手」开关，返回 `mistakeSummary`。 |
| `addLessonMistake` | `index` | 将复盘第 `index` 条关键手手动加入或更新至错题本，返回 `mistakeAdded` 与 `mistakeMessage`。 |
| `addCurrentMistake` | 无 | 将复盘当前手手动加入或更新至错题本，返回 `mistakeAdded` 与 `mistakeMessage`。 |
| `addPuzzleMistake` | 无 | 仅在残局练习中可用；将当前残局手动加入错题本，返回 `mistakeAdded`、`mistakeMessage` 与 `mistakeSummary`。 |
| `startMistake` | `id` | 进入指定错题的独立重做模式（`mode="practice"`，`practice.kind="mistake"`；残局错题切入对应残局练习），不向 `app/games/` 写入临时棋谱。 |
| `deleteMistake`、`resetMistake` | `id` | 分别删除错题（自动收录错题或残局错题删除后记入忽略键避免重复自动弹回）或重置为未掌握状态，均返回刷新后的 `mistakes` 与 `mistakeSummary`。 |
| `listPuzzles` | 无 | 返回残局题库列表 `puzzles` 与进度摘要 `puzzleSummary`（含 `total`、`solved`、`attempted`、`unsolved`、`customCount`、`solveRate`、`byGame`）。 |
| `importPuzzles` | `path`（可选） | 导入 JSON 或围棋 SGF 残局题包；未传 `path` 时弹出文件选择器（取消返回 `{"cancelled": true}`）。成功导入返回 `cancelled: false`、`imported`、`skipped`、`puzzles` 与 `puzzleSummary`。 |
| `exportPuzzles` | `customOnly`、`path`（均可选） | 导出 JSON 残局题包；`customOnly` 为布尔值（默认 `false`），未传 `path` 时弹出保存框（取消返回 `{"cancelled": true}`）。成功返回 `cancelled: false`、`count` 与 `path`。 |
| `deleteCustomPuzzle` | `id` | 校验残局编号并删除自定义题（内置题或不存在的编号按动作错误拒绝），返回刷新后的 `puzzles` 与 `puzzleSummary`。 |
| `startPuzzle` | `id` | 校验残局编号后进入指定残局练习模式（`mode="practice"`，`practice.kind="puzzle"`），加载摆子起始局面且不向 `app/games/` 写入临时棋谱。 |
| `puzzleHint` | 无 | 仅在残局练习中可用；将提示语写入 `notes`，置 `puzzleHintShown=true` 并在 `marks` 中标出当前正解落子点。 |
| `puzzleSolution` | 无 | 仅在残局练习中可用；切入正解演示模式（`puzzleSolutionMode=true`，`line="reference"`），展示第 1 手参考变化与说明，后续手数可用 `practiceStep` 推进。 |
| `puzzleNext` | 无 | 仅在残局练习且 `puzzleNextId` 非空时可用；跳转到下一道待做或同棋种残局题目。 |
| `analyzeVariations` | 无 | 在复盘当前可分析局面异步分析候选着法和变化；模型关闭或已有后台任务时拒绝。 |
| `setContinuousAnalysis` | `enabled` | 布尔值；在复盘的当前可分析局面开启或停止持续分析，周期性采样当前局面的候选、变化和胜率。切换或试下后转而分析新局面，停止时保留已采样结果。 |
| `setVariationCount` | `count` | 设置复盘显示的候选数量，整数 1–6，默认 6；仅筛选已有结果，不重新计算。隐藏已固定选点时清除固定选择。 |
| `selectVariation` | `index`、可选 `point` | 选择当前局面的候选变化，`index=null` 返回当前局面；`point` 用于候选实时排序变化时按坐标确认选点，预览不修改棋谱。 |

状态对象由 `WebDesk.snapshot()` 构造。字段为 `game`、`size`、`board`、`mode`、`turn`、`ended`、`moves`、`total`、`last`、`lastLabel`、`status`、`notes`、`marks`、`dead`、`opponent`、`opponentLabel`、`opponentLabels`、`defaultOpponents`、`modelLabel`、`side`、`opponents`、`canPrevious`、`canNext`、`hintLabel`、`hintDisabled`、`canAnalyze`、`canExportSgf`、`canPass`、`canScore`、`canResume`、`busy`、`lessons`、`selectedLesson`、`branches`、`activeBranch`、`practice`、`pv`、`variationReview`、`continuousAnalysis`、`reviewTrial`、`movePoints`、`curve`、`candidates`、`mistakeSummary`、`collectedLessonPlies`、`mistakeNotice`、`puzzleSummary`。`opponents` 按四种棋种标识映射对手列表，`opponentLabels` 给出对应显示名称；`defaultOpponents` 为各棋种初始化对手，五子棋默认选择当前最强的内置自训权重。`modelLabel` 是当前对弈或复盘实际使用模型的显示名称，界面在页面顶部标注；围棋使用简短权重名，如本机默认 `KataGo · b20c256x2`、远程 AutoDL 镜像默认 `KataGo · Transformer 11B`，五子棋使用「自训 完成时间 · Elo」。`lessons` 和 `branches` 的条目均含 `index` 和 `ply`，`lessons.ply` 是跳过围棋恢复对弈标记的棋面手数。布尔能力字段用于界面显示，后端仍按实际状态校验动作。教练提示首次点击返回提示并把按钮改为「查看变化」，再次点击显示参考变化；`pv` 返回参考点位数组（过滤 `PASS`），对局和重下分支最多包含当前玩家的一手，普通复盘可包含后续变化。`movePoints` 返回历史落子点位数组（`PASS` 对应 `None`）。

`curve` 返回胜率走势数组 `[{"ply": int, "winrate": float}]`，`winrate` 始终是黑方胜率。界面在实时对局中按当前玩家一方显示胜率，本地双人实时对局同时显示黑白双方胜率；复盘走势默认显示黑方胜率，点击图例可在本页切换黑白视角，白方曲线按 1 − 黑方胜率绘制，不修改原始采样，候选选点和棋盘右下角信息仍按当前行棋方或双方显示。本手分析尚未完成时，对局图例沿用最近一手的有效结果，本手数据返回后自动替换。分析当前局面或持续分析只为已采样的局面发布胜率点，界面按手数排序绘制散点及连线，不伪造未分析的数据；分析期间可通过图表切换局面。试下时 `curve` 使用起点之前的原局采样及独立的试下采样，返回原局后恢复原局数据。点击「分析关键手」仍会分析完整棋谱。对局中的「显示胜率 / 隐藏胜率」偏好保存在 `qixi.showLiveWinrate`。

`candidates` 返回当前选中关键手或 AI 候选点的数组 `[{"point": int, "weight": float}]`。`mistakeSummary` 返回错题本统计 `{"total": int, "unmastered": int, "reviewing": int, "mastered": int, "autoCollect": bool, "puzzleCount": int, "masteryRate": int}`。`puzzleSummary` 返回残局题库统计 `{"total": int, "solved": int, "attempted": int, "unsolved": int, "customCount": int, "solveRate": int, "byGame": {"gomoku_9": {"total": int, "solved": int}, "gomoku_15": ..., "go_9": ..., "go_19": ...}}`。

`variationReview` 含 `canAnalyze`、`busy`、`color`、`count`、`options`、`selected` 和 `preview`。`count` 为本次运行中期望显示的数量，`options` 不超过该数量或已分析的可用项数。候选项含坐标 `point`、显示坐标 `label`、当前行棋方估计胜率 `winrate`、按黑方视角换算的 `blackWinrate`（0–1，缺失为 `null`）及 `preview`；候选列表和棋盘数字都按当前行棋方显示其胜率（黑方用 `blackWinrate`，白方用互补值），胜率图和黑方视角换算使用 `blackWinrate`；该胜率不是 `candidates.weight` 推荐权重。每项 `preview` 包含按棋规回放后的 `board`、用于显示变化手数的 `movePoints` 和含停着的坐标文字 `sequence`，以及逐手记录的 `steps`。每步的 `changes` 是相对上一步的 `[交叉点, 棋子颜色]` 数组（0 表示空点），`movePoints` 是该步后仍在棋盘上的变化棋子编号；停着的 `changes` 为空。顶层 `preview` 是选中项的预览，否则为 `null`。变化手数从 1 开始，停着或被提掉的变化棋子对应空项。Web 棋盘或列表悬停时，可通过滚轮逐手查看该预览，界面从当前局面依次应用后端给出的变化；悬停和滚轮不发送动作，不影响固定选择和棋谱。界面在进入悬停或固定变化时保存线路快照，后续持续分析即使发布新的预览，也不会替换当前查看中的线路；固定变化同样隐藏其他候选胜率点。再次点击同一候选会取消固定并恢复普通候选点，离开悬停后恢复固定变化或原局面。切换手数、棋谱、权重或关闭模型后不显示不匹配的结果；后台旧结果按任务编号丢弃。对局和重下分支的 `pv` 最多包含当前玩家的一手推荐，普通复盘使用 `variationReview` 展示完整参考变化，不再另设教练提示模块。

`continuousAnalysis` 含布尔字段 `enabled` 和本棋谱保留的候选缓存数 `cached`。开启后只对当前局面周期性采样，返回已缓存局面时先恢复候选、再继续采样；切换手数或试下时取消旧任务并采样新的当前局面。选点和变化可在采样过程中查看。离开复盘、换棋谱、关闭或切换模型时自动关闭持续分析；停止和切换后旧任务结果不会回写。围棋使用 KataGo 搜索期间的实际采样，本机五子棋使用搜索树的实际采样，远程五子棋按远端返回的搜索批次采样。

`reviewTrial` 含 `active`、`count`、起点原局手数 `basePly` 及仅记录试下棋子的 `movePoints`。Web 点击棋盘会按当前棋规临时交替落子，编号从 1 起；被提掉的试下棋子对应空项。上一手优先撤回一手试下，重置或切换原局手数后返回原局面。围棋因双方停着结束时，可从该终局恢复试下或分析。试下不写入棋谱或保存分支。

`modelDebug` 含当前 `settings`、`defaults`、`weights`、`weightDefaults`、`weightOptions`、`weightLabels`、`analysisEnabled`、`analysisDefaults`、`analysisBusyGame`、`importMessage` 和 `last`。`weightLabels` 将每个可选标识映射为显示文字，内置围棋模型会显示文件名。`setModelDebug` 的 `settings` 必须完整包含以下两个对象，不接受额外字段：

```json
{
  "go": {"visits": 48, "maxTime": 0, "policyTemperature": 0},
  "gomoku": {"visits": 64, "maxTime": 0, "exploration": 1.5}
}
```

`visits` 围棋为 2–100000、五子棋为 1–100000 的整数；KataGo 需要至少两次访问才能返回候选着法。`maxTime` 是 0–600 秒，0 表示不设时间上限。围棋 `policyTemperature` 为 0（使用引擎默认值）或 0.01–5；五子棋 `exploration` 为 0.1–5。访问数和时间是独立上限，先达到任一上限即结束搜索。五子棋对弈在所有合法点上搜索，不强制战术手或首手。15 路远程搜索若未返回全部合法根候选点，客户端会提示更新远端代码。五子棋至少完成一次子节点访问，单次网络推理或引擎初始化也可能超过所设时间。参数仅存于本次进程，应用于之后的对弈与普通重下 AI 应手，不改变提示、复盘或棋谱格式。`last` 初始为 `null`，成功返回后包括 `game`、`opponent`、`move`、实际 `visits`（不可得时为 `null`）、总 `elapsed` 秒以及本次任务所用 `settings`。切换局面后被丢弃的结果不会发布。

可选 `weights` 必须完整包含 `go`、`gomoku`，值属于对应 `weightOptions`；默认值均为 `跟随开局选择`。选择具体权重后，Web 新对局弹窗和 Tk 新开局默认选用该对手，用户仍可在开局设置中另选对手。权重选择只影响新对局，不改变当前或已保存棋谱；普通重下和续下继续核对棋谱原有的模型版本。新对局默认选择仅保留至进程退出，导入的文件则保留在本地。

可选 `analysis` 必须完整包含 `go`、`gomoku` 两个布尔字段，默认均为 `true`。设为 `false` 后，该棋种暂停 AI 应手、提示、复盘、练习应手及胜率/候选点模型分析；五子棋仍保留棋规可以直接判定的连五及唯一挡五提示和应手，围棋不生成新的模型提示。更改当前棋种开关会取消正在执行的模型任务并清除已生成的模型分析结果，不改变棋谱；正在进行的练习保留已有内容。`analysisBusyGame` 在 AI 应手、提示、复盘、练习分析或快捷启动进行中为对应棋种，否则为 `null`。开关仅保留至进程退出。

顶栏快捷按钮使用 `analysisShortcut` 对象：`game` 为当前 `go` 或 `gomoku`，`state` 为 `off`、`unloaded`、`loading`、`ready`、`busy` 或 `error`，`label` 是顶栏短提示，`message` 是详细状态说明，`canToggle` 表示当前能否操作。`weight` 是当前实际选用的模型。`ready` 和使用已就绪模型计算时的 `busy` 均亮绿灯；`loading` 提示首次加载可能需要几分钟。围棋须收到有效的 KataGo 搜索结果、五子棋须完成实际网络推理后才可就绪。失败时显示原因并允许重试。AI 计算或加载时可关闭并中断当前任务；其他后台任务不会被启动操作抢占。开关已允许但模型尚未加载时显示 `unloaded`，可通过快捷按钮预加载，也可由提示或复盘按需加载。

围棋自选权重支持 `.bin.gz` 和 `.bin`，通过本机 KataGo 实际载入并搜索以校验；五子棋支持棋习训练格式的 `.pt`，通过网络与棋规载入校验。原文件保留，成功后副本分别位于 `app/models/katago/custom/` 和 `app/models/gomoku-custom/`；相同内容不会重复复制，也不覆盖现有文件。自选权重以 `KataGo · 文件名` 或 `自选 · 文件名` 作为对手标识，棋谱的既有 `model` 字段记录版本与 SHA-256；原先的内置围棋权重版本格式不变。文件删除或内容变化后，原棋谱仍可复盘，但不会用不同权重自动续下。
`cloudTraining` 为云端训练状态，含 `phase`、`message`、`engine`、`logs` 和本次进程检测到的上传数 `uploaded`。安装、连接和对弈均异步进行；日志由后台线程读取，状态变化经 Tk 主线程发布。`running` 表示客户端已连接服务器，并不证明已经完成上传。上传数量只统计官方客户端报告成功的日志行，最终记录以官方贡献页面为准。用户名和密码不进入快照；密码通过一次性本机命名管道交给训练引擎。

`recentRecords` 含最近保存的至多六份棋谱，按文件修改时间降序排列。每项含 `id`、`game`（`go` 或 `gomoku`）、`size`、`moves`（原局手数，计入停着，跳过恢复对弈标记）、`status`（`playing`、`scoring` 或 `finished`）和 `availability`（`ready`、`legacy` 或 `missing`）。`continueRecordId` 为最近一份可恢复棋谱的编号，候选可在六条以外，无候选时为 `null`。`recentRecordsWarning` 提示目录中无法读取的棋谱，`recentRecordError` 说明单次打开失败，均以空字符串表示无提示。棋谱删除、读入校验失败或切换前无法保存当前对局时，动作返回带反馈的当前快照。

棋谱库按内部编号查找 `app/games/` 的直接子文件，支持自定义文件名和大小写形式的 JSON 扩展名。重复编号优先显示有效的默认命名文件，其余取修改时间最新的一份并提示重复。管理动作校验条目标识与版本，只操作所选文件。库内续下会写回所选文件。外部 JSON 如与库内已有棋谱同编号，使用新编号保存。完整列表、外部文件选择结果和本机文件路径都无需随状态轮询传输。`recentRecords` 和完整列表均含 `title`，空字符串表示默认显示棋种与路数。管理动作的错误字段以空字符串表示成功。

选中关键手后，`restart` 进入 `practice` 模式并保留 `selectedLesson`。其他可重下的普通回放位置仍会建立自由重下分支。练习中的 `practice` 含 `line`、`awaitingMove`、`canStep`、`canCompare`、`canSave`、`kind`（`"review"`、`"mistake"` 或 `"puzzle"`），错题模式还附带 `mistakeId`、`mistakeStatus`、`mistakePassed`、`mistakeStreak`、`mistakeTitle`，残局模式（`practice.kind == "puzzle"`）附带 `puzzleId`、`puzzleTitle`、`puzzleGoal`、`puzzleCategory`、`puzzleDifficulty`、`puzzleStatus`（`"playing"` / `"solved"` / `"failed"`）、`puzzleHintShown`、`puzzleSolutionMode`、`puzzleNextId`、`puzzleInMistakes`、`canCollectPuzzle` 以及关联错题状态字段（`mistakeId`、`mistakeStatus`、`mistakePassed`、`mistakeStreak`），且 `canCompare` 与 `canSave` 为 `false`，其他模式下 `practice` 为 `null`。学生的 `place` 或 `pass` 只提交一手；残局模式下连续正解会自动落出对手应手，走错置为 `"failed"` 并记录尝试次数（开启自动收录且未被忽略时自动收录至错题本），五子棋通关或正解演示末尾未连五时 `marks` 会附带 `puzzle_threat_marks` 计算的后续杀点，可通过 `puzzleHint` 在 `marks` 标出当前正解点或通过 `puzzleSolution` 配合 `practiceStep` 演示参考正解。`practiceStep` 在关键手/错题练习中可异步计算学生走法的一个应手，也可推进已分析的参考变化一手；残局失败后也可调用 `practiceStep` 基于初始摆子分析对手应手。`compare` 在练习中切到实战首手，推进时优先显示棋谱记载的应手，缺少记载时显示根据该局面分析的可能应手。`practiceSave` 将学生首手和已展示的试走应手写入原格式的重下分支，同一次作答只保存一次；错题与残局模式下 `canSave` 为 `false`。

普通 `branch` 模式沿用原棋谱的执子和对手。AI 根据原局前缀与分支着手自动应一手，双方走法写入当前分支。轮到 AI 时玩家无法落子或停着。切换分支、对照实战或返回原局会使待处理的分支应手失效。引擎不可用或权重版本不符时，在 `status` 中给出提示。

## 错误与同步语义

错误响应体为 `{"error":"代码"}`。实现中可见的状态码与错误为：421 `invalid_host`。403 `unauthorized`。400 `invalid_json`、`invalid_body`、`invalid_action`、`action_failed`。413 `too_large`。415 `json_required`。404 `not_found`。503 `starting`。500 `invalid_ui`。无法序列化快照时 `_safe_json` 返回 200 和 `state_unavailable` 错误体。动作参数/状态校验失败映射为 `invalid_action`。分发期间其他异常映射为 `action_failed`，均为 400。不要向调用者暴露 Python 异常。

HTTP 处理线程把动作排进队列。Tk 每 40 ms 在主线程处理队列。动作处理后发布快照，再以该快照回应。引擎任务可异步运行：提交后状态可能显示 `busy`，后续 `GET /api/state` 反映完成结果。当前 UI 在忙碌或持续分析状态延迟 80 ms 轮询，否则延迟 650 ms（`desk.js` 的 `setTimeout`）。这是客户端调度值，不是服务端保证。维护动作分发或快照时，保持 Tk 主线程边界、动作前置条件校验、状态字段与 UI 消费处同步更新。

`cloudTraining.boards` 是当前贡献会话内有限数量的局面快照，按最后收到棋步的新旧排序。每条仅含 `id`、`width`、`height`、棋盘颜色数组 `board`、`moveNumber`、`last`（停着为 `null`）、`lastColor`、`blackWinrate`（落子前黑方估计胜率，可能为 `null`）及 `status`（`live`、`uploaded`、`finished` 或 `ended`）。不传输引擎原始 JSON、账号或任务里的文本字段。

贡献进度另含客户端已确认的 `trainingUploads`、`ratingUploads` 和 `trainingRows`（仅累计日志明确给出行数的训练上传）。每局可含 `taskKind` 和已知的 `trainingRows`；`replay` 保留最近 16 个连续的已观察棋步，包含提子还原信息，以及落子前的胜率、目差、根访问数和最多 5 个有效候选。候选为 `[点位或 null（停着）, 策略先验, 访问次数]`，缺少日志时不补造。官方模型更新不进入状态快照。modelName 仅来自官方开局日志。history 是最近 20 条终态会话的本机汇总，不保存账号、棋谱、主机或原始日志。

### 训练与算力

`POST /api/training` 的 `deleteModel` 接受 `runId` 和整数 `round`，回收该轮本机权重和独立评估文件，保留训练曲线。导入项同时回收导入记录，原始文件不变。`deleteRun` 仅接受 `runId`，回收实验记录及关联的本机权重和评估文件。两者均须在训练和评估空闲时执行，不接受路径，不操作内置模型、对局副本或远端文件。

训练室共用本机和 SSH 提交流程。任务完成或停止且有完整轮次时，快照的 `pending=true` 表示等待用户决定。向 `POST /api/training` 发送 `{"action":"submit","runId":"任务编号"}` 保存完整记录与最高 Elo 的一个晋级权重，或发送 `{"action":"discard","runId":"任务编号"}` 放弃结果。待提交时拒绝新训练，过期编号和重复提交返回 400。放弃或退出后临时结果不可恢复。未提交任务不进入报告列表、模型目录和排名。

远程训练的 `draft=true` 请求在终态快照后通过 SSH 回传权重：连续混训回传末轮 EMA，旧混训回传最强晋级权重。每个文件以 `weight 轮次 字节数` 行开头，紧跟指定长度的二进制数据，全部结束后发送 `done` 行。接收阶段为 `transfer`。提交后 `retrieved=true` 表示远程计算、本机保存，`compute` 保留主机名称。连续混训报告的 `checkpointRound` 为末轮轮次，旧混训为所保留权重的实际轮次；无权重时为 0，`completedRounds` 包含未晋级轮次。

连续混训远程任务在 payload 中带 `profileId`、`trainingSizes` 和 `randomSeed`，可附带 `simulationVisits`；密码连接将所选权重上传为 `seed` 并带 `seedName`、`seedRating`，SSH 别名使用远端仓库内置权重时改为 `builtinSeed` 和同一组显示元数据。工作端以 `continuousTraining: true` 声明支持，旧工作端没有该标记时在开始任务前拒绝并提示更新远端代码；`mixedTraining` 保留为旧方案能力兼容字段。远端每一帧按自己的 `boardSize` 校验：棋盘长度必须为 `boardSize²`，末手和候选坐标必须落在当前棋盘内，不能再用任务首个尺寸校验整个任务。

`GET /api/training` 返回五子棋连续混训状态，包括 `profileId`、`trainingSizes`、`playableSizes`、轮次、局数、样本、当前观察棋盘、逐轮损失、检查点与计算位置。`POST /api/training` 接受 `{"action":"start","rounds":N,"profileId":"gomoku-continuous-v1",...}` 或 `{"action":"stop"}`。连续混训的 `rounds` 必须是 5 的倍数：本机为 5、10……100，远程为 5、10、15、20。启动时可用 `builtin`（内置轮次整数）、`runId` 及可选的 `round`（1–100），或 `custom`（已导入对弈权重的安全文件名）选择起始权重，省略轮次时使用最新权重；旧字段 `builtins` 保留兼容。旧请求中的 `boardSize` 仍按 9 或 15 解析，但不决定混训任务范围；混训固定从 9–15 路抽样。

混训快照新增或统一以下字段：`profileId`、`trainingSizes`、`playableSizes`、`round`、`completedInRound`、`gameId`、`ply`、`gamesBySize`。`trainingSizes` 描述整个任务，固定为 `[9,10,11,12,13,14,15]`；`playableSizes` 为 `[9,15]`，仅表示正式对弈开放的尺寸。`boardSize` 只表示当前观察棋局，可为 9–15；`board` 长度随 `boardSize²` 变化，切换 `gameId` 时整套棋盘、手数、末手和候选一起切换。实时快照顶层的 `gamesBySize` 是本次任务截至当前的累计局数，当前轮的分区局数在 `learning.gamesBySize`；训练报告中的 `gamesBySize` 是本次任务累计，两者都按尺寸键记录。`completedInRound` 只表示当前轮已完成局数。模型评估阶段的 `learning.evaluation` 发布 `phase`（`gate`、`seed`、`random` 或 `reference`）、`completed`、`total`、`wins`、`draws`、`losses` 和当前 `game`（总体局号、开局编号、模型执色、尺寸、末手、手数、行棋方、是否结束及结果）；顶层 `board`、`boardSize`、`gameId`、`ply`、`last` 同步到当前评估棋局。该字段只用于实时遥测，不写入训练报告。

GET 的 `ratingAnchor` 固定为 1000，`models` 是唯一模型目录，覆盖随机落子基准、全部内置权重、自训逐轮权重、导入权重及 `app/models/gomoku-custom/` 中的 `.pt`。目录按文件 sha256 合并同源记录，同一权重只显示一个综合 Elo，并保留 `sources[]` 说明来源。每项至少含 `id`、`name`、`category`、`rating`、`ratingVersion`、`boardSize`、`sizes`、`seedKey`、`seedable`、`playable` 和 `evaluable`，训练与导入项另带 `runId`、`round`、`file`。`sizes` 是可用于继续训练的尺寸；`boardSize` 只保留旧版权重的单尺寸含义，混训权重可以为空。自训模型和内置模型统一命名为「自训 完成时间 · Elo」，没有准确训练时间时使用「自训 第 N 轮 · Elo」，例如「自训 2026-12-15 00:38 · 1594 Elo」「自训 第 98 轮 · 1694 Elo」；导入模型显示「导入 文件名 · Elo」，尚无成绩时显示「待评级」。目录内置并默认用于五子棋对弈的 2026-12-15 00:38 自训权重为 1594 Elo，第 98 轮权重以 1694 Elo 加入同一列表。榜单只按综合分排序，内置权重作为统一的多尺寸校准基准。两者沿用环回服务的会话认证。任务切换页面时继续运行，退出棋习时停止。

可选 `learning` 表示当前轮次的学习细节：`stage`（`prepare`、`openings`、`selfplay`、`samples`、`review`、`mix`、`update`、`save`、`evaluate`、`blind` 或 `complete`）、`round`、局数、样本数、批次数、价值目标分布（负/和/胜）、本轮混入的回放样本数 `replay` 和当前轮 `gamesBySize`。参数更新阶段另提供当前 `epoch`／`epochs`、当前 epoch 的 `batch`／`batches`，以及跨 epoch 单调递增的本轮累计 `roundBatch`／`roundBatches`，远端快照校验范围后下发，旧版工作端缺少这些字段时界面按单 epoch 兼容显示。混训同时提供 `learning.example`，记录当前观察局当前局面的下一手预览：`kind="next"`、`move=null`、`ply`、`turn`（待走方）、`value`、`target=null`、`visits` 与最多 5 个 `candidates`（`move`、`prior`、`visits`）。预览复用观察局实际搜索树，展示与搜索对应的落子前棋盘，访问总数取所有子节点的访问次数之和。策略目标为实际根搜索子节点访问占比。棋盘、末手与预览来自同一局面。每轮按 9～15 路固定配额 40／6／8／10／14／22／100 局安排 200 局，并另配 40 局同比例备用局补位；每局固定尺寸、开局种子和走子种子。训练从空盘开始，搜索保留全部合法点。自对弈中未访问分支沿用父节点当前方的平均估值，评测和对局沿用零初值。只在开局探索期将根先验按温度 1.2 处理并混入 25% Dirichlet 噪声（总浓度 10.83，按合法点数折算 α），探索手数从 9 路 6 手到 15 路 12 手按尺寸线性插值，温度从 0.75 连续衰减到 0.15。每局逐手随机抽取八种旋转或镜像，网络策略反变换回原棋盘，前 6 手按对称归一化避免重复前缀。完整重复棋局不加入训练。标准自对弈在 CPU 与 CUDA 上均使用每手 64 次访问，晋级门禁每手 64 次，独立评级与参考模型复测每手 16 次；快速模拟只把自对弈降至每手 8 次。每轮从新样本中留出约 10% 作为未增强验证集（某尺寸不足 4 条时不切分），默认训练 8 个 epoch，在第 2、4、6、8 个 epoch 计算验证损失并恢复验证损失最低的网络与优化器。远程快照的 `replay`、`targets`、`example` 各自独立校验，单个可选字段异常不会清空整块 `learning`。候选访问次数由实际 MCTS 提供；旧版工作端只返回上一手搜索时仍按 `move` 为实际末手的格式兼容读取。旧版 SSH 工作程序未返回 `learning` 时仍显示基础进度。可选 `learner` 提供真实网络结构、学习率、设备、检查点轮次、优化批次损失、实测自对弈吞吐、`searchActors`（0 表示串行）和 `inferenceBackend`，不包含估算 GPU 利用率；界面据此区分本机 CPU、本机 CUDA、远程 CPU 与远程 CUDA，缺少设备字段时显示设备未记录。Linux CUDA 自对弈默认按 cgroup CPU 配额自动选择 actor，同轮计划少于 64 个局面时串行，单次活跃根不足 24 时回退串行；`QIXI_SELFPLAY_ACTORS=0` 显式关闭。CUDA FCN 推理使用折叠 BatchNorm 的 FP16 融合副本并优先尝试 `torch.compile`，失败自动回退。训练报告的单轮记录另含 `accepted`、`gateScoreRate`、`searchActors` 与 `inferenceBackend`，用于表示该轮是否通过晋级门禁及实际搜索路径。

连续混训的 `start` 请求可附加布尔字段 `simulation`，本机和远程均使用 `true` 将自对弈每手搜索降为 8 次；晋级与独立评估预算不变。省略或传入 `false` 使用标准预算。起始 Elo 沿用选中的权重，未知时以 1000 为起点。快照包括 `localDevice`、`simulationVisits` 和失败时的 `error`。批次数据 `learner.latestBatch` 提供梯度范数和策略熵。报告新增可选的 `metrics[].diagnostics`，含设备、搜索预算、策略来源 `policySource="mcts-visits"`、耗时、梯度、策略熵、价值权重、每轮 8 个 epoch 与采用的最佳 epoch、留出验证样本数及最佳验证损失、指数学习率调度及其下限、独立或重复棋局、重复中后盘局面、开局多样性、旁支搜索尝试数 `sidePositionAttempts`、录取数 `sidePositions` 与因旁支直接终局而跳过数 `skippedFinishedForks`，以及 CUDA 分配显存峰值。`selfPlay.bySize` 提供各尺寸胜负、平均手数、新样本数、独立与重复局面数。历史报告的 `selfPlay.assisted`、`diagnostics.tacticalSamples` 仅用于回看。混训客户端每 15 秒在收到有效运行快照后发送一次 `ping`，新工作端首次心跳后若连续 90 秒未收到下一次心跳，退出该训练进程。旧客户端继续使用原控制通道。远端混训将 `randomSeed` 用于 NumPy 自对弈、回放和组批抽样。有晋级赛结果时，Elo 只按相对上一晋级版的换色对局更新；独立参考局仍保留为诊断值，但 `ratingAdjustments` 中 `reference.delta=0`，不再与晋级赛重复计分；无晋级赛结果时才以参考局回退评级。当上一版与固定参考模型的参数和运行统计完全一致，且落盘复测结果与晋级首批 36 局重叠时，`diagnostics.referenceInGate=true`，保留参考结果但不重复计分。旧报告沿用原评分。报告读取上限为 128 KiB。

围棋题包使用原有的 `importPuzzles` 和 `listPuzzles`。题目 `difficulty` 可包含保留加号的 K/D 级别或 `unrated`，`source` 标注来源，`attribution` 记录离线改编题包的作者与许可。SGF 导入及变招约定见 [本机说明](local-training.md)。

同一训练任务由实时快照的 `runId` 与报告的 `id` 关联。`GET /api/training-reports` 沿用环回会话鉴权，返回 `{"runs":[...]}`，仅列出最近 30 份通过校验的终态记录。混训条目含 `profileId`、`trainingSizes`、`gamesBySize`、起止时间、状态、计划与完成轮次、局数、样本、损失、耗时、计算位置、相对权重路径及本机结果清单路径；新报告不写单一 `boardSize`。缺少 `trainingSizes` 和 `gamesBySize` 的旧记录按 9 路兼容，报告阅读端仍会得到 `boardSize=9`、`trainingSizes=[9]` 和 `gamesBySize={"9": 局数}`。不接受路径参数、也不直接提供文件下载。

`setRemoteCompute` 仅接受 play、training、contribution 全为空串，用于恢复本机。对局 AI 正忙时禁止切换对局算力。远程连接只走指定镜像的 SSH 密码直连流程。

`POST /api/compute-connect` 接受 `command`、`password`、`fingerprint` 三个字符串、可选的 32 位十六进制 `progressId`，以及可选的 `checks`。`checks` 须完整包含 `analysis`、`gomoku`、`training`、`contribution` 四个布尔值，至少一项为真；省略时沿用全部检查。首次遇到未知主机时，在发送密码前返回 409 和 `fingerprint`；用户核对后再次提交该指纹。已知主机密钥变更时返回 409 和新指纹及原指纹 `previousFingerprint`。用户确认后同时提交这两个字符串，原记录与新主机密钥均核对一致且登录成功后才更新记录。验证成功后自动准备轻量的远端工作目录，返回 `sessionId`、`host` 和 `capabilities`。`sessionId` 是仅在本机短暂有效的随机引用，指向只保存在内存中的认证信息。`POST /api/compute-connect-progress` 按 `progressId` 查询阶段；`POST /api/compute-connect-cancel` 取消同一连接并关闭已建立的 SSH 会话。默认围棋模型来自镜像，五子棋及自选权重按需同步。

`capabilities.autoDL` 标识镜像模式，`gpuVisible` 表示驱动能枚举 NVIDIA 设备。`checked` 记录实际检查范围，界面对局同时选择 analysis 与 gomoku。缺少 Python 时也返回检查范围，允许安装。五子棋实测 GPU 运算，训练额外检查反向传播。围棋默认使用镜像预装 CUDA 引擎和模型，`requirements` 中的 analysisProvider、analysisVersion、analysisActiveBackend、analysisSuggestedThreads、analysisModelSha256 和 analysisProfileId 描述已验证组合。启动时重新核对摘要。contributionRevision 返回已核对的官方贡献引擎 Git 提交，contributionRun 表示 GTP 加载网络成功，contributionNetwork 表示官网 TCP 443 可达。账号登录和上传需在训练室实际执行。

远程贡献固定使用 CUDA，本机贡献保留 backend 和 device 选项。贡献配置在远端通过 Linux memfd 传递，账号不进入状态快照。

`POST /api/compute-install` 接受 sessionId、component、variant。镜像会话仅支持 python 搭配空字符串、gomoku 搭配 cu130、contribution 搭配 cuda132。返回 jobId，使用 `POST /api/compute-install-status` 轮询。成功返回重新检查结果和新 sessionId，安装失败时可使用返回的新会话重试。`POST /api/compute-refresh` 接受 sessionId 和可选 checks，更新检查范围、结果和会话。

`setRemotePasswordCompute` 接受 `sessionId` 和 `roles`；`roles` 必须完整包含 `play`、`training`、`contribution` 三个布尔值，至少一项为 `true`。被选任务使用已准备好的主机，其他任务保留原设置；新直连会话必须与最近检查范围一致，且所选检查均通过才能应用。`remoteCompute` 仍只公布各任务的主机显示名称，`remoteComputeType` 为 `local` 或 `password`；均不包含密码。远程主机指纹仅追加保存在当前工作树的 `app/models/remote-ssh/known-hosts.jsonl`，主机指纹变化时拒绝连接。

### 逐轮权重与训练成长

- 混训权重使用 `formatVersion=2`，字段为 `rules="freestyle"`、`config`、`round`、`profileId`、`trainedSizes`、`gamesBySize` 和 `weights`，不写 `boardSize`；`load_net` 载入后返回 `net.board_size=None`，同一份权重可直接在 9–15 路推理。`trainedSizes` 只列出本次任务已产生样本的尺寸，`gamesBySize` 是截至该权重完成时的累计自对弈局数。旧 `freestyle-9`、`freestyle-15`、`boardSize` 和旧 `Network` 仍可读。新训练只接受 FCN 作为起始权重，从零训练建立 `FCNNetwork(width=32, blocks=2)`。
- 训练的 `learning.stage` 增加 `evaluate`。完整换色后 `metrics[]` 追加 `match`（对上一版的 36 局或含加赛的 48 局 W/D/L，每手 64 次）、`winRate`、`scoreRate`、`gateBlackRate`、`gateWhiteRate`、`random`（独立评估集对固定随机落子的 12 局 W/D/L）、`reference`（独立评估集对内置第 200 轮的 12 局 W/D/L）、`ratingVersion=3`、`ratingAnchor=1000`、有上限的 `ratingAdjustments`、连续计分的 `elo` 和相较上一版的 `delta`。晋级首批 36 局为 12 局 9 路加 24 局 15 路；16～20 分时加赛 12 局为 4 局 9 路加 8 局 15 路。独立评估集为 4 局 9 路加 8 局 15 路，与晋级开局完全不相交，每手 16 次。`vsSeed` 保存对起始模型的 12 局战绩，`seedRating` 记录训练起点 Elo。总分低于 52% 时 `accepted=false`，不更新 Elo 或自对弈模型，网络与优化器回滚到最近一次晋级状态；本轮完整自对弈由最近一次晋级模型或起始模型产生，仍加入下一轮回放。`gateBlackRate`、`gateWhiteRate` 保留为黑白两侧的诊断指标。评估局的模型与基准使用训练设备，CUDA 训练时不再复制到 CPU；每个晋级候选每轮重新测试随机基准。`selfPlay` 记录本轮自对弈的黑胜、白胜、和棋、平均手数、独立与重复棋局、独立开局、重复中后盘局面和策略熵；`replay` 记录本轮混入的回放样本数。明显不符合随机基准的极端分数按保守阈值校正，并写入 `ratingAdjustmentReason`。旧记录仅有的相对 elo 不参与排名。
- `POST /api/training` 的 `start` 统一启动连续混训，起始权重用 `builtin`、`runId`（可带 `round`）或 `custom` 选择；不再传 `boardSize`，旧字段只做兼容解析。密码型远程连接按需上传所选权重；SSH 别名连接使用远端 `~/qixi` 仓库内置权重。远端回报的 `seedName`、`seedRating`、`profileId`、`trainingSizes` 和当前观察 `boardSize` 随任务状态保存。
- `uploadTrainingWeight` 不接受参数，原生文件框选择本机 .pt，返回 `uploadedRun`（取消为 null）或 `uploadError`。记录以 `kind=upload`、`label`、`sourceRound` 标识，单份权重按第 1 个槽位读取，无训练损失或训练局数。
- `GET /api/training-reports` 中的本机可用权重列表为 `weights[]`，包含 `round`、`filename` 、可选的统一评分 `rating` 和手动对战摘要 `benchmark`。旧任务只列实际存在的文件。计分与文件命名见[强化学习可视化](rl-visualization.md)。

### 本机训练评估与算力

- GET /api/host-metrics?mode=go 查询正在执行的围棋贡献，mode=gomoku 查询正在执行的五子棋训练。省略查询参数沿用围棋入口。接口需要本机会话鉴权，只接受这两个任务选择，不接受主机地址或命令。scope 取 local-host、remote-host 或 idle。活动任务返回 runId、host、cpuPercent、cpuCores、gpuPercent、gpuScope、gpuSource、sampledAt、gpuSampledAt 和 failed。host 只包含远端地址和端口，cpuCores 是容器 CPU 配额，缺失时 CPU 按整机计。GPU 来源为 Windows 最忙引擎或 NVIDIA 最忙可见设备。采样值不可用时为 null，断线不切换采样主机。cloudTraining.runId 为活动贡献会话标识，和训练的 runId 一样用于丢弃迟到的采样。
- GET /api/training-evaluation?runId=… 查询训练任务的当前或持久结果；POST /api/training-evaluation 接受 action（start 或 stop）与 runId。GET 与 POST 均可附带 round 指定已存档轮次，默认最新。评估和五子棋训练不可并行启动；仅接受有效本机训练任务的已完成轮次权重。综合评级使用 `RATING_VERSION=3`：在独立评估集的 12 局组合上，对内置第 200 轮和随机落子基准分别换色测评，即 4 局 9 路加 8 局 15 路。该评估集与晋级门禁开局完全不相交。状态分别发布 `results`/`randomResults`、`trainingSizes`、得分率、表现分与 `ratingVersion=3`。运行中另发布 `evaluationStage`（`preparing`、`baseline` 或 `random`）、`completedGames`、固定总进度 `totalGames` 和 `currentGame`；`currentGame` 含总体局号、开局编号、候选模型执色、棋盘尺寸、当前 `board`、末手 `last`、手数 `ply`、行棋方 `turn`、是否结束与结果，随每批落子更新。`wins`/`draws`/`losses` 和 `randomWins`/`randomDraws`/`randomLosses` 同样实时更新，结束后清空仅用于运行态的 `currentGame`。结果 JSON 字段为 `version`、`runId`、`rounds`、`elapsed`、`visitsPerMove`、`trainingSizes`、`results` 和 `randomResults`，每行含 `size`；文件名为 `RUNID-rating-v3.json` 或 `RUNID-rN-rating-v3.json`。已有的 v2、旧 `rating` 和 `evaluation` 文件仍可读取，不覆盖也不改写。
- 本机 CPU 混训在训练任务期间临时使用最多 8 个 PyTorch 线程，结束时恢复原设置；`QIXI_CPU_THREADS` 可覆盖训练线程数。`learner.cpuThreads` 和单轮 `diagnostics.cpuThreads` 发布实际值，CPU 自对弈的 `inferenceBackend` 为 `cpu-fp32-fused`，CUDA 和远程快照不伪造线程字段。
- Web 动作 importTrainingWeight 接受 runId 和可选的 round，返回训练模型标识 trainingWeight 或可读的 trainingWeightError，不接受浏览器传入路径，不改变当前棋局。newGame 的可选布尔字段 followChosen 仅用于显式选择本机自选五子棋模型，确认新局时才清除五子棋的调试覆盖。
