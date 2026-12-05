# 棋习界面组件

打开 [可交互模板](../app/ui/component-template.html)，可以试用普通按钮、主操作、分段滑块和弹窗内下拉。React 示例位于 [components.jsx](../app/ui/components.jsx) 的 `ComponentTemplate`，使用正式界面的离线组件包。

| 场景 | 复用方式 |
| --- | --- |
| 页面、状态区和表格外框 | 给容器建立定位上下文，放置空的 `.glass-layer-host[aria-hidden="true"]` 作为底层，再放标题或内容。用 `--qixi-panel-fill` 调节表面色。 |
| 普通按钮和主操作 | 使用 Glisse `Button`。每个操作区的主按钮用 `variant="filled"`。使用原生按钮时加 `.glass-control`。共用边缘高光和浅投影，各按钮沿用自己的填色、文字和选中状态。 |
| 两至五项同级切换 | 复用 `SegmentedControl`，传入 `value`、`onValueChange` 和 `aria-label`。 |
| 弹窗里的选项 | 「新开一局」和「棋谱库」的下拉共用 `SetupChoice`，沿用 Glisse 的玻璃层、控件回弹和 `animateReveal` 菜单展开。可点击字段或箭头开合，也可用键盘选择。 |
| 弹窗、页面和折叠区域 | 弹窗复用 `RevealModal`。页面和面板用 `animateReveal`，传入实际触发控件的视口矩形。`details` 的正文用 `.reveal-content` 包裹。 |
| 小状态或计数 | 使用 `.glass-chip`，状态更新用 `role="status"` 或合适的 `aria-live`。 |
| 复盘选中行 | 保留原生按钮和 `aria-pressed`。棋谱跳转由后端处理，行回弹由 CSS 处理。 |

[layout.css](../app/ui/layout.css) 定义字号和页面网格。[glass.css](../app/ui/glass.css) 管理纯暖白配色、描边、焦点和回弹。字体优先使用思源宋体，未安装时回退到系统宋体。大面积面板绘制半透明底色和边缘高光，弹窗可用一层轻模糊。新增动效须遵循 `prefers-reduced-motion`。

[reveal.js](../app/ui/reveal.js) 维护展开动效，随组件一起打包。开局弹窗从触发按钮拉开，取消时沿来路收回。训练报告、对局室、教练提示、棋谱复盘及下拉和折叠内容也共用展开逻辑。Tk 备用界面的按钮用原生主题色和细高光呈现。

「分析关键手」复用原生玻璃按钮，字号和留白由 `layout.css` 的 `.review-head .button` 控制。

主界面标题和复盘状态标签垂直居中，切换「教练提示」和「棋谱复盘」时保持标题栏高度及棋盘位置。

「继续上局」使用顶栏 Glisse `Button`。顶栏按钮标签保持单行，窄窗口按可用宽度重新排列整枚按钮。顶栏「打开棋谱」和底部最近棋谱的「查看全部棋谱」共用 `RevealModal` 棋谱库。库内可以按棋种和状态筛选、刷新，或打开外部 JSON。打开棋局后焦点回到棋盘，失败消息在操作所在列表呈现。Tk 的「打开棋谱」使用同一份数据呈现可滚动、可筛选的原生列表。

棋谱库行的「更多」沿用 Glisse `Menu` 的面板样式和按钮回弹。菜单以棋谱库弹窗面板为定位边界，棋谱列表只沿竖向滚动。验证时检查单条和多条棋谱的首尾菜单，以及未断行长标题下的窄窗口。编辑标题可留空恢复默认，删除需要确认后才提交。复盘侧栏的分支行可以单独删除，确认框显示分支起点。

练习中用侧栏的练习面板显示当前线路和 `notes`。验收实战对照时，推进一手后应能同时看到棋盘上的应手和面板里的讲解。普通复盘的教练提示区在练习中隐藏。

训练报告位于 `index.html` 的 `#report-view`，展示新版对局成绩和旧版训练档案。页面保留图表、统计和原始数据入口，详细评测资料随包放在 `app/runs/`。

修改 JSX 后，在开发环境运行下面两条命令。

```powershell
npm.cmd --prefix app/ui ci
npm.cmd --prefix app/ui run build
```

正式软件直接加载随包分发的 `app/ui/glisse-controls.js` 和本地 CSS、JS。开发依赖用于生成组件包。修改界面后，用字段和箭头各点两次检查下拉开合，再检查键盘选择、取消后的焦点，以及正式软件的 9 路和 15 路开局。检查一次窄窗口和系统减少动态效果的设置。
