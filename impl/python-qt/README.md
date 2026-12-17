# uTopilot（Python + PyQt5 版）

桌面 AI 助手，仓库内唯一实现（PRD §2.1 IM-1；v3.65 起不再保留第二套实现或归档目录）。
产品规格见 [`docs/PRD-uTopilot.md`](../../docs/PRD-uTopilot.md)（v4.2，唯一需求源）。 本轮 Markdown 通用编辑器的规格与集成清单见 [`docs/SDD-MARKDOWN-EDITOR.md`](../../docs/SDD-MARKDOWN-EDITOR.md)。

## 五个无边框窗口

| 窗口 | 说明 |
|---|---|
| W1 主窗口 | 1120×740，左导航（**应用** + **系统** 两段）+ 右内容，可拖动、双击最大化、四边缩放 |
| W2 快速搜索条 | 720×72，只有一条搜索栏；Enter 交接给会话窗，Esc 隐藏且保留输入 |
| W3 单次会话窗 | 780×660，顶部输入条 + 阶段条 + 内容区 + 底栏（复制 / 收藏 / 主窗口打开 / 新会话） |
| W4 悬浮球 | 60×60 圆形异形窗，单击快速条、双击主窗口、拖动贴边、右键菜单 |
| W5 托盘 | 单击快速条、双击主窗口、右键菜单含实际热键 |
| W6 错误提示窗 | 420 宽非模态浮层，不抢焦点，标题为「发生了什么：定性」，带建议与主操作 |

## 能力

- **组件化平台**（v3.28）：大模型访问收敛为内核 `core/ai.py` 的唯一入口；应用是组件——`app/apps/<id>/` 一个目录即一个应用，**新增应用不改宿主代码**。详见 [`docs/APP-PLATFORM.md`](../../docs/APP-PLATFORM.md) 与 PRD §18。
- **应用自包含**（v3.29）：每个应用自带**提示词**（`prompts.py`，动作类由应用声明、不可增删）与**设置**（`settings.py`，声明式 schema，宿主按表渲染表单）。数据落 `data/apps/<id>/`，三样东西全归应用所有。
- **一应用一面板（内嵌）**：应用内 `⚙` 或应用页双击卡片，都在**右侧内容区**打开同一个 `AppHubPanel`（设置 / 提示词 / 数据 三分区），不弹窗；返回按来源回退（`← 返回笔记` / `← 所有应用`）。提示词列表里与出厂文案不同的条目标「自定义」（不用「已改」），右键可「设为默认 / 复制为新模板 / 删除 / 恢复默认文案」。
- **内置两个组件应用**：笔记（`notes`）与备忘录（`memo`），均支持 Markdown 编辑/预览、自动保存、Markdown 导入导出、AI 加工。
- **脚手架**：`python tools/scaffold_app.py new <id> --name <名>` 直接生成可运行的应用骨架（含 `prompts.py` / `settings.py`）。
- **交接流程**：快速条 → 会话窗（先 show 后 hide，防焦点回落到上一个应用）；生成中再次提问**入队**（≤3），不打断当前回合。
- **智能探测**：一次 `GET /models` + 并发测速（默认 4 并发），记录 `ttft_ms`；进度条 `已测 n/N · 正在测 xxx`，可取消，探测期间界面不冻结。
- **自动路由**：按「有效延迟」升序选模型（有实测值用实测、否则用探测值，MP-26），首选模型优先；同一 Provider 内换模型，必要时跨 Provider 兜底。
- **首字对冲**（v3.47）：首选 2.5s 还没吐字就**并行**再发一个候选，先出首字者上屏、另一路静默取消（阶段条 `◷ A 首字偏慢，已并行启动 B`）。慢模型不再拖住整轮——本机实测首选首字中位数 13.3s，对冲后取「最快到达的那一路」。
- **实测首字反馈**（v3.47）：每轮真实首字以 EMA 写回 `llm_models.json`（`live_ttft_ms` / `live_n`），路由与对冲的下一跳优先用它；首选模型实测 > 6s 且超过最优候选 2 倍时本轮跳过，并在轮次元信息写明「首选模型实测偏慢，已跳过」。
- **上下文裁剪**（v3.47）：追问带入的历史同时受「≤ 6 轮」与「≤ 12000 字」约束，超了整轮丢弃，不再把 6 段长答案整包重发。
- **失败换模型**：失败自动切下一个模型，最多重试 3 次（可设 0–5，对冲计入同一预算），阶段条显示 `⚠ A 无响应，切换到 B（1/3）`；全部失败给出可执行建议并弹出 W6。
- **进度反馈**：L2 旋转圈（选模型 / 等首字计时 / 生成字数 / 重试）、L3 进度条（探测）、L1 轻提示（保存 / 复制 / 停止）。
- **连接复用**（v3.47）：同一 Provider 全进程共用一个 `requests.Session`（连接池），启动与呼出快速条时后台预热，省掉每次 40~70ms 的 DNS/TCP/TLS 握手。
- **关键字检索**：会话记录（标题 + 轮次问答全文）与收藏夹（内容 + 会话标题 + 收藏夹名）实时过滤，命中摘要高亮，`匹配 N 项 / 共 M 项`，Esc 先清空再失焦，切页签保留关键词。
- **提示词工程**：问答应用 7 条内置模板（`kind=template`，下拉可选角色）+ 全局 `answer_contract`；笔记 / 备忘录各自声明动作类提示词。改动只存与出厂的差异，可一键恢复默认。
- **答案渲染**：Markdown / 表格 / `json` 键值卡片 / callout，亮暗两套色值。
- **文本复制**（v3.48）：任意轮次的**问题块 / 答案正文 / 每个代码块**都带一枚**悬停才现形**的复制角标（`HoverCopyBox` 统一广播，不用 `:hover`——鼠标在正文里而不在按钮上时按钮仍要能出来）；会话窗另有「复制整段」，笔记有「复制正文」（与导出同源）。代码块角标认渲染后的文档样式而非 Markdown 源码，位置在布局落定后重算。
- **停止生成**：按钮变「停止」，已产出内容保留落盘；无内容则删除空会话并把问题放回输入框。
- **数据安全**：API Key 以机器绑定密钥加密（`enc::`）落盘，全部数据本地存储。

