# uTopilot（Python + PyQt5 版）

桌面 AI 助手，唯一在维护的实现（Electron 版已归档到 `archive/electron/`）。
产品规格见 [`docs/PRD-uTopilot.md`](../../docs/PRD-uTopilot.md)（v3.17，唯一需求源）。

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
- **内置两个组件应用**：笔记（`notes`）与备忘录（`memo`），均支持 Markdown 编辑/预览、自动保存、Markdown 导入导出、AI 加工。
- **脚手架**：`python tools/scaffold_app.py new <id> --name <名>` 直接生成可运行的应用骨架。
- **交接流程**：快速条 → 会话窗（先 show 后 hide，防焦点回落到上一个应用）；生成中再次提问**入队**（≤3），不打断当前回合。
- **智能探测**：一次 `GET /models` + 并发测速（默认 4 并发），记录 `ttft_ms`；进度条 `已测 n/N · 正在测 xxx`，可取消，探测期间界面不冻结。
- **自动路由**：按探测延迟升序选模型，首选模型优先；同一 Provider 内换模型，必要时跨 Provider 兜底。
- **失败换模型**：失败自动切下一个模型，最多重试 3 次（可设 0–5），阶段条显示 `⚠ A 无响应，切换到 B（1/3）`；全部失败给出可执行建议并弹出 W6。
- **进度反馈**：L2 旋转圈（选模型 / 等首字计时 / 生成字数 / 重试）、L3 进度条（探测）、L1 轻提示（保存 / 复制 / 停止）。
- **关键字检索**：会话记录（标题 + 轮次问答全文）与收藏夹（内容 + 会话标题 + 收藏夹名）实时过滤，命中摘要高亮，`匹配 N 项 / 共 M 项`，Esc 先清空再失焦，切页签保留关键词。
- **提示词工程**：7 个内置模板 + 全局 `answer_contract`（结论先行、表格、⚠️ 注意、科学严谨）；新增内置模板启动时按 id 补齐。
- **答案渲染**：Markdown / 表格 / `json` 键值卡片 / callout，亮暗两套色值。
- **停止生成**：按钮变「停止」，已产出内容保留落盘；无内容则删除空会话并把问题放回输入框。
- **数据安全**：API Key 以机器绑定密钥加密（`enc::`）落盘，全部数据本地存储。

## 目录结构

