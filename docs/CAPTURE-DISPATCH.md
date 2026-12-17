# 统一输入分流（Capture Dispatch）设计

> 状态：**已落地（v4.2 / 2026-12-15）**，设计 v2.0。
> v2.0 变更：入口收敛为**唯一 Dock**（主窗首页纯问答）；决策升级为 `actions[]`（1~2 个，支持 answer+保存）；低置信 / 混合 / 回退走「先答 + 答案下方一键存」；分类附带最近笔记/备忘标题做上下文。
> 落地顺序：先回写 [`PRD-uTopilot.md`](PRD-uTopilot.md) 的 §20 与 §3.4 / §3.8 / §4.1 / §14.5 / §16.12 / §18.3 / §18.4，再实现（仓库约定：实现与 PRD 冲突时先改 PRD）。
> 关联：PRD §3.4（W2 快速条）、§3.8（快速条 → 会话窗交接）、§4.1（入口矩阵）、§14.5（分流日志）、§18.3 / §18.4（笔记 / 备忘录）、§19（AI 文字助手）。

## 1. 问题

产品现在有 4 个提问入口和 2 个直接写入入口，**"这次输入该去哪"始终由用户自己判断**：

| 入口 | 今天的落点 |
|---|---|
| 快速条 `Alt+Space` / 悬浮球 / 托盘 | 只能当问题，Enter 转会话窗 |
| 划词 `Alt+Q` | 只能当问题（预填） |
| 主窗首页输入框 | 只能当问题 |
| 会话窗 / 对话追问条 | 只能当问题（追问） |
| 笔记「＋ 新建」 | 只能写笔记，正文要用户自己组织 |
| 备忘录快速新增 | 只能写备忘，无 AI |

结果是：想记一句话，要先进笔记应用；想加待办，要先进备忘录；想问一句，才按 `Alt+Space`。**入口数量不是问题，问题是每个入口都已经预设了去向。**

另一条路线已经验证过不可取：让 AI 对每次输入产出完整的结构化计划（xTopilot）。代价是每次输入都要等一次非流式 JSON 生成（90s 超时 × 2 次规划 × 3 模型 × 3 次重试，最坏 18 次 HTTP），澄清只回一段文字，L1/L2 确认要切到"活动"页点批准。**本设计刻意不采用计划驱动**：分类只回答一个三选一问题，不承载对象模型、工作流、权限与审计。

## 2. 目标与非目标

目标：

1. 一个入口接受任意文本，由 AI 判定这次输入是 **问答 / 笔记 / 备忘**。
2. 提问速度不下降：问句不额外发起分类请求。
3. 笔记 / 备忘直接落进现有应用，立即可见、可撤销。
4. 判错可改：撤销即回滚条目并把原文放回输入框。
5. 全链路可离屏自检，不依赖真实网络。

非目标（本期明确不做）：

- 不引入 SQLite 上下文库，不移植主题 / 事件 / 任务 / 提醒 / 工作流引擎。
- 不做"问答答案 → 保存为笔记"的二次落库。
- 不做待确认中心、置信度数值 UI、多轮澄清。
- 不自动改写 / 润色 / 生成标题；标题只从原文抽取。
- 不新增窗口，不改主窗导航结构，不引入第二套输入组件。
- 不做"分类设置"面板（阈值与开关留在代码常量，试用后再决定是否上 UI）。

## 3. 关键决策

| 编号 | 决策 | 理由 |
|---|---|---|
| D1 | **混合时机**：显式前缀 → 问句/请求启发式 → 小模型分类；问句走零延迟直通 | 提问是最高频、最怕慢的动作；笔记/备忘多等 1~2 秒可接受 |
| D2 | 分类集是**闭集** `ask / note / memo`，新增类型必须改契约与验收 | 闭集才能测、才能兜底 |
| D3 | 分类**只决定去向与标题**，不改写正文 | 用户的字是原件；改写会让人不敢用 |
| D4 | 置信度 < 0.60 一律回退 `ask`，**不落库** | 错答可接受，错存污染笔记库不可接受 |
| D5 | 会话态追问**永不分类**，直接续轮 | 追问是上下文的一部分，分类只会误伤 |
| D6 | 落库**只经由应用页面**（`NotesPage.ingest` / `MemoPage.ingest`），平台不直接写应用 JSON | 每个应用只有一个写者，避免 `JsonDoc` 双实例互相覆盖（APP-R4） |
| D7 | 任何分类异常（超时 / 坏 JSON / 无模型）都回退 `ask` | 宁可答错，不可吞掉用户输入 |
| D8 | 决策日志只记指纹与元数据，**不记正文** | 与 §11 隐私约束一致 |