## 目录结构

```
python-qt/
├─ main.py                 入口 / 控制器（托盘、热键、悬浮球、窗口编排、交接派发）
├─ requirements.txt        运行时依赖
├─ requirements-build.txt  打包依赖（PyInstaller，仅出 exe / 安装包时需要）
├─ setup_deps.bat          自动创建 .venv 并安装依赖
├─ run.bat                 启动
├─ tools/
│  ├─ scaffold_app.py      应用脚手架（list / new）
│  ├─ make_ico.py          从 logo-tile.svg 生成多尺寸 uTopilot.ico（打包与系统外壳用）
│  └─ build_exe.py         一条命令打包：exe（带图标 / 版本资源）+ 安装包
├─ packaging/
│  ├─ uTopilot.spec        PyInstaller 配置（onedir、icon、add-data、版本资源）
│  ├─ version_info.txt     exe 版本资源（由 build_exe.py 从 config.VERSION 渲染）
│  ├─ uTopilot.iss         Inno Setup 安装包脚本（按用户安装、卸载保留数据）
│  └─ languages/ChineseSimplified.isl  安装向导简体中文（官方包不自带）
├─ tests/
│  ├─ check_apps.py        组件化平台离屏自检（39 项）
│  └─ check_stream.py      流式管线离屏自检（25 项：对冲 / 预算 / 停止 / 裁剪 / 路由，不需 Key）
└─ app/
   ├─ config.py            路径、默认值与运行参数（超时 / 并发 / 重试）
   ├─ store.py             JSON 存储（原子写）+ Key 加密
   ├─ templates.py         7 个内置模板 + 出厂 Provider
   ├─ llm.py               OpenAI 兼容客户端：模型列表、流式对话、错误归类、单模型测速、连接池
   ├─ probe.py             探测线程（并发 + 进度 + 取消），结果写回并保留默认模型
   ├─ router.py            路由计划：实测/探测延迟择优 / 首选优先（偏慢则让位）/ 跨 Provider 兜底
   ├─ worker.py            问答线程：模板 → messages → 交给通用流式内核
   ├─ errors.py            错误文案表（code → 级别 / 标题 / 建议 / 主操作）
   ├─ search.py            关键字检索与命中摘要（会话 / 收藏共用）
   ├─ mdrender.py          Markdown → HTML（适配 QTextBrowser，内联样式随主题）
   ├─ theme.py             亮/暗 token 与全局 QSS
   ├─ brand.py             品牌标识渲染（TH-16：只从 assets/*.svg 出图）
   ├─ assets/              随主题取色的 SVG（logo / 箭头 / 对勾），禁止 PNG（TH-7）
   ├─ capture.py           划词捕获（Ctrl+C + 剪贴板还原）
   ├─ hotkeys.py           全局热键（keyboard 库，注册失败会回报）
   ├─ autostart.py         开机自启（注册表 Run）
   ├─ core/                平台内核（不依赖 app.ui，也不认识具体应用）
   │  ├─ ai.py             AI 网关：流式 + 路由 + 重试 + 错误分类
   │  ├─ plugin.py         Manifest / AppPlugin / AppContext
   │  ├─ registry.py       应用发现、懒加载、失败降级
   │  ├─ prompts.py        提示词：按应用隔离、差异存储、出厂兜底、跨应用汇总
   │  ├─ settings.py       设置：schema 声明、类型校验裁剪、按应用落盘
   │  ├─ storage.py        应用私有原子 JSON 存储
   │  └─ uikit.py          MarkdownView / AIPanel / ListDetailPage
   ├─ apps/                组件应用（一个目录一个应用，自包含界面 + 提示词 + 设置）
   │  ├─ _template/        脚手架模板（不参与发现，含 prompts.py / settings.py）
   │  ├─ notes/            笔记（page / data / prompts / settings）
   │  └─ memo/             备忘录（page / data / prompts / settings）
   └─ ui/
      ├─ chrome.py         无边框基类：自绘标题栏、拖动、双击最大化、边缘缩放、几何持久化
      ├─ widgets.py        进度圈 / 阶段条 / 进度条 / 空态 / 结果卡片 / 轮次 / 记录视图 / 两行委托
      ├─ chat_panel.py     问答面板（主窗与会话窗共用）：流式、队列、重试、落盘
      ├─ main_window.py    主窗口：注册表驱动的导航 + 应用页 + 系统页 + 关键字检索
      ├─ app_hub.py        应用面板：设置 / 提示词 / 数据 三分区（内嵌在应用页，不是窗口）
      ├─ app_settings.py   SettingsForm（按应用 schema 渲染表单）
      ├─ prompt_dialog.py  PromptForm（名称 / 图标 / 系统提示词 / 用户模板 / 输出规范）
      ├─ quick_window.py   快速搜索条（可拖动、抖动提示、内联错误）
      ├─ session_window.py 单次会话窗（展开动画、置顶、Esc 语义）
      ├─ error_window.py   W6 错误提示窗 + 栈式管理（合并计数、自动消失）
      ├─ float_ball.py     圆形悬浮球
      └─ dialogs.py        Provider / 确认 / 输入对话框
```

