# AI 文字助手（AI-TEXT）

> 版本：v1.10（2026-11-14，P0~P3 全部落地；v3.58 把取文默认反转为「无选中即整篇」；v3.66 把组件应用的文本面收进平台控件 `MarkdownPreviewEditor`，应用只给五项元数据，见 PRD TA-23）
> 状态：**已并入 PRD §19**（v3.58）；内核 `core/text_ai.py` 与宿主壳 `app/ui/assist.py` 均已实现，
> `notes` / `memo` / 脚手架模板都已迁到 `TextSurface`；就地建议、采纳率面板、用户自建动作与问答答案区只读 surface 均已落地，P3 收官；v3.56 新增 `proofread` 并修掉「重写只输出一行」，v3.57 新增第五种结果形态 `report`（TA-20）：文案改名「查错」，只输出错误清单、零写入
> 对应实现：`impl/python-qt/`
> 关联：PRD §18 组件化应用平台、[APP-PLATFORM.md](APP-PLATFORM.md) §6 提示词、`app/core/ai.py`

## 1. 主张

**把「对一段文本做一次 AI 加工」从应用的功能，变成平台的能力。**

应用只提供**上下文**（这段文字是什么、有什么要求、结果怎么写回），平台提供**链路**
（取文 → 拼装 → 请求 → 预览 → 采纳 → 度量）。应用不再拥有 AI 功能，因此新增一个
文本入口的成本，从「再写一遍 AI」降到「声明一个 surface」。

## 2. 现状：能力被切成三段，中间那段是空的

| 层 | 现有实现 | 它知道 | 它不知道 |
|---|---|---|---|
| 模型访问 | `core/ai.py::AIGateway` | 路由、首字对冲、失败换模型、流式、错误分类 | 这段文本是什么、要做什么 |
| 结果呈现 | `core/uikit.py::AIPanel` | 怎么流式显示、停止、采用、复制 | 提示词从哪来、结果写回哪里 |
| 动作定义 | 各应用的 `page.py::run_ai` | 菜单文案、取哪段、插到哪 | 别的应用需要同一套 |

证据（当前代码）：

- `app/apps/notes/page.py:141-146`：自己建 `QMenu`，硬写四个动作；
- `app/apps/notes/page.py:479-495`：自己取正文、自己 `prompt(kind, body)`、自己设按钮文案；
- `app/apps/notes/page.py:497-518`：自己实现「插入到光标 / 追加到末尾 / 替换正文」；
- `app/apps/memo`：同一套逻辑再来一遍（提取待办 / 整理归类）；
- `core/uikit.py:78`：`AIPanel` 需要整个 `AppContext`，结果通过 `applied` 信号交回页面，
  页面再决定怎么写。

**代价不是「代码丑」，而是四件具体的事：**

1. 每接一个文本入口 = 复制约 60 行（菜单 + 取文 + 拼提示词 + 回写 + 失败提示），
   并且这 60 行每份都会独立漂移；
2. 同名动作在不同应用里行为不一致（笔记的「润色」与备忘录的「润色」可能取不同范围、
   用不同提示词、走不同回写模式），用户无法形成稳定预期；
3. 动作不可发现：不点开 `✨` 就不知道这里能做什么，也没有快捷键与检索；
4. 无法度量：没有任何数据说明「哪个动作真的被采纳」，优化只能靠感觉。

## 3. 新形态：四个转变

| # | 旧形态 | 新形态 | 为什么 |
|---|---|---|---|
| 1 | 应用 = 页面 + 功能 | 应用 = 数据 + **上下文** + 回写规则 | AI 让「操作」变得通用，只有「这段文字是什么」是应用独有的知识 |
| 2 | 能力 = 按钮 | 能力 = **动作声明** | 按钮是 UI，动作是数据；数据才能被检索、被快捷键、被多个入口复用 |
| 3 | 提示词 = 应用私有文案 | 提示词 = 应用声明的**契约** | 归属不变（PR-7），但通过统一契约暴露，平台不必知道内容 |
| 4 | 质量 = 看起来不错 | 质量 = **采纳率** | AI 功能没有穷举用例，只有行为数据能说明它有没有用 |

一句话：**应用提供语义，平台提供智能，用户保留决定权。**

这也是「AI 时代软件形态」与上一代最实质的差别：上一代软件把能力做成菜单里的命令，
用户必须先学会软件；这一代软件把能力做成**对当前内容的建议**，用户只需要知道自己想
要什么结果。要做到这一点，平台必须能读懂「当前内容是什么」——这就是 surface 契约。