## 4. 用户流程

### 4.1 冷启动输入（唯一 Dock）

```text
Dock 输入 → 规则命中？
              ├─ 是 → 直接得动作（0ms）
              └─ 否 → 问句/请求启发式命中？
                        ├─ 是 → answer（0ms，不联网）
                        └─ 否 → 小模型 actions[]（≤4s，异常回退 answer）
                                  ↓
                    有 answer → 走 request_dispatch（流式会话）
                    纯 note   → NotesPage.ingest → 回执「已存为笔记」
                    纯 memo   → MemoPage.ingest → 回执「已存为备忘」
                    answer+保存 / 低置信 / 回退 → 先回答 + 答案下方「存为笔记 / 备忘」
```

### 4.2 三个分支的落点

| kind | 落点 | 用户看到 |
|---|---|---|
| `ask` | 现状不变：快速条淡出 → 会话窗展开 → 流式回答 | 与今天完全一致 |
| `note` | 笔记应用新增一条（标题取首行，正文是原文），列表选中该条 | 快速条底部回执「已存为笔记《标题》」，6s 自动消失，带「打开 / 撤销」 |
| `memo` | 备忘录新增一条（标题取首行，其余行进正文；必要时切筛选以可见） | 同上，文案「已存为备忘」 |

- **Dock 不因 note/memo 打开主窗**：用户是在"随手记"，不该被拽走。回执里的「打开」才是显式跳转。
- **answer + 保存同时出现**：只回答，保存动作变成答案下方的「存为笔记 / 存为备忘」一键；不自动双写。
- **划词来源只认规则**：显式前缀落库；未命中直接问答，不进入小模型（保住「划词提问」语义）。
- **主窗首页是纯问答**：不参与分流，也不再有只读/回执状态。

### 4.3 回执与撤销

- 回执沿用快速条内联条的位置（`QuickInline` 那条带），内容 = 「已存为笔记《标题》」+ 两个链接按钮「打开」「撤销」，6s 后自动收起；下一次输入立即清掉。
- **撤销** = 删除刚创建的条目 + 刷新列表 + 把原文放回快速条输入框（不自动发送）。回填后下一次 Enter 会带一次性 `force_ask`，跳过规则与分类直接走问答——这就是"改判"。
- 撤销时条目已被用户删掉 → 幂等：提示「这条已经不存在」，不报错。
- **一键存**（answer + 建议）：答案下方「存为笔记 / 存为备忘」保存**原文**，不保存答案、不二次分类；点击后写 `event="correction"` 日志。新一轮输入或回答时收起。
- 主窗首页不再有捕获回执（它是纯问答）。

### 4.4 会话追问

会话窗底部输入条、主窗对话态底部输入条**不做分类**，永远是 `ask` 续轮：它们根本不经过 `submit_input`，因此不存在 `source` 分支被误判的路径。

## 5. 组件与分层

```text
UI 层
  QuickWindow（唯一 Dock） ─ submit_input(snapshot) ─► Controller（编排：分类、策略、回执/建议）
                                                        │
                                                        ├─ dispatch.quick_route(text)        规则/启发式，同步
                                                        ├─ dispatch.Classifier.classify(ctx) 小模型，异步
                                                        │        └─ AIGateway.run_once（唯一 AI 入口，APP-R1）
                                                        ├─ 纯保存 → MainWindow.capture → 页面 ingest
                                                        ├─ 回答   → request_dispatch → W3 / 主窗会话
                                                        ├─ 建议   → SessionWindow.show_suggestions（一键存）
                                                        └─ CaptureLog.append（route / undo / correction）
```

依赖方向：

- `app/core/dispatch.py` 只依赖 `core.ai`、`core.storage`，**不 import ui、不 import apps**。
- 落库在应用页内完成，平台只调用页面暴露的 `ingest`；应用仍然只经自己的 repo 写自己的数据。
- 撤销 / 打开由 Controller 调用 `MainWindow`，不反过来让页面找 Controller（APP-R10）。

### 5.1 新增与修改的接口