```
python-qt/
├─ main.py                 入口 / 控制器（托盘、热键、悬浮球、窗口编排、交接派发）
├─ requirements.txt
├─ setup_deps.bat          自动创建 .venv 并安装依赖
├─ run.bat                 启动
├─ tools/
│  └─ scaffold_app.py      应用脚手架（list / new）
├─ tests/
│  └─ check_apps.py        组件化平台离屏自检（12 项）
└─ app/
   ├─ config.py            路径、默认值与运行参数（超时 / 并发 / 重试）
   ├─ store.py             JSON 存储（原子写）+ Key 加密
   ├─ templates.py         7 个内置模板 + 出厂 Provider
   ├─ llm.py               OpenAI 兼容客户端：模型列表、流式对话、错误归类、单模型测速
   ├─ probe.py             探测线程（并发 + 进度 + 取消），结果写回并保留默认模型
   ├─ router.py            路由计划：延迟择优 / 首选优先 / 跨 Provider 兜底
   ├─ worker.py            问答线程：模板 → messages → 交给通用流式内核
   ├─ errors.py            错误文案表（code → 级别 / 标题 / 建议 / 主操作）
   ├─ search.py            关键字检索与命中摘要（会话 / 收藏共用）
   ├─ mdrender.py          Markdown → HTML（适配 QTextBrowser，内联样式随主题）
   ├─ theme.py             亮/暗 token 与全局 QSS
   ├─ capture.py           划词捕获（Ctrl+C + 剪贴板还原）
   ├─ hotkeys.py           全局热键（keyboard 库，注册失败会回报）
   ├─ autostart.py         开机自启（注册表 Run）
   ├─ core/                平台内核（不依赖 app.ui，也不认识具体应用）
   │  ├─ ai.py             AI 网关：流式 + 路由 + 重试 + 错误分类
   │  ├─ plugin.py         Manifest / AppPlugin / AppContext
   │  ├─ registry.py       应用发现、懒加载、失败降级
   │  ├─ storage.py        应用私有原子 JSON 存储
   │  └─ uikit.py          MarkdownView / AIPanel / ListDetailPage
   ├─ apps/                组件应用（一个目录一个应用）
   │  ├─ _template/        脚手架模板（不参与发现）
   │  ├─ notes/            笔记
   │  └─ memo/             备忘录
   └─ ui/
      ├─ chrome.py         无边框基类：自绘标题栏、拖动、双击最大化、边缘缩放、几何持久化
      ├─ widgets.py        进度圈 / 阶段条 / 进度条 / 空态 / 结果卡片 / 轮次 / 记录视图 / 两行委托
      ├─ chat_panel.py     问答面板（主窗与会话窗共用）：流式、队列、重试、落盘
      ├─ main_window.py    主窗口：注册表驱动的导航 + 系统页 + 关键字检索
      ├─ quick_window.py   快速搜索条（可拖动、抖动提示、内联错误）
      ├─ session_window.py 单次会话窗（展开动画、置顶、Esc 语义）
      ├─ error_window.py   W6 错误提示窗 + 栈式管理（合并计数、自动消失）
      ├─ float_ball.py     圆形悬浮球
      └─ dialogs.py        Provider / 模板 / 确认 / 输入对话框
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

## 组件应用

导航分两段：**应用**（问答 / 笔记 / 备忘录，由注册表生成）与 **系统**（收藏 / 模型 / 模板 / 设置）。
应用页面首次进入时才构造；某个应用插件损坏只会被跳过（写 `app.log`），不影响启动。

| 应用 | 数据文件 | 导入 / 导出 |
|---|---|---|
| 笔记 `notes` | `data/apps/notes/notes.json` | 单条导出 `.md`（含 front-matter）· 全部导出到目录 · 导入 `.md` / `.json` |
| 备忘录 `memo` | `data/apps/memo/memos.json` | 导出 `.md` checklist（`- [ ]` / `- [x]`）· 导入解析 checklist |

两个应用共用同一套 AI 能力：笔记「润色 / 摘要 / 续写」，备忘录「提取待办 / 整理归类」；
结果以流式面板呈现，**点按钮才回写正文**，不会自动覆盖。无模型 / 无密钥时面板直接给出「去配置模型」。

新增应用：

```bat
.venv\Scripts\python.exe tools\scaffold_app.py list
.venv\Scripts\python.exe tools\scaffold_app.py new reading --name 读书记录 --icon 📚 --order 40
```

生成 `app/apps/reading/` 后重启即出现在导航；契约与规则见 [`docs/APP-PLATFORM.md`](../../docs/APP-PLATFORM.md)。

## 快捷键

| 功能 | 热键 |
|---|---|
| 快速提问 | `Alt+Space` |
| 划词提问 | `Alt+Q` |
| 主窗口 | `Alt+Shift+U` |
| 主窗口内 | `Ctrl+N` 新会话 · `Ctrl+K` 搜索 · `Ctrl+W` 隐藏到托盘 |
| 快速条 / 会话窗 | `Enter` 发送 / 生成中停止 · `Esc` 隐藏（生成中先停止） |

## 默认大模型

出厂预置 United Imaging AI Gateway（`https://ai-gw.united-imaging.com/v1`），首次启动自动探测一次并选延迟最低的模型作默认；探测失败静默降级为 W6 提示，不阻塞启动。

## 错误响应策略（可配置）

十四类错误的「级别 / 主操作 / 是否自动重试 / 文案」均可在 **设置 → 错误响应策略** 面板里逐码调整（级别、主操作为受限下拉，取值来自内置对照表，不能乱填）。想更彻底地定制，可编辑数据目录下的 `error_policy.json`（首次启动自动生成示例文件，含 `_help` 与 `reference` 对照表）。文件损坏或字段非法时自动退回出厂默认，不会崩。

## 自检

组件化平台自检（离屏、不联网，覆盖应用发现 / 契约校验 / 持久化 / 导入导出 / AI 降级 / 导航与搜索）：

```bat
.venv\Scripts\python.exe tests\check_apps.py
```

失败会逐条打印原因并以非 0 退出码结束，可直接接 CI。

## 打包为 exe（可选）

```bat
.venv\Scripts\python.exe -m pip install pyinstaller
.venv\Scripts\python.exe -m PyInstaller --noconfirm --windowed --name uTopilot main.py
```

## 说明

- 全局热键与划词发送依赖 `keyboard` 库（Windows 低层键盘钩子，通常无需管理员权限）。
- 划词捕获通过向前台窗口发送 `Ctrl+C` 并还原剪贴板实现，对个别拒绝复制的应用可能失效（此时快速条正常打开并提示）。
- 无边框窗口在 Windows 缩放下若出现边缘热区偏移，属于 DPI 换算问题，见 PRD 第 17 章风险项。
