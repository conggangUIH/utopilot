# uTopilot Markdown 通用编辑器 · 规格驱动设计（SDD）

> 版本：v1.2 ｜ 日期：2026-11-16 ｜ 对应 PRD：v4.0 ｜ 状态：**本期实现依据**（§12 取代 §11 的形态决策；§13 为 Typora 对齐基线）
> 本文是「Markdown 通用编辑控件」这一模块的规格驱动开发（SDD）文档：
> 需求归集 → 规格 → 契约 → 实现 → 验收 → 集成。
> **产品行为的唯一需求源仍是 [`PRD-uTopilot.md`](PRD-uTopilot.md)**；本文负责把一次对话里
> 分六次给出的诉求收敛成一份可追溯的规格，并写清「为什么这样切」。需求编号两边一致，
> 冲突时以 PRD 为准。[`SDD-uTopilot.md`](SDD-uTopilot.md) 是 Electron 时代的归档材料，与本文无关。

---

## 1. 需求归集

用户在本轮分六次给出诉求，外加两次形态选择。逐条归集，避免把「同一件事的不同说法」实现成六个功能：

| # | 用户原话 | 归并后的能力域 | 需求编号 | 验收 |
|---|---|---|---|---|
| 1 | 重构 markdown 编辑器 | 平台级通用控件基座 | APP-R17 / APP-R18 | §16.8 |
| 2 | 引入 AI 助手 | AI 文本面 + AI 工具栏（APP-R16 已内建文本面） | APP-R19 / TA-25 | §16.9 |
| 3 | 直接预览 | 全幅只读渲染视图 | APP-R18 / NS-15（既有） | §16.8 |
| 4 | 编辑所见即所得 | 源码 + 渲染**同屏实时预览** | APP-R18 / NS-16 / MM-13 | §16.8 |
| 5 | 这个编辑器组件作为通用组件，可以被各种应用使用 | 声明式一行接入 | APP-R17 | §16.8 |
| 6 | 控件中支持显示 AI 工具栏、常用编辑工具，并支持编辑回退 | 内建工具带 | APP-R19 / TA-25 | §16.8 |
| 7 | 支持查看 md 源文件 | 源码视图 + 复制源码 | APP-R18 | §16.8 |
| 8 | AI 工具支持注入不同的模板参数 | 提示词模板变量 | APP-R20 / TA-26 | §16.9 |
| 9 | 基于 SDD 流程完成需求的开发和集成 | 流程约束（本文 + 集成清单） | 全文 | §8 |

**两次形态决策**（决定本期不做什么，比决定做什么更重要）：

| 决策 | 选择 | 被否掉的方案与理由 |
|---|---|---|
| 「编辑所见即所得」的形态 | **C 纯富文本 WYSIWYG（v4.0 反转，见 §12）** | A 实时同屏预览要求用户在另一个源码框里写字，用户明确否掉；B 就地淡化标记（v3.69）看到的仍是 `#` / `**`，同样被否掉。C 的反向序列化成本真实存在，但用「语义写进格式属性、序列化读属性」可控 |
| 通用组件的收敛范围 | **A 一行接入** | B 覆盖问答答案区等非笔记场景会引入只读 / 单行等模式，超出本期边界；C 只改形态留下约 10 行接入胶水，不算通用件 |

**共同主线**：一个可被任意应用**声明式接入**的 Markdown 编辑基座。视图、AI、工具带、回退、模板参数都是它的可配置项，不是六个并列功能。这也是「通用」与「被复用三次」的区别。

---

## 2. 定位、目标与非目标

### 2.1 定位
宿主层 `app/ui/md_editor.py::MarkdownPreviewEditor` 是组件应用正文的**唯一**实现。应用只声明
「这段文字是什么」（`MarkdownAI` 元数据）与「改了之后怎么落盘」（`bind()` 回调），不再碰视图、
工具条、AI 接线、取文回写、防误写版本号。

### 2.2 目标
- 任意应用（含脚手架新生成的应用）以「构造 + 绑定」两行获得：三视图、AI 加工、常用编辑、
  撤销回退、图片、主题联动。
- 编辑时同屏看到排版，不需要在「写完 → 切预览 → 切回来」之间来回跳。
- 同一套 AI 动作，在不同应用里能带不同的模板参数（语气 / 目标语言 / 受众 / 篇幅…）。