## 4. 分层

```
┌───────────────────────── 宿主壳 app/ui/ ─────────────────────────┐
│  AssistBar（选中浮条）  AssistPalette（命令面板）  AssistReview（结果）│
└──────────────────────────────┬───────────────────────────────────┘
                               │ 只依赖内核契约
┌───────────────────────── 内核 app/core/ ─────────────────────────┐
│  text_ai.TextHub         surface 注册表 + 焦点归属判定            │
│  text_ai.TextAssistant   run(surface, action)：取文 → 拼装 → 请求 │
│  text_ai.constraints     内容要求渲染（tone/length/format/…）      │
│  ai.AIGateway            消息进、token 出（已有，不改）            │
└──────────────────────────────┬───────────────────────────────────┘
                               │ attach(surface) 一次
┌───────────────────────── 应用 app/apps/<id>/ ────────────────────┐
│  NotesSurface / MemoSurface   text() selection() constraints() apply() │
│  prompts.py                   动作提示词（已有，不改归属）        │
└──────────────────────────────────────────────────────────────────┘
```

| 层 | 唯一职责 | 不该做的事 |
|---|---|---|
| 应用 | 说清「这段文本是什么、有哪些内容要求、怎么写回」 | 不拼 messages、不碰线程、不建 AI 面板 |
| TextAssistant | 组请求、注入约束、校验结果、记录采纳 | 不 import `app.ui`、不认识具体应用 |
| AIGateway | 发给谁、失败怎么办、流式怎么切 | 不管提示词、不管回写 |
| 宿主壳 | 在哪儿出现、长什么样、键盘怎么走 | 不判断业务、不读应用数据 |

依赖方向与 APP-R1 一致：**内核不依赖 ui，应用不依赖宿主**。宿主壳通过 `TextHub`
拿到 surface，应用通过 `AppContext` 注册 surface，两边都只认契约。

## 5. 契约

### 5.1 TextAction：动作是数据

```python
@dataclass(frozen=True)
class TextAction:
    id: str                    # 与 prompts.py::DEFAULTS 的 action id 同名
    label: str                 # 「润色」
    alias: tuple = ()          # 检索词：("polish", "改写通顺")
    scope: str = "selection"   # selection / paragraph / document
    mode: str = "replace"      # replace / insert / append / clipboard / report
    stream: bool = True
    hint: str = ""             # 浮条 tooltip，一句话说清「会改变什么」
```

| 字段 | 取值 | 语义 |
|---|---|---|
| `scope` | `selection` | 有选中**只取选中**；**无选中取整篇**（TA-21，v3.58 反转）；全文为空则拒绝 |
| | `paragraph` | 总是取光标段落；**必须动作显式声明**才生效，不做任何动作的隐式兜底 |
| | `document` | 取全文（排版、摘要、续写） |
| `mode` | `replace` | 替换取文范围 |
| | `insert` | 插入光标处（不替换任何内容） |
| | `append` | 追加为新段落（续写） |
| | `clipboard` | 只复制，不写回（只读文本自动降级到此） |
| | `report` | 输出审查报告 / 错误清单，只复制不写回（诊断型动作，TA-20） |

`scope=selection` 的两条默认必须写进实现（TA-5 / TA-21）：**有选中只改选中**——用户选了一段却把整篇改掉，是这类功能
最典型的事故。「润色」的动作语义是「把这段变通顺」，不是「重排全文」。

### 5.2 TextSurface：应用声明的唯一接口

```python
class TextSurface:
    app_id: str            # "notes"
    surface_id: str        # "notes.body"，全局唯一，自检校验
    label: str             # "笔记正文"，出现在结果卡标题与命令面板
    readonly: bool = False # 只读文本（问答答案）→ 动作自动降级 clipboard
    actions: tuple = ()    # 该 surface 可用的 TextAction（默认取动作目录）
    ghost_action: str = "" # 就地建议用的动作 id；空串 = 该文本面不提供（TA-15）

    def text(self) -> str: ...          # 全文
    def selection(self) -> str: ...     # 选中文本，无选中返回 ""
    def block(self) -> str: ...         # 光标所在段落（可选，默认空）
    def constraints(self) -> dict: ...  # 内容要求，见 §5.3
    def apply(self, text: str, mode: str) -> bool: ...   # 只读 surface 不实现
```

约定：

- `apply()` **只做写入与必要的最小调整**（光标位置、脏标记），不弹窗、不 toast
  （提示由 TextAssistant 统一发，避免每个应用一套文案）；
