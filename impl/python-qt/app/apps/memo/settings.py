"""备忘录应用的设置项（PRD §18.7）。

与笔记的重合项（自动保存延迟）各存各的：改备忘录不会顺手改掉笔记。
"""

DEFAULTS = [
    {
        "key": "default_filter",
        "label": "默认筛选",
        "type": "choice",
        "default": "all",
        "choices": [("all", "全部"), ("open", "未完成"), ("done", "已完成")],
        "hint": "进入备忘录页时先看到哪一类；切换筛选不会写回此项",
    },
    {
        "key": "autosave_ms",
        "label": "自动保存延迟",
        "type": "int",
        "default": 800,
        "min": 300,
        "max": 5000,
        "step": 100,
        "unit": "毫秒",
        "hint": "停止输入多久后落盘",
    },
    {
        "key": "confirm_replace",
        "label": "替换前确认",
        "type": "bool",
        "default": True,
        "hint": "AI 结果替换正文前先弹确认，避免误覆盖已写好的内容",
    },
    {
        "key": "default_preview",
        "label": "打开时预览",
        "type": "bool",
        "default": True,
        "hint": "打开条目时进入排版视图（格式随 Markdown 语义生效，可直接写）；关掉后打开即源码视图",
    },
    {
        "key": "live_preview",
        "label": "编辑时同屏预览",
        "type": "bool",
        "default": True,
        "hint": "提供「对照」视图：左边源码、右边真渲染（看图片 / 表格 / Mermaid 实际效果）；关掉后工具条不显示「对照」",
    },
]