### 2.3 非目标（本期明确不做）
- ~~不做 Typora 式就地渲染 / 纯富文本 WYSIWYG~~ **v4.0 已反转**：主视图就是可直接编辑的富文本（见 §12）；v4.0 起以 Typora 为对齐基线（见 §13）。
- ~~不做 HTML→Markdown 反向序列化~~ **v4.0 已反转**：新增 `md_document.to_markdown()`，`mdrender.py` 仍保持单向、不参与反向转换。
- **不新开 AI 请求链路**：AI 工具栏按钮复用 `AssistHost.menu_for()` 的菜单动作，
  执行仍走 `TextAssistant.plan/start/adopt`（TA-1 / APP-R10 不回退）。
- **不改数据格式**：`notes.json` / `memos.json` / `prompts.json` 结构不变，不迁移用户值。
- **不让控件碰落盘**：采纳只发 `aiApplied`，写盘仍归页面 `_flush()`。
- **不覆盖问答答案区 / 输入条**：只读 surface 与 `ChatAnswerSurface` 保持现状。

---

## 3. 架构与分层

```
docs/PRD-uTopilot.md            唯一需求源（需求编号 / 验收清单）
docs/SDD-MARKDOWN-EDITOR.md     本文（规格与实现依据）
        │
        ├── app/core/prompts.py        提示词模板渲染（fill_vars / prompt）
        ├── app/core/text_ai.py        TextSurface 契约 / TextAssistant.plan
        ├── app/core/uikit.py          MarkdownView（只读渲染，单向）
        │                  ↑ 内核不依赖 app.ui
        ├── app/ui/md_editor.py        ★ 通用控件：三视图 / 工具带 / MarkdownSurface
        ├── app/ui/assist.py           AssistHost（唯一 AI 执行链，不改）
        │                  ↑ 应用不持有 Controller
        └── app/apps/<id>/page.py      构造 + bind + set_text + 设置项
             apps/<id>/settings.py     live_preview（按应用隔离）
             tools/scaffold_app.py     复制 _template → 新应用天生带全套能力
```

| 层 | 职责 | 禁令 |
|---|---|---|
| 内核 `core/` | 提示词、文本面契约、动作目录、MarkdownView 渲染 | 不 import `app.ui`；不认识具体应用 |
| 宿主 `ui/` | 视图状态机、工具带、文本面实现、AI 入口 | 不拼 messages、不建面板、不发起请求、不读写 repo、不碰 Controller |
| 应用 `apps/` | 元数据声明、条目 CRUD、设置 schema | 不定义 `TextSurface` 子类、不摆工具按钮、不写 `_show_ai_menu` |
| 规格 / 自检 | PRD、本文、`tests/check_apps.py` | 编号一致；验收逐条可测 |

---

## 4. 功能规格

### F1 三视图状态机（APP-R18）

| 视图 | `stack` 当前页 | 同屏渲染 `live` | 触发 | 用途 |
|---|---|---|---|---|
| `preview` 预览 | `preview_page` | 隐藏 | 工具条「预览」/ `set_mode(True)` | 只读渲染，直接预览 |
| `split` 同屏 | `edit_page` | 可见 | 工具条「同屏」/ 双击预览 / 空态「开始编辑」 | 源码 + 实时渲染，所见即所得 |
| `source` 源码 | `edit_page` | 隐藏 | 工具条「源码」/ `set_live_preview(False)` | 查看 / 编辑完整 Markdown 源文件 |

- `is_preview()` 仍按 `stack.currentWidget()` 判定，语义与 v3.64 一致，既有验收不回退。
- `set_view()` 是唯一对外状态入口；`mode_button()` / `live_button()` 保留为兼容影子按钮。
- 视图互斥由 `QActionGroup` 保证；`viewChanged(str)` 供宿主观测。

### F2 同屏实时渲染（APP-R18 / NS-16 / MM-13）
- 编辑页 = `QSplitter(MediaTextEdit, MarkdownView)`；`live` 只读、不注册 surface、不吞选区。
- 击键 → `QTimer` 300ms 单发防抖；首击立即渲染一次，连续击键每 300ms 最多重渲染一次。
- 宽度 < 620px 自动由左右分栏改上下分栏（`QSplitter::handle` 已有主题化样式）。
- `set_base()` / `apply_theme()` 同时作用于 `preview` 与 `live`。
- `live_preview`（bool，默认 `true`）按应用独立存 `data/apps/<id>/settings.json`（AS-2）。
  **`apply_settings()` 必须在构造期 early return 之前应用它**，否则已打开过条目的页面改设置不生效。