- `apply()` 返回 `False` 表示写入失败（例如条目已被删除），TextAssistant 提示
  「原文已变化，结果已复制到剪贴板」，不静默丢弃；
- **准入判据**：只有「用户自己创作、且可以修改」的文本才注册 surface。配置项、
  搜索框、状态栏文字不注册——它们不是创作对象，弹浮条只会打扰。
- `ghost_action` 由**应用**声明（如笔记写 `continue`）：备忘录是「一条一行」的清单、模板只有摘要，就地续写在语义上不成立，就不声明。宿主不能替应用决定哪种文本适合被续写。

### 5.3 内容要求：由应用给，宿主只负责渲染

```python
def constraints(self) -> dict:
    return {
        "tone": "克制、书面",          # 语气
        "length": "不超过原文",        # 篇幅
        "language": "跟随原文",        # 语言
        "format": "Markdown，保留原有标题层级与列表",  # 格式
        "must_keep": ["专有名词", "数字", "代码块"],   # 必须保留
        "must_avoid": ["解释性前言", "「以下是」"],    # 禁止出现
    }
```

渲染成 system 末尾的一段自然语言（不是 JSON）：

```
内容要求（由「笔记正文」声明，必须遵守）：
- 语气：克制、书面
- 篇幅：不超过原文
- 格式：Markdown，保留原有标题层级与列表
- 必须保留：专有名词、数字、代码块
- 禁止出现：解释性前言、「以下是」
```

**为什么不做成统一提示词**：笔记要 Markdown、待办要一行一条、邮件要有称呼落款。
统一提示词一定会把待办输出成散文。内容要求是**领域知识**，只能由应用声明；
平台能做的只是把它稳定地送到模型面前，并且有地方让用户看见与覆盖。

**为什么用自然语言而不是 JSON**：模型对自然语言约束的服从度高于嵌套结构，
且用户能在应用面板里直接读懂、直接改（沿用 PR-7 的可编辑原则）。

### 5.4 结果与采纳：永不自动改写

沿用 NS-6 / MM-4 的既有原则，并把它上升为平台规则：

```
请求 ──► 流式预览（可停止）──► 结果卡（采用 / 换个说法 / 复制 / 放弃）──► 应用回写
```

- 结果先在 `AssistReview` 里以 Markdown 呈现，**原文一字未动**；
- 「换个说法」= 同一动作重跑一次，不叠加、不拼接；
- 采纳才调 `surface.apply(text, action.mode)`；
- 关闭结果卡等价于放弃，不留残留状态；
- **就地建议（TA-15）是第四种结果呈现形态**，不是新动作：`GhostSuggestion` 复用同一个 `plan()/start()/adopt()`，只是把结果画成光标后的一行灰字（Tab 采纳 / Esc 放弃），预览不进文档、不进撤销栈、不落盘。

采纳记录（只记元数据，不记原文）：

```json
{"ts": "2026-11-09T10:20:31", "app": "notes", "surface": "notes.body",
 "action": "polish", "chars_in": 812, "chars_out": 790,
 "ms": 1840, "adopted": true, "mode": "replace"}
```

写入 `data/text_ai_log.json`，环形保留最近 500 条；**放弃也记一条 `adopted=false`**（`TextAssistant.dismiss()`），否则采纳率没有分母。用途只有一个：回答「哪个动作
值得继续打磨」，不做用户画像、不上传。

设置页的 `AssistStatsCard`（TA-16 / P3-2）只读渲染 `TextAssistant.stats()` 的返回值：总次数 / 采纳率 / 采纳与放弃 / 按动作条形。条形**同时编码次数与采纳率**——只看采纳率会被「用过 1 次、恰好采纳」的动作误导。日志是唯一真源，UI 不落第二份统计；聚合不读正文、不上传，清空须二次确认并走原子写。

### 5.5 注册与发现

```python
# 应用页面构造时一次，之后不关心
self.ctx.text_ai.attach(NotesSurface(self))
```

- `TextHub` 以 `surface_id` 为键注册，重复注册视为配置错误（自检报出）；
- 宿主壳在焦点变化时问 `TextHub.owner_of(widget)`：这个控件属于哪个 surface，
  只在该控件内弹浮条，**不做全局监听**；
- 页面隐藏 / 应用切走时不注销（surface 仍可被命令面板调用），但浮条只在可见时出现；
- 应用整体卸载时随页面一起释放，`TextHub` 用弱引用持有，避免悬挂。