## 运行

1. 安装 Python 3.10+（勾选 Add to PATH）。
2. 双击 `run.bat`（首次自动调用 `setup_deps.bat` 建虚拟环境并装依赖）。
3. 或手动：

```bat
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt -i https://pypi.org/simple
.venv\Scripts\pythonw.exe main.py
```

> **源码启动的任务栏图标（v3.63 / W5-R9）**：`run.bat` 首次启动会在
> `HKCU\Software\Classes\AppUserModelId\UIH.uTopilot` 幂等写下 `DisplayName=uTopilot`
> 与 `IconUri=<本仓库>\app\assets\uTopilot.ico`，只写 HKCU、不需要管理员权限。
> 安装包写的是同一个键（指向 exe）；**已装过正式版时源码启动不会改写它**。
> 想撤销开发版注册，删掉这个键即可，程序不依赖它才能跑。首次注册后任务栏若仍是
> 旧图标，重启 Explorer 或注销一次刷新任务栏缓存。详见下方「任务栏图标为什么…」。

## 组件应用

导航分两段：**应用**（问答 / 笔记 / 备忘录，由注册表生成）与 **系统**（收藏 / 模型 / 应用 / 设置）。
应用页面首次进入时才构造；某个应用插件损坏只会被跳过（写 `app.log`），不影响启动。