- AI 采纳写回后，编辑态立即刷新 `live`、预览态立即刷新 `preview`，都不切模式（TA-24）。

### F3 声明式一行接入（APP-R17）
- 控件内建 `ai_bar` / `edit_bar` 两条工具带并自行挂进布局；应用**零行挂载按钮**。
- `bind(on_save, on_dirty, on_image, on_mode)` 一次接好 `aiApplied` / `textChanged` /
  `set_image_sink` / `modeChanged`。
- `set_text(md, key=…)` 合并「换正文 + 换条目 + 递增 `revision()`」。
- `ctx` 缺失或应用无 AI 能力时，✨ 按钮**显式禁用 + tooltip 说明**，不许点了没反应。
- 无 AI 能力的应用仍可使用预览 / 同屏 / 源码 / 编辑工具 / 回退。

### F4 AI 工具栏（APP-R19 / TA-25）
- `ai_bar`：`✨ AI` 主按钮（弹完整动作菜单，行为与 v3.66 一致）+ 每个可用动作一枚快捷按钮。
- 快捷按钮**不是第四条执行链**：首屏经 `AppContext.text_actions_for(surface)`
  （宿主装配为 `AssistHost.actions_for`）**只查询**动作列表并建按钮，不造菜单、不发起请求；
  按钮只存动作 `id`，点击时才向 `ctx.text_menu_for()` 取一张新菜单，按 `QAction.data()`
  找到对应项并 `emit` 菜单的 `triggered(QAction)`，走菜单自己的 `on_pick → AssistHost.run`。
- 菜单用完即回收，按钮不持有 `QAction`；取文发生在 `plan()` 那一刻，
  因此点工具条按钮拿到的仍是**当前**选区，不会用旧快照。
- 切视图 / 改设置 / 首次显示时按查询接口重建，反映自建动作增删；
  宿主没注入查询接口时保留已有按钮，等用户点 ✨ 由菜单生成（自检的轻量上下文不受影响）。
- 假菜单 / 非 `QAction` 条目一律跳过，自检不弹模态也能通过。

### F5 常用编辑工具与编辑回退（APP-R19）
- 八种格式：加粗、斜体、二级标题、无序列表、有序列表、引用、行内代码、链接。
- 全部走 `QTextCursor` + `beginEditBlock()/endEditBlock()`：一次成形、**一次可撤销**、
  不 `setPlainText`（不清空撤销栈、不弹光标到开头，TA-12）。
- 回退三档：`撤销`（`editor.undo`，随 `undoAvailable` 启用）、`重做`（`redoAvailable`）、
  `还原`（回到 `set_text()` 时的原文快照，用全选 `insertText` 保留撤销栈，可再撤销回来）。
- 预览态禁用改写类工具，AI 与视图按钮始终可用。

### F6 Markdown 源文件（APP-R18）
- 「源码」视图 = 全幅 `MediaTextEdit`，即 `.md` 原文，可查看可编辑。
- 「复制源码」把 `editor.toPlainText()` 原样放进剪贴板，与保存 / 导出同源。

### F7 AI 模板参数注入（APP-R20 / TA-26）
- `MarkdownAI.variables`（静态声明）+ `body.set_variables()` / `set_variable()`（运行时按条目注入）。
- `MarkdownSurface.variables()` 把变量交给内核；旧 surface 无此方法时按 `{}` 处理，**向后兼容**。
- 内置保留字由宿主注入且不可覆盖：`input`（正文）、`label`、`app_id`、`action`。
- 渲染顺序：先用 `fill_vars()` 替换模板里的 `{{key}}`（保留 `{{input}}`），再由 `fill()` 填正文；
  最后在 system 末尾追加「本次参数」清单，使**没写占位符的模板也能收到参数**。
- 未提供的变量替换为空串，不把 `{{foo}}` 发给模型；变量只进内存，不落盘、不进采纳日志原文（DT-12）。

---

## 5. 接口契约

### 5.1 `MarkdownPreviewEditor`（宿主）