## 6. 内置动作目录

动作 id 与 `prompts.py` 的 `kind="action"` 条目**一一对应**，缺失即启动自检报错
（呼应 PR-5：不允许存在点了没反应的死动作）。

| id | 文案 | 默认 scope | 默认 mode | 必须改变的 | 必须保留的 |
|---|---|---|---|---|---|
| `format` | 智能排版 | document | replace | 段落结构、标题层级、列表 | 全部信息与措辞 |
| `proofread` | 查错 | document | report | ——（不改正文，只输出错误清单） | 全文逐字不动、撤销栈与磁盘不变 |
| `polish` | 润色 | selection（无选中→整篇） | replace | 用词、语病、口语化 | 原意、信息量、句子顺序与段落结构 |
| `rewrite` | 重写 | selection（无选中→整篇） | replace | 句式、段落与标题结构 | 意图、关键事实、段落数与篇幅量级 |
| `continue` | 续写 | document | append | ——（只新增） | 原文一字不动，承接语气 |
| `summary` | 摘要 | document | insert | 压缩为要点 | 数字、结论、待办 |
| `translate` | 翻译 | selection（无选中→整篇） | replace | 语言 | 专有名词、代码、链接 |

**两个改写类动作与一个诊断类动作必须正交**，差异要写进各自的 system prompt，而不是靠名字暗示：
`polish` 只改「表达」（逐句微调，不动句子顺序与段落结构，**替换写回**）；
`rewrite` 改「结构」（可重排段落与标题，信息量、段落数与篇幅量级不减，**替换写回**）；
`proofread` 只做「读」（通读全文列出拼写 / 语义 / 语法标点 / 格式错误，**零写入**，TA-20）。
v3.55 之前 `polish` 与 `rewrite` 同为 `selection + replace`、只差一句「可否改结构」，
模型面对短输入输出几乎一样。v3.58 起取文统一按 TA-5 / TA-21：**有选中只改选中，
无选中取整篇**（结果卡标题标明「整篇」、预览后采纳、回写保留撤销栈），
两个改写类一律禁止把多段压成一句 / 一行（TA-19）。v3.56 引入的 `fallback_scope`
已在 v3.58 移除——「有的动作有无选中兜底、有的没有」是用户看不出来的差异。
v3.57 起 `proofread` 的文案由「纠错」改名「查错」（「纠错」暗示修改行为）并固定 `document + report`：
审查对象是整份文档、不受选区影响，结果是一份 Markdown 错误清单，
结果卡按钮为「复制清单」，`adopt()` 显式拒绝写回。

动作 id 一律沿用应用里**已经发布过的写法**（`summary` 而不是 `summarize`）：提示词的用户
差异按 id 存储，改 id 会让用户已经改过的提示词变成取不到的孤儿（PR-3）。

`translate` 的目标语言来自应用设置（`text_ai.targetLang`，默认「跟随原文」→ 中英互译），
不在动作里写死。

## 7. 交互形态：三档，按成本递进

| 档 | 形态 | 触发 | 适用 | 阶段 |
|---|---|---|---|---|
| A | **选中浮条** `AssistBar` | 选中非空文本后出现在选区下方 | 润色 / 智能排版 / 摘要 / 续写（超过 4 个进「更多」） | ✅ P1 |
| B | **命令面板** `AssistPalette` | `Ctrl+Shift+J`，无选区也能开 | 全部可用动作、中文名 / id / 别名搜索、显示取文状态、跨 surface 切换 | ✅ P2 |
| C | **就地建议** `GhostSuggestion` | `Ctrl+Shift+G` 显式请求，光标行尾画一行灰字（首行预览 + 「Tab 采纳 · Esc 放弃」），Tab 采纳完整结果 / Esc 放弃 | 正在写作、不想切走视线的连续输入 | ✅ P3-1 |

规则：

- 浮条只在**可编辑且已注册**的控件内出现；只读 surface 只提供命令面板入口；
- 浮条不抢焦点（`Qt.NoFocus`），Esc 关闭，方向键可在动作间移动；
- 命令面板列出**当前 surface 经 TA-13 过滤后的全部动作**（不另起一套全局动作），每项两行显示作用范围与 `hint`，回车执行；
- 结果卡默认停靠在内容区右侧（不遮挡原文），窄窗时改为底部抽屉；
- 全部入口共用 `TextAssistant.plan()` + `start()` 与 `actions_for()` 一处动作真源，不存在「浮条走一套、面板走另一套」；
- 就地建议**显式触发**（不监听停笔）、只在声明了 `ghost_action` 的可写文本面响应，出现期间不抢焦点、不动光标，与其余三个入口互斥。