| 单元 | 位置 | 接口 | 说明 |
|---|---|---|---|
| `quick_route(text) -> Route \| None` | `app/core/dispatch.py` | 规则 + 启发式，纯函数 | 命中即返回，未命中返回 `None` |
| `Classifier` | `app/core/dispatch.py` | `classify(text, context=())` / `cancel()` / `routed(Route)` 信号 | 一次 `AIGateway.run_once`（温度 0），3s 本地兜底，低置信回退 |
| `Route` | `app/core/dispatch.py` | `kind, confidence, title, body, decision, actions, suggestions` | `actions` 为 1~2 个 `Action`；`suggestions` 为待用户一键存的 kind |
| `CaptureLog` | `app/core/dispatch.py` | `append(**record)` / `entries()` / `limit=200` | 原子写，append-only；`event ∈ route/undo/correction` |
| `NotesPage.ingest(text, title="") -> (id, 标题)` | `app/apps/notes/page.py` | 返回 id 与展示标题 | `_flush()` → `repo.create` → `refresh(select=id, keep=id)` |
| `MemoPage.ingest(text, title="") -> (id, 标题)` | `app/apps/memo/page.py` | 返回 id 与展示标题 | `_flush()` → `repo.create` → `_reveal()` → `refresh(select=id, keep=id)` |
| `NotesPage / MemoPage.reveal(id)` | 同上 | — | 回执「打开」定位并选中 |
| `NotesPage / MemoPage.discard(id)` | 同上 | `bool` | 回执「撤销」删除，幂等、不发二次确认 |
| `MainWindow.capture(kind, text, title="")` | `app/ui/main_window.py` | `(id, title)` | 懒构造页面后调用 ingest；不切页 |
| `MainWindow.open_capture(kind, id)` | `app/ui/main_window.py` | — | `goto` 对应页 + 选中该条 |
| `MainWindow.delete_capture(kind, id)` | `app/ui/main_window.py` | `bool` | 撤销用；不发二次确认（刚创建，可恢复） |
| `Controller._submit_text(...)`（只有 `submit_input` 一个外壳） | `main.py` | `ok / no_model / queue_full / error / routing` | 唯一分流内核：规则 → 启发式 → 分类 → 策略 |
| `Controller.save_suggestion(kind)` / `_context_titles()` | `main.py` | — | 一键存原文并记 correction；最近笔记/备忘标题作上下文 |
| `SessionWindow.show_suggestions(kinds)` / `hide_suggestions()` / `save_requested(str)` | `app/ui/session_window.py` | — | 答案下方的「存为笔记 / 存为备忘」建议条 |
| `QuickWindow` 路由态 | `app/ui/quick_window.py` | `enter_routing()` / `abandon_routing()` / `show_capture_receipt(...)` / `hide_receipt()` | 新增状态 `routing` / `receipt`；回执条两个按钮；撤销回填后置 `_force_text` |

`request_dispatch` 保留为 `ask` 分支的实现，签名不变，**现有调用方与自检不受影响**。

## 6. 分类契约

### 6.1 规则（同步，0 网络）

| 模式 | kind | 说明 |
|---|---|---|
| `^#笔记\s+`、`^/note\s+`、`^笔记[：:，,\s]` | note | 显式笔记 |
| `^(帮我\|给我\|请)?(备忘\|待办\|提醒我\|提醒\|todo)[：:，,\s]` | memo | 显式备忘 |
| `^/memo\s+`、`^- \[ \]` | memo | 显式备忘 / 清单 |
| `^(问一下\|请问\|帮我查\|查一下)[：:，,\s]` | ask | 强制问答 |
| 泛记录 `记一下：` / `先记下来：` / `记录：` | note 或 memo | 剥前缀后按内容判：未来时间 / 截止 / 提醒 / 安排 → memo，否则 note |
| `记到笔记里：` / `记到备忘里：` | note / memo | 用户指定了落点 |

规则命中 `confidence=1.0`，`decision="rule"`。前缀在落库前从正文中剥掉（如 `记一下：xxx` 的正文是 `xxx`）。

> 「记一下」是**泛记录**，不等于「笔记」：`记一下：下周三下午三点对齐规范` 是备忘，
> `记一下：昨天开会决定方案 B` 才是笔记。未来时间信号见 `dispatch.py::_MEMO_CUE_RE`。

### 6.2 问句 / 请求启发式（同步，0 网络）

