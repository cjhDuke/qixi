# 本机 Web JSON 接口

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
| `place` | `point` | 从 0 开始的线性棋盘索引，必须在当前棋盘范围内。 |
| `lesson`、`branch` | `index` | 分别选择提示/复盘条目或棋谱分支，必须是有效的非负整数索引。选择分支后，如果轮到 AI，则调度分支应手。 |
| `listRecords` | 无 | 刷新本地目录，在动作响应中附加 `recordLibrary`，包含完整的 `records` 与 `warning`。每项多带 `opponent`、`savedAt`（文件修改时间，Unix 毫秒）和管理操作使用的 `revision`。 |
| `renameRecord` | `id`、`revision`、`title` | 校验列表条目版本后，原子更新棋谱的可选标题。标题去除首尾空白后最多 80 个字符，空串恢复默认标题。响应附加刷新后的 `recordLibrary` 和 `recordManageError`。 |
| `deleteRecord` | `id`、`revision` | 校验列表条目版本后，把对应的一份 JSON 移到 Windows 回收站。响应同 `renameRecord`。 |
| `deleteBranch` | `index`、`revision` | 按当前棋谱的 `branchRevision` 校验分支列表版本，只移除该分支并保存。删除活动分支会取消待处理的 AI 应手，回到原局的分支起点。响应附加 `branchDeleteError`。 |
| `openRecord` | 无 | 从棋谱库显式打开外部 JSON 选择器。响应附加 `recordOpened`（布尔值）与 `recordOpenError`（空字符串表示取消或成功）。 |
| `importModels` | 无 | 打开模型导入选择器。可能等待用户处理对话框。 |
| `setModelDebug` | `settings`，可选 `weights`、`analysis` | 同时设置搜索参数、对弈与分析共用的权重及 AI 开关。无效输入整体拒绝；切换当前棋种的权重或关停会取消旧任务，不重开棋局。 |
| `toggleModelAnalysis` | 无 | 启动或关闭当前棋种的 AI 对弈与分析。关闭时立即取消当前模型任务；开启后如果正轮到 AI，则使用选定权重从当前局面继续。 |
| `importModelWeight` | `game` | `game` 为 `go` 或 `gomoku`。打开本机文件选择框，异步校验并复制兼容权重；当前有后台任务时拒绝。导入结果通过 `modelDebug.importMessage` 和后续状态发布。 |
| `installCloudEngine` | 无 | 异步下载并校验官方 Windows OpenCL 训练引擎。 |
| `selectCloudEngine` | 无 | 打开本机文件选择器，选择已安装的官方 KataGo 可执行文件。 |
| `startCloudTraining` | `username`、`password`、`games`；可选 `backend`、`device` | 启动官方 `contribute` 进程。`games` 为 1–64；`backend` 为 `opencl`、`cuda`、`rocm` 或 `tensorrt`；`device` 为 0–255 或 `null`，留空时自动选择。账号不写入配置文件或进程命令行，也不进入状态快照。 |
| `stopCloudTraining`、`forceStopCloudTraining` | 无 | 前者要求引擎结束当前对局并上传，后者立即停止未完成对局；关闭桌面也会立即停止进程。 |
| `refreshRecentRecords` | 无 | 扫描应用棋谱目录，刷新最近棋谱和继续上局候选。 |
| `openRecentRecord` | `id` | 以 JSON 内部编号查找应用目录中已索引的棋谱。待数子的围棋回到数子界面，可续下的棋局回到末手，其余棋局打开复盘。 |
| `pass`、`score`、`resume`、`previous`、`next`、`play`、`review`、`analyze`、`hint`、`restart`、`compare` | 无 | 具体可用性取决于棋种、当前局面、模式和异步任务状态。无效状态按动作错误返回。 |
| `practiceStep`、`practiceReset`、`practiceExit`、`practiceSave` | 无 | 分别推进当前变化、从题目起点再试、退出到选中的关键手、保存学生试走。 |
| `practiceLine` | `line` | 切到学生走法 `trial`、实战对照 `actual` 或参考变化 `reference`。 |