**为什么不做全局划词监听**：那会把「在别处复制的密码」也送进模型，隐私边界不可控。
第一版只服务本进程内、用户明确在编辑的文本。

## 8. 与现有体系的对齐

| 现有资产 | 处理 | 原因 |
|---|---|---|
| `AIGateway` | **不改** | 它的边界（消息进 / 事件出）正好是 L1 该有的样子 |
| `PromptStore` / `prompts.py` | **不改归属**，只按 id 取用 | 提示词属于应用（PR-7），助手不建中央提示词库 |
| `uikit.AIPanel` | 保留，作为 `AssistReview` 的一种实现 | 已有流式、停止、采用、无模型引导，不重复造 |
| `AppContext` | 增一个字段 `text_ai: TextHub` | 与应用拿 `ai` / `prompts` 同构，不破坏现有签名 |
| `Manifest` | **不改** | surface 是运行期对象，不是元信息 |
| 导航 / 注册表 | **不改** | 新增应用仍只需一个目录 |
| 内核不 import `app.ui` | **保持** | 浮条与面板在 ui 层，内核只出契约 |

`uikit.AIPanel` 需要 `AppContext` 才能构造，这会让「平台壳」反过来依赖应用上下文。
处理办法：新增 `ui/assist.py` 里的 `AssistReview`（不依赖 `AppContext`，只依赖
`AIGateway` + 一个 `apply` 回调）。P1 迁完 notes / memo / 模板后 `AIPanel` 已零调用方，
P2 连同类定义、`add_ai_panel` 便捷方法与三条孤立 QSS 一并移除（187 行），
避免新应用照着旧路径再写一遍。

## 9. 接入一个应用：前后对照

**现在（笔记，约 60 行，每个应用复制一遍）：**

```python
ai_menu = QMenu(self.ai_btn)
ai_menu.addAction("智能排版", lambda: self.run_ai("format"))
ai_menu.addAction("润色这段", lambda: self.run_ai("polish"))
ai_menu.addAction("生成摘要", lambda: self.run_ai("summary"))
ai_menu.addAction("接着写下去", lambda: self.run_ai("continue"))

def run_ai(self, kind):
    body = self.editor.toPlainText().strip()
    if not body: ...
    item = self.ctx.prompts.get(kind) or {}
    p = self.ctx.prompts.prompt(kind, body)
    self.ai.set_actions(apply_text=..., second_text=...)
    self.ai.title.setText(...)
    self.ai.run(p["system"], p["user"])

def _insert_ai(self, text): ...   # 10 行
def _replace_ai(self, text): ...  # 6 行
```

**之后（约 20 行，一次声明，四个入口自动可用）：**

```python
class NotesSurface(TextSurface):
    app_id = "notes"
    surface_id = "notes.body"
    label = "笔记正文"

    def __init__(self, page):
        self.page = page

    def text(self):     return self.page.editor.toPlainText()
    def selection(self): return self.page.editor.textCursor().selectedText().replace("\u2029", "\n")
    def block(self):    return self.page.editor.textCursor().block().text()

    def constraints(self):
        return {"format": "Markdown，保留标题层级与列表",
                "must_keep": ["图片引用", "代码块"], "must_avoid": ["解释性前言"]}

    def apply(self, text, mode):
        return self.page.write_from_ai(text, mode)   # 页面只保留这一个写入函数

# 构造时
self.ctx.text_ai.attach(NotesSurface(self))
```

页面不再有 `run_ai`、不再建 `QMenu`、不再拼接提示词、不再决定按钮文案。
`write_from_ai` 仍然归应用——**写入是领域操作**，平台不该知道「笔记要不要 `_flush()`」。

## 10. 迁移清单

| 对象 | 动作 | 验收 |
|---|---|---|
| `core/text_ai.py` | 新增：TextAction / TextSurface / TextHub / TextAssistant / constraints | 单元自检可独立跑，不依赖 UI |
| `ui/assist.py` | 新增：AssistBar / AssistPalette / AssistReview | 三档入口共用 `run()` |
| `notes` | 删 `run_ai` / `_insert_ai` / `_replace_ai` / `ai_menu`，加 `NotesSurface` | 行为不变，动作从 4 个增至 6 个 |
| `memo` | 同上，删自己那套 | 行为不变 |
| `chat` | **P3 评估**：输入框是否注册（提问润色）与答案区只读 surface | 只读 surface 只出「复制/重写后复制」 |
| `_template` / `scaffold_app.py` | 生成 surface 骨架 + 一个 `summary` 示例动作 | 新应用自带 AI，不用写一行请求代码 |
| `tests/check_apps.py` | 增：action↔prompt 一一对应、surface_id 唯一、只读 surface 动作降级、apply 失败有兜底 | 自检项数增加并全绿 |

