"""主题：亮 / 暗 token 与全局 QSS。

token 与 docs/PRD-uTopilot.md 第 13 章、shared/theme.tokens.json 保持一致。
markdown 渲染（mdrender）也从此处取当前主题色，避免暗色下出现白底黑字。
"""
from string import Template

from PyQt5.QtCore import QTranslator
from PyQt5.QtGui import QColor, QPalette

from . import rc_assets  # noqa: F401  注册 :/assets/*，QSS 的 url() 才能取到（TH-27）

# QSS 用到的位图图标走 qrc 里的 PNG，不走磁盘 SVG —— 两个原因，都在
# `tools/make_qss_icons.py` 里写清了：磁盘 SVG 打包后是密文；qrc+SVG 会让
# PyQt5 的 qsvg 插件硬崩。QSS 路径在此集中拼，别处不要写 url()。
QSS_ICON_DIR = ":/assets/qss"

LIGHT = dict(
    bg="#F5F7FB", card="#FFFFFF", text="#1F2430", sub="#6B7280", border="#E8EBF2",
    divider="#DCE1EE",
    primary="#4F6BFF", accent="#7C5CFF", primaryh="#4058E0",
    hover="#F0F3FF", activebg="#EEF1FF", inputbg="#FFFFFF",
    danger="#E5484D", dangerf="#B3261E", dangerbg="#FDECEC", warn="#E8833A", warnbg="#FDF1E4",
    ok="#2FA36B", okbg="#E8F6EE", scroll="#C9CFDD",
    codebg="#0F172A", codetext="#E2E8F0", inlinecode="#EEF1F8",
    qbg="rgba(79,107,255,0.08)", qline="#4F6BFF",
    tablehead="#F2F4FA", cardbg="#F5F7FB",
)

DARK = dict(
    bg="#151922", card="#1E2330", text="#E6E9F0", sub="#9AA3B2", border="#2A3142",
    divider="#39415A",
    primary="#6E8BFF", accent="#8E7BFF", primaryh="#5878F0",
    hover="#262D3C", activebg="#2A3346", inputbg="#1B2130",
    danger="#FF6B6F", dangerf="#FF9A9D", dangerbg="#3A2326", warn="#F0A05A", warnbg="#3A2E22",
    ok="#4CC38A", okbg="#1F3A2C", scroll="#3A4256",
    codebg="#0F131C", codetext="#DCE3F0", inlinecode="#242B3A",
    qbg="rgba(110,139,255,0.14)", qline="#6E8BFF",
    tablehead="#232A39", cardbg="#1A1F2B",
)

_current = "light"
_style_ready = False

# Qt 标准对话框 / 右键菜单的中文词条（TH-26，v3.48）。
#
# 为什么不装 `qt_zh_CN.qm`：本机 PyQt5 自带的 `qt_zh_CN.qm` 里**没有**
# `QWidgetTextControl` 上下文（实测 `QCoreApplication.translate("QWidgetTextControl",
# "Copy")` 仍返回 `Copy`），只有 `QLineEdit` / `QMessageBox` 这些类。所以
# `QTextBrowser` / `QPlainTextEdit` 上右键出来的仍是 `Copy` / `Select All`。
# 自己实现 `QTranslator` 才能覆盖那个上下文，且不依赖随包 .qm 的内容。
_ZH = {
    # 编辑类控件通用
    "&Copy": "复制(&C)", "&Paste": "粘贴(&P)", "&Cut": "剪切(&T)",
    "&Undo": "撤销(&U)", "&Redo": "重做(&R)", "&Delete": "删除(&D)",
    "Select All": "全选", "&Select All": "全选(&A)",
    "Copy": "复制", "Paste": "粘贴", "Cut": "剪切",
    "Undo": "撤销", "Redo": "重做", "Delete": "删除",
    "Copy Link Location": "复制链接地址",
    "Open Link in New Window": "在新窗口打开链接",
    "Open Link": "打开链接",
    "&OK": "确定", "OK": "确定", "Cancel": "取消", "&Cancel": "取消",
    "&Yes": "是", "Yes": "是", "&No": "否", "No": "否",
}