| 接口 | 说明 |
|---|---|
| `text()` / `set_text(md, key=None)` | 唯一真源；`key` 一并换条目与递增版本号 |
| `bind(on_save, on_dirty, on_image, on_mode)` | 一次接好页面回调，返回 self |
| `set_view("preview"\|"split"\|"source")` / `view()` | 三视图状态入口 |
| `set_live_preview(bool)` / `live_preview()` | 同屏开关（供设置项调用） |
| `set_ai_bar_visible(bool)` | 应用可关掉 AI 工具栏 |
| `set_variables(dict)` / `set_variable(k, v)` / `variables()` | 运行时模板参数 |
| `set_document_key(k)` / `revision()` / `set_base(p)` / `set_image_sink(fn)` | 兼容既有契约 |
| `apply_theme()` / `toolbar()` / `ai_button()` / `mode_button()` / `live_button()` | 主题与兼容入口 |
| `surface()` / `ai_widget()` / `copy_source()` | 文本面 / 可见控件 / 复制源码 |
| `modeChanged(bool)` / `textChanged()` / `aiApplied()` / `viewChanged(str)` | 信号 |

公开成员：`editor`、`preview`、`live`、`splitter`、`stack`、`preview_page`、`edit_page`、
`ai_bar`、`edit_bar`、`empty_row`、`empty_edit_btn`。

### 5.2 `MarkdownAI`（应用声明，七项元数据）

| 字段 | 类型 | 说明 |
|---|---|---|
| `surface_id` / `label` | str | 文本面标识与显示名 |
| `constraints` | dict | 内容要求（TA-3） |
| `actions` | tuple | 动作白名单，空 = 内置全集 |
| `ghost_action` | str | 就地建议动作，空 = 不支持 |
| `variables` | dict | **本期新增**：模板参数，可被 `set_variables()` 覆盖 |

### 5.3 内核增量

| 位置 | 增量 | 兼容性 |
|---|---|---|
| `core/prompts.py` | `fill_vars(text, variables)`；`PromptStore.prompt(pid, body, variables=None)` | 第三参可选，旧调用逐字不变 |
| `core/text_ai.py` | `plan()` 读 `surface.variables()` 并合并保留字；`assemble_system()` 追加参数清单 | 用 `getattr` 探测，旧 surface 无需改 |
| `core/text_ai.py::TextSurface` | 可选 `variables()` 方法（默认 `{}`） | 非破坏性扩展 |
| `core/text_ai.py::TextSurface` | 可选 `auto_apply()` 方法（默认 `False`，v3.68 / TA-27） | Markdown surface 返回 `True`：可写回动作流式收完由 `AssistHost` 自动走 `_accept()`，与手动点「替换」同一条 `adopt()` 链路 |
| `core/plugin.py::AppContext` | `text_actions` 字段 + `text_actions_for(surface)`（宿主装配为 `AssistHost.actions_for`） | 未注入返回空列表，旧上下文不受影响 |

---

## 6. 关键数据流

**击键**
`editor.textChanged` → `textChanged`（页面 `_touch` 起防抖）+ `_bump_revision` +
`_on_editor_changed`（首击渲染 / 重启 300ms timer）→ `live.set_markdown()`。
`text()` 永远读 `editor.toPlainText()`；`MarkdownSurface.widget()` 在编辑态返回可见的 editor。

**AI 采纳**
工具条按钮 / ✨ 菜单 → `AssistHost.run(surface, aid)` → `TextAssistant.plan()`
（此刻取文 + `variables()` + 拼 messages）→ 结果卡 → `adopt()` → `surface.apply()`
→ `apply_text()` 用 `QTextCursor` 写回 → 刷新 `preview` 或 `live` → `aiApplied` → 页面 `_flush()`。

**模板参数**
`MarkdownAI.variables` / `body.set_variables()` → `MarkdownSurface.variables()`
→ `plan()` 合并保留字 → `PromptStore.prompt(..., variables=...)` → `fill_vars()` → `fill()`
→ system 末尾「本次参数」 → `messages`。

---

## 7. 集成清单