## 11. 分阶段路线

| 阶段 | 内容 | 可验收的产出 | 不改什么 |
|---|---|---|---|
| **P0** | 契约与内核（`core/text_ai.py`）+ 自检 + 本文档并入 PRD | ✅ 已完成：自检 41→47，`notes` 仍走旧路径 | 不动 UI、不动应用 |
| **P1** | 宿主壳（浮条 / 动作菜单 / 结果卡）+ `notes`、`memo`、脚手架模板迁移 | ✅ 已完成：自检 47→53，两个应用零重复代码 | 未做命令面板与问答接入 |
| **P2** | 命令面板（可搜索 / 无选区入口）、`rewrite` / `translate` 补到内置应用、`AIPanel` 移除、`chat` 评估移到 P3 | ✅ 已完成：自检 53→57，notes / memo 各六动作 | 不动提示词归属 |
| **P3-1** | 就地 ghost text（`Ctrl+Shift+G` / Tab / Esc）、`MediaTextEdit.set_ghost()`、`TextAssistant.dismiss()` | ✅ 已完成：自检 57→63，notes 声明 `continue` | 不动提示词归属、不新增动作 |
| **P3-2** | 采纳率面板（内核 `stats()` + 设置页只读统计卡）、用户自建动作、`chat` 只读 surface | ✅ 全部落地：v3.53（63→68）、v3.54（68→74，TA-17）、v3.55 只读答案（74→80，TA-18） | 不动问答模板、不放加工入口 |
| **P3-3** | 修「重写只输出一行」、拉开润色 / 重写 / 纠错三者边界、新增 `proofread` | ✅ v3.56：自检 80→86，`fallback_scope` 由动作显式声明 | 不动 TA-5 的默认降级、不给只读答案区加纠错 |
| **P3-4** | 「纠错」改名「查错」并重定义为诊断型动作：新增 `report` 结果形态、`proofread` 固定整篇并只输出错误清单、三动作边界与提示词同步 | ✅ v3.57：自检 86→92，`ACTION_MODES` 新增 `report`，`adopt()` 拦截报告写回 | 不改正文、不动另两个改写动作、不改动作 id |
| **P3-5** | **取文默认反转**：「无选中 → 光标段落」改为「无选中 → 整篇」，段落降级改为动作显式声明，移除 `fallback_scope`，翻译一并纳入 | ✅ v3.58：自检 92→98，`resolve_body` 无选中取整篇 | 不动 `apply` 的范围分支、不给只读答案区加整篇写回 |

每阶段结束跑 `tests/check_apps.py` 并单独提交（项目约定：一个阶段一个 commit）。

## 12. PRD §19 落点（已并入 v3.49）

> 以下内容已并入 `docs/PRD-uTopilot.md` §19，并同步四处版本号（PRD 头、根 `README.md` 两处、
> `docs/README.md`、`impl/python-qt/README.md`）。此处保留为设计说明，规则以 PRD 为准。

### §19 AI 文字助手（AI-TEXT）

平台级能力：对**当前正在编辑的文本**提供格式化 / 润色 / 重写 / 续写 / 摘要 / 翻译，
所有应用共享同一条执行链与同一套交互。能力归平台，上下文归应用。

