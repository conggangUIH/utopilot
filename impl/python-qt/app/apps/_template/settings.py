"""本应用的设置项（PRD §18.7）。

声明在这里，界面自动生成（平台设置页「应用设置」+ 应用内 ⚙ 入口），
不需要自己写表单。字段类型：bool / int / choice / text。

    key       代码里用 ctx.settings.get("key") 读取
    label     设置界面显示的名称
    default   出厂默认（也是「恢复默认」的目标值）
    type      bool（勾选）/ int（数字）/ choice（下拉）/ text（单行）
    hint      一行说明，讲清「改了会怎样」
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
        "hint": "停止输入多久后落盘；切页与关闭前仍会立即保存",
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