| 集成点 | 改动 |
|---|---|
| `app/ui/md_editor.py` | 重写：三视图、两条工具带、AI 动作代理、格式化 / 回退、variables |
| `app/core/prompts.py` / `app/core/text_ai.py` | 模板参数渲染与 plan 注入 |
| `app/apps/notes/page.py` | 删 6 行胶水 → `bind()`；`set_text(..., key=…)`；`apply_settings` 提前应用 `live_preview`；声明示例 variables |
| `app/apps/memo/page.py` | 同上；`_flush()` 里保留 `preview.set_markdown(body)` 改为由控件统一刷新 |
| `app/apps/_template/page.py` | 同上；脚手架新应用一出生就带全套能力 |
| 三个 `settings.py` | 新增 `live_preview`（bool，默认 true，按应用隔离） |
| `tools/scaffold_app.py` | 提示文案同步「构造 + bind」 |
| `tests/check_apps.py` | 新增 `[27]` 组：三视图 / 同屏防抖 / 工具带与回退 / 一行绑定 / 模板参数 / 脚手架零胶水 |
| 文档 | PRD v3.67 头部与编号、根 README 两处、`docs/README.md`（含本文登记）、`impl/python-qt/README.md` |
| 打包 | 无新增模块，`collect_submodules("app")` 已覆盖；无需改 spec |

---

## 8. 验收矩阵

| 编号 | 验收要点 | 自检用例 |
|---|---|---|
| APP-R17 | 应用源码无 `ai_button()` / `mode_button()` / `aiApplied.connect` / `set_document_key`；无 ctx 时 ✨ 禁用 | `[27]` 一行绑定与降级 |
| APP-R18 | 三视图切换；击键 300ms 同屏刷新；窄栏改上下；主题两处同色；源码可复制 | `[27]` 视图与渲染 |
| APP-R19 | AI 工具栏按钮数 = 菜单动作数且点击走 `triggered`；8 种格式一次可撤；撤销 / 重做 / 还原可用 | `[27]` 工具带与回退 |
| APP-R20 | `{{key}}` 被替换、保留字不可覆盖、system 带参数清单、旧 surface 不报错 | `[27]` 模板参数 |
| TA-24 | 编辑态 `widget()` 仍是可见 editor；两态采纳都刷新且不切态、可撤销 | `[27]` 文本面不回退 |
| TA-25 | 工具条不新开 AI 链路；菜单空时按钮不静默；假菜单安全跳过 | `[27]` 复用菜单 |
| TA-26 | 变量只进内存，不落盘、不进日志原文 | `[27]` 参数隔离 |
| 回归 | 既有 122 项全绿（含 TA-22 / TA-23 / NS-15 / MM-12 / IM-1） | 全量 `check_apps.py` |

---

## 9. 风险与缓解

| 风险 | 缓解 |
|---|---|
| 每次击键重渲染含 Mermaid / 图片的文档会卡 | 300ms 单发防抖 + 首击立即一次；连续输入每 300ms 最多一次 |
| 窄栏下工具带按钮被压到裁字（TH-18） | 用 `QToolBar`，放不下的动作自动进扩展菜单，不压缩文字 |
| AI 菜单对象被 `deleteLater()` 后 QAction 失效 | 按钮只存动作 id、不持有菜单 QAction；菜单用完即回收，首屏改由 `text_actions_for()` 查询动作 |
| 自动写回把结果盖到用户已改过的正文上（v3.68） | 三条守卫：`_plan is plan`（被新请求覆盖不写）、`meta.aborted`（停止不写）、`adopt()` 的 revision 校验（生成期间打字 → stale，卡片留原地提示） |
| 模板变量值里含 `{{input}}` 导致正文错填 | 先替换非保留字变量、保留 `{{input}}`，最后由 `fill()` 填正文 |
| `apply_settings()` 构造期 early return 吞掉新设置 | `live_preview` 在 return **之前**应用；自检显式覆盖「已打开条目后改设置」 |
| 影子的 `mode_button()` 隐藏后既有验收失效 | 保留 QPushButton 与信号，只从布局移除；`.text()` / `.icon()` / `.click()` 不变 |

---

## 10. 流程与里程碑

按 SDD 顺序一次交付、一个里程碑一个提交：

1. **需求归集**（§1）→ 2. **规格与契约**（§2~§5）→ 3. **实现**（§6~§7 清单）
   → 4. **验收**（§8 自检全绿）→ 5. **集成**（三应用 / 脚手架 / 四处文档 / 打包检查）
   → 6. **提交**（中文 conventional commit，正文列 PRD 编号）。

> 本模块不引入新的运行时依赖、不新增数据文件、不改变任何既有用户数据。
> 若后续要把组件扩展到问答答案区（本次被否掉的 B 范围），应另开一期并先补只读 / 单行模式的契约。