class _ZhTranslator(QTranslator):
    """把 Qt 内置词条翻成中文（TH-26）。

    `translate` 的签名必须带 `n`：PyQt5 用签名重载虚函数，少一个参数就匹配不上，
    调用时直接**硬崩**（rc=127，连 faulthandler 都来不及写日志），不是抛异常——
    这一点踩过一次，改签名前先数参数。
    """

    def translate(self, context, source, disambiguation=None, n=-1):
        hit = _ZH.get(source)
        if hit is None:
            # 有些上下文里源串不带 &（PyQt 不替我们剥前缀），两种写法都试
            hit = _ZH.get(source.replace("&", ""))
        return hit or ""

    def isEmpty(self):
        """必须返回 False：返回 True 时 Qt 认为这个翻译器没内容，直接跳过。"""
        return False


_zh_translator = None


def install_translations(app):
    """装上中文词条（幂等）。在 `apply()` 里自动调用，调用方不用管。"""
    global _zh_translator
    if _zh_translator is not None:
        return
    _zh_translator = _ZhTranslator()
    app.installTranslator(_zh_translator)


def tokens():
    """当前主题 token 字典。"""
    return DARK if _current == "dark" else LIGHT


_QSS = Template("""
QWidget {
    color: $text;
    font-family: "Microsoft YaHei","Segoe UI","PingFang SC";
    font-size: 13px;
}
QToolTip { background: $card; color: $text; border: 1px solid $border; padding: 4px 6px; border-radius: 6px; }

/* ---------- 无边框窗口骨架 ---------- */
#WinBody, #SessionRoot, #QuickRoot, #Root { background: $bg; }
#TitleBar { background: $card; border-top-left-radius: 11px; border-top-right-radius: 11px; }
/* 主窗不画标题栏（品牌已在导航），顶栏与导航各自负责顶部圆角 */
#TopBar { border-top-right-radius: 11px; }
#SuggestBar { background: $card; border-top: 1px solid $border;
    border-bottom-left-radius: 11px; border-bottom-right-radius: 11px; }
#SuggestText { color: $sub; font-size: 12px; }
#StatusBar { background: $card; border-top: 1px solid $border; color: $sub; font-size: 11.5px;
    border-bottom-right-radius: 11px; }
#StatusBar[kind="ok"] { color: $ok; }
#StatusBar[kind="warn"] { color: $warn; }
#StatusBar[kind="error"] { color: $danger; }
#LogoBadge { background: transparent; }   /* 徽标为 SVG 渲染的位图，不再用 QSS 画渐变方块 */
#TitleText { font-size: 13px; font-weight: 600; }
#TitleSub { color: $sub; font-size: 12px; }
QPushButton#WinBtn, QPushButton#WinBtnClose {
    background: transparent; border: none; color: $sub; font-size: 13px;
    border-radius: 6px; padding: 0;
}
QPushButton#WinBtn:hover { background: $hover; color: $text; }
QPushButton#WinBtnClose:hover { background: $danger; color: #ffffff; }
QPushButton#GhostMini {
    background: transparent; border: none; color: $sub; padding: 4px 9px; border-radius: 6px;
}
QPushButton#GhostMini:hover { background: $hover; color: $primary; }
QPushButton#GhostMini:checked { background: $activebg; color: $primary; }
/* 不可用的幽灵按钮必须「看得出不可用」，否则用户会一直点它 */
QPushButton#GhostMini:disabled { color: $sub; background: transparent; }
/* 带下拉菜单的幽灵按钮（✨ AI）：不画系统菜单指示箭头 */
QPushButton#GhostMini::menu-indicator { image: none; width: 0px; }

/* ---------- 导航 ---------- */
#Nav { background: $card; border-right: 1px solid $border;
    border-top-left-radius: 11px; border-bottom-left-radius: 11px; }
#LogoName { font-size: 16px; font-weight: 600; color: $text; }
#NavItem {
    text-align: left; padding: 10px 14px; border: none; border-radius: 9px;
    color: $sub; background: transparent;
}
#NavItem:hover { background: $hover; }
#NavItem:checked { background: $activebg; color: $primary; font-weight: 600; }
#NavVer { color: $sub; font-size: 11px; }
#NavDivider { background: $border; }

/* ---------- 顶栏 / 搜索 ---------- */
#TopBar { background: $card; border-bottom: 1px solid $border; }
#PageTitle { font-size: 15px; font-weight: 600; }
QLineEdit#Search {
    background: $bg; border: 1px solid $border; border-radius: 8px;
    padding: 6px 10px; color: $text;
}
QLineEdit#Search:focus { border: 1px solid $primary; background: $card; }

/* ---------- 通用控件 ---------- */
QLineEdit, QComboBox, QPlainTextEdit, QTextEdit {
    background: $inputbg; border: 1px solid $border; border-radius: 8px;
    padding: 6px 9px; color: $text;
    selection-background-color: $primary; selection-color: #ffffff;
}
QLineEdit:focus, QComboBox:focus, QPlainTextEdit:focus, QTextEdit:focus { border: 1px solid $primary; }
QLineEdit:disabled, QComboBox:disabled { color: $sub; background: $hover; }
QLineEdit:read-only { background: $hover; }
QPlainTextEdit:disabled, QTextEdit:disabled { color: $sub; background: $hover; }
QComboBox::drop-down { border: none; width: 24px; }
QComboBox::down-arrow { image: url("$chev_down"); width: 10px; height: 10px; }
QComboBox::down-arrow:disabled { image: none; }
QComboBox QAbstractItemView {
    background: $card; border: 1px solid $border; padding: 5px;
    selection-background-color: $activebg; selection-color: $primary; outline: none;
}
/* 弹出项不写内边距时逐项贴边，与卡片列表风格不一致；
   行高按字号 + 上下 8px 内边距留白，避免密集小字挤成一片 */
QComboBox QAbstractItemView::item { padding: 8px 10px; border-radius: 6px; min-height: 21px; }
QComboBox QAbstractItemView::item:hover { background: $hover; }
QComboBox QAbstractItemView::item:selected { background: $activebg; color: $primary; }
QTextBrowser, QTextEdit#AnswerView {
    background: transparent; border: none; padding: 0px;
}
QTextBrowser#DocView {
    background: $card; border: 1px solid $border; border-radius: 10px; padding: 10px;
}

/* 基类规则：没有 objectName 的按钮也必须跟随主题（否则退回 Fusion 立体按钮） */
QPushButton {
    background: $card; color: $text; border: 1px solid $border; border-radius: 8px;
    padding: 6px 14px; min-height: 20px;
}
QPushButton:hover { background: $hover; border-color: $primary; color: $primary; }
QPushButton:pressed { background: $activebg; }
QPushButton:disabled { background: $hover; border-color: $border; color: $sub; }
QPushButton:focus { outline: none; }

QPushButton#Primary {
    background: $primary; color: #ffffff; border: none; border-radius: 8px; padding: 6px 16px;
    font-weight: 600;
}
QPushButton#Primary:hover { background: $primaryh; }
QPushButton#Primary:pressed { background: $primaryh; }
QPushButton#Primary:disabled { background: $border; color: $sub; }
QPushButton#Ghost {
    background: $hover; color: $primary; border: none; border-radius: 8px; padding: 6px 14px;
}
QPushButton#Ghost:hover { background: $activebg; }
QPushButton#Ghost:disabled { color: $sub; background: $hover; }
QPushButton#Danger {
    background: $dangerbg; color: $danger; border: none; border-radius: 8px; padding: 6px 12px;
}
QPushButton#Danger:hover { background: $danger; color: #ffffff; }
QPushButton#Danger:disabled { color: $sub; background: $hover; }
QPushButton#Link { background: transparent; border: none; color: $primary; padding: 2px 4px; }
QPushButton#Link:hover { text-decoration: underline; }

#Card { background: $card; border: 1px solid $border; border-radius: 12px; }
#Muted { color: $sub; }
#Tiny { color: $sub; font-size: 11.5px; }
#StatValue { color: $text; font-size: 20px; font-weight: 600; }
#StatLabel { color: $sub; font-size: 11.5px; }
#SectionTitle { font-size: 14px; font-weight: 600; color: $text; }
/* 设置项标签：次级色、固定列宽，与控件基线对齐（排版统一由布局保证） */
#FieldLabel { color: $sub; font-size: 13px; }
#Tag { color: $primary; background: $activebg; border-radius: 5px; padding: 1px 7px; font-size: 11px; }
#TagWarn { color: $warn; background: $warnbg; border-radius: 5px; padding: 1px 7px; font-size: 11px; }
#TagOk { color: $ok; background: $okbg; border-radius: 5px; padding: 1px 7px; font-size: 11px; }
#TagDanger { color: $danger; background: $dangerbg; border-radius: 5px; padding: 1px 7px; font-size: 11px; }
#Divider { background: $border; }
#KeyBanner { background: $warnbg; border: 1px solid $warn; border-radius: 10px; }
#KeyBanner QLabel { color: $warn; font-size: 12.5px; }

/* ---------- 列表 / 表格 ---------- */
QListWidget {
    background: transparent; border: 1px solid $border; border-radius: 10px; outline: none; padding: 5px;
}
QListWidget::item { padding: 10px 12px; border-radius: 7px; color: $text; }
QListWidget::item:hover { background: $hover; }
QListWidget::item:selected { background: $activebg; color: $primary; }
QListWidget::item:disabled { color: $sub; }

QTableWidget {
    background: $card; border: 1px solid $border; border-radius: 10px;
    gridline-color: $border; outline: none;
}
QHeaderView::section {
    background: $tablehead; color: $sub; border: none;
    border-bottom: 1px solid $border; padding: 9px 8px; font-weight: 600;
}
QTableWidget::item { padding: 7px 8px; }
QTableWidget::item:hover { background: $hover; }
QTableWidget::item:selected { background: $activebg; color: $primary; }
/* 失焦时保持同一选中色，避免整行变系统灰蓝 */
QTableWidget::item:selected:!active { background: $activebg; color: $text; }
QHeaderView::section:hover { background: $activebg; color: $primary; }
QHeaderView::section:pressed { background: $activebg; }
QHeaderView::section:vertical {
    border-right: 1px solid $border; border-bottom: 1px solid $border; padding: 4px 6px;
}
/* 左上角交叉块不写样式会是一块系统灰方块 */
QTableCornerButton::section {
    background: $tablehead; border: none;
    border-bottom: 1px solid $border; border-right: 1px solid $border;
}
QTableWidget QTableCornerButton::section {
    background: $tablehead; border: none;
    border-bottom: 1px solid $border; border-right: 1px solid $border;
}

QCheckBox { spacing: 8px; }
/* 勾选框自绘：圆角方框 + 选中态主色填充并叠白色对勾 */
QCheckBox::indicator {
    width: 16px; height: 16px;
    border: 1px solid $border; border-radius: 4px; background: $inputbg;
}
QCheckBox::indicator:hover { border: 1px solid $primary; }
QCheckBox::indicator:checked {
    background: $primary; border: 1px solid $primary; image: url("$check");
}
QCheckBox::indicator:checked:disabled { background: $border; border-color: $border; }
QCheckBox::indicator:disabled { background: $hover; border-color: $border; }

/* ---------- 数值输入（QSpinBox 若不写样式会退回系统原生立体外观）---------- */
QSpinBox, QDoubleSpinBox {
    background: $inputbg; border: 1px solid $border; border-radius: 8px;
    padding: 5px 8px; color: $text; min-height: 20px;
    selection-background-color: $primary; selection-color: #ffffff;
}
QSpinBox:focus, QDoubleSpinBox:focus { border: 1px solid $primary; }
QSpinBox:disabled, QDoubleSpinBox:disabled { color: $sub; background: $hover; }
QSpinBox::up-button, QDoubleSpinBox::up-button {
    subcontrol-origin: border; subcontrol-position: top right;
    width: 20px; margin: 1px 1px 0px 0px;
    border-left: 1px solid $border; border-bottom: 1px solid $border;
    border-top-right-radius: 7px; background: transparent;
}
QSpinBox::down-button, QDoubleSpinBox::down-button {
    subcontrol-origin: border; subcontrol-position: bottom right;
    width: 20px; margin: 0px 1px 1px 0px;
    border-left: 1px solid $border;
    border-bottom-right-radius: 7px; background: transparent;
}
QSpinBox::up-button:hover, QSpinBox::down-button:hover,
QDoubleSpinBox::up-button:hover, QDoubleSpinBox::down-button:hover { background: $hover; }
QSpinBox::up-button:pressed, QSpinBox::down-button:pressed,
QDoubleSpinBox::up-button:pressed, QDoubleSpinBox::down-button:pressed { background: $activebg; }
/* 箭头必须是图片：QSS 无法用纯 CSS 画矢量箭头，而若不指定 image，
   Qt 会退回系统原生方块箭头（与扁平主题冲突）。此处用随主题取色的 SVG。 */
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {
    image: url("$chev_up"); width: 10px; height: 10px;
}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {
    image: url("$chev_down"); width: 10px; height: 10px;
}

/* ---------- 进度 ---------- */
QProgressBar {
    background: $hover; border: none; border-radius: 3px; height: 6px; text-align: center;
    color: $sub; font-size: 11px;
}
QProgressBar::chunk { background: $primary; border-radius: 3px; }
QProgressBar::chunk:disabled { background: $border; }

/* ---------- 容器：滚动区 / 堆叠页 / 对话框 ---------- */
/* 不写这两条时，QScrollArea 自带白底与系统边框，嵌在卡片里会露白 */
QScrollArea { background: transparent; border: none; }
QScrollArea > QWidget > QWidget { background: transparent; }
QStackedWidget { background: transparent; }
QAbstractScrollArea::corner { background: transparent; }
QDialog { background: $bg; }

/* ---------- 状态栏 / 滚动条 / 菜单 ---------- */
QStatusBar {
    background: $card; border-top: 1px solid $border; color: $sub; font-size: 12px;
    padding: 2px 12px;
}
QStatusBar::item { border: none; }

QScrollBar:vertical { width: 8px; background: transparent; margin: 2px; }
QScrollBar::handle:vertical { background: $scroll; border-radius: 4px; min-height: 24px; }
QScrollBar::handle:vertical:hover { background: $sub; }
QScrollBar::handle:vertical:pressed { background: $primary; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
QScrollBar:horizontal { height: 8px; background: transparent; margin: 2px; }
QScrollBar::handle:horizontal { background: $scroll; border-radius: 4px; min-width: 24px; }
QScrollBar::handle:horizontal:hover { background: $sub; }
QScrollBar::handle:horizontal:pressed { background: $primary; }
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0; }
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal { background: transparent; }

QMenu { background: $card; border: 1px solid $border; border-radius: 8px; padding: 6px; }
/* 菜单项上下 8px 内边距 + 24px 行高：文字不再顶满整行 */
QMenu::item { padding: 8px 22px 8px 18px; min-height: 24px; border-radius: 6px; color: $text; }
QMenu::item:selected { background: $activebg; color: $primary; }
QMenu::item:disabled { color: $sub; }
QMenu::item:selected:disabled { background: transparent; color: $sub; }
QMenu::separator { height: 1px; background: $border; margin: 6px 10px; }
/* 可勾选菜单项：不写 indicator 会是系统原生勾选块 */
QMenu::indicator { width: 14px; height: 14px; }
QMenu::indicator:checked { image: url("$check"); background: $primary; border-radius: 3px; }

/* ---------- 预留：当前代码未用，但保持主题全覆盖，防止后续新增控件退回原生 ---------- */
QToolButton {
    background: transparent; border: 1px solid $border; border-radius: 8px; padding: 4px 8px;
    color: $text;
}
QToolButton:hover { background: $hover; border-color: $primary; color: $primary; }
QToolButton:pressed { background: $activebg; }
QToolButton:checked { background: $activebg; color: $primary; }
QToolBar#MdAiBar QToolButton, QToolBar#MdEditBar QToolButton {
    padding: 3px 5px; border-radius: 6px;
}
QRadioButton { spacing: 8px; }
QRadioButton::indicator {
    width: 16px; height: 16px; border: 1px solid $border; border-radius: 8px; background: $inputbg;
}
QRadioButton::indicator:hover { border-color: $primary; }
QRadioButton::indicator:checked { border: 5px solid $primary; background: $inputbg; }
QGroupBox {
    border: 1px solid $border; border-radius: 10px; margin-top: 10px; padding-top: 6px;
}
QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 4px; color: $sub; }
QTabBar::tab {
    background: transparent; color: $sub; border: none; padding: 7px 14px;
    border-bottom: 2px solid transparent;
}
QTabBar::tab:hover { color: $text; }
QTabBar::tab:selected { color: $primary; border-bottom: 2px solid $primary; font-weight: 600; }
QTabWidget::pane { border: 1px solid $border; border-radius: 10px; background: $card; }
QSlider::groove:horizontal { height: 4px; background: $hover; border-radius: 2px; }
QSlider::sub-page:horizontal { background: $primary; border-radius: 2px; }
QSlider::handle:horizontal {
    width: 14px; height: 14px; margin: -6px 0; border-radius: 7px;
    background: $card; border: 2px solid $primary;
}
QSplitter::handle { background: $border; }
QSplitter::handle:horizontal { width: 3px; }
QSplitter::handle:vertical { height: 3px; }
QSplitter::handle:hover { background: $primary; }

/* ---------- 问答页：首页态 / 会话态（W1-C0 / v3.20） ---------- */
/* 会话列表面板：不再用卡片边框包裹，仅以一条分隔线与详情区相隔（W1-C1） */
#SessPanel { background: $card; border-right: 1px solid $border; }
/* 会话列表本体去边框：框层数只保留「整行选中态」一层（W1-C2） */
QListWidget#SessList {
    background: transparent; border: none; border-radius: 0px; padding: 2px;
}
#HomeTitle { font-size: 22px; font-weight: 600; color: $text; }
QLineEdit#HomeInput {
    background: $card; border: 1px solid $border; border-radius: 12px;
    padding: 10px 16px; font-size: 14px; color: $text;
}
QLineEdit#HomeInput:focus { border: 1px solid $primary; background: $inputbg; }
#HomeHint { color: $sub; font-size: 12px; }

/* ---------- 单行 / 双行输入控件（PRD v3.39 / IN-1~IN-4） ---------- */
/* 边框与圆角画在**外壳**上，内部的 line / combo 一律透明去边框：
   焦点态是整块亮主色，而不是框里再套一个自己亮一下的小框（TH-6）。 */
#SearchField { background: $inputbg; border: 1px solid $border; border-radius: 12px; }
#SearchField[focused="true"] { border: 1px solid $primary; }
/* flat：外壳本身就是整块输入区（快速条），再画一层框就成了框里套框 */
#SearchField[flat="true"], #SearchField[flat="true"][focused="true"] {
    background: transparent; border: none;
}
#SearchField QLineEdit {
    background: transparent; border: none; border-radius: 0px;
    padding: 0px; color: $text; font-size: 14px;
}
#SearchField QLineEdit:focus { border: none; }
/* 框内下拉：只留文字与箭头，右侧不写 padding —— 箭头自己占 18px。
   文字用正文色而不是次级色：它是可点的控件，不是说明文字（$sub 会被读成禁用）。 */
#SearchField QComboBox {
    background: transparent; border: none; border-radius: 0px;
    padding: 0px 2px 0px 12px; color: $text; font-size: 12.5px;
}
#SearchField QComboBox:hover { color: $primary; }
#SearchField QComboBox::drop-down { border: none; width: 18px; }
#SearchField QComboBox::down-arrow { image: url("$chev_down"); width: 10px; height: 10px; }
#FieldSep { background: $divider; }
#SearchHint { color: $sub; font-size: 12px; }

/* ---------- 收藏页详情（W1-F10 / v3.22） ---------- */
#FavTitle { font-size: 15px; font-weight: 600; color: $text; }
#FavMeta { color: $sub; font-size: 12px; }

/* ---------- 模板卡片（PRD W1-T3：图标 + 标题 + 描述） ---------- */
#TplCard { background: $card; border: 1px solid $border; border-radius: 12px; }
#TplCard:hover { border-color: $primary; background: $hover; }
#TplCard[selected="true"] { border: 1px solid $primary; background: $activebg; }
#TplIcon { background: $activebg; border-radius: 9px; font-size: 18px; color: $text; }
#TplCard[selected="true"] #TplIcon { background: $card; }
#TplName { font-size: 13.5px; font-weight: 600; color: $text; }
#TplDesc { color: $sub; font-size: 12.5px; }
#TplBadge { color: $sub; font-size: 11px; background: $tablehead; border-radius: 4px; padding: 1px 6px; }
#TplCard[selected="true"] #TplBadge { background: $card; color: $primary; }
#TplBadgeDefault { font-size: 11px; font-weight: 600; color: $primary; background: $activebg; border-radius: 4px; padding: 1px 6px; }
#TplBadgeChanged { font-size: 11px; color: $warn; background: $tablehead; border-radius: 4px; padding: 1px 6px; }
#TplCard[selected="true"] #TplBadgeChanged { background: $card; }

/* ---------- 模型卡片（W6-M3） ---------- */
#ModelCard { background: $card; border: 1px solid $border; border-radius: 10px; }
#ModelCard:hover { border-color: $primary; background: $hover; }
#ModelCard[selected="true"] { border: 1px solid $primary; background: $activebg; }
#ModelName { font-size: 13px; font-weight: 600; color: $text; }
#ModelCard[selected="true"] #ModelName { color: $primary; }
#ModelIcon {
    background: $activebg; border-radius: 7px; color: $primary;
    font-size: 12px; font-weight: 600;
}
#ModelCard[selected="true"] #ModelIcon { background: $card; }
#ModelMeta { color: $sub; font-size: 12px; }
#ModelBadge { font-size: 11px; border-radius: 4px; padding: 1px 6px; background: $tablehead; color: $sub; }
#ModelBadge[state="ok"] { background: $okbg; color: $ok; }
#ModelBadge[state="bad"] { background: $dangerbg; color: $danger; }
#ModelBadgeDefault {
    font-size: 11px; font-weight: 600; color: $primary;
    background: $activebg; border-radius: 4px; padding: 1px 6px;
}
#ModelCard[selected="true"] #ModelBadgeDefault { background: $card; }

/* ---------- 对话 ---------- */
#QuickBar { background: $card; border: 1px solid $border; border-radius: 15px; }
#QuickInput {
    background: transparent; border: none; font-size: 15px; padding: 2px 4px; color: $text;
}
#QuickInput:focus { border: none; }
#RoundQ {
    color: $primary; font-weight: 600; font-size: 13px;
}
#RoundMeta { color: $sub; font-size: 11.5px; }
#ResultCard { background: $cardbg; border: 1px solid $border; border-radius: 10px; }
#ResultKey { color: $sub; font-size: 12px; }
#ResultVal { color: $text; font-size: 12.5px; }
#JumpBtn {
    background: $primary; color: #ffffff; border: none; border-radius: 14px;
    padding: 5px 14px; font-size: 12px;
}
#JumpBtn:hover { background: $primaryh; }

/* ---------- 组件应用通用（PRD §18 / v3.28） ---------- */
/* 导航分段标题：不可点击，只做视觉分组 */
#NavSection { color: $sub; font-size: 11px; padding: 10px 14px 2px 14px; }
/* 应用左栏：与问答会话列表同一套「白底 + 一条分隔线」减层原则 */
#AppPanel { background: $card; border-right: 1px solid $border; }
#AppTitle {
    background: transparent; border: none; border-bottom: 1px solid transparent;
    font-size: 16px; font-weight: 600; color: $text; padding: 2px 0;
}
#AppTitle:focus { border-bottom: 1px solid $primary; }
#AppMeta { color: $sub; font-size: 12px; }
#AppCount { color: $sub; font-size: 11.5px; }
QPlainTextEdit#MdEditor, QTextEdit#MdEditor {
    background: $card; border: 1px solid $border; border-radius: 10px;
    padding: 10px 12px; color: $text;
    font-family: Consolas, "Cascadia Mono", monospace; font-size: 13px;
}
QPlainTextEdit#MdEditor:focus, QTextEdit#MdEditor:focus { border: 1px solid $primary; }
/* ---------- AI 文字助手浮层（PRD §19 / TA-6） ----------
   浮条与结果卡都是主窗的子控件，共用一套选择器。不写无选择器的内联样式：
   那会下传整棵子树，浮出来的菜单会被画成纯黑（TH-25）。 */
#AssistBar { background: $card; border: 1px solid $border; border-radius: 9px; }
QPushButton#AssistBtn {
    background: transparent; border: none; color: $text;
    padding: 5px 10px; border-radius: 6px; font-size: 12.5px;
}
QPushButton#AssistBtn:hover { background: $hover; color: $primary; }
QPushButton#AssistBtn:pressed { background: $activebg; }
/* 「更多」带菜单：不画系统三角，和全局幽灵按钮一致（TH-9 的同类处理） */
QPushButton#AssistBtn::menu-indicator { image: none; width: 0px; }
#AssistReview { background: $card; border: 1px solid $border; border-radius: 11px; }
#AssistTitle { color: $primary; font-size: 13px; font-weight: 600; }
#AssistMeta { color: $sub; font-size: 11.5px; }
QTextBrowser#AssistText {
    background: $inputbg; border: 1px solid $border; border-radius: 7px; padding: 6px;
}
QPushButton#AssistGhost {
    background: transparent; border: none; color: $sub; padding: 4px 9px; border-radius: 6px;
}
QPushButton#AssistGhost:hover { background: $hover; color: $primary; }
QPushButton#AssistGhost:disabled { color: $sub; background: transparent; }
/* 命令面板（TA-14）：条目背景与两行文字由 _PaletteDelegate 按 token 绘制，
   QSS 不再碰 ::item，否则选中色会被画两遍。 */
#AssistPalette { background: $card; border: 1px solid $border; border-radius: 12px; }
QLineEdit#AssistSearch {
    background: $inputbg; border: 1px solid $border; border-radius: 7px;
    padding: 5px 10px; color: $text; font-size: 13px;
}
QLineEdit#AssistSearch:focus { border: 1px solid $primary; }
QListWidget#AssistList { background: transparent; border: none; }
#AssistTarget { color: $text; font-size: 12.5px; font-weight: 600; }
#EmptyHint { color: $sub; font-size: 13px; }
/* 悬停复制角标（PRD v3.48 / CP-1）：常驻不可见，宿主 hover 时才显形。
   不用内联样式：内联的无选择器声明块会下传给子控件（TH-25），而且角标在
   正文与问题块两处都有，样式只能有一个真源。 */
QPushButton#CopyChip {
    background: $card; color: $sub; border: 1px solid $border;
    border-radius: 6px; padding: 2px 9px; font-size: 11.5px;
}
QPushButton#CopyChip:hover { background: $hover; border-color: $primary; color: $primary; }
QPushButton#CopyChip:pressed { background: $activebg; }
/* 代码块角落那枚更小、贴在半透明底上：压住代码首行也不能挡字，
   所以底色用卡片色带一档不透明度，文字沿用次级色。 */
QPushButton#CopyChip[tiny="true"] {
    padding: 1px 7px; font-size: 11px; border-radius: 5px;
    background: $inputbg;
}
QPushButton#CopyChip[tiny="true"]:hover { background: $hover; border-color: $primary; color: $primary; }
/* 备忘录行：完成项置灰 + 删除线（MM-1） */
#MemoTitle { color: $text; font-size: 13px; font-weight: 600; }
#MemoTitle[done="true"] { color: $sub; font-weight: 400; text-decoration: line-through; }
""")


