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
├─ plugin.py         # 契约实现：MANIFEST + create_plugin()
├─ page.py           # 页面（可再拆分模块）
└─ __init__.py       # 可为空
```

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
├─ notes.json        # 应用自己决定文件名与结构
└─ notes.json.corrupt  # 解析失败时的备份（不静默丢用户数据）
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

## 6. 导入 / 导出

导入导出是「应用级能力」，格式由应用自己定义并在本文登记，保证可迁移、可回归。

### 6.1 笔记（`notes`）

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

- **导出全部**：选择目录，逐条写 `<安全文件名>.md`。
- **导入**：支持 `.md` / `.markdown` / `.json`；`.md` 有 front-matter 用其 `title/tags`，
  否则取首个 `# 标题`，再否则取文件名；`.json` 支持 `[{...}]` 或 `{"notes": [...]}`。
- 导入冲突：id 重新生成（不覆盖已有笔记），标题重复时追加「（导入）」。

### 6.2 备忘录（`memo`）

- **导出**：`.md` 清单，`- [ ]` 未完成、`- [x]` 已完成；多行正文缩进四空格续行。
- **导入**：解析 checklist；若无 checklist 行，则整篇作为一条备忘录导入。
- 导出文件名带日期（`备忘录-YYYYMMDD.md`），便于版本归档。

## 7. 脚手架

```bash
cd impl/python-qt
python tools/scaffold_app.py list                       # 列出已发现应用
python tools/scaffold_app.py new reading --name 读书记录 --icon 📚
```

生成 `app/apps/reading/{manifest.json,plugin.py,page.py,__init__.py,README.md}`，
内置「左列表 + 右详情」骨架与示例 AI 动作，改 `page.py` 即可运行；
重启应用即在导航「应用」区出现，**无需改宿主代码**。

脚手架同时校验：id 合法、目录不冲突、模板占位符全部替换。

## 8. 新增应用检查清单

1. `manifest.json` 的 `id` 与目录名一致、`name` 非空。
2. `plugin.create_page(ctx)` 首次调用耗时 < 100ms（重活放到页面首次显示）。
3. 所有落盘走 `ctx.doc()`，不直接 `open()` 业务数据文件。
4. AI 调用只走 `ctx.ai`，失败文案直接展示错误描述的 `title/body`。
5. 页面提供 `on_search(text)`（若 `searchable`），并能优雅处理空态。
6. 页面实现 `apply_theme()`（若自绘或用 `mdrender`）：主题切换后重新渲染。
7. `python tests/check_apps.py` 通过，且新应用被注册表发现。

## 9. 降级与兼容

| 场景 | 行为 |
|---|---|
| manifest 损坏 / 缺字段 | 跳过该应用，日志记录，其余应用正常 |
| `plugin.py` 导入异常 | 同上，导航不出现该应用，不影响启动 |
| 页面构造抛异常 | 显示占位页「应用加载失败」+ 错误摘要，可切走 |
| 无模型 / 无密钥 | AI 面板展示 `no_model` 错误描述 + 「去配置模型」 |
| 数据文件损坏 | 备份为 `.corrupt`，页面以空集合启动并在状态栏提示 |

## 10. 演进方向

- 应用可声明 `window` 能力（弹出独立窗口 / 悬浮球入口），宿主按 manifest 注册托盘与热键。
- 应用间协作走「显式导出 + 宿主中转」（如笔记 → 备忘录「提取待办」），不允许直接引用。
- 插件化第三方安装（zip 安装到 `data/apps/`）留待 P2，当前只支持随包发布。