状态对象由 `WebDesk.snapshot()` 构造。字段为 `game`（上述棋种标识）、`size`、`board`（扁平棋盘）、`mode`、`turn`、`ended`、`moves`、`total`、`last`、`lastLabel`、`status`、`notes`、`marks`、`dead`、`opponent`、`side`、`opponents`、`canPrevious`、`canNext`、`hintLabel`、`hintDisabled`、`canAnalyze`、`canPass`、`canScore`、`canResume`、`busy`、`lessons`、`selectedLesson`、`branches`、`activeBranch`、`practice`、`pv`、`movePoints`、`curve`、`candidates`。`opponents` 按四种棋种标识映射对手列表。`lessons` 和 `branches` 的条目均含 `index` 和 `ply`。`lessons.ply` 是棋面手数，跳过围棋恢复对弈标记。布尔能力字段用于界面显示，后端仍按实际状态校验动作。`pv` 在复盘且 `stage >= 3` 时返回 AI 参考变化点位数组（过滤 `PASS`），否则返回 `[]`。`movePoints` 返回全盘历史落子点位数组（`PASS` 对应 `None`，用于按需绘制手数标记）。`curve` 返回胜率走势数组 `[{"ply": int, "winrate": float}]`。`candidates` 返回当前选中关键手或 AI 候选点的数组 `[{"point": int, "weight": float}]`。

`modelDebug` 含当前 `settings`、`defaults`、`weights`、`weightDefaults`、`weightOptions`、`weightLabels`、`analysisEnabled`、`analysisDefaults`、`analysisBusyGame`、`importMessage` 和 `last`。`weightLabels` 将每个可选标识映射为显示文字，内置围棋模型会显示文件名。`setModelDebug` 的 `settings` 必须完整包含以下两个对象，不接受额外字段：

```json
{
  "go": {"visits": 48, "maxTime": 0, "policyTemperature": 0},
  "gomoku": {"visits": 64, "maxTime": 0, "exploration": 1.5}
}
```

`visits` 围棋为 2–100000、五子棋为 1–100000 的整数；KataGo 需要至少两次访问才能返回候选着法。`maxTime` 是 0–600 秒，0 表示不设时间上限。围棋 `policyTemperature` 为 0（使用引擎默认值）或 0.01–5；五子棋 `exploration` 为 0.1–5。访问数和时间是独立上限，先达到任一上限即结束搜索。五子棋至少完成一次子节点访问，单次网络推理或引擎初始化也可能超过所设时间。参数仅存于本次进程，应用于之后的对弈与普通重下 AI 应手，不改变提示、复盘或棋谱格式。`last` 初始为 `null`，成功返回后包括 `game`、`opponent`、`move`、实际 `visits`（不可得时为 `null`）、总 `elapsed` 秒以及本次任务所用 `settings`。切换局面后被丢弃的结果不会发布。

可选 `weights` 必须完整包含 `go`、`gomoku`，值属于对应 `weightOptions`；默认值均为 `跟随开局选择`。选择具体权重后，Web 新对局弹窗和 Tk 新开局默认选用该对手，用户仍可在开局设置中另选对手。权重选择只影响新对局，不改变当前或已保存棋谱；普通重下和续下继续核对棋谱原有的模型版本。新对局默认选择仅保留至进程退出，导入的文件则保留在本地。

可选 `analysis` 必须完整包含 `go`、`gomoku` 两个布尔字段，默认均为 `true`。设为 `false` 后，该棋种暂停 AI 应手、提示、复盘、练习应手及胜率/候选点模型分析；五子棋仍保留棋规可以直接判定的连五及唯一挡五提示和应手，围棋不生成新的模型提示。更改当前棋种开关会取消正在执行的模型任务并清除已生成的模型分析结果，不改变棋谱；正在进行的练习保留已有内容。`analysisBusyGame` 在 AI 应手、提示、复盘、练习分析或快捷启动进行中为对应棋种，否则为 `null`。开关仅保留至进程退出。

顶栏快捷按钮使用 `analysisShortcut` 对象：`game` 为当前 `go` 或 `gomoku`，`state` 为 `off`、`unloaded`、`loading`、`ready`、`busy` 或 `error`，`label` 是顶栏短提示，`message` 是详细状态说明，`canToggle` 表示当前能否操作。`weight` 是当前实际选用的模型。`ready` 和使用已就绪模型计算时的 `busy` 均亮绿灯；`loading` 提示首次加载可能需要几分钟。围棋须收到有效的 KataGo 搜索结果、五子棋须完成实际网络推理后才可就绪。失败时显示原因并允许重试。AI 计算或加载时可关闭并中断当前任务；其他后台任务不会被启动操作抢占。开关已允许但模型尚未加载时显示 `unloaded`，可通过快捷按钮预加载，也可由提示或复盘按需加载。