| 应用 | 数据文件 | 导入 / 导出 |
|---|---|---|
| 笔记 `notes` | `data/apps/notes/notes.json` | 单条导出 `.md`（含 front-matter）· 全部导出到目录 · 导入 `.md` / `.json` |
| 备忘录 `memo` | `data/apps/memo/memos.json` | 导出 `.md` checklist（`- [ ]` / `- [x]`）· 导入解析 checklist |

两个应用共用同一套 AI 能力：笔记「润色 / 摘要 / 续写」，备忘录「提取待办 / 整理归类」；
结果以流式面板呈现，**点按钮才回写正文**，不会自动覆盖。无模型 / 无密钥时面板直接给出「去配置模型」。

### Markdown 通用编辑控件（v3.64 / APP-R15；v3.66 内建 AI 文本面 / APP-R16；v3.67 一行接入 / APP-R17；v4.0 真正所见即所得 + 打字即排版 / APP-R22 / APP-R23）

`app/ui/md_editor.py::MarkdownPreviewEditor` 是三个组件应用（笔记 / 备忘录 / 脚手架模板）共用的正文控件：
**出厂默认就是可直接编辑的渲染结果**（v4.0）：标题是字号、粗体是真粗，Markdown 标记不出现，
光标点进去就能改字，不再需要切到另一个编辑框。要看 / 改标准 Markdown 时点工具条「源码」。
空正文时给一行提示和「开始写」按钮。

应用设置里的「打开时预览」（`default_preview`，默认 `true`）可关掉，回到打开即编辑；笔记与备忘录
各存各的值（AS-2）。新建笔记 / 快速新增是例外：空正文直接给光标。

控件不碰落盘、不认识 Controller。切回预览时页面通过 `modeChanged` 把未保存的改动收掉；预览态的
`TextSurface.widget()` 返回**当前可见控件**（TA-22），所以命令面板与 ✨ AI 菜单不会因编辑器隐藏而变空，
取文按「无选中即整篇」，采纳后预览立刻刷新且不把用户踢进编辑态。

**v3.66 起 AI 文本面由控件内建**（APP-R16 / TA-23）：构造时传 `ctx` 与一份 `MarkdownAI` 元数据
（`surface_id` / `label` / `constraints` / `actions` / `ghost_action`），控件自己 `ctx.text_ai.attach()`
注册 `MarkdownSurface`、自己提供 `ai_button()` 与 ✨ 动作菜单；应用不再写 `TextSurface` 子类、
`_show_ai_menu` 或自造 AI 按钮。请求仍走 `AssistHost` / `TextAssistant`，控件不新开 AI 链路；
采纳写回用 `QTextCursor` 保留撤销栈，只发 `aiApplied` 信号让页面 `_flush()` 落盘。

**v3.67 起编辑态同屏实时预览**（APP-R18）：编辑页是 `QSplitter`——左边（窄栏时为上边）Markdown 源码，
右边（下边）同一份内容渲染后的只读视图，击键 300ms 防抖刷新；主题切换两处一起重渲染，宽度小于 620px
自动改上下分栏。Markdown 源码仍是唯一真源，`TextSurface` / 撤销栈 / 图片 / 导出契约逐条不变，
所以不需要 HTML→Markdown 反向转换。设置项 `live_preview`（默认 `true`）按应用独立存储，可一键收起。

