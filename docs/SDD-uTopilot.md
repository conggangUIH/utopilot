# uTopilot 软件设计文档（SDD）

> ⚠️ **本文档已归档**：产品需求以 [`PRD-uTopilot.md`](PRD-uTopilot.md) v3.0 为准。
> 保留本文用于追溯初版设计意图（Electron 时代）。文中 Electron 技术选型、四模板、原生边框窗口等描述均已失效；**v3.65 起 Electron 源码与归档目录已从仓库移除，本文件仅作历史材料，不作为实现依据**（PRD §2.1 IM-1）。
>
> 版本：v1.0 ｜ 日期：2026-10-27 ｜ 阶段：P1（第一期）
> uTopilot —— 桌面 AI 智能助手。Logo 主视觉为字母 **U**，寓意 *Your Ultimate Copilot*。

---

## 1. 产品概述

### 1.1 定位
一款运行于 Windows 桌面端的 AI 助手应用，以**最低摩擦**的方式让用户随时向主流大模型提问：悬浮球/托盘/全局热键三种入口，支持快速问答与划词解答，答案结构化呈现，并具备完整的问答记录、收藏与多领域提示词模板管理能力。

### 1.2 第一期目标
- 3 秒内完成"呼出 → 提问 → 首字返回"链路。
- 划词解答一键完成：选中文本 → 热键 → 自动检索 → 结构化答案。
- 问答可追溯（历史）、可沉淀（收藏）、可定制（提示词模板、模型配置）。

### 1.3 非目标（P1 明确不做）
- 多轮 Agent / 工具调用 / RAG 私有知识库。
- macOS / Linux 适配（P2 考虑）。
- 移动端、团队协作、云端账号同步（P2+）。

---

## 2. 总体架构

### 2.1 技术选型（建议）

| 层 | 技术 | 理由 |
|---|---|---|
| 桌面壳 | **Electron + Vue 3 + TypeScript**（备选：Tauri，体积更小） | 生态成熟，全局热键/托盘/剪贴板能力完善；UI 用 Web 技术实现"现代化 web 风格" |
| 渲染 UI | Vue 3 + Pinia + Naive UI / Element Plus | 左右布局主窗口 |
| 主进程服务 | Node.js 主进程内嵌本地服务层 | 全局热键、剪贴板、托盘、悬浮球窗口管理 |
| 本地存储 | SQLite（better-sqlite3）+ JSON 配置 | 问答记录、收藏、模板；配置轻量 |
| LLM 接入 | 统一 Provider 抽象（OpenAI 兼容协议为主） | 兼容 OpenAI / DeepSeek / 通义 / 智谱 / Ollama / vLLM 等 |
| 模型探测 | `GET /models` + `GET /capabilities` 探测链 | 自动发现模型列表与能力 |

### 2.2 进程与模块结构

```
uTopilot/
├── main/                      # Electron 主进程
│   ├── tray.ts                # 系统托盘
│   ├── hotkey.ts              # 全局热键注册（可配置）
│   ├── floatingBall.ts        # 悬浮球（置顶无边框小窗，可拖拽）
│   ├── quickPanel.ts          # 快速解答输入条窗口（极简）
│   ├── clipboard.ts           # 划词：剪贴板捕获 + 恢复
│   └── ipc.ts                 # IPC 桥
├── renderer/                  # 渲染进程
│   ├── views/
│   │   ├── Chat/              # a. 问答列表 + 问答详情
│   │   ├── Favorites/         # b. 收藏夹 + 文档详情
│   │   └── Settings/          # c. 分组设置
│   ├── components/            # 答案结构化渲染、Markdown/表格渲染、累积检索条
│   └── store/
├── core/                      # 与 UI 无关的业务核心（可单测）
│   ├── llm/
│   │   ├── provider.ts        # Provider 抽象接口
│   │   ├── openaiCompat.ts    # OpenAI 兼容实现
│   │   ├── discovery.ts       # 模型自动探测
│   │   └── types.ts
│   ├── prompt/
│   │   ├── templateManager.ts # 多领域模板（内置 + 自定义）
│   │   └── builtins/          # 通用/医学影像/AI/计算机科学 内置模板
│   ├── history.ts             # 问答记录
│   └── favorites.ts           # 收藏
└── resources/                 # 图标、Logo
```

### 2.3 核心数据流

```
[入口]                      [采集]                [组装]                  [输出]
悬浮球点击 ─┐
托盘点击  ─┼─► QuickPanel ──► (划词时:剪贴板捕获) ──► 模板组装 ──► LLM 流式 ──► 结构化答案渲染
全局热键  ─┘        输入条          自动填充选中文本      System+User      SSE 流
                                                           │
                                    多次检索 ◄──────────────┘ 结果累积到同一会话
```