围棋自选权重支持 `.bin.gz` 和 `.bin`，通过本机 KataGo 实际载入并搜索以校验；五子棋支持棋习训练格式的 `.pt`，通过网络与棋规载入校验。原文件保留，成功后副本分别位于 `app/models/katago/custom/` 和 `app/models/gomoku-custom/`；相同内容不会重复复制，也不覆盖现有文件。自选权重以 `KataGo · 文件名` 或 `自选 · 文件名` 作为对手标识，棋谱的既有 `model` 字段记录版本与 SHA-256；原先的内置围棋权重版本格式不变。文件删除或内容变化后，原棋谱仍可复盘，但不会用不同权重自动续下。
`cloudTraining` 为云端训练状态，含 `phase`、`message`、`engine`、`logs` 和本次进程检测到的上传数 `uploaded`。安装、连接和对弈均异步进行；日志由后台线程读取，状态变化经 Tk 主线程发布。`running` 表示客户端已连接服务器，并不证明已经完成上传。上传数量只统计官方客户端报告成功的日志行，最终记录以官方贡献页面为准。用户名和密码不进入快照；密码通过一次性本机命名管道交给训练引擎。

`recentRecords` 含最近保存的至多六份棋谱，按文件修改时间降序排列。每项含 `id`、`game`（`go` 或 `gomoku`）、`size`、`moves`（原局手数，计入停着，跳过恢复对弈标记）、`status`（`playing`、`scoring` 或 `finished`）和 `availability`（`ready`、`legacy` 或 `missing`）。`continueRecordId` 为最近一份可恢复棋谱的编号，候选可在六条以外，无候选时为 `null`。`recentRecordsWarning` 提示目录中无法读取的棋谱，`recentRecordError` 说明单次打开失败，均以空字符串表示无提示。棋谱删除、读入校验失败或切换前无法保存当前对局时，动作返回带反馈的当前快照。

棋谱库按内部编号查找 `app/games/` 的直接子文件，支持自定义文件名和大小写形式的 JSON 扩展名。重复编号优先显示有效的默认命名文件，其余取修改时间最新的一份并提示重复。管理动作校验条目标识与版本，只操作所选文件。库内续下会写回所选文件。外部 JSON 如与库内已有棋谱同编号，使用新编号保存。完整列表、外部文件选择结果和本机文件路径都无需随状态轮询传输。`recentRecords` 和完整列表均含 `title`，空字符串表示默认显示棋种与路数。管理动作的错误字段以空字符串表示成功。

选中关键手后，`restart` 进入 `practice` 模式并保留 `selectedLesson`。其他可重下的普通回放位置仍会建立自由重下分支。练习中的 `practice` 含 `line`、`awaitingMove`、`canStep`、`canCompare`、`canSave`，其他模式下为 `null`。学生的 `place` 或 `pass` 只提交一手。`practiceStep` 可异步计算学生走法的一个应手，也可推进已分析的参考变化一手。`compare` 在练习中切到实战首手，推进时优先显示棋谱记载的应手，缺少记载时显示根据该局面分析的可能应手。`practiceSave` 将学生首手和已展示的试走应手写入原格式的重下分支，同一次作答只保存一次。

普通 `branch` 模式沿用原棋谱的执子和对手。AI 根据原局前缀与分支着手自动应一手，双方走法写入当前分支。轮到 AI 时玩家无法落子或停着。切换分支、对照实战或返回原局会使待处理的分支应手失效。引擎不可用或权重版本不符时，在 `status` 中给出提示。

## 错误与同步语义

错误响应体为 `{"error":"代码"}`。实现中可见的状态码与错误为：421 `invalid_host`。403 `unauthorized`。400 `invalid_json`、`invalid_body`、`invalid_action`、`action_failed`。413 `too_large`。415 `json_required`。404 `not_found`。503 `starting`。500 `invalid_ui`。无法序列化快照时 `_safe_json` 返回 200 和 `state_unavailable` 错误体。动作参数/状态校验失败映射为 `invalid_action`。分发期间其他异常映射为 `action_failed`，均为 400。不要向调用者暴露 Python 异常。

HTTP 处理线程把动作排进队列。Tk 每 40 ms 在主线程处理队列。动作处理后发布快照，再以该快照回应。引擎任务可异步运行：提交后状态可能显示 `busy`，后续 `GET /api/state` 反映完成结果。当前 UI 在忙碌状态延迟 190 ms 轮询，否则延迟 650 ms（`desk.js` 的 `setTimeout`）。这是客户端调度值，不是服务端保证。维护动作分发或快照时，保持 Tk 主线程边界、动作前置条件校验、状态字段与 UI 消费处同步更新。

