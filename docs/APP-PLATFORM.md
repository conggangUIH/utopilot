# 组件化应用平台（APP-PLATFORM）

> 版本：v1（2026-11-02）
> 对应 PRD：§18 组件化应用平台；§2.3 目录结构；§14.4 应用数据契约
> 适用实现：`impl/python-qt/`

## 1. 为什么改

原实现把「窗口 + 页面 + 业务」写在同一个 `main_window.py` 里，问答是唯一的业务，
导航是硬编码的五个页签。这带来三个问题：

1. **能力边界错位**：大模型访问（路由 / 重试 / 流式 / 错误策略）散落在会话逻辑里，
   任何新功能想用 AI，都得复制一遍 `ChatWorker` 的 200 行。
2. **不可扩展**：加一个「笔记」就要改 `PAGES`、`TITLE`、`PLACEHOLDER`、`goto()`、
   `_apply_search()` 五处，还要往 1800 行的主窗里再塞一个 `_build_xxx_page()`。
3. **无法验证**：新增页面与既有页面没有统一契约，无法自动检查。

组件化改造后，平台只负责三件事：**给 AI、给数据目录、给宿主能力**；
其余一切（页面布局、业务逻辑、存储结构）都由应用自己决定。

```
┌──────────────────────────────────────────────────────────┐
│  宿主 Host：W1 主窗口 / 托盘 / 主题 / 错误中心             │
│  ┌────────────────────────────────────────────────────┐  │
│  │  内核 Core                                          │  │
│  │  ai.AIGateway   统一大模型访问（流式 + 路由 + 重试） │  │
│  │  plugin         应用契约（Manifest / AppPlugin）     │  │
│  │  registry       应用发现与生命周期                   │  │
│  │  storage        应用私有原子 JSON 存储               │  │
│  │  uikit          跨应用共用控件（Markdown / AI 面板）  │  │
│  └────────────────────────────────────────────────────┘  │
│  ┌──────────┬──────────┬──────────┬──────────────────┐   │
│  │ 问答(core)│ 笔记(app) │ 备忘录(app)│ 收藏/模型/模板/设置 │   │
│  └──────────┴──────────┴──────────┴──────────────────┘   │
└──────────────────────────────────────────────────────────┘
```

## 2. 分层与依赖方向

| 层 | 目录 | 允许依赖 |
|---|---|---|
| 内核 | `app/core/` | `app.config/store/llm/router/errors/theme`（不得依赖 `app.ui`） |
| 应用 | `app/apps/<id>/` | 内核 + `app.ui.widgets`（只读复用控件），**不得反向依赖宿主** |
| 宿主 | `app/ui/`、`main.py` | 内核 + 应用（通过注册表，不 import 具体应用） |

硬性约束：

- 宿主不认识任何具体应用：新增应用不需要改 `main_window.py`。
- 应用不持有 `Controller` 引用：需要宿主能力时，一律走 `AppContext` 暴露的窄接口。
- 所有网络请求在子线程（沿用 PRD 2.2）；应用不得自己起 `requests`。

## 3. 应用契约

### 3.1 目录

```
app/apps/<app_id>/
├─ manifest.json     # 元信息（发现入口，必须存在）
├─ plugin.py         # 契约实现：create_plugin() + create_page()
├─ page.py           # 界面（可再拆分模块）
├─ prompts.py        # 出厂提示词：DEFAULTS（可选，见 §6）
├─ settings.py       # 设置项声明：DEFAULTS（可选，见 §7）
└─ __init__.py       # 可为空
```

**界面、提示词、设置都在这里**——应用是自包含单元，宿主不内置任何应用的具体文案或配置项。

`app/apps/_template/` 是脚手架模板，**以下划线开头的目录不参与发现**。

### 3.2 `manifest.json`

```json
{
  "id": "notes",
  "name": "笔记",
  "icon": "📝",
  "description": "Markdown 笔记，随时记下并交给 AI 加工",
  "version": "1.0.0",
  "order": 20,
  "searchable": true,
  "placeholder": "搜索笔记标题与正文"
}
```