**v3.67 起接入只需两行**（APP-R17）：构造时传 `ctx` + `MarkdownAI`，再
`body.bind(_flush, _touch, insert_image, _on_mode_changed)`；`body.set_text(md, key=条目id)`
一次完成换正文与版本号递增。两条工具带（AI 动作 / 三视图 / 常用格式 / 撤销重做还原 / 复制源码）
由控件内建并自行挂载，应用不摆任何按钮。首屏经 `AppContext.text_actions_for()` 列出动作，
点击时取一张新菜单并 `emit` 它的 `triggered` 复用 `AssistHost` 执行链；`ctx` 缺失或该应用
没有 AI 能力时 ✨ 会禁用并说明原因，不会点了没反应。脚手架生成的新应用一出生就带这套能力。

**v4.0 起主视图是真正的所见即所得**（APP-R22 / APP-R23 / TA-28）：打开条目直接看到渲染结果——`# 标题`
显示成大字、`**粗体**` 显示成粗体，**标记本身不出现**，光标落在渲染文字上直接改。工具条三视图：
**所见即所得**（默认，可写）/ **对照**（左主视图 + 右真渲染，看图片表格 Mermaid）/ **源码**（标准
Markdown 可编辑）。`app/ui/md_document.py` 负责 Markdown ↔ `QTextDocument` 双向转换：块 / 行内语义
写进格式对象的自定义属性，序列化读属性而不猜样式；工具带格式与 AI 写回都能原样落盘为 Markdown。
原来的 `md_style.py::MarkdownHighlighter`（标记淡化）已退役。

**v3.68 起 AI 结果直接写回**（APP-R21 / TA-27）：可写回动作（排版 / 润色 / 重写 / 摘要 / 续写 / 翻译）
在结果卡流式收完后**自动覆盖正文**，不用再点「替换」；不满意就 `Ctrl+Z` 一次撤回，或点工具条「还原」
回到打开时原文。生成期间继续打字、点「停止」、改发新动作都不会覆盖；查错等报告类动作仍出结果卡。

新增应用：
```bat
.venv\Scripts\python.exe tools\scaffold_app.py list
.venv\Scripts\python.exe tools\scaffold_app.py new reading --name 读书记录 --icon 📚 --order 40
```

生成 `app/apps/reading/` 后重启即出现在导航；契约与规则见 [`docs/APP-PLATFORM.md`](../../docs/APP-PLATFORM.md)。

> **本期不新增应用**（PRD §18.8）：现有「问答 / 笔记 / 备忘录」已足够验证平台契约。真要加，先过四条准入判据——
> 数据全在本地、条目几千以内、AI 只需读文本出文本、界面能装进「左列表 + 右详情」；任一条不成立，
> 该补的是内核能力，而不是在应用层绕过它。脚手架仍可用于验证契约或做原型。

### 应用的提示词（`prompts.py`）

每个应用自己声明提示词，不再共享一套。两类：

| 类型 | 谁来决定 | 能否增删 | 用在哪 |
|---|---|---|---|
| `action`（动作） | 应用 `DEFAULTS` 声明 | **不能**（按钮是写死的，删了就是死按钮） | 笔记 / 备忘录的 AI 按钮 |
| `template`（模板） | 出厂预置 + 用户新增 | 能（出厂项只能改，不能删） | 问答的角色下拉 |

页面里不要写 system 常量，改成：

```python
p = self.ctx.prompts.prompt("polish", body)   # 取「润色」这条，并把正文填进 {{input}}
self.ai.run(p["system"], p["user"])           # 交给 AI 网关
```

`prompt(pid, body)` 返回 `{"system": ..., "user": ...}`，正文永远会被带上：用户改过 → 用改过的；
没改过 → 出厂默认；提示词被删 / 文件损坏 → 仍返回可用的 `user`（正文原样 + 输出规范）；
用户把 `{{input}}` 删了 → 正文自动追加到末尾。**所以 AI 按钮不会因为提示词被删而失效。**

用户改动只存**差异**到 `data/apps/<id>/prompts.json`，出厂更新后未被改动的项自动跟上；面板里有「恢复默认」。
组件应用的面板还能「＋ 新增动作」：填名称 / 作用范围 / 结果处理，条目同样落在 `custom` 段并带 `action_scope` / `action_mode`；内核把它解析成 `TextAction`，✨ 菜单、浮条「更多」与命令面板共用同一份列表（§19 TA-17）。