---

## 11. v3.69 增补：排版即编辑（APP-R22 / TA-28）

用户验收 v3.68 后把主诉求说破：「相当于在预览界面编辑，自动匹配 Markdown 格式。
在预览界面生效。用户可以额外打开源码查看。主视图是预览图。」—— 主视图从「只读
渲染」翻成「排版本身可编辑」。形态决策：**标记淡化保留**（不做 HTML→Markdown
反向序列化），落盘永远是标准 Markdown。

- **实现**：编辑器底座 `QPlainTextEdit → QTextEdit`（`setAcceptRichText(False)`，
  只有 QTextEdit 能按块设字号）；新增 `app/ui/md_style.py::MarkdownHighlighter`，
  只经 `setFormat` 上字符样式 —— 不进撤销栈、不触发 `textChanged`、`toPlainText()`
  逐字不变。标题倍数 1.70/1.45/1.25/1.12/1.0/1.0；行内规则 代码→粗体→斜体→删除线→链接，
  跳过重叠区间；标题 / 围栏标记淡化**复制块格式**再改色（否则字号丢失）；
  围栏代码块沿用 mdrender 深底浅字（前景显式 codetext，浅色主题下 codebg 是深色）。
- **三视图重定义**：排版（默认，可写）/ 对照（源码 + 真渲染）/ 源码（关掉高亮）。
  `surface.widget()` 恒为编辑器，TA-22 / TA-24 的「只读预览」描述作废。
- **设置语义**：`default_preview` = 打开即排版视图；`live_preview` = 「对照」是否可用。
- **验收**：`tests/check_apps.py [29]` 组 —— 格式自动匹配且真源逐字不变、
  格式不进撤销栈、工具带在排版视图直接生效。

---

## 12. v4.0 增补：主视图改为真正所见即所得（APP-R22 / TA-28）

用户验收 v3.69 后把形态再次说破：「我要的相当于在同一个标准编辑界面里面显示预览，同时支持直接编辑，
而不是要到另一个编辑框去完成编辑」。§11 的「标记淡化保留」仍让用户看到 `#` / `**`，**本节取代 §11
的形态决策**，也取代 §1、§2.3 中否掉纯富文本 WYSIWYG 的结论。

### 12.1 形态

| 视图 | 内容 | 可写 | 用途 |
|---|---|---|---|
| WYSIWYG（默认） | `QTextDocument`，渲染结果本身 | 是，光标直接落在渲染文字上 | 日常写作；看不到 Markdown 标记 |
| 对照 | 左 WYSIWYG + 右 `MarkdownView` 真渲染 | 左可写 | 图片 / 表格 / Mermaid 校验 |
| 源码 | 独立纯文本文档，标准 Markdown | 是 | 精确改标记 / 排查转换 |

三视图共用同一个 `QTextEdit` 控件，切换时换 `QTextDocument`（各自保留撤销栈）；
`ai_widget()` 恒返回该控件，`text()` 恒返回标准 Markdown。

### 12.2 规格变更

- **F1**：`preview` 不再是只读渲染，而是 WYSIWYG；`live` 仅在对照视图出现，仍由 `live_preview` 控制。
- **F5**：八种格式改为设置 `QTextCharFormat` / `QTextBlockFormat` 的语义属性，不再往正文插 `**` / `## `；
  源码视图仍插 Markdown 标记。撤销 / 重做 / 还原三档不变。
- **F6**：源码视图用独立文档；回 WYSIWYG 时由 `build_document()` 重建，往返必须保真。
- **F2 / F3 / F4 / F7**：同屏防抖、一行接入、AI 工具栏复用菜单、模板参数注入全部不变。

### 12.3 契约

新增 `app/ui/md_document.py`：

| 接口 | 说明 |
|---|---|
| `build_document(md, style=None, base=None) -> QTextDocument` | Markdown → 富文本，语义写进块 / 字符格式自定义属性 |
| `to_markdown(doc) -> str` | 富文本 → 标准 Markdown，读属性而非猜展示样式 |
| `markdown_fragment(md, style=None) -> QTextDocumentFragment` | AI 选区 / 插入写回用 |