| 字段 | 必填 | 说明 |
|---|---|---|
| `id` | 是 | 唯一标识，同时是数据目录名，只允许 `[a-z0-9_]` |
| `name` | 是 | 导航与标题显示名 |
| `icon` | 否 | 导航图标（emoji 或单个字符） |
| `order` | 否 | 应用区内排序，升序；同值按名称排 |
| `searchable` | 否 | 是否接管顶栏搜索（默认 `true`；`false` 时隐藏搜索框） |
| `placeholder` | 否 | 搜索框占位文案 |

非法 manifest（缺 `id`/`name`、`id` 不合规、JSON 损坏）→ **跳过该应用并写日志**，
不阻塞启动，不影响其他应用（APP-R3）。

### 3.3 `plugin.py`

```python
from app.core.plugin import AppPlugin

def create_plugin(manifest):
    return NotesPlugin(manifest)

class NotesPlugin(AppPlugin):
    def create_page(self, ctx):
        from .page import NotesPage
        return NotesPage(ctx)
```

- `create_plugin(manifest)` 必须存在且返回 `AppPlugin` 实例。
- `create_page(ctx)` 在**首次进入该应用时**才调用（懒加载），返回值必须是 `QWidget`。
- 可选实现 `on_activate(page)` / `on_deactivate(page)`（切换页签时回调；`on_deactivate`
  是「切走前落盘」的落点）。

页面可选钩子（宿主优先调插件钩子；插件未实现时直接调页面同名方法）：

| 页面方法 | 时机 | 约定 |
|---|---|---|
| `on_activate()` | 进入该页 | 刷新数据、聚焦输入 |
| `on_deactivate()` | 离开该页 / 关闭主窗 | 必须落盘（防抖中的输入不能丢） |
| `on_search(text) -> int` | 顶栏关键词变化 | 返回命中数供状态栏提示（0 显示「无匹配结果」） |
| `apply_theme()` | 亮/暗切换后 | 重新渲染 Markdown，不能残留上一主题色 |

### 3.4 `AppContext`（应用能拿到的一切）

| 成员 | 说明 |
|---|---|
| `app_id` | 应用 id |
| `app_dir` | 应用源码目录（`Path`，读模板/资源用） |
| `data_dir` | 应用数据目录（`Path`，已创建） |
| `ai` | `AIGateway`，唯一的大模型入口 |
| `prompts` | `PromptStore`，本应用的提示词（出厂 + 用户覆盖，见 §6） |
| `settings` | `AppSettings`，本应用的配置项（见 §7） |
| `toast(text, kind)` | 状态栏轻提示（`info/ok/warn/error`） |
| `open_page(page_id)` | 跳转到任意页（如 `models` 引导配置密钥） |
| `tokens()` | 当前主题 token（画自绘内容用，与 `theme.py` 同源） |
| `log(text)` | 写 `app.log`（排错用，不弹窗） |
| `doc(name, default)` | 取应用私有 `JsonDoc`（原子读写，见 §5） |

宿主**不**通过 `ctx` 暴露窗口、控制器、其他应用——避免应用之间隐式耦合。

## 4. AI 网关

### 4.1 原则

- **唯一入口**：应用只调 `ctx.ai.run(...)`，不直接 import `llm` / `router` / `worker`。
- **能力复用**：路由择优、首字超时、失败换模型、错误分类（`errors.describe`）
  全部在网关内完成，应用只消费「增量 / 完成 / 失败」三态。
- **不阻塞 UI**：网关总是返回一个 `AITask`（`QThread` 承载），信号回主线程。
- **失败可解释**：失败事件是完整的错误描述字典（标题 / 正文 / 主操作），
  应用直接展示，不自己拼文案（沿用 ERR-R3）。

### 4.2 用法

```python
self._task = ctx.ai.run(
    messages=[
        {"role": "system", "content": "你是中文写作助手，只输出润色后的正文。"},
        {"role": "user", "content": body},
    ],
    app_id=ctx.app_id,
)
self._task.delta.connect(self._on_delta)     # 增量文本
self._task.done.connect(self._on_done)       # (全文, 元信息)
self._task.failed.connect(self._on_failed)   # (错误描述 dict)
self._task.start()
```