### 应用的设置（`settings.py`）

应用声明 schema，宿主只负责渲染和校验（`app/apps/<id>/settings.py`，与 `prompts.py::DEFAULTS` 同款列表）：

```python
DEFAULTS = [
    {"key": "autosave_ms", "label": "自动保存延迟", "type": "int", "default": 800,
     "min": 300, "max": 5000, "step": 100, "unit": "毫秒",
     "hint": "停止输入多久后落盘"},
    {"key": "export_frontmatter", "label": "导出带元信息", "type": "bool", "default": True},
    {"key": "default_filter", "label": "默认筛选", "type": "choice", "default": "all",
     "choices": [("all", "全部"), ("open", "未完成")]},
]
```

支持 `bool` / `int` / `choice` / `text`。读取时逐项校验：类型不对就退回默认、数值越界就裁到边界、未知 key 直接忽略；文件坏了备份成 `.corrupt` 再重建。**新增设置项不需要动宿主一行代码。**

页面里：`self.ctx.settings.get("autosave_ms")`；改了立即持久化，并在 `apply_settings()` 里让界面生效。

### 入口只有一个：应用面板

「应用内 ⚙」与「平台导航 → 应用 → 卡片」打开的是**同一个** `AppHubPanel`——它嵌在应用页的
右侧内容区，不是独立窗口（面板态自动隐藏顶部搜索框，返回按钮按来源回退）。三个分区：

- **设置**：按 `settings.py` 渲染表单，底部「全部恢复默认」
- **提示词**：列表 + 编辑区，输入即自动保存（800 ms 防抖），动作类不可删除
- **数据**：文件路径、条目数、大小，以及「打开所在目录」

「提示词」页已经从平台一级导航移除——**主人是谁，入口就在谁那**。平台导航现在只剩「应用」页，用来总览和进入各应用面板；面板本身是这张页的第二张视图（卡片总览 ↔ 面板），切换不离开当前页。

## 快捷键

| 功能 | 热键 |
|---|---|
| 统一输入 | `Alt+Space` |
| 划词提问 | `Alt+Q` |
| 主窗口 | `Alt+Shift+U` |
| 主窗口内 | `Ctrl+N` 新会话 · `Ctrl+K` 搜索 · `Ctrl+W` 隐藏到托盘 |
| 快速条 / 会话窗 | `Enter` 发送 / 生成中停止 · `Esc` 隐藏（生成中先停止） |

## 默认大模型

出厂预置 United Imaging AI Gateway（`https://ai-gw.united-imaging.com/v1`），首次启动自动探测一次并选延迟最低的模型作默认；探测失败静默降级为 W6 提示，不阻塞启动。

## 错误响应策略（可配置）

十四类错误的「级别 / 主操作 / 是否自动重试 / 文案」均可在 **设置 → 错误响应策略** 面板里逐码调整（级别、主操作为受限下拉，取值来自内置对照表，不能乱填）。想更彻底地定制，可编辑数据目录下的 `error_policy.json`（首次启动自动生成示例文件，含 `_help` 与 `reference` 对照表）。文件损坏或字段非法时自动退回出厂默认，不会崩。

## 自检

组件化平台自检（离屏、不联网，覆盖应用发现 / 契约校验 / 持久化 / 导入导出 / AI 降级 / 导航与搜索 / 提示词隔离 / 设置校验 / 文字不裁切（全量扫描）/ AI 文字助手（内核契约 / 浮条 / 结果卡 / 采纳）/ 命令面板 / 就地建议 / 采纳率统计 / 用户自建动作 / 只读答案 / 纠错与改写动作边界 / 打包契约 / 资源内嵌（qrc）/ 统一输入分流（规则 / 分类契约 / 落库 / 回执 / 一键存 / 决策日志），共 154 项）：

```bat
.venv\Scripts\python.exe tests\check_apps.py
```

失败会逐条打印原因并以非 0 退出码结束，可直接接 CI。