块语义：标题层级 / 引用 / 无序 / 有序 / 任务勾选 / 围栏语言 / 分隔线。
行内语义：粗 / 斜 / 删除线 / 行内码 / 链接 / 图片。
图片走占位符 + 属性，真图仍在「对照」视图由 `MarkdownView` 渲染；不引入 qrc / 资源系统改动。

### 12.4 验收

`tests/check_apps.py [30]` 组：主视图无标记且字号为真、直接编辑改的是渲染文字、
工具带格式写语义属性、`Ctrl+Z` 一次撤回、Markdown 双向往返保真、源码视图可改并回写、
AI 结果按 mode 解析成富文本。替换 `[27]/[29]` 中已失效的「标记淡化 / 真源逐字不变」断言。

---

## 13. v4.0 增补：Typora 对齐基线与打字即排版（APP-R23）

v4.0 是 4.x 系列开端，目标：**Markdown 支持层面向 Typora 对齐**。本节先把调研结论固化，
再给出本期（L1）的交互设计。调研对象：Typora 官方站点 / 主题开发文档 / 支持文档，
以及两个开源同构实现 MarkText（Muya 内核）与 typora-web（ProseMirror）。

### 13.1 调研结论：Typora 的实现模型

| 层面 | Typora 的做法 |
|---|---|
| 外壳 / 渲染 | Electron + Chromium `contenteditable` DOM；**自研 Markdown parser**（CommonMark + GFM + 扩展） |
| 真源 | 落盘永远是标准 Markdown；运行时权威是 DOM 树 |
| 核心机制 | ① **触发式即时转换**：`#`+空格立即变标题，移除标记显示、光标原地不动；② **光标进入元素 → 标记重现**：行内元素是 `span[md-inline]`，标记字符包在 `md-meta`（默认 `display:none`），光标进入加 `md-expand` 使其可见；③ 源码模式（Ctrl+/）= CodeMirror 语法高亮的**可编辑**源码视图 |
| 性能 | 增量渲染（只重排受影响块）+ 「视觉位置 ↔ 源码位置」光标映射表 |

开源同构实现佐证这套模式的普适性：**MarkText/Muya** 以块树 JSON state 为唯一真源
（`markdownToState` / `stateToMarkdown` 双向，仓库里有 CommonMark / GFM / roundTrip
一致性测试）；**typora-web** 以 ProseMirror `EditorState` 为运行时权威，原话
「编辑过程中不会把 Markdown 文本当作唯一真相源」。

**对我们的映射**：`QTextDocument` + 格式自定义属性 = 结构化文档模型，
`md_document.build_document / to_markdown` = markdownToState / stateToMarkdown。
§12 的架构方向与 Typora 系一致；差异只有一点——Typora 的标记是真实字符（可隐藏），
我们的标记被属性吸收（不存在字符），这决定了 §13.3 的取舍。

### 13.2 语法对齐分级矩阵

Typora 语法面 = CommonMark + GFM + 扩展（官方 Markdown Reference；
行内元素清单见其主题文档的 `md-inline` 类型表；高亮 / 上下标 / 行内数学 / 图表默认关闭）。
以此为基准分三级：

| 级 | 范围 | 内容 |
|---|---|---|
| **L1（v4.0 本期）** | 打字手感 | 触发式块级转换（§13.4）；列表回车续接 / 空项退出 / `Tab` 升降级；工具带「正文」清除块格式；行内按钮开关语义；Setext 读入兼容（输出统一 ATX）；嵌套列表序列化 |
| **L2（4.1+ 候选）** | 语法覆盖 | 行内闭合即时渲染（输完 `**粗**` 立即变粗）；表格读入解析 + 基础编辑（`QTextTable`）；下划线 `<u>` / 高亮 `==` / 上标 `^` / 下标 `~`（属性位已预留扩展空间）；引用式链接 `[t][ref]`；emoji 短代码；脚注 `[^1]`；缩进代码块读入（输出转围栏，typora-web 同策略） |
| **L3（明确不做）** | 超界能力 | 数学公式渲染（MathJax/KaTeX）；主视图 Mermaid / 图表（对照视图经 mdrender 已有）；`[toc]` 目录；HTML 块渲染；YAML front matter 专用 UI（当普通块原样保留）；Pandoc 扩展 |

### 13.3 不抄的部分与替代设计