| 编号 | 规则 | 可验收的判据 |
|---|---|---|
| TA-1 | **AI 文字助手是内核能力**，入口 `core/text_ai.py::TextAssistant`，宿主与其他应用不得自行拼装文本类请求 | 全仓库 `ai.run(` 的调用点只剩文字助手与问答两条 |
| TA-2 | **应用以 `TextSurface` 声明文本上下文**：`text/selection/block/constraints/apply` 五项，不含 UI | 应用代码中不再出现 `QMenu` 动作菜单与提示词拼接 |
| TA-3 | **动作是数据**（`TextAction`），可被浮条、命令面板、快捷键共用；同一动作在任何入口行为一致 | 同一 action 在三种入口取到的文本范围、回写模式完全相同 |
| TA-4 | **动作与提示词一一对应**：`TextAction.id` 必须在该应用 `prompts.py` 存在同名 `kind="action"` 条目 | 缺失时启动自检报错，不出现「点了没反应的死按钮」 |
| TA-5 | **取文范围只有两种默认**：有选中只取选中（**禁止把整篇当作选区**）；无选中取整篇（TA-21）；`scope=paragraph` 须动作显式声明；全文为空则拒绝并提示 | 未选中时点「润色」，正文其余部分不变 |
| TA-6 | **内容要求由应用声明**（语气/篇幅/语言/格式/必须保留/禁止出现），助手渲染进 system 末尾 | 待办条目经「润色」后仍是一行一条，不被写成散文 |
| TA-7 | **永不自动改写**：结果先呈现，用户采纳才回写；关闭结果卡不留残留 | 任何动作执行后，未点「采用」时正文与执行前逐字相同 |
| TA-8 | **只读文本可接入**：`readonly=True` 时动作自动降级为「复制结果」，不提供回写 | 问答答案区可用「重写」，但按钮为「复制」 |
| TA-9 | **准入判据**：仅用户创作且可修改的文本注册 surface；配置项、搜索框、状态栏不注册 | 设置页与搜索框不出现浮条 |
| TA-10 | **不做全局监听**：只服务本进程内已注册的 surface，不监听系统剪贴板与其他应用 | 在外部应用选中文本时，本软件不弹任何入口 |
| TA-11 | **采纳可度量**：记录 app/action/长度/耗时/adopted 到 `data/text_ai_log.json`，环形 500 条，不记原文 | 文件存在且无正文内容 |
| TA-12 | **失败有落点**：`apply` 返回 False 时结果转入剪贴板并提示原文已变化，不静默丢弃 | 删除条目后采纳旧结果，剪贴板拿到全文 |
| TA-13 | **可用动作在入口侧过滤**：浮条 / 菜单 / 面板只列「声明 ∩ 真有提示词」 | 只有 4 条提示词的应用不出现第 5、6 个死按钮 |
| TA-14 | **命令面板补无选区入口**：打开前判定 surface；关闭只归还焦点、不动光标；列表高度随可见条目联动 | 焦点在别处且无选中时仍能排版；关面板后选区不丢 |
| TA-15 | **就地建议是呈现形态，不是新能力**：复用 `ghost_action` 与既有执行链；预览只在 `paintEvent` 画一行灰字，不进正文 / 撤销栈 / 落盘；Tab 采纳、Esc 放弃并记账；请求期间正文变化照 TA-12 拒绝 | 出现建议后正文与磁盘逐字不变；Esc 后无残留；Tab 后按 append 追加 |
| TA-18 | **只读答案区真正接入**：`ChatAnswerSurface` 取渲染后的 Markdown、选中哪轮加工哪轮、`apply()` 恒为 False；动作自动降级 `clipboard`、不弹浮条；答案动作提示词不进模板下拉；复制与关卡都记账 | 执行「重写」后按钮为「复制结果」，答案与会话逐字不变 |
| TA-17 | **用户自建动作与出厂动作同源**：组件应用面板新增动作（名称 / scope / mode / 提示词），存本应用 `prompts.json` 的 `custom` 段；内核校验并解析成 `TextAction` 并入 `actions_for()`，四个入口共用；非法条目跳过而不是死按钮；日志带 `action_label`、不带正文 | 新建后菜单 / 浮条「更多」/ 命令面板同时出现，删除后同时消失；跨应用不可见 |
| TA-20 | **查错是诊断型动作，不是改写**（文案不叫「纠错」：纠错暗示修改行为）：`proofread` 固定 `document + report`，输出 Markdown 错误清单（拼写 / 语义 / 语法标点 / 格式，逐条给位置、原文、问题与建议；无错写「未发现错误」）；`report` 永不写回，按钮「复制清单」，复制即采纳并记账；自建动作也可声明 `report` | 执行「查错」后正文、撤销栈、磁盘逐字不变；清单可复制；日志 `mode=report` |
| TA-21 | **无选中即整篇**：用户什么都没选 = 处理整篇，不是处理光标所在那一行；`fallback_scope` 已移除 |
| TA-16 | **采纳率可见且只读**：聚合在内核 `TextAssistant.stats()`，日志是唯一真源；放弃计入分母；设置页只放度量，不注册 surface、不放加工入口；日志缺失 / 畸形按空表；清空须二次确认并原子写 | 统计卡数字与日志逐条对得上；清空后归零；设置页不出现浮条或 ✨ 按钮 |

