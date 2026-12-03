# 棋习代码索引

| 模块 | 入口与约定 |
| --- | --- |
| Windows 启动 | `启动棋习.vbs` 和 `备用启动.cmd` 调用 `app/desk.py`，优先打开本地 Edge 应用窗口。Edge 不可用时使用 Tk 桌面。 |
| 桌面界面 | `app/ui/index.html`、`desk.js` 和 `board.js`。组件源在 `components.jsx`，运行时使用随包分发的 `glisse-controls.js`。主题约定和构建命令见 [界面组件](../ui-components.md)。 |
| 本机连接 | `app/web_host.py` 负责环回 HTTP、会话鉴权和窗口生命周期，`app/web_desk.py` 将界面操作交给 `Desk`。浏览器请求经队列交到 Tk 主线程，异步引擎结束后同步状态。 |
| 对局与文件 | `app/desk.py` 管理开局、棋谱保存、复盘分支和权重导入。棋谱位于 `app/games/`，围棋和五子棋局面由 `app/rules.py` 回放。 |
| 引擎与训练报告 | `app/engines.py` 接 KataGo 和五子棋权重，`app/coach.py` 生成提示。训练报告数据在 `app/runs/local-4060/`。 |

改界面时，第 1 手落子、回放、分支、原局返回以及开局弹窗的选择都应通过本机接口验证。底图缓存在绘制层，棋规由 Python 后端执行。界面资源和模板均可离线加载。