| Typora 行为 | 决策 | 理由与替代 |
|---|---|---|
| 光标进入元素显示标记 | **不抄** | 它的标记是 DOM 里的真实字符，可 `display:none`；我们的标记被格式属性吸收，没有字符可显示。替代：工具带行内按钮以**按下态**反映光标处格式（光标在粗体里，B 按钮高亮） |
| 行内闭合即时渲染 | **4.1 再做** | 需每次输入后重扫当前块行内区间并重排格式，误触发边界多（`*` 乘号、路径里的 `_`）；本期行内格式靠工具带与快捷键 |
| 表格鼠标拖拽调宽 | **不抄** | `QTextTable` 支持基础编辑；拖拽调宽成本高收益低，4.x 再评估 |
| Focus / Typewriter 模式 | **不抄** | 与我们的五窗体宿主定位无关 |

### 13.4 触发式转换机制设计（APP-R23 本期实现）

**挂接点**：`MediaTextEdit.keyPressEvent` —— 先 `super()` 让字符正常落盘，再检查光标所在块；
匹配则在一次 `beginEditBlock` 内删触发字符 + 套块格式。另挂 `inputMethodEvent`：
中文输入法可能把「触发符 + 空格 + 正文」（如 `# 标题`）一次 commit 上屏，没有独立的
空格 keyPressEvent；这条路径用 `startswith` 认行首触发符，**只删触发符、保留已上屏正文**。
两条路径共用 `MarkdownPreviewEditor._apply_trigger()`。仅主视图生效（源码视图永不转换）。

**触发集**（全部要求：无选区、触发符位于行首即其前无其他字符）：

| 输入 | 时机 | 结果 |
|---|---|---|
| `#`~`######` + 空格 | 空格落盘后 | 当前块转 H1~H6，删去 `#` 与空格 |
| `-` / `*` / `+` + 空格 | 空格落盘后 | 当前块转无序列表项 |
| `1.` + 空格 | 空格落盘后 | 当前块转有序列表（起始序号按上文连续） |
| `>` + 空格 | 空格落盘后 | 当前块转引用 |
| `` ``` `` 或 `~~~` | 回车时 | 当前块转围栏代码块（` ```lang ` 带语言），光标留在块内 |
| `---` / `***` / `___` | 回车时 | 当前块替换为分隔线，下方留一个空正文块供继续写 |

**列表行为**（QTextList 交互）：

- 列表项里回车：插入同类型同缩进的新项；任务列表新项默认未勾选。
- **空列表项回车**：退出列表，当前块变普通段落。
- `Tab` / `Shift+Tab`：`QTextListFormat.indent` ±1（下限 1）；`md_document` 读入按
  前导空格每 2~4 个解析一级，序列化统一每级 2 空格。

**清除格式与开关语义**：

- 工具带新增「正文」（¶）：标题 / 引用块清回 `KIND_PARA`；列表块先移出列表再清属性。
- 行内按钮（B / I / `<>` / 链）：选区已带该属性位 → 取消（清属性位 + 复位可见样式）；
  未带 → 施加。光标处格式经 `cursorPositionChanged` 同步到按钮按下态（§13.3 的替代设计）。

**Setext 兼容**：`build_document` 解析「文本行 + 下一行 `===`/`---`」为 H1 / H2；
`---` 与前一行之间有空行时仍是分隔线（CommonMark 规则）。序列化统一输出 ATX `#`。

**已知边界（本期接受）**：

- 粘贴进来的 Markdown 文本不即时转换（保持字面字符）；切一次源码再回来即规范化。
  自动嗅探「这段文本是不是 Markdown」误判代价太大（密码、路径、C 指针里的 `*`）。
- 触发转换只认空行首，正文中间的 `#`/`-` 永远不触发。
- 有序列表序号按上下文连续生成，不保留原文里的手写数字（GFM 渲染器同样忽略）。

### 13.5 验收

`tests/check_apps.py [30]` 组在 §12.4 基础上追加：
行首 `#`+空格 → 块为 H1 且正文无 `#`，后输入的文字继承标题字号 / 加粗；
输入法整段上屏 `# 标题` 也转 H1 且不吞正文；`Ctrl+Z` 一步回 `# ` 原文；
列表回车续接 / 空项退出 / `Tab` 层级 ±1 且序列化缩进正确；
「正文」按钮把 H2 清回段落；已加粗选区再点 B 取消；
Setext 读入为标题、落盘为 ATX；源码视图里敲触发符不转换。