- 去掉尾部空白后以 `?` 或 `？` 结尾 → `ask`。
- 或以这些词开头 → `ask`：`什么|怎么|怎样|为什么|为何|如何|哪|谁|何时|几时|多少|是否|能不能|可不可以|有没有|请问|帮我|请|解释|说明|总结|翻译|改写|润色|纠错|查|搜索|列出|对比|分析|推荐|看看`。
- `confidence=0.90`，`decision="heuristic"`。

刻意**不**把「写」「生成」「给个」放进启发式：`写下今天的想法` 是笔记，`写一封邮件` 是请求，靠这几个词分不干净，交给小模型。

### 6.3 小模型分类

- 调用：`AIGateway.run_once(messages, app_id="capture", timeout=6, temperature=0)`；本地 `QTimer` 4s 兜底，超时先发 `ask` 回退、再异步停掉请求（回退不被停表阻塞）。
- 取样：长输入取「头 400 + 尾 200」字。只截头部会漏掉末尾指令——用户贴 2000 字材料再写「帮我总结这段」，会把整段判成 note。
- 只发 1 次，**不重试**（延迟优先）。
- 提示词真源：`app/core/dispatch.py::CLASSIFY_SYSTEM`（随代码版本化）。要点：三类定义、已发生 vs 未来的时间辨析、「记下一个问题」仍是 note、拿不准回 answer、8 个示例（含混合意图）；输出 `actions[]`（1~2 个，type 不重复，`body` 必须是原文片段）。

### 6.4 判定顺序与置信度

1. 泛记录前缀（100%，剥前缀后按内容分 note / memo）
2. 固定前缀（100%）
3. 启发式（0.90）
4. 小模型（原样）
5. 解析失败 / 超时 / 无模型 → `ask`，`confidence=0`，`decision="fallback"`

`note` / `memo` 要求 `confidence ≥ 0.60`；不足按 `ask` 处理。`ask` 不受置信度影响（答错的代价最小）。

`decision` 取值：`rule`（规则 / 划词直答）/ `heuristic`（问句启发式）/ `llm`（小模型）/ `fallback`（失败回退）/ `forced`（撤销后按 Enter 改判）/ `user`（一键存）。

执行策略（Controller 层）：

- **有 answer**：先回答；保存动作不自动写，变成答案下方的一键存。
- **纯保存**：`confidence ≥ 0.60` 且 `body` 是原文连续片段 → 自动落库 + 回执；否则降级为回答 + 一键存。
- **超时 / 无模型 / 解析失败**：回答 + 「存为笔记 / 存为备忘」，任何情况下不丢捕获。
- 一次输入最多 2 个动作，不做第二次分类。

划词来源**不走第 4 步**：规则没命中就直接 `ask`，避免「划词提问」被小模型改判成笔记。

### 6.5 解析校验

- 去代码围栏 → `json.loads` → 必须是对象。
- `actions` 1~2 个、`type` 在闭集内且不重复；`confidence` 转 float 并夹到 `[0,1]`；`title` 转 str、去换行、截 40；`body` 必须是原文连续片段（空=整段）；`reason` 只作自检，不参与判定、不落盘。
- 任一不满足即视为非法，走 6.4 第 4 条。

## 7. 落库规则

### 7.1 笔记

- `body` = 原文（规则前缀已剥掉）；**不删首行、不改写**。
- `title` = 首行去 `#`/`-`/空白后截 40 字；模型给了合法 `title` 则优先用模型的。
- `tags` = `[]`；`pinned=false`；id / 时间戳由 `NoteRepo.create` 生成。
- 标题只是列表标签，正文永远是原文；打开后看到的是完整内容（首行可能同时出现在标题与正文里，这是有意的，避免为了"好看"删用户的话）。

### 7.2 备忘

- `title` = 首行截 40 字。
- `body` = 首行之后的其余内容（原文，去掉开头一个空行）；单行输入且标题与首行一致时 `body=""`，与 MM-5 快速新增一致。
- **不丢字**：标题是首行前缀（截断 / 分类给短标题）时，只把首行余下部分放进正文；标题不是首行前缀时正文保留整段原文；`title + body` 必须还原原文。
- `priority="normal"`，`done=false`；若当前筛选看不到它，由 `_reveal` 切到「未完成」。

### 7.3 可见性

- 落库后必须 `refresh(select=id, keep=id)`：搜索态下新条目豁免检索词（NS-13 / MM-10），否则"存了却看不见"。
- 不切换主窗页面（由回执的「打开」显式触发）。

