"""笔记应用的设置项（PRD §18.7）。

只放「会改变笔记行为」的项：自动保存节奏、导出是否带元信息、打开时是否
直接进预览。做界面时才起作用的偏好（字号之类）不放这里，避免设置页变成
设置垃圾场。
"""

DEFAULTS = [
    {
        "key": "autosave_ms",
        "label": "自动保存延迟",
        "type": "int",
        "default": 800,
        "min": 300,
        "max": 5000,
        "step": 100,
        "unit": "毫秒",
        "hint": "停止输入多久后落盘；切换条目、切页、隐藏窗口前仍会立即保存",
    },
    {
        "key": "export_frontmatter",
        "label": "导出带元信息",
        "type": "bool",
        "default": True,
        "hint": "在 .md 顶部写入 title / created / updated 的 YAML front-matter，便于再导入",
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
