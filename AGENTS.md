# 棋习项目协作约定

## 入口与边界

棋习是 Windows x64 离线围棋与五子棋桌面应用。运行环境为 CPython 3.12、Tkinter、CPU 版 PyTorch、NumPy 和 KataGo。Edge 应用窗口通过本机 HTTP 服务连接 Python，Edge 不可用时走 Tk 界面。Glisse／React 组件由 esbuild 打包，运行时随应用加载本地资源。

| 范围 | 位置与职责 |
| --- | --- |
| 桌面与棋谱 | `app/desk.py` 管理对局、存档、复盘及权重导入。Windows 启动文件为 `启动棋习.vbs` 和 `备用启动.cmd`。 |
| 浏览器桥接 | `app/web_host.py` 管理环回服务、会话认证和窗口生命周期，`app/web_desk.py` 转发界面命令。 |
| 规则和推理 | `app/rules.py` 管理棋规，`app/engines.py` 接入 KataGo 和五子棋权重，`app/az.py` 负责五子棋搜索，`app/coach.py` 负责提示与复盘。 |
| 界面与资源 | `app/ui/` 收录页面、CSS、棋盘绘制及组件，`components.jsx` 生成 `glisse-controls.js`。 |
| 模型与验证 | `app/models/gomoku-checkpoints/` 收录内置权重，`app/runs/` 收录既有训练报告，`tests/` 收录 unittest 回归测试，`tools/build_offline_zip.py` 构建离线包。 |

工作前阅读 [代码索引](docs/ai/INDEX.md) 及相关实现。涉及前端样式时读 [界面组件](docs/ui-components.md)，涉及页面与 Python 的交互时读 [内部界面接口](docs/api.md)。

## 运行与检查

从仓库根目录运行。首次安装和 KataGo 准备见[开发指南](docs/development.md)。

```powershell
.\.venv\Scripts\python.exe -B -X utf8 app/desk.py
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -v
npm.cmd --prefix app/ui ci
npm.cmd --prefix app/ui run build
```

离线包环境也可用 `runtime\python.exe -B -m unittest discover -s tests -v`。运行时及 CPU 版 KataGo 素材齐备时，用 `runtime\python.exe -B tools\build_offline_zip.py` 构建并校验 ZIP。

每次验收时不要都构建zip，只要发送可直接运行的文件即可。

## 修改规则

- 只改当前任务相关文件，优先复用现有类、组件、工具函数和数据结构。未经讨论，避免大范围重构、替换技术栈和引入依赖。
- 界面中不允许出现无用的冗余注释小字（例如表单控件下方重复复述当前所选选项的说明性小字）。
- 遵循所在文件的风格及 `.editorconfig`。Python 使用四空格缩进，界面脚本、JSX 和 YAML 使用两空格。组件生成文件通过现有构建脚本更新。
- 由 Python 判定棋规和本地棋谱，界面负责呈现与交互。环回服务端口、认证和 Tk 主线程调度属于桌面运行边界。
- 公共接口、棋谱结构、已有存档兼容性和模型清单需要维护。变更前与相关成员确认，变更后同步维护内部接口文档、代码索引和对应检查。
- 保护其他开发者的未提交修改。运行前先检查 Git 状态，未经用户明确授权，请勿切换分支、暂存、创建提交、推送、改 remote 或合并 PR。团队分支、提交和 PR 规范见 [CONTRIBUTING.md](CONTRIBUTING.md)。
- 只有用户在当前任务中明确要求提交时，才可创建本地 Git commit；没有明确要求时不得暂存或提交。收到提交要求后，先完成必要检查并审查差异，只纳入本次任务的相关文件，保留其他未提交改动。提交授权不包含 push，任何 push 都必须获得用户对当次操作的明确批准。
- 保护本地棋谱、运行数据、凭据和个人路径。示例用安全占位值，发现疑似密钥时只报告位置和风险。避免把环回服务配置为对外服务。
- 以现有源码和实际命令结果为准。避免编造 API、配置、部署地址和测试结果，也避免通过删除测试、降低检查要求或隐藏异常来使检查通过。

## 完成标准

每次交付验收时提供可直接打开的文件入口。棋习验收优先提供已验证的 Windows 启动文件，验收交付使用解包后的目录。

验证正常入口和受影响的回归路径。区分本次引入的问题、历史问题和环境限制。提交审查时列出修改文件、执行过的命令与结果、仍待验证的场景和需要更新的文档。

## 界面使用约定

- 日常使用、界面开发与功能验收统一以项目根目录执行 `.\.venv\Scripts\python.exe -B -X utf8 app/desk.py` 后打开的 Edge Web 界面为准。界面位于 `app/ui/`，通过 `app/web_host.py` 和 `app/web_desk.py` 与 Python 交互。
- 原有 Tk 备用界面不作为使用、界面开发或验收对象；除非用户明确要求，不为其实现界面需求或执行界面验收。若启动回退到 Tk，应先排查 Edge Web 界面的启动问题。
- `app/desk.py` 仍承担对局业务和 Tk 主线程调度；Web 界面依赖这些共用部分及必要的原生对话框，应继续维护。

## 合并与界面协调

- 经用户允许执行 Merge 时，不仅要解决 Git 代码冲突，还要从整体角度协调各分支的 UI 布局、视觉风格和交互逻辑。
- 在保留各分支有效功能的前提下，自主进行必要的前端调整，避免机械拼接。
- 即使没有代码冲突，也应检查合并后的实际界面和功能。
- 涉及重大设计变更或功能取舍时，先向用户确认。