def stylesheet(theme="light"):
    t = dict(DARK if theme == "dark" else LIGHT)
    suffix = "dark" if theme == "dark" else "light"
    t["chev_up"] = f"{QSS_ICON_DIR}/chevron-up-{suffix}.png"
    t["chev_down"] = f"{QSS_ICON_DIR}/chevron-down-{suffix}.png"
    t["check"] = f"{QSS_ICON_DIR}/check.png"
    return _QSS.substitute(**t)


def apply(app, theme="light"):
    global _current, _style_ready
    if not _style_ready:
        # 以 Fusion 作基座：控件默认扁平，与自定义 QSS 主题一致；
        # 系统原生样式（WindowsVista）在多个 sub-control 上残留立体效果。
        app.setStyle("Fusion")
        install_translations(app)      # TH-26：标准菜单/对话框说中文，只装一次
        _style_ready = True
    _current = "dark" if theme == "dark" else "light"
    app.setStyleSheet(stylesheet(_current))
    # 让原生对话框（文件选择等）也跟随主题
    pal = QPalette()
    t = tokens()
    pal.setColor(QPalette.Window, QColor(t["bg"]))
    pal.setColor(QPalette.WindowText, QColor(t["text"]))
    pal.setColor(QPalette.Base, QColor(t["inputbg"]))
    pal.setColor(QPalette.Text, QColor(t["text"]))
    pal.setColor(QPalette.Button, QColor(t["card"]))
    pal.setColor(QPalette.ButtonText, QColor(t["text"]))
    pal.setColor(QPalette.Highlight, QColor(t["primary"]))
    pal.setColor(QPalette.HighlightedText, QColor("#ffffff"))
    # 占位符文字跟随主题（不设则沿用系统灰，暗色下几乎不可见）
    ph = getattr(QPalette, "PlaceholderText", None)
    if ph is not None:
        pal.setColor(ph, QColor(t["sub"]))
    app.setPalette(pal)


def current():
    return _current
