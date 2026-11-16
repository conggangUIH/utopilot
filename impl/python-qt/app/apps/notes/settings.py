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
        "hint": "默认显示渲染后的 Markdown（只读），点「编辑」才进编辑模式；关掉后回到打开即编辑",
    },
    {
        "key": "live_preview",
        "label": "编辑时同屏预览",
        "type": "bool",
        "default": True,
        "hint": "编辑 Markdown 时旁边同步显示渲染结果；关掉后编辑区只剩源码（也可用工具条的「源码」切换）",
    },
]