| 成员 | 说明 |
|---|---|
| `run(messages, app_id, provider_id=None, mode=None)` | 返回 `AITask`；无可用模型时不抛异常，`start()` 后立刻 `failed(no_model)` |
| `AITask.start()` / `.stop()` | 启动 / 打断（关闭底层响应，保留已产出内容） |
| `AITask.delta/done/failed/phase` | 信号，主线程回调 |
| `AITask.is_running` | 是否进行中（页面据此禁用重复触发） |
| `AIGateway.available()` | 是否至少有一个启用 Provider 配了密钥 |
| `AIGateway.models()` | 当前已探测模型快照（只读，用于提示） |

同一页面同一时刻只允许一个 `AITask`；再次触发前先 `stop()` 上一个（避免写回错内容）。

### 4.3 复用件：`AIPanel`

`app/core/uikit.py::AIPanel` 把「流式展示 + 停止 + 采用 / 复制 / 关闭 + 无模型引导」
封装成一个面板，笔记与备忘录共用。新应用需要 AI 加工时优先用它，
避免每个应用各写一套流式 UI。

面板提供两个可回写按钮：`applied`（主操作，如「插入到光标 / 追加到正文」）与
`second_applied`（次操作，如「替换正文」）；文案由 `set_actions(apply_text, second_text)`
按动作改写。**任何回写都不自动发生**，必须用户点按钮（NS-6 / MM-4）。

## 5. 数据与持久化

### 5.1 目录

```
%APPDATA%/uih.topilot/data/apps/<app_id>/
├─ notes.json          # 应用自己决定文件名与结构
├─ notes.json.corrupt  # 解析失败时的备份（不静默丢用户数据）
└─ media/              # 图片资产（可选）：img-<内容哈希>.png
```

应用数据与全局数据（`sessions.json` 等）物理隔离：删除/重置某个应用不影响问答历史。

### 5.2 原子写

`ctx.doc("notes", default=[])` 返回 `JsonDoc`：

```python
doc = ctx.doc("notes", [])
notes = doc.load()          # 文件不存在 → default；损坏 → 备份 + default
doc.save(notes)             # 临时文件 + os.replace，中断不会留半截文件
```

对应 PRD DT-2 / DT-3，与 `app.store._write` 同语义，但走各自的目录。

### 5.3 约定

- 每条记录必须有 `id`（`storage.new_id()` 生成，时间前缀 + 随机后缀，天然按时间有序）。
- 时间统一为**毫秒时间戳整数**（`now_ms()`），与 `sessions.json` 一致。
- 必填字段缺失时按默认值处理（DT-1），不得因旧数据报错。

### 5.4 图片资产（`app/media.py`，PRD RD-11 / RD-12）

正文里**只存相对路径** `media/img-<hash>.png`，路径相对应用数据目录；文件由公共模块
统一收口，应用不用自己拼目录、也不用自己算哈希。

```python
from ... import media

rel = media.save(payload, ctx.data_dir)     # QImage / QPixmap / 本地文件 → "media/img-….png"
body = f"![]({rel})"                         # 存进正文
```

- **落盘**：按内容哈希命名（同一张图粘两次只存一份），走 `storage.atomic_write_bytes`
  （与文本同一套 `os.replace` 重试，避开本机加密/杀软的瞬时占用）；超过 1920px 先等比缩小。
- **渲染**：`mdrender.apply_to(browser, md, base=ctx.data_dir)` 负责把相对路径解析成本地
  文件、按预览区尺寸缩放后挂成 `QTextDocument.ImageResource`；`MarkdownView(base=...)` 记住基准目录，
  切主题重渲染时不会丢图。尺寸规则见 `mdrender.fit()`：同时受宽和高度上限约束，小图不放大，
  轻微超高整体缩、长图按原宽只显示上段并标注（RD-13）。