### 同期需回看的结构性章节

- §2.3 目录树（新增 `core/text_ai.py`、`ui/assist.py`、`ui/assist_stats.py`、`ui/chat_surface.py`，`widgets.py` 的 ghost 预览）
- §4.3 主窗口快捷键（`Ctrl+Shift+J` / `Ctrl+Shift+G` / `Tab` / `Esc`）
- §2.4 数据目录（新增 `data/text_ai_log.json`）
- §2.4 / §14.4 数据契约（DT-12 日志、DT-13 只读统计、DT-14 用户自建动作、DT-15 问答答案动作）
- §18.6 / PR-5（出厂动作仍不可增删；用户自建动作可增删，须带 scope/mode，`report` 亦为合法 mode）
- §16 验收清单（TA-1~TA-21）

## 13. 不做什么

| 不做 | 原因 |
|---|---|
| 全局划词 / 剪贴板监听 | 隐私边界不可控，会把无关内容送进模型 |
| 自动改写正文 | 已有 NS-6 / MM-4 原则；AI 的建议不是用户的决定 |
| 停笔就自动发请求 | 反复产生费用与打扰，且用户没表达意图（TA-15） |
| 中央提示词库 | 违反 PR-7：提示词是应用资产，不是平台配置 |
| 把所有 `QLineEdit` 都接上 | 配置项与搜索框不是创作对象，弹浮条是噪音 |
| 无预览 / 不可撤销的整篇重写 | 长文本成本高、可控性差；v3.56 起「重写」允许无选中时取全文，但必须标明范围、预览后采纳、走 `QTextCursor` 保留撤销栈；v3.57 起「查错」虽固定取全文，但只输出报告、根本不写回 |
| 统计里展示正文 / 上传行为数据 | 日志本就不记原文，做用户画像会越过隐私边界（TA-10 / TA-16） |

## 14. 验收清单

- [ ] 笔记正文选中一段 → 浮条出现 → 润色 → 结果卡显示 → 采用 → 只有选区被替换
- [ ] 未选中任何文本 → 润色作用于**整篇**（`chars_in` 等于全文长度），结果卡标题显示「整篇」；选中一段 → 其余正文逐字不变（TA-5 / TA-21）
- [ ] 查询「查错」「润色」「重写」：前者输出错误清单且零写入，中者只改表达并替换选区，后者可改结构并替换；两个改写类都不把多段压成一句
- [ ] 多段笔记未选中执行「重写 / 润色 / 翻译」→ 都取全文、结果卡标题显示「整篇」、采纳后 `Ctrl+Z` 能撤回
- [ ] 「查错」通读整篇输出 Markdown 清单（拼写 / 语义 / 标点 / 格式，逐条给位置、原文与建议）；无错误明确写「未发现错误」；结果卡按钮为「复制清单」，正文逐字不变（TA-20）
- [ ] 三处入口（浮条「更多」/ ✨ 菜单 / 命令面板）都能搜到「查错」，搜「拼写」「语义」「错别字」也能命中
- [ ] 删除正在编辑的笔记后点「采用」→ 结果进剪贴板 + 明确提示，不丢内容
- [x] 问答答案区（只读）可执行「重写」，按钮为「复制结果」，结果不改动答案（v3.55 / TA-18）
- [ ] 设置页、搜索框、状态栏不出现任何浮条入口
- [ ] 无 API Key 时，动作入口仍可点，点击后给「去配置模型」的落点（沿用 AI_ACTIONS）
- [ ] 新增一个应用：只写 `TextSurface` + `prompts.py`，不写任何 `ai.run`，七个动作可用
- [ ] `data/text_ai_log.json` 存在且不含任何原文片段
- [ ] 笔记行尾 `Ctrl+Shift+G` 出现灰字建议时，`toPlainText()` / 撤销栈 / 磁盘文件都与请求前逐字相同（TA-15）
- [ ] `Tab` 按 `continue` 的 append 语义追加完整结果；`Esc` / 继续输入 / 点别处放弃后无残留灰字且记 `adopted=false`
- [ ] 备忘录按 `Ctrl+Shift+G` 不发请求；请求期间继续输入后按 `Tab` 拒绝写回（TA-12 / TA-15）
- [ ] 设置页统计卡数字与日志逐条对得上、放弃计入分母；清空有二次确认；统计卡里不出现正文与加工入口（TA-16）
- [ ] `tests/check_apps.py` 全绿，新增 TA 相关断言