## 8. 快速条状态机

```text
hidden ──open_with──► shown ──submit──► routing
                        ▲                 ├─ ask ──► dispatching ──► hidden（现状）
                        │                 ├─ note/memo ──► receipt ──6s/下一次输入──► hidden
                        └── error/rollback ┘                 └─「撤销」──► shown（原文回填）
```

- `routing` 期间：输入框只读、发送键禁用、占位文案「正在判断去向…」；`focusOut` 不自动隐藏（现有 `_maybe_autohide` 只对 `shown` 生效，需把 `routing` 一并排除）。
- `receipt` 期间：输入框清空可用；按 Enter 直接开始下一次输入（清回执）。
- 回执不进入 `streaming` 状态，不干扰会话窗。

## 9. 决策日志

- 位置：`data/dispatch.json`，`JsonDoc` 原子写，append-only，超过 200 条裁掉最旧的。
- 记录：`ts`、`source`（quick / selection）、`kind`、`confidence`、`decision`、`latency_ms`、`text_sha1_12`、`event`（route / undo / correction）；**每次冷启动分流都写一条**（含 `ask` / `fallback`），不只记录落库路径。
- **不记正文、不记标题**；`text_sha1_12` 只用于同一输入的重复率统计。
- 用途：试用期回看误判比例、调整阈值；不是审计流水（对象审计仍归各应用）。

## 10. 延迟预算

| 路径 | 目标 | 硬约束 |
|---|---|---|
| 规则 / 启发式 | < 5 ms | 不发网络 |
| 小模型分类 | P50 ≤ 1.2 s | 3 s 兜底，超时立即转问答 |
| 笔记/备忘落库 | < 50 ms（页面已构造） | 首次懒构造页面 ≤ 200 ms |
| 提问首字 | 与今天相同 | 问句路径零新增请求 |

关键取舍：**提问的"秒转会话"优先于分流的确定性**。宁可把一句像笔记的话先当问题回答，也不让每次提问多等 1 秒。

## 11. 错误处理矩阵

| 场景 | 行为 |
|---|---|
| 无可用模型 / 无密钥 | 回退 `ask` + 一键存；走现有 `no_model` 内联提示；不落库 |
| 分类超时（>4s） | 回退 `ask` + 一键存，日志记 `fallback` |
| JSON 非法 / 字段非法 | 回退 `ask` + 一键存，日志记 `fallback` |
| 页面构造失败 | `registry` 已有 `FailurePage`；`capture` 返回失败 → 快速条回滚原文 + 内联「保存失败」 |
| 应用 JSON 写盘失败 | `JsonDoc` 已有 `.corrupt` 备份与错误上抛；回滚原文并提示 |
| 撤销重复 | 幂等返回「这条已经不存在」 |
| 快速条在分类中被 Esc | 取消分类任务、保留原文、回到 `shown` |
| 一键存时条目已存在 | 仍按用户点击新建一条，写 correction；不做语义去重 |

## 12. 改动清单（预估）

| 文件 | 改动 | 预估行数 |
|---|---|---|
| `impl/python-qt/app/core/dispatch.py` | 新增：规则、启发式、Classifier、Route、CaptureLog | ~260 |
| `impl/python-qt/app/core/textutil.py` | 新增：`derive_title`（分流与两个页面共用） | ~25 |
| `impl/python-qt/app/ui/quick_window.py` | `routing` 态、回执条、两个按钮、取消 | ~80 |
| `impl/python-qt/main.py` | `submit_input` 编排、回执/撤销/打开、日志 | ~70 |
| `impl/python-qt/app/ui/main_window.py` | `capture / open_capture / delete_capture`，`show_main(select=…)` | ~35 |
| `impl/python-qt/app/apps/notes/page.py` | `ingest` | ~25 |
| `impl/python-qt/app/apps/memo/page.py` | `ingest` | ~25 |
| `impl/python-qt/tests/check_apps.py` | 新增第 [31] 组断言（含双入口 / 并发作废 / 同步回执） | ~300 |
| `docs/PRD-uTopilot.md`、`docs/README.md`、本文件 | 契约与索引 | — |

合计约 **1000 行**（含自检约 430 行）。不改 `core/ai.py`、`core/plugin.py`、`registry`、笔记/备忘数据模型。

## 13. 验收（CD-1 ~ CD-15）