- **看原图**：`apply_to` 返回 `{资源名: 原图}`，`MarkdownView` 存下来；点图时调
  `uikit.set_image_viewer(fn)` 装的回调。查看器（`ui/dialogs.ImageViewer`）在 `main_window`
  启动时装配——**内核不 import `ui`**，这条线得由宿主接。
- **导出 / 导入**：`media.export_assets(md, target, data_dir)` 把引用到的图复制到
  `<目标名>.assets/` 并改写链接；`media.absorb(md, 源目录, data_dir)` 反向收进 `media/`。
- **清理**：删除记录后调 `media.sweep(data_dir, 全库正文列表)`，按全库引用判断，
  10 分钟内的新文件不扫（防扫掉还没落盘的那张）。
- **编辑器**：`ui/widgets.MediaTextEdit` 已接管剪贴板图片与图片文件拖放，应用只需
  `editor.set_image_sink(page.insert_image)`；插图位置由组件保证独占一行。

## 6. 提示词（按应用隔离）

### 6.1 为什么不是一套通用模板

一套「通用提示词」适配所有场景的结果是：润色开始解释、摘要开始客套、提取待办
写小作文。每项 AI 能力对「输出什么」的要求本来就不同，所以**一条提示词 = 一个
应用的一项能力**。

| 应用 | 提示词 | 类型 |
|---|---|---|
| `chat` | 7 条角色模板 + 用户新建 | `template`（用户可切换） |
| `notes` | 智能排版 / 润色 / 摘要 / 续写 | `action`（页面固定按钮） |
| `memo` | 智能排版 / 提取待办 / 整理归类 | `action` |

### 6.2 声明（`prompts.py`）

```python
DEFAULTS = [
    {
        "id": "polish",                 # 应用内唯一，页面按 id 取
        "kind": "action",               # action | template
        "name": "润色", "icon": "✨",
        "system_prompt": "你是中文写作助手……只输出改写后的正文。",
        "user_template": "请润色下面这段笔记：\n\n{{input}}",
        "output_schema_hint": "直接输出 Markdown 正文，不加引导语。",
    },
]
```

### 6.3 使用

```python
p = ctx.prompts.prompt("polish", body)     # 已填好正文与输出规范
self.ai.run(p["system"], p["user"])        # 交给网关
```

`prompt()` 的兜底很重要：提示词被删 / 文件损坏 → 回退出厂默认；用户把
`{{input}}` 删掉 → 正文自动追加到末尾。**任何情况下 AI 按钮都不会变成死按钮。**

### 6.4 管理界面

提示词只在**应用面板的「提示词」分区**里管（`ui/app_hub.py`）：左侧列表（图标 + 名称，
与出厂文案不同的追加「· 自定义」，默认模板前加 `★`）+ 右侧编辑区，改动 800ms 防抖自动保存。
列表宽约 200px，**名字再长也不能把条目撑宽**：横向滚动条关掉、`ElideRight` 收尾、全文进
tooltip（开着 AsNeeded 横滚时条目按全文排版，文字会在视口边缘被硬切，连「…」都没有）。
列表右键菜单：

| 菜单项 | 可用条件 | 说明 |
|---|---|---|
| ★ 设为默认 / 取消默认 | 仅问答模板 | 新会话自动采用；同时最多一个 |
| 复制为新模板 | 仅问答 | 以当前内容生成可编辑副本（内置项也能复制出一份可改的） |
| 删除 | 非内置、非动作类 | 内置项只给「恢复默认文案」，动作类一律不可删（PR-5） |
| 恢复默认文案 | 只在该条**确实与出厂不同**时可用 | 清掉差异，不改出厂声明；未改动时置灰并给 tooltip |

两个措辞约定（v3.31）：

- 标的是**属性**不是**动作**：写「自定义」（这条文案不是出厂那份），不写「已改」——
  后者隐含「有人改过它」，而用户很可能并没有亲手改过（例如出厂文案升级过、或早期
  版本写入了不同文案），会直接被问住；