> 已知环境问题：本机 Python 3.14 + PyQt5 5.15 下，离屏运行会在第 [11] 组之后偶发 Qt 层
> access violation（循环 GC 回收 QWidget 时触发，与断言结果无关）。稳定跑法（关闭 GC）：
>
> ```bat
> .venv\Scripts\python.exe -c "import gc, runpy, sys; gc.disable(); sys.argv=['tests/check_apps.py']; runpy.run_path('tests/check_apps.py', run_name='__main__')"
> ```
>
> 直接跑偶尔中途退出时，已打印的断言仍然有效；重跑或换上面这条即可。

## 打包与安装包（PRD §15.1 / PK-1~PK-8）

一条命令出两个产物：

```bat
.venv\Scripts\python.exe -m pip install -r requirements-build.txt   # 只装一次
.venv\Scripts\python.exe tools\build_exe.py
```

```
dist\uih.topilot\uih.topilot.exe       ← 免安装版（onedir，双击即用）
dist\uih.topilot-<版本>-setup.exe     ← 安装包（中文向导、不弹 UAC）
```

常用变体：`--exe-only` 只出目录（调打包问题时用）、`--setup-only` 复用已有目录只重打安装包、`--clean` 先清 `build/`+`dist/`。

三个容易踩的点，都已经写死在 spec / iss 里：

| 点 | 为什么不能漏 |
|---|---|
| `icon` + `version` | `icon` 决定资源管理器 / 任务栏 / 快捷方式上的**图标**；`version` 决定属性页里的**版本号与公司名**。漏了 icon 就退回 Python 的图标 |
| `--add-data app/assets` 与 `app/apps` | `brand.py` 找不到 `logo.svg` 时**给透明图、不报错**，表现是「图标空了但程序正常」；`registry` 找不到 `manifest.json` 则整个应用消失 |
| `collect_submodules("app")` | `app.apps.<id>.plugin` 是 `importlib` 动态导入，静态分析看不见，漏收就是「装完了某个应用不见了」 |

版本号只有一个真源：`app/config.py::VERSION`。`build_exe.py` 读它、渲染 `packaging/version_info.txt`、再作为 `/DAppVersion` 传给 Inno Setup，所以 exe 属性页、安装包文件名、界面左下角三处不会漂。

安装包的行为：按用户装到 `%LOCALAPPDATA%\Programs\uTopilot`（**不弹 UAC**）、开始菜单快捷方式必装、桌面快捷方式与开机自启为可选项；**卸载默认保留数据**（`%APPDATA%\uih.topilot`），只有卸载时明确选「是」才删。静默安装：`uTopilot-<版本>-setup.exe /VERYSILENT /SUPPRESSMSGBOXES /NORESTART`。

