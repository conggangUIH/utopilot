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