- 用户新建的模板不叫「自定义」（那词在本模块专指「内置项被改过」），提示语直接说
  「这是新建的模板，没有出厂文案可恢复」。

> 踩过的坑：原「模板页」删掉、功能并入面板时，`store.set_default_template()` 一度
> 没有任何调用方 —— 界面没了，读数还在，表现为「默认模板永远设不了、新会话只能回到
> 第一项」。搬功能时要连带检查**后端函数的调用方是否被搬走**，自检里加了这条断言。

### 6.5 存储与规则

- 用户改动只写差异：`data/apps/<id>/prompts.json` → `{"overrides": {...}, "custom": [...]}`；
- 出厂文案升级时，未被用户改过的条目自动跟着升级（与 `LEGACY_PROMPTS` 同一思路）；
- `kind="action"` **不可新增、不可删除**：页面按钮是代码写死的，多一条就是死条目；
- 问答模板仍是 `prompt_templates.json`（不迁移、不重写用户已有数据）。

## 7. 设置（按应用声明）

### 7.1 声明（`settings.py`）

```python
DEFAULTS = [
    {"key": "autosave_ms", "label": "自动保存延迟", "type": "int",
     "default": 800, "min": 300, "max": 5000, "step": 100, "unit": "毫秒",
     "hint": "停止输入多久后落盘"},
    {"key": "export_frontmatter", "label": "导出带元信息", "type": "bool", "default": True},
    {"key": "default_filter", "label": "默认筛选", "type": "choice", "default": "all",
     "choices": [("all", "全部"), ("open", "未完成")]},
]
```

类型只有 4 种：`bool` / `int` / `choice` / `text`。宿主按 schema 生成表单，
**新增一项设置不用改宿主代码**。

有一个约定要守：`label` 是**你自己写的文案**，宿主不猜长度——标签列宽按最宽那条
实测（+6px，夹在 76~132px），所以写 4~8 个汉字都没问题；真写到超过 132px 会**折行**
（并给 tooltip），不会把右边的控件挤出去。宿主侧不再有「写死 78px 列宽」这种事，
反过来说也别指望宿主替你把文案缩短（PRD TH-19）。

### 7.2 读取

```python
ms = ctx.settings.get("autosave_ms", 800)
```

读取永远返回合法值：类型不符 / 超范围 / 未知 key → 出默认，坏文件安全降级并留
`.corrupt` 备份。应用不需要自己 try/except 配置。

### 7.3 生效

保存后宿主调用 `page.apply_settings()`（应用实现该钩子），把新值落到运行中的对象上
——不允许出现「改了没反应」的摆设项。

## 8. 入口布局

一个应用的资产（界面 / 提示词 / 设置 / 数据）只经**两个入口**触达：

```
应用内  ⚙ 应用设置 ─┐
                    ├─→ 应用页的第二张视图：AppHubPanel
平台「应用」页 ─────┘     （设置 / 提示词 / 数据 三分区，内嵌在右侧内容区）
```

- **面板是内容区里的一页，不是窗口**（PRD AL-2）：`ui/app_hub.py` 导出的是 `QWidget`，
  宿主把它塞进应用页的 `QStackedWidget`；全工程不存在第二个顶层窗口，也无法弹模态框；
- 应用内入口就近：用户正在用笔记，改笔记行为不该先回平台层；
- 返回按来源回退（AL-7）：从笔记 ⚙ 进来是「← 返回笔记」，从平台进来是「← 所有应用」；
  面板态隐藏顶部搜索框（此时检索应用没有意义），标题变「应用管理 · 笔记」；
- 平台「应用」页是总览：列出应用与规模（提示词数 / 设置项数 / 数据文件数），双击卡片进同一个面板；
  卡片右键可直达某个分区（设置… / 提示词… / 数据与位置…）；
- **选择与管理分离**：问答的模板下拉是「选择」（高频、就地），编辑提示词是「管理」（进面板）；
- 平台设置页不再复制应用配置，只留一句指路。