---

## 3. 功能规格

### F1 入口系统

| 入口 | 交互 | 规格要点 |
|---|---|---|
| 悬浮球 | 常驻置顶小窗（约 56px），可拖拽记忆位置，贴边半隐藏；单击 → 快速解答；双击 → 主窗口；右键菜单（退出/设置） | 动效：呼吸光环；DPI 缩放适配 |
| 系统托盘 | 单击 → 快速解答；双击 → 主窗口；右键菜单：主窗口/快速解答/划词解答/设置/开机自启/退出 | 托盘图标使用 Logo 单色版 |
| 全局热键 | 默认：`Alt+Space` 快速解答、`Alt+Q` 划词解答、`Alt+Shift+U` 主窗口；全部可在设置中改键，冲突检测 | 失焦自动隐藏（Esc 关闭） |

### F2 快速解答
1. 热键呼出**输入条窗口**：屏幕顶部居中，仅一条输入框（高约 60px，圆角、毛玻璃），无其他内容。
2. 输入问题 → Enter 发送 → 输入条下方展开**答案卡片**（流式渲染），Esc 收起。
3. 模板选择：输入条左侧小型下拉（默认"通用"），可切换领域模板。
4. 答案完整后自动写入问答记录。

### F3 划词解答
1. 用户在任意应用选中文本 → 按 `Alt+Q`。
2. 流程：捕获选中文本（优先 UIA/Accessibility，降级模拟 Ctrl+C 读剪贴板，完成后**恢复原剪贴板**）→ 打开输入条并**自动填充**选中内容（可编辑）→ 自动执行检索 → 流式返回答案。
3. 填充内容以引用块样式区分用户附加指令。
4. 答案进入问答记录，来源标记 `划词`。

### F4 提示词工程（多模板领域）
- 模板结构：`{id, name, icon, systemPrompt, userTemplate, outputSchemaHint, isBuiltin}`。
- 内置模板：**通用问答 / 医学影像 / 人工智能 / 计算机科学**（P1 内置 4 个）。
- 自定义：设置中可新建/编辑/复制/删除（内置模板可复制后修改，不可删除）；变量占位符 `{{input}}`、`{{context}}`。
- 每个模板可声明 `outputSchemaHint`（如 JSON 字段建议），引导模型输出结构化数据。

### F5 结构化答案
- 渲染器支持：Markdown、表格、代码高亮、JSON Schema 驱动的结构化卡片（字段→图标/标签）。
- LLM 侧约定：system prompt 末尾附加"如答案含结构化信息，以 Markdown 表格或 ```json 块输出"。
- 渲染层识别 ```json 块并尝试卡片化展示，失败则回退原文。

### F6 多次检索与结果累积
- 答案卡片底部提供"继续追问"输入框，输入后**在当前会话上下文中再次检索**。
- 结果以时间线形式**累积**在同一答案卡片内（第 1 次、第 2 次……），不覆盖；可折叠/展开每轮。
- 累积轮次随会话一并保存。

### F7 问答记录
- 每次问答生成记录：`{id, time, source(快速|划词), templateId, modelId, rounds[]}`。
- 列表页：按日期分组、关键词搜索、模板/模型筛选、批量删除。
- 详情页：完整多轮内容，可跳转收藏。

### F8 问答收藏
- 答案卡片/详情页一键收藏（⭐），可归入收藏夹（多收藏夹，默认"默认收藏夹"）。
- 收藏项 = 问答快照（问题+答案+轮次），可编辑备注。
- 收藏夹列表 → 收藏列表 → 文档详情（只读渲染，可导出 Markdown）。

### F9 大模型管理（独立模块）
- **Provider 配置**：名称、BaseURL、API Key、协议（OpenAI 兼容/Ollama）、启用状态。
- **自动探测**：调用 `/models` 拉取模型列表；探测服务能力（chat / streaming / function-call / context window / vision——通过协议字段与轻量探测请求推断），探测结果缓存并显示"最后探测时间"。
- 模型可标记默认模型、按模板绑定推荐模型。
- 连通性测试按钮（延迟、可用性）。

### F10 设置（分组）
分组：**通用**（开机自启、悬浮球显隐、热键）、**模型**（跳转模型管理）、**提示词模板**、**答案呈现**（字号、主题亮/暗、结构化卡片开关）、**数据**（存储路径、导出/清空记录）、**关于**。

---

## 4. UI 设计规格

### 4.1 主窗口（约 1080×720，最小 900×600）
左右布局，现代化 Web 风格：

```
┌──────────┬──────────────────────────────────────────┐
│  Logo U  │  面包屑 / 页标题            [搜索] [主题] │
│──────────│──────────────────────────────────────────│
│ 💬 问答  │                                          │
│ ⭐ 收藏  │           右侧内容区域                     │
│ 🤖 模型  │   （问答列表｜详情 / 收藏夹｜文档 / 设置） │
│ ⚙ 设置  │                                          │
│──────────│                                          │
│ 版本信息  │                                          │
└──────────┴──────────────────────────────────────────┘
```
- 左侧导航 220px：图标+文字，当前项高亮胶囊；底部版本号。
- 设计变量：主色 `#4F6BFF`（智能蓝）、强调 `#7C5CFF`；圆角 12px；卡片式分区；亮/暗双主题。
- 问答页：列表 320px 左栏 + 详情区（多轮累积时间线）。