`cloudTraining.boards` 是当前贡献会话内有限数量的局面快照，按最后收到棋步的新旧排序。每条仅含 `id`、`width`、`height`、棋盘颜色数组 `board`、`moveNumber`、`last`（停着为 `null`）、`lastColor`、`blackWinrate`（落子前黑方估计胜率，可能为 `null`）及 `status`（`live`、`uploaded`、`finished` 或 `ended`）。不传输引擎原始 JSON、账号或任务里的文本字段。

### 训练与算力

`GET /api/training` 返回自对弈训练状态（轮次、局数、样本、棋盘、逐轮损失、检查点与计算位置）。`POST /api/training` 接受 `{"action":"start","rounds":1}`（轮数 1–20）或 `{"action":"stop"}`。两者沿用环回服务的会话认证。任务切换页面时继续运行，退出棋习时停止。

`setRemoteCompute` 接受 `play`、`training`、`contribution` 三个 SSH Host 别名字符串，空串表示本机。当前会话的配置在 `remoteCompute` 快照字段中发布；`POST /api/compute-check` 仅在用户点击测试时对 `{"alias":"qixi-gpu"}` 发起 SSH 能力检查。配置本身不包含凭据、不主动连接，也不迁移已经启动的训练任务。对局 AI 正忙时禁止切换其算力，避免已有计算结果混入新配置。

`POST /api/compute-connect` 接受 `command`、`password`、`fingerprint` 三个字符串，以及可选的 32 位十六进制 `progressId`。首次遇到未知主机时，在发送密码前返回 409 和 `fingerprint`；用户核对后再次提交该指纹。验证成功后自动准备轻量的远端工作目录，返回 `sessionId`、`host` 和 `capabilities`。`sessionId` 是仅在本机短暂有效的随机引用，指向只保存在内存中的认证信息。`POST /api/compute-connect-progress` 按 `progressId` 查询阶段；`POST /api/compute-connect-cancel` 取消同一连接并关闭已建立的 SSH 会话。默认围棋和五子棋权重在实际使用时按需同步，官方贡献不需要这些对局权重。

`capabilities.requirements` 区分 Python、分析引擎、默认模型、贡献引擎、PyTorch 和 Linux memfd 等检查结果；缺少 Python 时 SSH 连接仍可返回，供用户选择安装。Python 检查会尝试棋习环境、PATH 和常见 Conda 位置，并实际运行候选解释器确认版本为 3.10 或更新。memfd 检查会实际创建并关闭文件描述符，Python 缺少 `os.memfd_create` 时回退调用 libc，按系统真实能力报告。`capabilities.cudaVersion` 和 `cudnnVersion` 公布远端 PyTorch 检测到的版本；`requirements.analysisBackend` 只在三者之一完全匹配 KataGo v1.16.3 官方分析包时取值 `cuda128`（CUDA 12.8/cuDNN 9.8）、`cuda125`（CUDA 12.5/cuDNN 8.9）或 `cuda121`（CUDA 12.1/cuDNN 8.9），否则为空串。自动安装不得在空串时猜测或回退 OpenCL。

`POST /api/compute-install` 接受 `sessionId`、`component`、`variant`，只在用户点击时启动对应后台任务并返回随机 `jobId`。项目白名单为 `python`、`analysis`、`model`、`contribution`、`gomoku`，后端也采用固定白名单。`analysis` 的 `variant` 为 `opencl`、`cuda121`、`cuda125` 或 `cuda128`；`opencl` 只在用户明确选择时使用。`POST /api/compute-install-status` 接受 `jobId`，返回进度和状态；成功后附带重新检查结果和新的 `sessionId`。失败时返回错误及可供重试的新会话引用。`POST /api/compute-refresh` 接受 `sessionId` 并返回重新检查结果。安装包来源、校验和及远程路径不由 UI 提供，密码不进入任务状态。

`setRemotePasswordCompute` 接受 `sessionId` 和 `roles`；`roles` 必须完整包含 `play`、`training`、`contribution` 三个布尔值，至少一项为 `true`。被选任务使用已准备好的主机，其他任务保留原设置。`remoteCompute` 仍只公布各任务的主机显示名称，`remoteComputeType` 分别为 `local`、`alias` 或 `password`；均不包含密码。远程主机指纹仅追加保存在当前工作树的 `app/models/remote-ssh/known-hosts.jsonl`，主机指纹变化时拒绝连接。