应用侧只调 `ctx.open_app_settings(part)`，不自己 import `ui.app_hub` —— 谁开、开在哪、
返回去哪都由宿主决定，所以「应用内 ⚙」与「平台卡片」打开的必然是同一个东西。

一级导航叫「应用」而不是「提示词」：提示词只是应用的一项资产，独立一级入口会让人
以为它能脱离应用存在（PRD AL-1）。原「模板页」（W1-T1~T6）因此改名应用页
（W1-A1~A6），模板的增删改整体搬进问答面板。

## 9. 导入 / 导出

导入导出是「应用级能力」，格式由应用自己定义并在本文登记，保证可迁移、可回归。

### 9.1 笔记（`notes`）

- **导出单条**：`.md`，带 front-matter，便于再次导入与外部编辑器识别：

```markdown
---
title: 会议纪要
created: 2026-11-02T10:20:31
updated: 2026-11-02T10:31:02
tags: 项目, 会议
---

正文…
```

- **导出全部**：选择目录，逐条写 `<安全文件名>.md`；正文引用的图片复制到
  `<安全文件名>.assets/`（RD-12），导出的文件离开应用也能看。
- **导入**：支持 `.md` / `.markdown` / `.json`；`.md` 有 front-matter 用其 `title/tags`，
  否则取首个 `# 标题`，再否则取文件名；`.json` 支持 `[{...}]` 或 `{"notes": [...]}`。
- 导入冲突：id 重新生成（不覆盖已有笔记），标题重复时追加「（导入）」。

### 9.2 备忘录（`memo`）

- **导出**：`.md` 清单，`- [ ]` 未完成、`- [x]` 已完成；多行正文缩进四空格续行。
- **导入**：解析 checklist；若无 checklist 行，则整篇作为一条备忘录导入。
- 导出文件名带日期（`备忘录-YYYYMMDD.md`），便于版本归档。

## 10. 脚手架

```bash
cd impl/python-qt
python tools/scaffold_app.py list                       # 列出已发现应用
python tools/scaffold_app.py new reading --name 读书记录 --icon 📚
```

生成 `app/apps/reading/{manifest.json,plugin.py,page.py,__init__.py,README.md}`，
内置「左列表 + 右详情」骨架与示例 AI 动作，改 `page.py` 即可运行；
重启应用即在导航「应用」区出现，**无需改宿主代码**。

脚手架同时校验：id 合法、目录不冲突、模板占位符全部替换。

## 11. 新增应用检查清单

1. `manifest.json` 的 `id` 与目录名一致、`name` 非空。
2. `plugin.create_page(ctx)` 首次调用耗时 < 100ms（重活放到页面首次显示）。
3. 所有落盘走 `ctx.doc()`，不直接 `open()` 业务数据文件。
4. AI 调用只走 `ctx.ai`，失败文案直接展示错误描述的 `title/body`。
5. 页面提供 `on_search(text)`（若 `searchable`），并能优雅处理空态。
6. 页面实现 `apply_theme()`（若自绘或用 `mdrender`）：主题切换后重新渲染。
7. `python tests/check_apps.py` 通过，且新应用被注册表发现。

## 12. 降级与兼容

| 场景 | 行为 |
|---|---|
| manifest 损坏 / 缺字段 | 跳过该应用，日志记录，其余应用正常 |
| `plugin.py` 导入异常 | 同上，导航不出现该应用，不影响启动 |
| 页面构造抛异常 | 显示占位页「应用加载失败」+ 错误摘要，可切走 |
| 无模型 / 无密钥 | AI 面板展示 `no_model` 错误描述 + 「去配置模型」 |
| 数据文件损坏 | 备份为 `.corrupt`，页面以空集合启动并在状态栏提示 |

## 13. 演进方向

- 应用可声明 `window` 能力（弹出独立窗口 / 悬浮球入口），宿主按 manifest 注册托盘与热键。
- 应用间协作走「显式导出 + 宿主中转」（如笔记 → 备忘录「提取待办」），不允许直接引用。
- 插件化第三方安装（zip 安装到 `data/apps/`）留待 P2，当前只支持随包发布。