### 4.2 QuickPanel（快速/划词共用）
- 顶部居中悬浮，宽 640px；输入条 60px；答案区最大高度 50vh，可滚动。
- 划词模式：输入条内选中内容以浅色引用块展示，前缀 ✂️ 图标。

---

## 5. 数据模型（SQLite）

```sql
CREATE TABLE session (          -- 问答会话
  id TEXT PRIMARY KEY, source TEXT, template_id TEXT, model_id TEXT,
  created_at INTEGER, title TEXT);
CREATE TABLE round (            -- 多次检索累积轮次
  id TEXT PRIMARY KEY, session_id TEXT, seq INTEGER,
  question TEXT, answer_md TEXT, answer_json TEXT, created_at INTEGER);
CREATE TABLE favorite (
  id TEXT PRIMARY KEY, folder_id TEXT, session_id TEXT,
  round_id TEXT, note TEXT, created_at INTEGER);
CREATE TABLE favorite_folder (id TEXT PRIMARY KEY, name TEXT, sort INTEGER);
CREATE TABLE prompt_template (
  id TEXT PRIMARY KEY, name TEXT, icon TEXT, system_prompt TEXT,
  user_template TEXT, output_schema_hint TEXT, is_builtin INTEGER);
CREATE TABLE llm_provider (
  id TEXT PRIMARY KEY, name TEXT, base_url TEXT, api_key TEXT,
  protocol TEXT, enabled INTEGER);
CREATE TABLE llm_model (
  id TEXT PRIMARY KEY, provider_id TEXT, model_name TEXT,
  capabilities TEXT /*json*/, is_default INTEGER, probed_at INTEGER);
```

---

## 6. 接口抽象（core/llm）

```ts
interface LLMProvider {
  id: string;
  listModels(): Promise<ModelInfo[]>;
  probeCapabilities(model: string): Promise<Capabilities>; // 流式/上下文/vision…
  chat(req: ChatRequest): AsyncIterable<ChatChunk>;        // 统一流式
}
```
- P1 仅实现 `OpenAICompatProvider`（覆盖 OpenAI/DeepSeek/通义/智谱/Ollama/vLLM/LM Studio）。
- 错误分级：网络错误（可重试）、鉴权错误（提示配置）、模型错误（原样透传）。

---

## 7. 非功能需求

| 项 | 指标 |
|---|---|
| 启动 | 冷启动 ≤ 3s；托盘常驻，主窗口按需创建 |
| 内存 | 空闲 ≤ 300MB（含悬浮球） |
| 安全 | API Key 本地加密存储（safeStorage）；不上传任何用户数据 |
| 隐私 | 全部本地存储，无遥测（P1） |
| 安装包 | NSIS 安装包，目标 ≤ 120MB（Electron）；Tauri 路线 ≤ 30MB |

---

## 8. 里程碑

| 阶段 | 内容 | 验收 |
|---|---|---|
| M1 骨架（1.5w） | Electron 壳、三入口、主窗口左右布局 | 热键/托盘/悬浮球可用，UI 可导航 |
| M2 LLM 核心（1.5w） | Provider 抽象、模型探测、流式问答、结构化渲染 | 可连 2+ 家模型流式问答 |
| M3 划词与模板（1w) | 剪贴板捕获恢复、划词自动检索、模板管理 | 划词 → 答案 ≤ 3 步操作 |
| M4 记录与收藏（1w） | SQLite、历史、收藏夹、导出 | 数据完整可检索 |
| M5 打磨（1w） | 主题、动效、快捷键冲突检测、安装包 | Beta 发布 |

## 9. 风险

- **划词兼容性**：不同应用（浏览器/Electron 应用/受保护文档）选中文本捕获方式不一 → 双通道（UIA + 剪贴板）+ 白名单降级策略。
- **热键冲突**：常见热键被占用 → 冲突检测 + 引导换键。
- **结构化输出不稳定**：小模型不遵循格式 → 渲染回退原文 + 模板内 few-shot 示例。