| 编号 | 验收 | 可测方式 |
|---|---|---|
| CD-1 | 只有 Dock 分流；主窗首页纯问答 | 控制器用例只走 `submit_input`；首页 `ask_from_home_now` 不分类 |
| CD-2 | 闭集之外的 kind 视为非法、回退 | `test_dispatch_parse_contract`（`kind="other"`） |
| CD-3 | 规则前缀 0 网络、正文剥前缀 | `test_dispatch_rules` |
| CD-4 | 问句直达、不发起分类请求 | `test_dispatch_rules` + 接线用例断言假网关 0 调用 |
| CD-5 | 分类只发一次 / 4s 超时回退 | `test_dispatch_classifier` |
| CD-6 | 置信 < 0.60 不落库、回退 ask | 同上（0.3 → ask） |
| CD-7 | 正文逐字保留（除规则前缀） | `test_dispatch_ingest_notes` / `test_dispatch_ingest_memo` |
| CD-8 | 落库可见 / 搜索态豁免 / 筛选切换 | 两个 ingest 用例断言列表与筛选 |
| CD-9 | 回执出现、文案正确 | `test_dispatch_receipt_and_routing` |
| CD-10 | 撤销删除 + 原文回填 + undo 日志 | 同上 + `test_dispatch_controller_wiring` |
| CD-11 | 会话追问不进入分流（结构约束：只有 `submit_input` 会分类，追问走 `chat.ask`） | 问句路径断言 0 分类；追问路径无分流调用点 |
| CD-12 | 坏 JSON / 失败 / 超时回退、原文不丢 | `test_dispatch_classifier` + 回执回填 |
| CD-13 | 日志不含正文与标题 | `test_dispatch_log_no_body` |
| CD-14 | 既有 143 条断言不回退；新增第 [31] 组 11 条（合计 154 条） | `tests/check_apps.py` 全量 |
| CD-15 | 低置信 / 混合 / 回退都留一键存；保存原文并记 correction | `test_dispatch_policy_fallback` + `test_dispatch_suggestions` |

## 14. 风险与对策

| 风险 | 后果 | 对策 |
|---|---|---|
| 误判把问题存成笔记 | 用户找不到答案 | 回执可见 + 一键撤销并回填原文；日志统计误判率 |
| 分类拉高提问延迟 | 违背"秒转会话" | 问句启发式零延迟直通；4s 硬超时；不重试 |
| 分类消耗额外 token | 成本上升 | 一次 ≤600 字输入、只要求一个短 JSON；只在非问句时发生 |
| 应用页面懒加载导致首写慢 | 首次几百毫秒卡顿 | ingest 前 `_ensure_page`（已有），不阻塞 UI 线程的业务逻辑 |
| 应用 JSON 双写覆盖 | 丢数据 | D6：只经页面 ingest，单写者 |
| 与 PRD 既有条款冲突（W2"只收问题"） | 规格失真 | 落地第一步回写 PRD（§3.4 / §3.8 / §4.1 / §18.3 / §18.4 / 新 §20） |
| 模型换了之后判定漂移 | 误判率变化 | 契约固定 JSON 形状；阈值常量可调；日志可回看 |

## 15. PRD 回写清单（实现前完成）

1. **§3.4 W2 快速条**：语义从"只收问题"改为"统一输入口"；新增 `routing` 态、回执条、撤销；明确"不显示答案"仍成立（W2-R14 不变）。
2. **§3.8 交接流程**：新增 note / memo 分支（不转会话窗），回执与撤销的时序。
3. **§4.1 入口矩阵**：主窗首页也走分流；会话追问不分类。
4. **§18.3 / §18.4**：笔记 / 备忘录新增"宿主可调用 `ingest`"的条目，明确可见性与搜索豁免。
5. **新增 §20 统一输入分流**：CD-1 ~ CD-14 原文入册，验收清单 §16 增补。
6. **§12 设置项**：写明本期**不加**分类开关（明确"不做"，避免以后被当成遗漏）。

## 16. 后续候选（本期不做）

- 低置信时在答案下方给「存为笔记 / 存为备忘」按钮（二次落库）。
- 多行备忘拆成多条待办。
- 分类阈值与开关进入设置页。
- 若跨应用记忆成为真需求，再评估从 xTopilot 移植 SQLite 上下文内核（来源链 / 权限 / 审计），而不是反过来重做产品层。