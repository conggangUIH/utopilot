"""本应用的出厂提示词（PRD §18.6）。

一个应用有几项 AI 能力，就写几条提示词 —— 每条的「角色 / 约束 / 输出形态」
可以完全不同，不要写成一条万能提示词。id 一旦发布就不要改：页面按钮与
用户已保存的改动都按 id 对应。

字段说明（与问答模板一致，便于复用编辑界面）：
    id                 应用内唯一，`ctx.prompts.get("summarize")`
    kind               "action"（应用动作，只可编辑/恢复默认）
    name / icon        提示词管理里显示的名称与图标
    system_prompt      角色、领域边界、输出约束
    user_template      必须含 {{input}}，正文会替换到该位置
    output_schema_hint 可选，拼在用户消息末尾的输出规范
"""

DEFAULTS = [
    {
        # id 必须与 `core/text_ai.CATALOG` 里的动作 id 对齐（摘要 = `summary`）。
        # 写成 `summarize` 时动作解析不到，浮条上这个动作会直接消失（§19 TA-13）。
        "id": "summary",
        "kind": "action",
        "name": "摘要",
        "icon": "📝",
        "system_prompt": "你是信息整理助手。任务是把一段内容压成要点。\n\n"
                         "只输出 Markdown 无序列表，不要解释、不要前后缀；"
                         "每条一句话、独立可读，按重要性排序，3~5 条为宜；"
                         "只使用原文已有信息，不推断、不补充。",
        "user_template": "请提炼下面这段内容的要点：\n\n{{input}}",
        "output_schema_hint": "输出 - 列表，每条形如「- 结论」。",
    },
]