依赖 Inno Setup 6（[下载](https://jrsoftware.org/isdl.php)）：脚本会按 `INNO_SETUP_DIR` → 常见安装路径 → PATH → 注册表 的顺序找 `ISCC.exe`；找不到时只出 exe 并提示，不会假装成功。安装向导的简体中文语言文件随仓库走（`packaging/languages/ChineseSimplified.isl`，官方安装包不自带）。

图标是同一犬形的三种呈现，真源在 `design/logo/`，运行期副本在 `app/assets/`：

| 真源 | 运行期副本 | 用途 |
|---|---|---|
| `uTopilot-logo.svg`（方形主标：蓝底白犬） | `logo.svg` | 界面徽标 / 窗口（方形）；悬浮球为圆形裁切 |
| `uTopilot-logo-outline.svg`（白犬，透明底） | `logo-outline.svg` | 深色界面 / 水印 |
| `uTopilot-logo-tile.svg`（与主标同源的方形图标） | `logo-tile.svg` | 托盘 / 任务栏 / exe / 安装包图标 |

改了任一 SVG 后要做两件事：重跑 `tools/build_rc.py`（编进 qrc），以及从 **tile 版** 重新生成 ICO：

```bat
.venv\Scripts\python.exe tools\make_ico.py
```

本机（加密系统）必须让 shell 落盘，Python 直接写的文件系统读不到：

```bash
./.venv/Scripts/python tools/make_ico.py --stdout > app/assets/uTopilot.ico
```

任务栏图标为什么会显示 Python 的：Windows 按 AppUserModelID 给任务栏按钮归组、并取该组 exe 的图标。`main.py` 启动时先登记身份、再调 `SetCurrentProcessExplicitAppUserModelID`（`config.APP_ID`）把进程挂到自己的 AppID 上，`setWindowIcon(brand.icon())` 供窗口取图。**「声明」与「登记」是两件事**：缺了后者，Windows 找不到这个 AppID 的显示名与图标资源，按钮就是一块空白 / 黑块——很容易被误判成「qrc 又没编进去」，其实是另一条链路。

两条启动路径各自补齐登记：

- **打包版**：安装包 `packaging/uTopilot.iss` 的 `[Registry]` 写 `DisplayName` / `IconUri`（指向 `uih.topilot.exe`），快捷方式带 `AppUserModelID`；
- **源码 / `run.bat`（v3.63 / W5-R9）**：不经过安装包，`main._ensure_dev_appid()` 在启动早期往同一个 `HKCU\Software\Classes\AppUserModelId\UIH.uTopilot` 幂等写入 `DisplayName=uTopilot` 与 `IconUri=<仓库>\app\assets\uTopilot.ico`。只在非冻结进程执行、只写 HKCU（不需 UAC）、指向有效 exe 的正式安装版一律不接管；仓库移动后会自动校正旧路径；删掉这个键即可撤销。

首次注册或改了 `IconUri` 后任务栏可能仍显示旧图标，重启 Explorer / 注销一次刷新缓存即可。源码模式下「任务栏右键 → 属性」里的宿主名仍是 `pythonw.exe`、`IconUri` 指向仓库路径，这两点只有打包成 exe 才能消除。

### 图形资源为什么走 qrc（TH-27 / PK-9）

`app/assets/*.svg` 是图形真源，但**运行时取图不读磁盘**：`pyrcc5` 把它们编进 `app/rc_assets.py`，`brand.py` 取 `:/assets/logo.svg`。原因是本机的透明加密系统按「写入进程」加密——PyInstaller 把 `logo.svg` 复制进 `dist/` 的那一刻落盘就是密文（文件头写着 `E-SafeNet LOCK`），只有 Python 进程能解，打包后的 exe 读到乱码，`QSvgRenderer` 直接 `isValid()=False`，于是 `QIcon` 七个尺寸全透明：任务栏一块空白、托盘没图、悬浮球整颗不见。qrc 编进 pyc，不经过文件系统。

QSS 的 `url()` 吃不进内存资源，所以另有一份 PNG：`tools/make_qss_icons.py` 把箭头 / 对勾渲染成 `app/assets/qss/*.png`，同样进 qrc，QSS 指 `:/assets/qss/*.png`。**不能**让 QSS 指 qrc 里的 SVG——PyQt5 的 qsvg 插件在 resource engine 上会硬崩（`QPixmap(":/assets/x.svg")` 直接退出码 127，没有 traceback）。

改了图之后（两份都要重生成；`build_exe.py` 在打包前会自动跑）：

```bat
.venv\Scripts\python.exe tools\make_qss_icons.py --all
.venv\Scripts\python.exe tools\build_rc.py
```

## 说明

- 全局热键与划词发送依赖 `keyboard` 库（Windows 低层键盘钩子，通常无需管理员权限）。
- 划词捕获通过向前台窗口发送 `Ctrl+C` 并还原剪贴板实现，对个别拒绝复制的应用可能失效（此时快速条正常打开并提示）。
- 无边框窗口在 Windows 缩放下若出现边缘热区偏移，属于 DPI 换算问题，见 PRD 第 17 章风险项。
- **数据规模**：全部数据是单实例 JSON（整份读入 → 改 → 原子写），按「个人本地工具、单应用几千条以内」设计；上万条后每次保存都会序列化全量，输入会有顿挫。超了要先改存储（分片或本地数据库），不是调参能解决的（PRD §15 / §17）。
- **导航宽度是应用数量的天花板**：侧栏固定 220px，`#NavItem` 不省略（只有 tooltip），约 9–10 项就挤。应用再多需先做导航分组 / 可折叠，属宿主 UI 改造（PRD §17）。
