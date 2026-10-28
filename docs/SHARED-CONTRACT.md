# 跨版本共享契约

所有实现版本必须满足本契约。修改时同步更新 `shared/` 与各实现副本。

## 1. 大模型 Provider（OpenAI 兼容）

- 协议：OpenAI Chat Completions 兼容。
- 基址（`base_url`）：**必须包含 `/v1`**（如 `https://ai-gw.united-imaging.com/v1`）。
- 鉴权：`Authorization: Bearer <api_key>`。
- 模型列表：`GET {base_url}/models` → `{ data: [{ id, context_length? }] }`。
- 对话：`POST {base_url}/chat/completions`，`stream: true`，SSE 行以 `data:` 前缀，`[DONE]` 结束。
- 出厂默认 Provider 见 `shared/provider.default.json`（不含真实 Key）。
- **密钥来源（优先级从高到低）**：环境变量 `UTOPILOT_API_KEY` → 本地加密存储 `llm_providers.json` → 空。
  - 环境变量注入的 Key 仅内存持有、**不落盘**；UI 需标注「来自环境变量」。
  - 解析为空时不得静默失败：跳过探测并引导用户配置（PRD §6.1.1 MP-8）。
- **仓库禁止携带真实密钥**：任何提交到版本库的文件（源码 / 示例配置 / 文档）中 `api_key` 只能是占位符 `<YOUR_API_KEY>`；已入库的密钥视为泄露，只能轮换，不能靠后续删除修复。
- 非对话模型过滤：正则 `bge|embed|rerank|jina|image|tts|whisper|clip|speech`。

## 2. 提示词模板

- 字段：`id, name, icon, system_prompt, user_template, output_schema_hint, isBuiltin`。
- 变量占位：`{{input}}` 用户输入；`{{context}}` 划词上下文（可选，模板含此占位时由 llm 层替换）。
- 内置模板见 `shared/prompt-templates.json`，`isBuiltin=true` 的不可删除。当前 7 个：通用问答（tpl_general）、医学影像（tpl_medical）、人工智能（tpl_ai）、计算机科学（tpl_cs）、软件工程师（tpl_swe）、软件架构师（tpl_arch）、DSA 血管造影（tpl_dsa）。
- 全局 `answer_contract`（回答结构规范 + 诚实原则）**不在模板内存储**，而是在请求时由两版 llm 层（`build_messages` / `buildMessages`）追加到 system 提示词末尾，使所有模板（含用户旧模板）即时受益。
  - 维护位置：共享契约 `shared/prompt-templates.json` 顶层 `answer_contract`；运行时副本 `impl/python-qt/app/templates.py::ANSWER_CONTRACT`、`impl/electron/src/main/templates.js::answerContract`，三者必须保持一致。

## 3. 结构化答案

- 输出规范统一附加系统提示（`answer_contract`）：结论先行、分点展开、表格/代码块结构化、关键术语加粗、风险单列“⚠️ 注意”、长度克制，并以「科学、严谨、尊重事实」为底线（区分事实/共识/推断、不编造数据/引用/版本/API、专业领域标注边界）。
- 渲染约定：
  - Markdown 表格 → 表格；```json 代码块 → 键值卡片。
  - 以 `⚠️` / `注意` / `**注意**` 开头的段落 → 橙色 callout 警告块（两版均支持）。
  - 标题加主题色下划线，强化分节层次。

## 4. 主题

- 品牌色：`primary #4F6BFF`、`accent #7C5CFF`。
- 亮/暗两套 token 见 `shared/theme.tokens.json`。
- 组件圆角 8–14px，滚动条为细条（默认隐藏上下按钮）。

## 5. 全局热键（默认值）

| 功能 | 默认热键 | 设置键 |
|---|---|---|
| 快速解答 | `Alt+Space` | `hotkeys.quick` |
| 划词解答 | `Alt+Q` | `hotkeys.selection` |
| 主窗口 | `Alt+Shift+U` | `hotkeys.main` |

均可改键并持久化到 `settings.hotkeys`。

## 6. 本地存储

- 数据目录：Windows `%APPDATA%/uih.topilot/data`。
- 文件（JSON）：
  - `sessions.json` 会话与轮次（`rounds[]`，含 `seq/question/answer_md`）
  - `favorites.json` 收藏
  - `favorite_folders.json` 收藏夹
  - `prompt_templates.json` 模板
  - `llm_providers.json` Provider（`api_key` 加密存储）
  - `llm_models.json` 已探测模型（`is_default` 标记默认）
  - `settings.json` 设置（`theme/autoStart/hotkeys`）
- API Key 加密：机器绑定密钥加密后落盘，前缀 `enc::`；读取时解密，兼容旧明文。
  - Electron：AES-256-GCM（Node `crypto`，密钥由主机名等派生）
  - Python-Qt：Fernet（`cryptography`，密钥由主机名等派生）

## 7. 交互约定

- 三种入口：悬浮球（圆形、单击快速解答、拖动移动、双击主窗口、右键菜单）、系统托盘、全局热键。
- 悬浮球右键使用**原生菜单**（不受 52–60px 窗口尺寸限制）。
- 会话内“继续追问”结果**按轮次累积**，不覆盖。

## 变更记录

| 日期 | 版本 | 说明 |
|---|---|---|
| 2026-10-27 | 1.0.0-beta | 初始契约 |
| 2026-10-27 | 2.0.0 | 新增全局 `answer_contract`（回答结构规范 + 诚实原则），强化 4 个内置模板提示词；渲染支持 ⚠️/注意 callout 与标题下划线 |
| 2026-10-28 | 2.0.1 | 新增内置模板：软件工程师（tpl_swe）、软件架构师（tpl_arch） |
| 2026-10-28 | 2.0.2 | 全局 answer_contract 的「诚实原则」升级为「科学、严谨、尊重事实」（区分事实/共识/推断、不编造数据/引用/版本/API、专业领域标注边界）；两新工程模板补充领域级严谨约束 |
| 2026-10-28 | 2.0.3 | 新增内置模板：DSA 血管造影（tpl_dsa），结构化血管段/病灶评估 + 量化口径标注 + 未提供即标注“未提供” |
| 2026-10-28 | 2.0.4 | 新增 `docs/INTERACTION.md` 交互规范；两版对齐：主窗口内置问答、停止生成与部分落盘、全局搜索、收藏夹过滤、一次性模型探测、主题全窗口同步、内置模板启动自动补齐 |
| 2026-10-28 | 2.1.0 | 新增密钥来源契约：`UTOPILOT_API_KEY` 环境变量优先、不落盘、空值引导；仓库禁止携带真实 Key（占位符 `<YOUR_API_KEY>`） |
