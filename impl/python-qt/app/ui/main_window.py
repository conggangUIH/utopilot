"""W1 主窗口（PRD 3.3）。

左导航 220px + 右内容区（顶栏 56px + 页签 + 状态栏）。
导航分两段（v3.28）：
- **应用**段由应用注册表生成（内置问答 + `app/apps/*` 组件应用）；
- **系统**段固定为 收藏 / 模型 / 模板 / 设置。

宿主不认识任何具体应用：新增应用只需新增目录，本文件无需改动（PRD APP-R5）。
"""
import os
import sys
import time

from PyQt5.QtCore import QEvent, QSize, Qt, QTimer
from PyQt5.QtGui import QFont
from PyQt5.QtWidgets import (
    QAbstractItemView, QApplication, QButtonGroup, QCheckBox, QComboBox, QFileDialog, QFrame,
    QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QMenu, QPushButton, QScrollArea, QSizePolicy, QSpinBox, QStackedWidget,
    QVBoxLayout, QWidget,
)

from .. import brand, config, errors, probe, router, search, store, theme
from ..core import registry, uikit
from ..core.ai import AIGateway
from ..core.plugin import AppContext
from ..core.prompts import PromptHub
from ..core.text_ai import TextHub
from .assist import AssistHost
from .assist_stats import AssistStatsCard
from .chat_panel import ChatPanel
from .chrome import FramelessWindow, WindowControls, WindowDrag
from .dialogs import ConfirmDialog, ImageViewer, InputDialog, ProviderDialog
from .widgets import (
    CardGrid, ComboBox, ElideLabel, EmptyState, ModelCard, ProgressLine, SearchField,
    Spinner, StarListWidget, TranscriptView, TwoLineDelegate,
)

# 分流落点：kind → 应用 id。属于宿主认知（应用由注册表发现），不放进 core。
CAPTURE_PAGES = {"note": "notes", "memo": "memo"}


class SystemPage:
    """系统页（不属于应用平台）：导航条目接口与 AppEntry 对齐。"""

    kind = "system"

    def __init__(self, pid, icon, name, title, placeholder="", searchable=True):
        self.id = pid
        self.icon = icon
        self.name = name
        self.title = title
        self.placeholder = placeholder
        self.searchable = searchable
        self.plugin = None

    @property
    def label(self):
        return f"{self.icon}  {self.name}"


SYSTEM_PAGES = [
    SystemPage("fav", "⭐", "收藏", "收藏", "搜索收藏"),
    SystemPage("models", "🤖", "模型", "模型管理", "搜索 Provider / 模型"),
    SystemPage("apps", "🧩", "应用", "应用管理", "搜索应用"),
    SystemPage("set", "⚙", "设置", "设置", "", searchable=False),
]


def _log_app_lines(lines):
    """应用加载问题写 app.log（不弹窗），同时打到 stderr 便于排错。"""
    if not lines:
        return
    try:
        config.APP_DIR.mkdir(parents=True, exist_ok=True)
        with open(config.APP_DIR / "app.log", "a", encoding="utf-8") as f:
            for ln in lines:
                f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} [apps] {ln}\n")
    except Exception:
        pass
    for ln in lines:
        print(f"[apps] {ln}", file=sys.stderr)


class MainWindow(FramelessWindow):
    def __init__(self, controller):
        super().__init__(controller, title="uTopilot", subtitle="",
                         controls=None,                     # 品牌已在左侧导航，标题栏会重复
                         min_size=config.MAIN_MIN, resizable=True)
        self.setObjectName("Root")
        self._page = "chat"
        self._query = ""
        self._sessions = []
        self._sess_map = {}
        self._sess_gone = set()        # 已确认删除的会话 id（负缓存，避免每条收藏反复读盘）
        self._favs = []
        self._folders = []
        self._cur_sid = ""
        self._syncing = False          # 防止「选中 → load → 列表重建 → 再选中」回环
        self._expect_conv = False      # 首页态提交瞬间屏蔽 sid="" 弹回（W1-C0）
        self.probe_worker = None

        # 预览里的图会按栏宽缩小、长图只显示上段，点一下要看原图（RD-13）。
        # 内核（app/core/uikit.py）不能 import ui，所以由宿主把查看器装配进去。
        uikit.set_image_viewer(lambda img, parent: ImageViewer(img, parent).exec_())

        # ---------- 应用注册表（PRD APP-R5） ----------
        # 内置问答排最前；组件应用按 manifest.order 升序；系统页固定在后。
        self.registry = registry.discover(logger=lambda t: _log_app_lines([t]))
        self.ai = getattr(controller, "ai", None) or AIGateway(self)
        # 文字 surface 注册表：全场一份，应用经 AppContext 往里注册（§19 TA-2）
        self.text_hub = TextHub()
        # 文字助手宿主壳：选中浮条 / 结果卡 / 事件编排（§19 TA-6）。
        # 它自己装 app 级事件过滤器，所以全场只能有一个——多建一个就会两个浮条同时弹。
        self.assist = AssistHost(self, hub=self.text_hub, toast=self.toast)
        chat_entry = registry.AppEntry(
            manifest=registry.Manifest(
                id="chat", name="问答", icon="💬", order=10,
                description="与大模型对话，支持模板与多轮上下文",
                placeholder="搜索问答内容"),
            kind=registry.CORE, factory=self._build_chat_page)
        self.app_entries = [chat_entry] + self.registry.components()
        self.sys_entries = list(SYSTEM_PAGES)
        self.page_entries = self.app_entries + self.sys_entries
        self._entry_map = {e.id: e for e in self.page_entries}
        self._pages = {}               # id -> 已构造的页面
        self._page_index = {}          # id -> stack 索引

        # ---------- 提示词中枢（PRD §18.5） ----------
        # 提示词归属于应用而不是平台：每个应用一份，管理界面按应用分组。
        self.prompt_hub = PromptHub([(e.id, e.name, e.icon) for e in self.app_entries])
        self._tpl_scope = ""           # 提示词页当前筛选的应用（"" = 全部）

        root = QHBoxLayout(self.content)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self._build_nav())

        right = QWidget(self.content)
        rv = QVBoxLayout(right)
        rv.setContentsMargins(0, 0, 0, 0)
        rv.setSpacing(0)
        rv.addWidget(self._build_topbar())
        self.stack = QStackedWidget(right)
        rv.addWidget(self.stack, 1)
        rv.addWidget(self._build_status())
        root.addWidget(right, 1)

        # 系统页与问答页随启动构造；组件应用先放占位页，首次进入才构造（APP-R3）
        built = {
            "chat": self._build_chat_page(),
            "fav": self._build_fav_page(),
            "models": self._build_model_page(),
            "apps": self._build_apps_page(),
            "set": self._build_set_page_wrapped(),
        }
        for entry in self.page_entries:
            if entry.id in built:
                page = built[entry.id]
                self._pages[entry.id] = page
            else:
                page = QWidget(self.stack)
            self._page_index[entry.id] = self.stack.addWidget(page)

        self.restore_geometry("mainWin", config.MAIN_SIZE)
        self._bind()
        self.goto("chat")
        self.load_sessions()
        self.load_favorites()
        self.load_apps()
        self.load_providers()
        if self.registry.problems:
            QTimer.singleShot(800, lambda: self.toast(
                f"{len(self.registry.problems)} 个应用加载失败，详见 app.log", "warn"))

    # ================= 应用页装配 =================
    def _entry(self, page_id):
        return self._entry_map.get(page_id)

    def app_context(self, app_id):
        """组件应用的运行期上下文：只暴露窄接口，不传窗口/控制器（APP-R10）。"""
        from ..core import storage
        from ..core.settings import AppSettings
        return AppContext(
            app_id=app_id,
            app_dir=registry.APPS_DIR / app_id,
            data_dir=storage.app_data_dir(app_id),
            ai=self.ai,
            prompts=self.prompt_hub.store(app_id),
            settings=AppSettings(app_id),
            text_ai=self.text_hub,
            text_menu=self.assist.menu_for,
            text_actions=self.assist.actions_for,
            _toast=self.toast,
            _open_page=lambda p: self.goto(p),
            _open_app_hub=self._open_app_hub_from_app,
            _log=lambda t: _log_app_lines([t]),
        )

    def _copy_data_dir(self):
        QApplication.clipboard().setText(str(config.DATA_DIR))
        self.toast("已复制数据目录")

    def _open_app_hub_from_app(self, app_id, part=0):
        """应用内 `⚙` 走这里：来源记成当前页，返回按钮就回到那个应用（AL-7）。"""
        origin = self._page if self._page != "apps" else ""
        self.open_app_hub(app_id, part, origin=origin)

    def _ensure_page(self, page_id):
        """懒构造组件应用页面，并把占位页替换掉。"""
        if page_id in self._pages:
            return self._pages[page_id]
        entry = self._entry(page_id)
        if entry is None:
            return None
        page = entry.page(self.app_context(page_id))
        idx = self._page_index[page_id]
        placeholder = self.stack.widget(idx)
        self.stack.insertWidget(idx, page)
        if placeholder is not None:
            self.stack.removeWidget(placeholder)
            placeholder.deleteLater()
        self._pages[page_id] = page
        return page

    # ================= 统一输入（§20） =================
    def capture(self, kind, text, title=""):
        """把一段文本交给对应应用落库，返回 `(id, 展示标题)`。"""
        page_id = CAPTURE_PAGES.get(kind)
        if not page_id:
            raise ValueError(f"未知的落点：{kind}")
        page = self._ensure_page(page_id)
        if page is None or not hasattr(page, "ingest"):
            raise RuntimeError(f"{page_id} 页面不可用")
        return page.ingest(text, title=title)

    def open_capture(self, kind, item_id):
        """回执「打开」：切到对应应用并选中该条。返回是否真的打开了。"""
        page_id = CAPTURE_PAGES.get(kind) or ""
        page = self._ensure_page(page_id)
        if page is None or not hasattr(page, "reveal"):
            self.toast("这个应用暂时打不开", "warn")
            return False
        self.goto(page_id)
        page.reveal(item_id)
        return True

    def delete_capture(self, kind, item_id):
        """回执「撤销」：删掉刚创建的条目（幂等）。"""
        page_id = CAPTURE_PAGES.get(kind) or ""
        if not page_id:
            return False
        page = self._pages.get(page_id) or self._ensure_page(page_id)
        if page is None or not hasattr(page, "discard"):
            return False
        return bool(page.discard(item_id))

    def _activate_page(self, page_id):
        entry = self._entry(page_id)
        page = self._pages.get(page_id)
        if page is None:
            return
        if entry is not None and entry.plugin is not None:
            entry.plugin.on_activate(page)
        elif hasattr(page, "on_activate"):
            page.on_activate()

    def _deactivate_page(self, page_id):
        entry = self._entry(page_id)
        page = self._pages.get(page_id)
        if page is None:
            return
        if entry is not None and entry.plugin is not None:
            entry.plugin.on_deactivate(page)
        elif hasattr(page, "on_deactivate"):
            page.on_deactivate()

    def refresh_theme(self):
        """主题切换后让所有已构造页面重渲染（APP-R7）。"""
        for page in self._pages.values():
            if hasattr(page, "apply_theme"):
                try:
                    page.apply_theme()
                except Exception:
                    pass
        card = getattr(self, "text_ai_stats", None)
        if card is not None:
            card.apply_theme()          # 条形颜色在 paint 时才读 token
        # 浮层不在页面树里，得单独刷：结果卡里是 Markdown 渲染，切暗色后
        # 不重绘就是一块白底黑字压在深色界面上。
        try:
            self.assist.review.body.apply_theme()
            # 就地建议的灰字按 token 取色，主题切换后要重画（TA-15）
            self.assist.ghost.retheme()
        except Exception:
            pass

    # ================= 骨架 =================
    def _build_nav(self):
        nav = QWidget(self.content)
        nav.setObjectName("Nav")
        nav.setFixedWidth(220)
        v = QVBoxLayout(nav)
        v.setContentsMargins(12, 14, 12, 10)
        v.setSpacing(4)

        head = QHBoxLayout()
        head.setSpacing(8)
        badge = brand.badge(24, nav)
        head.addWidget(badge)
        name = QLabel("uTopilot", nav, objectName="LogoName")
        head.addWidget(name)
        head.addStretch(1)
        v.addLayout(head)
        v.addSpacing(14)

        self.nav_group = QButtonGroup(self)
        self.nav_group.setExclusive(True)
        self.nav_btns = {}

        def section(title):
            lab = QLabel(title, nav, objectName="NavSection")
            v.addWidget(lab)

        def item(entry):
            b = QPushButton(entry.label, nav, objectName="NavItem")
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.setFixedHeight(38)
            # 侧栏宽度写死 220px，应用名一长就会被硬切（QPushButton 不省略）；
            # 全名至少要在 tooltip 里能看到，自检里另有「导航文案不得超宽」断言。
            desc = getattr(getattr(entry, "manifest", None), "description", "") or ""
            b.setToolTip(f"{entry.name}\n{desc}".strip() if desc else entry.name)
            self.nav_group.addButton(b)
            self.nav_btns[entry.id] = b
            v.addWidget(b)

        section("应用")
        for entry in self.app_entries:
            item(entry)
        v.addSpacing(8)
        section("系统")
        for entry in self.sys_entries:
            item(entry)
        v.addStretch(1)

        div = QFrame(nav, objectName="NavDivider")
        div.setFixedHeight(1)
        v.addWidget(div)
        v.addSpacing(6)
        ver = QLabel(f"v{config.VERSION}", nav, objectName="NavVer")
        v.addWidget(ver)
        return nav

    def _build_topbar(self):
        bar = QWidget(self.content)
        bar.setObjectName("TopBar")
        bar.setFixedHeight(56)
        self.topbar = bar
        h = QHBoxLayout(bar)
        h.setContentsMargins(18, 0, 12, 0)
        h.setSpacing(10)
        self.page_title = QLabel("问答", bar, objectName="PageTitle")
        h.addWidget(self.page_title)
        h.addStretch(1)
        # 顶栏搜索也是同一枚控件（IN-5）：单行版、不带模板下拉 —— 这里要的是
        # 「找东西」而不是「选模板」，摆个下拉只会把 240px 的宽度再切走一半。
        # 外壳负责边框与焦点，SearchEdit 仍是内部编辑区（Esc 两次清空 / 失焦）。
        self.search = SearchField(
            bar, mode="single", show_combo=False, line_cls=SearchEdit, h=36,
            placeholder=self._entry("chat").placeholder)
        self.search.setFixedWidth(240)
        self.search.setClearButtonEnabled(True)
        h.addWidget(self.search)
        # 主窗不画标题栏（品牌只在左侧导航出现一次），窗口按钮与拖动区落在顶栏
        self.win_controls = WindowControls(self, parent=bar)
        h.addWidget(self.win_controls)
        WindowDrag(bar, self)
        return bar

    def _build_status(self):
        self.status = QLabel("", self.content)
        self.status.setObjectName("StatusBar")
        self.status.setFixedHeight(26)
        self.status.setContentsMargins(18, 0, 16, 0)
        self._status_timer = QTimer(self)
        self._status_timer.setSingleShot(True)
        self._status_timer.timeout.connect(lambda: self.status.setText(""))
        return self.status

    def _bind(self):
        for entry in self.page_entries:
            self.nav_btns[entry.id].clicked.connect(
                lambda _, k=entry.id: self.goto(k))
        self.search.textChanged.connect(self._on_search)

    # ================= 页签切换 =================
    def goto(self, page, session_id=None, provider_id=None):
        entry = self._entry(page) or self._entry("chat")
        page = entry.id
        if page != self._page:
            self._deactivate_page(self._page)      # 离开前让应用落盘（NS-4 / MM-3）
            self._page = page
        self.nav_btns[page].setChecked(True)
        self._ensure_page(page)
        self.stack.setCurrentIndex(self._page_index[page])
        self.page_title.setText(getattr(entry, "title", entry.name))
        self.search.setVisible(entry.searchable)
        if page == "set":
            # 勾选框可能在页面构造之后被托盘 / 球右键改过状态；进页再对齐一次，
            # 不靠「用户切走再切回来」才看见真相（W4-R11 唯一状态真源）。
            self.sync_ball_setting()
            card = getattr(self, "text_ai_stats", None)
            if card is not None:
                card.refresh()          # 进设置页才读盘，不常驻轮询（TA-16）
        if entry.searchable:
            self.search.setPlaceholderText(entry.placeholder)
        if page == "apps":
            # 应用页可能是「卡片总览」也可能是「某个应用的面板」（AL-2）：
            # 有 pending 请求就挂面板，否则退回总览并清掉上一张面板。
            self._sync_apps_view()
        elif self.apps_panel is not None:
            self._unmount_hub()          # 离开应用页 = 关掉面板，避免留着一个隐藏的面板
        if page == "chat" and session_id:
            self.select_session(session_id)
        if page == "models" and provider_id:
            self.select_provider(provider_id)
        if entry.searchable:
            self._apply_search(self.search.text())
        if page == "chat":
            # 双态归位（W1-C0）：有会话或正在检索进会话态，否则回首页态
            if self._cur_sid or self.search.text().strip():
                self._show_chat_conv()
            else:
                self._show_chat_home()
        self._activate_page(page)

    def select_provider(self, provider_id):
        """选中指定 Provider（W6-R17 定位）；找不到则退回第一行。"""
        if self.prov_list.count() == 0:
            self.load_providers()
        for i in range(self.prov_list.count()):
            if self.prov_list.item(i).data(Qt.UserRole) == provider_id:
                self.prov_list.setCurrentRow(i)
                return True
        if self.prov_list.count():
            self.prov_list.setCurrentRow(0)
        return False

    def _on_search(self, text):
        self._query = text
        # 首页态下开始检索：自动切到会话态让命中列表可见（W1-C10）
        if (self._page == "chat" and text
                and self.chat_stack.currentWidget() is self.home_page):
            self._show_chat_conv()
        self._apply_search(text, announce=True)

    def _apply_search(self, q, announce=False):
        if self._page == "chat":
            self._render_sessions(q)
        elif self._page == "fav":
            self._render_favs(q)
        elif self._page == "models":
            self._filter_models(q)
        elif self._page == "apps":
            if self.apps_panel is None:      # 面板态没有卡片可过滤
                self._filter_apps(q)
        else:
            # 组件应用：宿主只转发关键词，过滤规则归应用自己（APP-R6）
            page = self._pages.get(self._page)
            hits = page.on_search(q) if page is not None and hasattr(page, "on_search") else None
            if announce and q.strip() and isinstance(hits, int):
                self.toast(f"匹配 {hits} 项" if hits else "无匹配结果",
                           "info" if hits else "warn")

    def toast(self, text, kind="info"):
        # 走 QSS 的属性选择器，避免在这里硬编码主题色（暗色切换后不再残色）
        self.status.setProperty("kind", kind)
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)
        self.status.setText("  " + text)
        self._status_timer.start(2600)

    def closeEvent(self, e):
        self.save_geometry("mainWin")
        self._deactivate_page(self._page)      # 隐藏前让当前应用落盘
        self.assist.detach()                   # 摘掉 app 级事件过滤器，免得窗口没了还在收事件
        e.ignore()
        self.hide()                      # W1-R2：关闭 = 隐藏到托盘
        self.c.on_main_hidden()

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
            if self.search.text():
                self.search.clear()
            else:
                self.search.clearFocus()
            return
        if e.key() == Qt.Key_N and e.modifiers() & Qt.ControlModifier:
            self._new_session()
            return
        if e.key() == Qt.Key_K and e.modifiers() & Qt.ControlModifier:
            self.search.setFocus()
            self.search.selectAll()
            return
        if e.key() == Qt.Key_W and e.modifiers() & Qt.ControlModifier:
            self.hide()
            return
        super().keyPressEvent(e)

    # ================= 问答页 =================
    def _build_chat_page(self):
        """问答页双态（W1-C0）：首页态（居中输入）→ 会话态（列表 + 详情）。"""
        page = QWidget(self.content)
        v = QVBoxLayout(page)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        self.chat_stack = QStackedWidget(page)
        v.addWidget(self.chat_stack)
        self.home_page = self._build_chat_home()
        self.conv_page = self._build_chat_conv()
        self.chat_stack.addWidget(self.home_page)
        self.chat_stack.addWidget(self.conv_page)
        return page

    def _build_chat_home(self):
        """首页态：不显示会话列表，只留居中的大输入控件（W1-C0）。"""
        home = QWidget(self.content)
        v = QVBoxLayout(home)
        v.setContentsMargins(24, 0, 24, 48)
        v.setSpacing(14)
        v.addStretch(5)

        title = QLabel("有什么可以帮你？", home, objectName="HomeTitle")
        title.setAlignment(Qt.AlignCenter)
        v.addWidget(title)

        # 双行输入控件（W1-C14 / v3.39）：第一行纯编辑区，第二行左侧「Enter 发送…」
        # 提示、右侧模板下拉。旧版把下拉单独摆一行、右侧留一块 96px 空占位去跟发送
        # 按钮对齐——窗口宽度一变就错位，而且「提示」「下拉」「输入」三样各占一行，
        # 视线要在三行之间来回跳。并成一块后，输入与选模板在同一个框里。
        row = QHBoxLayout()
        row.setSpacing(10)
        row.addStretch(1)
        self.home_field = SearchField(
            home, mode="double",
            placeholder="输入问题或要记的事，Enter 发送…",
            # 提示只留两条最常用的：三件事挤一行时，窗口一窄就先省掉最后一条，
            # 被省掉的那条等于没写（划词入口在空态说明与设置页里都有）。
            hint="Enter 发送 · Alt+Space 统一输入")
        self.home_field.setMinimumWidth(420)
        self.home_field.setMaximumWidth(760)
        self.home_field.setFocusPolicy(Qt.StrongFocus)
        self.home_field.submitted.connect(lambda _t: self._ask_from_home())
        row.addWidget(self.home_field, 4)
        self.home_send = QPushButton("提问", home, objectName="Primary")
        self.home_send.setFixedHeight(44)
        self.home_send.setFixedWidth(96)
        self.home_send.clicked.connect(self._ask_from_home)
        row.addWidget(self.home_send, 0, Qt.AlignVCenter)
        row.addStretch(1)
        v.addLayout(row)

        # 旧字段继续指向同一个控件：home_input 是编辑区、home_tpl 是框内下拉，
        # 外部调用点（含自检）不必跟着改名字。
        self.home_input = self.home_field.line
        self.home_tpl = self.home_field.combo
        self.home_input.installEventFilter(self)   # 分类期间 Esc 取消（CD-1）
        self.home_tpl.currentIndexChanged.connect(self._on_home_tpl)

        # 进列表的显式入口（W1-C13 / v3.36）：从前首页态只能靠「在搜索框敲字」才
        # 跳得到会话列表，等于没有入口。无记录时整枚按钮不显示，不摆死按钮。
        hrow = QHBoxLayout()
        hrow.addStretch(1)
        self.home_history = QPushButton("", home, objectName="Ghost")
        self.home_history.setCursor(Qt.PointingHandCursor)
        self.home_history.clicked.connect(self.open_session_list)
        hrow.addWidget(self.home_history)
        hrow.addStretch(1)
        v.addLayout(hrow)
        v.addStretch(6)
        return home

    def _build_chat_conv(self):
        """会话态：左会话列表（仅分隔线，无卡片嵌套）+ 右详情与追问输入条。"""
        conv = QWidget(self.content)
        h = QHBoxLayout(conv)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(0)

        left = QWidget(conv)
        left.setFixedWidth(300)
        left.setObjectName("SessPanel")
        lv = QVBoxLayout(left)
        lv.setContentsMargins(10, 10, 10, 10)
        lv.setSpacing(8)

        head = QHBoxLayout()
        self.sess_count = QLabel("0 条记录", left, objectName="Tiny")
        head.addWidget(self.sess_count)
        head.addStretch(1)
        new_btn = QPushButton("＋ 新建", left, objectName="GhostMini")
        new_btn.clicked.connect(self._new_session)
        head.addWidget(new_btn)
        lv.addLayout(head)

        self.sess_list = StarListWidget(left, objectName="SessList")
        # 会话列表三段式（W1-C2 / TH-15，v3.23 恢复图标块）；
        # 行尾星标用于整段会话收藏 / 取消收藏（W1-C12）
        self.sess_list.setItemDelegate(
            TwoLineDelegate(self.sess_list, show_icon=True, show_star=True))
        self.sess_list.setSelectionMode(QAbstractItemView.SingleSelection)
        self.sess_list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.sess_list.customContextMenuRequested.connect(self._sess_menu)
        self.sess_list.currentItemChanged.connect(self._on_sess_selected)
        self.sess_list.star_clicked.connect(self._on_star_clicked)
        lv.addWidget(self.sess_list, 1)

        self.sess_empty = EmptyState("🗂", "还没有问答记录",
                                     "在下方输入问题，或用 Alt+Space 快速提问", left)
        lv.addWidget(self.sess_empty)
        h.addWidget(left)

        self.chat = ChatPanel(self.c, source="main", input_on_top=False,
                             show_meta=False, assist=self.assist)
        self.chat.toast.connect(self.toast)
        self.chat.need_error.connect(lambda err: self.c.error_center.show(err, self))
        self.chat.session_changed.connect(self._on_chat_session_changed)
        self.chat.busy_changed.connect(lambda b: None)
        h.addWidget(self.chat, 1)

        self._render_sessions()
        return conv

    # ---------- 首页态 / 会话态切换（W1-C0） ----------
    def _show_chat_home(self):
        self._reload_home_tpl()      # 以会话面板当前选择为准回填（双向同步之一）
        self._sync_home_history()
        self.chat_stack.setCurrentWidget(self.home_page)
        QTimer.singleShot(0, self.home_input.setFocus)

    def _show_chat_conv(self):
        self.chat_stack.setCurrentWidget(self.conv_page)

    def open_session_list(self):
        """首页态 → 会话态：进列表并打开最近一条（W1-C13）。"""
        if self.sess_list.count() == 0:
            self.load_sessions()                  # 可能刚在别处新增/删过
        if self.sess_list.count() == 0:
            self.toast("还没有问答记录，先在下面提一个问题", "info")
            return
        self._show_chat_conv()
        first = self.sess_list.item(0).data(Qt.UserRole)
        if (self.chat.session or {}).get("id") != first:
            self.select_session(first)            # 右栏直接有内容，不留半张空页

    def _sync_home_history(self):
        """首页「全部问答」入口的文案与显隐（W1-C13）：条数取全部会话，不随检索变化。"""
        if not hasattr(self, "home_history"):
            return
        n = len(self._sessions)
        self.home_history.setText(f"全部问答 · {n} 条")
        self.home_history.setToolTip(f"打开问答列表，共 {n} 条记录")
        self.home_history.setVisible(n > 0)       # 无记录时整枚不显示，不摆死按钮

    def _reload_home_tpl(self):
        """首页模板下拉与右侧会话面板同源（W1-C0 / v3.25）。"""
        if not hasattr(self, "home_tpl") or not hasattr(self, "chat"):
            return
        cur = self.chat.tpl.currentData()
        self.home_tpl.blockSignals(True)
        self.home_tpl.clear()
        for t in store.get_templates():
            star = "★ " if t.get("is_default") else ""
            self.home_tpl.addItem(f"{star}{t.get('icon', '💬')} {t.get('name', '')}", t.get("id"))
        i = self.home_tpl.findData(cur)
        if i < 0:
            d = store.get_default_template()
            i = self.home_tpl.findData(d["id"]) if d else 0
        self.home_tpl.setCurrentIndex(max(0, i))
        self.home_tpl.blockSignals(False)

    def _on_home_tpl(self, i):
        """首页改模板 → 立即同步到会话面板（双向同步之二）。"""
        tid = self.home_tpl.itemData(i)
        j = self.chat.tpl.findData(tid)
        if j >= 0 and j != self.chat.tpl.currentIndex():
            self.chat.tpl.blockSignals(True)   # chat.tpl 未挂业务信号，屏蔽防回环
            self.chat.tpl.setCurrentIndex(j)
            self.chat.tpl.blockSignals(False)

    def _ask_from_home(self):
        """首页态提交：交给统一分流（§20）；宿主没有分流能力时退回直接问答。"""
        q = self.home_input.text().strip()
        if not q:
            self.home_input.setFocus()
            return
        submit = getattr(self.c, "submit_home", None)
        if callable(submit):
            submit(q)
        else:
            self.ask_from_home_now(q)

    def ask_from_home_now(self, q):
        """按问答处理：切到会话态，按新会话提问；被拦截（无模型/无密钥）则留在首页。"""
        q = (q or "").strip()
        if not q:
            return False
        # new_session 会先 detach（发 sid=""），别因此被弹回首页态
        self._expect_conv = True
        try:
            ok = self.chat.ask(q, new_session=True)
        finally:
            self._expect_conv = False
        if ok:
            self._show_chat_conv()
            self.home_input.clear()
        else:
            self._show_chat_home()      # 输入保留，便于按建议处理后重发
        return ok

    def set_home_routing(self, on):
        """分类期间锁住首页输入（CD-1）：只读 + 发送键禁用 + 占位说明。"""
        on = bool(on)
        if on and not getattr(self, "_home_placeholder", ""):
            self._home_placeholder = self.home_input.placeholderText()
        self.home_input.setReadOnly(on)
        self.home_send.setEnabled(not on)
        self.home_send.setText("…" if on else "提问")
        if on:
            self.home_input.setPlaceholderText("正在判断去向…")
        elif getattr(self, "_home_placeholder", ""):
            self.home_input.setPlaceholderText(self._home_placeholder)

    def eventFilter(self, obj, ev):
        """首页分类期间按 Esc = 取消分类、保留原文、解锁（CD-1）。"""
        if (obj is self.home_input and ev.type() == QEvent.KeyPress
                and ev.key() == Qt.Key_Escape and self.home_input.isReadOnly()):
            cancel = getattr(self.c, "cancel_home", None)
            if callable(cancel):
                cancel()
            return True
        return super().eventFilter(obj, ev)

    def home_captured(self, kind, title, item_id):
        """首页输入被判为笔记 / 备忘：清空输入、提示并按需切页（CD-9）。

        只有用户此刻仍停在**首页态**、且主窗是活动窗口时才切页；分类结果晚到时
        用户可能已经进了会话、打开了快速条或走开了——这时只落库 + 提示，不抢焦点。
        """
        self.home_input.clear()
        label = "笔记" if kind == "note" else "备忘"
        visible = self.isVisible() and not self.isMinimized()
        if visible:
            self.toast(f"已存为{label}《{title}》", "ok")
        on_home = (self._page == "chat"
                   and getattr(self, "chat_stack", None) is not None
                   and self.chat_stack.currentWidget() is self.home_page)
        foreground = (self.isActiveWindow()
                      and QApplication.applicationState() == Qt.ApplicationActive)
        if visible and on_home and foreground:
            return self.open_capture(kind, item_id)
        return False

    def load_sessions(self):
        self._sessions = store.get_sessions()
        self._sess_map = {s["id"]: s for s in self._sessions}
        self._sess_gone.clear()
        self._render_sessions()

    def _render_sessions(self, q=""):
        self.sess_list.blockSignals(True)
        self.sess_list.clear()
        t = theme.tokens()
        fav_sids = {f.get("session_id") for f in store.get_favorites()
                    if f.get("scope") == "session"}
        shown = 0
        for s in self._sessions:
            hit, snip = search.session_hit(s, q) if q else (True, "")
            if not hit:
                continue
            title = (s.get("title") or "未命名对话").strip()[:40]
            if q and snip:
                sub = search.highlight(snip, q, t["primary"])
            else:
                src = config.SOURCE_LABEL.get(s.get("source"), "主窗口")
                sub = f"{src} · {len(s.get('rounds') or [])} 轮"
            it = QListWidgetItem(title)
            it.setData(Qt.UserRole, s["id"])
            it.setData(Qt.UserRole + 1, sub)
            it.setData(Qt.UserRole + 4, s["id"] in fav_sids)
            self.sess_list.addItem(it)
            shown += 1
        self.sess_list.blockSignals(False)
        total = len(self._sessions)
        self.sess_count.setText(f"匹配 {shown} 项 / 共 {total} 项" if q else f"{total} 条记录")
        self.sess_empty.setVisible(shown == 0)
        self.sess_empty.set_text(
            "🔍" if q else "🗂",
            f"没有匹配「{q}」的问答" if q else "还没有问答记录",
            "换个关键词，或点右侧「清空搜索」" if q else "在下方输入问题，或用 Alt+Space 快速提问",
        )
        self.sess_list.setVisible(shown > 0)
        self._sync_home_history()          # 首页入口的条数跟着变（W1-C13）
        if q and shown == 0:
            self.toast(f"没有匹配「{q}」的问答", "warn")
        if self._cur_sid:
            self.select_session(self._cur_sid, silent=True)

    def select_session(self, sid, silent=False):
        self._cur_sid = sid
        for i in range(self.sess_list.count()):
            it = self.sess_list.item(i)
            if it.data(Qt.UserRole) == sid:
                self.sess_list.setCurrentItem(it)
                if not silent:
                    self.chat.load(sid)
                return

    def _on_sess_selected(self, cur, prev):
        if cur is None or self._syncing:
            return
        sid = cur.data(Qt.UserRole)
        if sid == self._cur_sid and (self.chat.session or {}).get("id") == sid:
            return
        self._cur_sid = sid
        self._syncing = True
        try:
            self.chat.load(sid)
        finally:
            self._syncing = False
        if sid:
            self._show_chat_conv()      # load 的 session_changed 被 _syncing 屏蔽，这里显式切态

    def _on_chat_session_changed(self, sid):
        if self._syncing:
            return                     # 由 load 引发，无需回灌列表
        if not sid and self._expect_conv:
            return                     # 首页态提交瞬间：detach 发出的空 sid 不弹回首页
        self._cur_sid = sid
        # 双态跟随会话（W1-C0）：有会话在会话态，无会话回首页态
        if sid:
            self._show_chat_conv()
        else:
            self._show_chat_home()
        self.load_sessions()
        if sid:
            self.select_session(sid, silent=True)

    def _new_session(self):
        self._cur_sid = ""
        self.sess_list.clearSelection()
        self.chat.new_session()
        self._show_chat_home()
        self.toast("已开始新的问答", "info")

    def _sess_menu(self, pos):
        it = self.sess_list.itemAt(pos)
        if it is None:
            return
        sid = it.data(Qt.UserRole)
        faved = store.get_session_favorite(sid) is not None
        m = QMenu(self)
        m.addAction("查看这次问答").triggered.connect(lambda: self.select_session(sid) or self.chat.load(sid))
        m.addAction("取消收藏" if faved else "★ 收藏这个会话").triggered.connect(
            lambda: self.toggle_session_favorite(sid))
        m.addSeparator()
        m.addAction("删除这次问答").triggered.connect(lambda: self._delete_session(sid))
        m.exec_(self.sess_list.mapToGlobal(pos))

    # ---------- 整段会话收藏 / 取消收藏（W1-C12） ----------
    def _on_star_clicked(self, it):
        if it is not None:
            self.toggle_session_favorite(it.data(Qt.UserRole))

    @staticmethod
    def _session_text(s, limit=20000):
        """把整段会话拼成可收藏、可检索的文本（问题 + 答案逐轮拼接）。"""
        bits = [(s.get("title") or "未命名对话").strip()]
        for r in s.get("rounds") or []:
            q = (r.get("question") or "").strip()
            a = (r.get("answer_md") or "").strip()
            if q:
                bits.append(f"Q：{q}")
            if a:
                bits.append(a)
        return "\n\n".join(b for b in bits if b)[:limit]

    def toggle_session_favorite(self, sid):
        """会话列表的星标动作：已收藏则取消，未收藏则整段存进默认收藏夹。"""
        s = store.get_session(sid) or next(
            (x for x in self._sessions if x.get("id") == sid), None)
        if s is None:
            self.toast("该会话已被删除", "warn")
            return
        if store.get_session_favorite(sid):
            n = store.remove_session_favorite(sid)
            self.load_favorites()
            self.load_sessions()
            self.toast("已取消收藏" if n <= 1 else f"已取消收藏（清理 {n} 条）", "ok")
            return
        store.add_favorite({
            "scope": "session",
            "note": self._session_text(s),
            "session_id": sid,
            "folder_id": "default",
            "title": s.get("title") or "",
        })
        self.load_favorites()
        self.load_sessions()
        self.toast("★ 已收藏到「默认收藏夹」", "ok")

    def _sess_row(self, sid):
        """会话在当前列表里的行号（被检索过滤掉则 -1）。"""
        for i in range(self.sess_list.count()):
            if self.sess_list.item(i).data(Qt.UserRole) == sid:
                return i
        return -1

    def _sess_id_at(self, row):
        """取第 row 行；越界取首/末行（row<0 表示原项不在可见列表里，退到首行）。"""
        n = self.sess_list.count()
        if n == 0:
            return ""
        return self.sess_list.item(min(max(row, 0), n - 1)).data(Qt.UserRole)

    def _delete_session(self, sid):
        dlg = ConfirmDialog("删除问答", "删除后不可恢复，确定删除这条问答记录吗？", "删除", self)
        if dlg.exec_() != dlg.Accepted:
            return
        row = self._sess_row(sid)                      # 删之前记下位置，删完按新列表接续
        viewing = sid == self._cur_sid or (self.chat.session or {}).get("id") == sid
        store.delete_session(sid)
        self.load_sessions()
        if viewing:
            # 删的正是在看的那条：先把面板清空（含停止生成；`_run_ctx` 指向已删会话，
            # 迟到的 aborted 会被判为「不归我」而落空，不会把残轮次写进接续的那条），
            # 再自动接续相邻会话，**留在列表里**（W1-C4）；一条不剩才回首页态（W1-C0）。
            # 两条路都不许把用户直接扔回搜索主页。
            self._syncing = True                       # 压住 new_session 发出的空 sid
            try:
                self.chat.new_session()
            finally:
                self._syncing = False
            keep = self._sess_id_at(row)
            if keep:
                self.select_session(keep)              # 载入相邻项并切回会话态
            else:
                self._cur_sid = ""
                self._show_chat_home()
        self.toast("已删除", "ok")

    # ================= 收藏页（W1-F，v3.22：与问答页同构的左右分栏） =================
    def _build_fav_page(self):
        page = QWidget(self.content)
        h = QHBoxLayout(page)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(0)

        # ---------- 左栏：收藏夹过滤 + 收藏列表（与会话列表同一套样式） ----------
        left = QWidget(page)
        left.setFixedWidth(300)
        left.setObjectName("SessPanel")
        lv = QVBoxLayout(left)
        lv.setContentsMargins(10, 10, 10, 10)
        lv.setSpacing(8)

        self.folder = ComboBox(left)
        self.folder.currentIndexChanged.connect(lambda _: self._render_favs(self._query))
        lv.addWidget(self.folder)

        row = QHBoxLayout()
        row.setSpacing(8)
        self.fav_count = QLabel("", left, objectName="Tiny")
        row.addWidget(self.fav_count)
        row.addStretch(1)
        add = QPushButton("＋ 收藏夹", left, objectName="GhostMini")
        add.clicked.connect(self._new_folder)
        row.addWidget(add)
        lv.addLayout(row)

        self.fav_list = QListWidget(left, objectName="SessList")
        self.fav_list.setItemDelegate(TwoLineDelegate(self.fav_list, show_icon=True))
        self.fav_list.setSelectionMode(QAbstractItemView.SingleSelection)
        self.fav_list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.fav_list.customContextMenuRequested.connect(self._fav_menu)
        self.fav_list.currentItemChanged.connect(lambda *_: self._show_fav_detail(self._cur_fav(True)))
        self.fav_list.itemDoubleClicked.connect(lambda _it: self._open_fav_session())
        lv.addWidget(self.fav_list, 1)

        self.fav_empty = EmptyState("⭐", "暂无收藏",
                                    "点问答列表行尾的 ★ 或会话面板「★ 收藏」即可保存", left)
        lv.addWidget(self.fav_empty)
        h.addWidget(left)

        # ---------- 右栏：详情（W1-F10 / W1-F11） ----------
        right = QWidget(page)
        rv = QVBoxLayout(right)
        rv.setContentsMargins(18, 12, 18, 12)
        rv.setSpacing(10)

        head = QHBoxLayout()
        head.setSpacing(8)
        col = QVBoxLayout()
        col.setSpacing(3)
        self.fav_title = ElideLabel("", right, objectName="FavTitle")
        self.fav_meta = ElideLabel("", right, objectName="FavMeta")
        col.addWidget(self.fav_title)
        col.addWidget(self.fav_meta)
        head.addLayout(col, 1)

        self.fav_open = QPushButton("在问答中打开", right, objectName="Primary")
        self.fav_open.clicked.connect(self._open_fav_session)
        head.addWidget(self.fav_open)
        self.fav_copy = QPushButton("复制", right, objectName="Ghost")
        self.fav_copy.clicked.connect(self._copy_fav)
        head.addWidget(self.fav_copy)
        self.fav_del = QPushButton("删除", right, objectName="Danger")
        self.fav_del.clicked.connect(self._delete_fav)
        head.addWidget(self.fav_del)
        rv.addLayout(head)

        self.fav_body = TranscriptView(right)
        rv.addWidget(self.fav_body, 1)

        self.fav_hint = EmptyState("⭐", "选择左侧一条收藏查看详情",
                                   "整段会话收藏显示完整问答，单轮收藏显示该轮内容", right)
        rv.addWidget(self.fav_hint)
        h.addWidget(right, 1)
        return page

    def load_favorites(self):
        self._favs = store.get_favorites()
        self._folders = store.get_folders()
        cur = self.folder.currentData()
        self.folder.blockSignals(True)
        self.folder.clear()
        self.folder.addItem(f"全部收藏（{len(self._favs)}）", None)
        for f in self._folders:
            n = sum(1 for x in self._favs if x.get("folder_id") == f["id"])
            self.folder.addItem(f"{f['name']}（{n}）", f["id"])
        i = self.folder.findData(cur)
        self.folder.setCurrentIndex(max(0, i))
        self.folder.blockSignals(False)
        self._render_favs(self._query)

    def _render_favs(self, q=""):
        fid = self.folder.currentData()
        prev = self.fav_list.currentItem()
        keep = prev.data(Qt.UserRole) if prev is not None else None
        self.fav_list.blockSignals(True)
        self.fav_list.clear()
        t = theme.tokens()
        sess_titles = {s["id"]: (s.get("title") or "") for s in self._sessions}
        folder_names = {f["id"]: f["name"] for f in self._folders}
        shown = 0
        for f in self._favs:
            if fid and f.get("folder_id") != fid:
                continue
            hit, snip = search.favorite_hit(
                f, q, sess_titles.get(f.get("session_id"), ""),
                folder_names.get(f.get("folder_id"), ""))
            if not hit:
                continue
            title, extra = self._fav_entry(f)
            title = title[:56] or "（空白收藏）"
            if q and snip:
                sub = search.highlight(snip, q, t["primary"])
            else:
                sub = folder_names.get(f.get("folder_id"), "默认收藏夹")
                if extra:
                    sub += " · " + extra
            it = QListWidgetItem(title)
            it.setData(Qt.UserRole, f["id"])
            it.setData(Qt.UserRole + 1, sub)
            self.fav_list.addItem(it)
            shown += 1
        self.fav_list.blockSignals(False)
        self.fav_count.setText(
            f"匹配 {shown} 项 / 共 {len(self._favs)} 项" if q else f"共 {len(self._favs)} 项")
        self._refresh_folder_labels(q, sess_titles, folder_names)
        self.fav_empty.setVisible(shown == 0)
        self.fav_empty.set_text(
            "🔍" if q else "⭐",
            f"没有匹配「{q}」的收藏" if q else "暂无收藏",
            "换个关键词" if q else "点问答列表行尾的 ★ 或会话面板「★ 收藏」即可保存")
        self.fav_list.setVisible(shown > 0)
        if self._page != "fav":
            # 不在收藏页时只重建列表，不预先渲染右栏：
            # 否则在问答页点星标会顺带把整段会话渲染一遍（白耗时间）
            return
        # 选中态：保留原选中项，否则落到第一条；右栏随之刷新（W1-F12）
        row = -1
        for i in range(self.fav_list.count()):
            if self.fav_list.item(i).data(Qt.UserRole) == keep:
                row = i
                break
        if row < 0 and self.fav_list.count():
            row = 0
        if row >= 0:
            self.fav_list.setCurrentRow(row)
        self._show_fav_detail(self._cur_fav(silent=True))

    # ---------- 右栏详情（W1-F10 / W1-F11） ----------
    def _fav_session(self, f):
        """收藏关联的原会话；已删除返回 None。"""
        sid = (f or {}).get("session_id")
        if not sid:
            return None
        s = self._sess_map.get(sid)
        if s is not None:
            return s
        if sid in self._sess_gone:      # 负缓存：已确认删除，不再反复读盘
            return None
        s = store.get_session(sid)
        if s is not None:
            self._sess_map[sid] = s
        else:
            self._sess_gone.add(sid)
        return s

    def _fav_entry(self, f):
        """列表项两行（W1-F9）：标题 + 副行附加信息。

        整段收藏用会话标题，单轮收藏用那一轮的问题——直接截答案正文会让每条
        都以同一段答案开头，列表里分不清是哪次收藏。
        """
        s = self._fav_session(f)
        note = (f.get("note") or "").strip()
        first = next((x.strip() for x in note.split("\n") if x.strip()), "")
        if f.get("scope") == "session":
            title = (s.get("title") if s else (f.get("title") or "")) or first
            extra = (f"整段会话 · {len(s.get('rounds') or [])} 轮"
                     if s else "原会话已删除")
        else:
            title = ""
            if s:
                r = next((x for x in (s.get("rounds") or [])
                          if (x.get("answer_md") or "").strip() == note), None)
                title = (r or {}).get("question") or ""
            title = title or f.get("title") or first
            extra = ((s.get("title") or "未命名对话")[:24] if s else "原会话已删除")
        return (title or "（空白收藏）"), extra

    @staticmethod
    def _parse_note_rounds(note):
        """把整段收藏文本（标题 + `Q：` 段落）反解回轮次，原会话删除后仍按轮次展示。"""
        rounds, cur = [], None
        for block in (note or "").split("\n\n"):
            block = block.strip()
            if block.startswith("Q："):
                cur = {"question": block[2:].strip(), "answer_md": ""}
                rounds.append(cur)
            elif cur is not None and block:
                cur["answer_md"] = (cur["answer_md"] + "\n\n" + block) if cur["answer_md"] else block
        return rounds

    def _show_fav_detail(self, f=None):
        """右栏：能找回原会话就渲染真实轮次，否则按收藏正文渲染。"""
        has = f is not None
        self.fav_body.setVisible(has)
        self.fav_hint.setVisible(not has)
        self.fav_copy.setEnabled(has)
        self.fav_del.setEnabled(has)
        if not has:
            self.fav_body.clear()
            self.fav_title.setText("")
            self.fav_meta.setText("")
            self.fav_open.setEnabled(False)
            self.fav_open.setToolTip("先选择左侧一条收藏")
            return
        s = self._fav_session(f)
        note = (f.get("note") or "").strip()
        folder_names = {x["id"]: x["name"] for x in self._folders}
        kind = "整段会话" if f.get("scope") == "session" else "单轮答案"
        if s is not None:
            if f.get("scope") == "session":
                rounds = s.get("rounds") or []
            else:
                r = next((x for x in (s.get("rounds") or [])
                          if (x.get("answer_md") or "").strip() == note), None)
                rounds = [r] if r else []
            if rounds:
                title = s.get("title") or "未命名对话"
            else:
                title, rounds = self._fav_note_view(note, f)
        else:
            title, rounds = self._fav_note_view(note, f)
        ts = time.strftime("%Y-%m-%d %H:%M",
                           time.localtime((f.get("created_at") or 0) / 1000))
        bits = [folder_names.get(f.get("folder_id"), "默认收藏夹"), kind, f"收藏于 {ts}"]
        if s is None:
            bits.append("原会话已删除")
        self.fav_title.setText(title)
        self.fav_meta.setText(" · ".join(bits))
        self.fav_open.setEnabled(s is not None)
        self.fav_open.setToolTip("" if s is not None else "原会话已删除，只能查看收藏正文")
        self.fav_body.load(rounds, start="top")

    def _fav_note_view(self, note, f):
        """无可用原会话（或数据对不上）时的兜底视图：正文按轮次/单块呈现。"""
        title = (f.get("title") or "").strip()
        if not title:
            title = next((x.strip() for x in note.split("\n") if x.strip()), "") or "（空白收藏）"
        rounds = self._parse_note_rounds(note)
        if not rounds:
            rounds = [{"question": title, "answer_md": note or "（空白收藏）"}]
        return title, rounds

    # ---------- 收藏项操作 ----------
    def _cur_fav(self, silent=False):
        it = self.fav_list.currentItem()
        f = None
        if it is not None:
            fid = it.data(Qt.UserRole)
            f = next((x for x in self._favs if x["id"] == fid), None)
        if f is None and not silent:
            self.toast("请先选择一条收藏", "warn")
        return f

    def _fav_menu(self, pos):
        it = self.fav_list.itemAt(pos)
        if it is None:
            return
        self.fav_list.setCurrentItem(it)
        f = self._cur_fav(silent=True)
        if f is None:
            return
        m = QMenu(self)
        a = m.addAction("在问答中打开")
        a.setEnabled(self._fav_session(f) is not None)
        a.triggered.connect(self._open_fav_session)
        m.addAction("复制内容").triggered.connect(self._copy_fav)
        m.addSeparator()
        m.addAction("删除收藏").triggered.connect(self._delete_fav)
        m.exec_(self.fav_list.mapToGlobal(pos))

    def _open_fav_session(self):
        """跳回问答页并载入原会话（W1-F2 / W1-F11）。"""
        f = self._cur_fav()
        if not f:
            return
        sid = f.get("session_id")
        if not sid or self._fav_session(f) is None:
            self.toast("原会话已删除，只能查看收藏正文", "warn")
            return
        self.goto("chat", session_id=sid)
        self.chat.focus_input()
        self.toast("已在问答中打开该会话", "ok")

    def _copy_fav(self):
        f = self._cur_fav()
        if not f:
            return
        from PyQt5.QtWidgets import QApplication
        QApplication.clipboard().setText(f.get("note") or "")
        self.toast("已复制到剪贴板", "ok")

    def _delete_fav(self):
        f = self._cur_fav()
        if not f:
            return
        if ConfirmDialog("删除收藏", "确定删除这条收藏吗？", "删除", self).exec_() != 1:
            return
        store.delete_favorite(f["id"])
        self.load_favorites()
        self.load_sessions()          # 星标状态要跟着变（W1-C12）
        self.toast("已删除", "ok")

    def _refresh_folder_labels(self, q, sess_titles, folder_names):
        """检索时下拉项显示「命中数」（W1-F5）。"""
        self.folder.blockSignals(True)
        self.folder.setItemText(0, f"全部收藏（{sum(1 for f in self._favs if search.favorite_hit(f, q, sess_titles.get(f.get('session_id'), ''), folder_names.get(f.get('folder_id'), ''))[0])}）"
                             if q else f"全部收藏（{len(self._favs)}）")
        for i in range(1, self.folder.count()):
            fid = self.folder.itemData(i)
            name = folder_names.get(fid, "收藏夹")
            rows = [f for f in self._favs if f.get("folder_id") == fid]
            if q:
                n = sum(1 for f in rows
                        if search.favorite_hit(f, q, sess_titles.get(f.get("session_id"), ""), name)[0])
            else:
                n = len(rows)
            self.folder.setItemText(i, f"{name}（{n}）")
        self.folder.blockSignals(False)

    def _new_folder(self):
        d = InputDialog("新建收藏夹", "收藏夹名称", "", self)
        if d.exec_() != 1:
            return
        name = d.edit.text().strip()
        if not name:
            return
        store.add_folder(name)
        self.load_favorites()
        self.toast(f"已创建收藏夹「{name}」", "ok")

    # ================= 模型页 =================
    def _build_model_page(self):
        page = QWidget(self.content)
        v = QVBoxLayout(page)
        v.setContentsMargins(18, 14, 18, 12)
        v.setSpacing(10)

        # Provider 卡片
        card = QFrame(page, objectName="Card")
        cv = QVBoxLayout(card)
        cv.setContentsMargins(12, 10, 12, 10)
        cv.setSpacing(8)
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(QLabel("Provider", card, objectName="SectionTitle"))
        row.addStretch(1)
        for text, obj, slot in (
            ("＋ 添加", "GhostMini", self._add_provider),
            ("编辑", "GhostMini", self._edit_provider),
            ("删除", "GhostMini", self._del_provider),
        ):
            b = QPushButton(text, card, objectName=obj)
            b.clicked.connect(slot)
            row.addWidget(b)
        self.probe_btn = QPushButton("探测模型", card, objectName="Primary")
        self.probe_btn.clicked.connect(self._start_probe)
        row.addWidget(self.probe_btn)
        cv.addLayout(row)

        self.prov_list = QListWidget(card)
        # 单行项约 40px：留 3 行可视高度，滚动条只在超出时出现
        self.prov_list.setFixedHeight(132)
        self.prov_list.currentItemChanged.connect(lambda *_: self._render_models())
        cv.addWidget(self.prov_list)

        self.probe_line = ProgressLine(card)
        self.probe_line.canceled.connect(self._cancel_probe)
        cv.addWidget(self.probe_line)
        v.addWidget(card)

        # 密钥未配置引导条（MP-8）：不静默失败，点击直达该 Provider 编辑
        self.key_banner = QFrame(page, objectName="KeyBanner")
        bh = QHBoxLayout(self.key_banner)
        bh.setContentsMargins(12, 8, 12, 8)
        bh.setSpacing(8)
        self.key_banner_text = QLabel("", self.key_banner)
        self.key_banner_text.setWordWrap(True)
        bh.addWidget(self.key_banner_text, 1)
        go = QPushButton("去配置", self.key_banner, objectName="Link")
        go.clicked.connect(self._edit_provider)
        bh.addWidget(go)
        self.key_banner.hide()
        v.addWidget(self.key_banner)

        # 路由
        rrow = QHBoxLayout()
        rrow.setSpacing(8)
        rrow.addWidget(QLabel("路由模式", page, objectName="Tiny"))
        self.mode_combo = ComboBox(page)
        self.mode_combo.addItem("自动（按延迟择优）", "auto")
        self.mode_combo.addItem("手动（用默认模型）", "manual")
        self.mode_combo.currentIndexChanged.connect(self._save_mode)
        rrow.addWidget(self.mode_combo)
        self.route_hint = QLabel("", page, objectName="Tiny")
        rrow.addWidget(self.route_hint, 1)
        v.addLayout(rrow)

        # 模型列表用卡片（W6-M3）：名称 + 默认标记 + 状态徽章 + 延迟/上下文/能力
        self.model_cards = CardGrid(
            page, card_cls=ModelCard, min_col=280,
            empty_text="该 Provider 下还没有模型，点右上角「探测模型」获取")
        self.model_cards.activated.connect(self._set_default_model)
        self.model_cards.menu_requested.connect(self._model_menu)
        v.addWidget(self.model_cards, 1)

        brow = QHBoxLayout()
        brow.addWidget(QLabel("双击卡片设为默认 · 右键可复制模型名", page, objectName="Tiny"))
        brow.addStretch(1)
        d = QPushButton("设为默认（选中）", page, objectName="Ghost")
        d.clicked.connect(lambda: self._set_default_model())
        brow.addWidget(d)
        v.addLayout(brow)
        return page

    def load_providers(self):
        self.prov_list.blockSignals(True)
        self.prov_list.clear()
        for p in store.get_providers():
            tag = " · 🌐 环境变量" if p.get("key_source") == "env" else ""
            it = QListWidgetItem(f"{p.get('name', '未命名')} — {p.get('base_url', '')}{tag}")
            it.setData(Qt.UserRole, p["id"])
            self.prov_list.addItem(it)
        self.prov_list.blockSignals(False)
        if self.prov_list.count():
            self.prov_list.setCurrentRow(0)
        mode = store.get_settings().get("routing.mode", "auto")
        self.mode_combo.blockSignals(True)
        i = self.mode_combo.findData(mode)
        self.mode_combo.setCurrentIndex(max(0, i))
        self.mode_combo.blockSignals(False)
        self._render_models()

    def _cur_provider(self):
        it = self.prov_list.currentItem()
        if it is None:
            return None
        pid = it.data(Qt.UserRole)
        return next((p for p in store.get_providers() if p["id"] == pid), None)

    def _refresh_key_banner(self, p):
        """无可用密钥时展示引导条（MP-8）；密钥来源见 MP-7。"""
        if p and (p.get("key_source") or "none") == "none":
            self.key_banner_text.setText(
                f"「{p.get('name', '该 Provider')}」未配置 API Key：不会自动探测，也无法提问。"
                f"点「去配置」填写，或设置环境变量 {config.ENV_API_KEY}。")
            self.key_banner.show()
        else:
            self.key_banner.hide()

    @staticmethod
    def _model_item(m):
        """把模型记录整理成卡片所需的展示字段（延迟 / 上下文 / 能力 / 状态）。"""
        ttft = m.get("ttft_ms")
        if ttft:
            latency = f"{ttft} ms"
        elif m.get("ok") is False:
            latency = "超时" if (m.get("error") or "").startswith("超时") else "失败"
        else:
            latency = "—"

        cw = m.get("context_window") or 0
        ctx = (f"{int(cw) // 1024}K" if cw >= 1024 else str(cw)) if cw else "—"
        cap = "视觉" if m.get("vision") else "基础"

        if m.get("ok"):
            state, state_text = "ok", "可用"
        elif m.get("ok") is None:
            state, state_text = "idle", "未探测"
        else:
            state, state_text = "bad", "不可用"

        return {
            "id": m["id"],
            "name": m.get("model_name", ""),
            "meta": f"{latency} · {ctx} · {cap}",
            # 搜索命中范围与原表格一致：模型名 + 能力 + 状态
            "search": f"{cap} {state_text} {latency}",
            "state": state,
            "state_text": state_text,
            "is_default": bool(m.get("is_default")),
        }

    def _render_models(self):
        p = self._cur_provider()
        self._refresh_key_banner(p)
        rows = [m for m in store.get_models() if p and m.get("provider_id") == p["id"]]
        rows.sort(key=lambda m: (not m.get("ok"), m.get("ttft_ms") or 10 ** 9, m["model_name"]))
        keep = self.model_cards.current_id()
        items = [self._model_item(m) for m in rows]
        self.model_cards.set_items(items)
        ids = [i["id"] for i in items]
        if keep not in ids:      # 首次渲染或原选中项已消失：优先落在默认模型上
            keep = next((i["id"] for i in items if i["is_default"]), ids[0] if ids else "")
        if keep:
            self.model_cards.select(keep)
        self._filter_models(self._query if self._page == "models" else "")

    def _filter_models(self, q):
        toks = search.tokens(q)
        shown = self.model_cards.filter(toks)
        p = self._cur_provider()
        n_ok = sum(1 for m in store.get_models()
                   if p and m.get("provider_id") == p["id"] and m.get("ok"))
        self.route_hint.setText(f"可用 {n_ok} 个 · 显示 {shown} 个" if toks
                                else f"可用 {n_ok} 个模型 · 共 {self.model_cards.count()} 个")

    def _save_mode(self):
        store.save_settings({"routing.mode": self.mode_combo.currentData()})
        self.toast(f"路由模式：{self.mode_combo.currentText()}", "ok")

    def _add_provider(self):
        d = ProviderDialog()
        if d.exec_() != d.Accepted:
            return
        store.upsert_provider(d.data())
        self.load_providers()
        self.toast("已保存 Provider", "ok")

    def _edit_provider(self):
        p = self._cur_provider()
        if not p:
            self.toast("请先选择一个 Provider", "warn")
            return
        d = ProviderDialog(p)
        if d.exec_() != d.Accepted:
            return
        data = d.data()
        data["id"] = p["id"]
        if "api_key" not in data and p.get("key_source") == "store":
            data["api_key"] = store.stored_key(p["id"])   # 只回写落盘值，绝不回写 env（MP-9）
        store.upsert_provider(data)
        self.load_providers()
        self.toast("已保存 Provider", "ok")

    def _del_provider(self):
        p = self._cur_provider()
        if not p:
            self.toast("请先选择一个 Provider", "warn")
            return
        if ConfirmDialog("删除 Provider",
                         f"将同时删除「{p.get('name')}」下的所有模型与探测记录，确定吗？",
                         "删除", self).exec_() != 1:
            return
        store.delete_provider(p["id"])
        self.load_providers()
        self.toast("已删除 Provider", "ok")

    def probe_current(self, provider_id=None):
        """按 id 定位并启动探测（W6-R18「重新探测」入口）。"""
        if provider_id:
            self.select_provider(provider_id)
        self._start_probe()

    def _start_probe(self):
        p = self._cur_provider()
        if not p:
            self.toast("请先添加 Provider", "warn")
            return
        if not p.get("api_key"):        # MP-8：无密钥不发起必然失败的探测
            self._refresh_key_banner(p)
            self.toast("未配置 API Key，请先点「去配置」填写", "warn")
            return
        if self.probe_worker is not None and self.probe_worker.isRunning():
            return
        s = store.get_settings()
        self.probe_btn.setEnabled(False)
        self.probe_btn.setText("探测中…")
        self.probe_line.reset()
        self.probe_line.start(1, "正在获取模型列表…")
        self.probe_worker = probe.ProbeWorker(
            p, concurrency=s.get("probe.concurrency", 4), timeout=s.get("probe.timeout", 15))
        self.probe_worker.progress.connect(self._on_probe_progress)
        self.probe_worker.finished_ok.connect(self._on_probe_done)
        self.probe_worker.failed.connect(self._on_probe_failed)
        self.probe_worker.canceled.connect(self._on_probe_canceled)
        self.probe_worker.start()

    def _on_probe_progress(self, done, total, current):
        if total <= 0:
            return
        self.probe_line.show()
        txt = f"已测 {done} / {total}" + (f" · 正在测 {current}" if current and done < total else "")
        self.probe_line.update(done, total, txt)

    def _on_probe_done(self, info):
        self.probe_btn.setEnabled(True)
        self.probe_btn.setText("探测模型")
        self.probe_line.finish(
            f"✓ 完成 {info['total']} 个模型，{info['ok']} 个可用 · {info['ms'] / 1000:.1f}s")
        self._render_models()
        self.toast(f"探测完成：{info['ok']}/{info['total']} 可用", "ok")

    def _on_probe_failed(self, err):
        self.probe_btn.setEnabled(True)
        self.probe_btn.setText("探测模型")
        self.probe_line.fail("探测失败")
        self.c.error_center.show(err, self)

    def _on_probe_canceled(self, info):
        self.probe_btn.setEnabled(True)
        self.probe_btn.setText("探测模型")
        self.probe_line.fail(f"已取消（完成 {info['done']}/{info['total']}）")
        self._render_models()
        self.toast("已取消探测，已完成的结果已保留", "warn")

    def _cancel_probe(self):
        if self.probe_worker is not None:
            self.probe_worker.cancel()

    def _set_default_model(self, mid=None):
        mid = mid or self.model_cards.current_id()
        if not mid:
            self.toast("请先选择一张模型卡片", "warn")
            return
        name = next((c._name_raw for c in self.model_cards._cards if c.tid == mid), "")
        store.set_default_model(mid)
        self._render_models()
        self.toast(f"默认模型已设为 {name}", "ok")

    def _model_menu(self, mid, pos):
        """模型卡片右键：设为默认 / 复制模型名（W6-M3）。"""
        from PyQt5.QtWidgets import QApplication

        card = next((c for c in self.model_cards._cards if c.tid == mid), None)
        if card is None:
            return
        menu = QMenu(self)
        act_default = menu.addAction("设为默认")
        act_default.setEnabled(not card.is_default)
        act_copy = menu.addAction("复制模型名")
        chosen = menu.exec_(pos)
        if chosen is act_default:
            self._set_default_model(mid)
        elif chosen is act_copy:
            QApplication.clipboard().setText(card._name_raw)
            self.toast("已复制模型名", "ok")

    # ================= 应用页（应用资产总览，PRD §18.7） =================
    # 提示词与设置是应用资产，所以一级导航是「应用」而不是「提示词」：
    # 点开一个应用 = 打开它的设置 / 提示词 / 数据面板（与应用内 ⚙ 同一个窗口）。
    def _build_apps_page(self):
        page = QWidget(self.content)
        v = QVBoxLayout(page)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)

        # 应用页 = 两张视图（AL-2）：0 卡片总览 / 1 某个应用的面板（内嵌，不弹窗）
        self.apps_stack = QStackedWidget(page)

        overview = QWidget(page)
        ov = QVBoxLayout(overview)
        ov.setContentsMargins(18, 14, 18, 12)
        ov.setSpacing(10)
        row = QHBoxLayout()
        row.addWidget(QLabel("应用", overview, objectName="SectionTitle"))
        self.apps_count = QLabel("", overview, objectName="Tiny")
        row.addWidget(self.apps_count)
        row.addStretch(1)
        tip = QLabel("双击应用卡进入它的设置 / 提示词 / 数据", overview, objectName="Tiny")
        row.addWidget(tip)
        ov.addLayout(row)

        self.apps_view = CardGrid(overview)
        self.apps_view.activated.connect(lambda aid: self.open_app_hub(aid, 0))
        self.apps_view.menu_requested.connect(self._app_menu)
        ov.addWidget(self.apps_view, 1)
        self.apps_stack.addWidget(overview)

        self.apps_panel_holder = QWidget(page)
        self.apps_panel_holder_layout = QVBoxLayout(self.apps_panel_holder)
        self.apps_panel_holder_layout.setContentsMargins(0, 0, 0, 0)
        self.apps_panel_holder_layout.setSpacing(0)
        self.apps_stack.addWidget(self.apps_panel_holder)

        self.apps_panel = None      # 当前挂载的 AppHubPanel（同时最多一个）
        self._hub_req = None        # (app_id, part, origin) 待 goto("apps") 消费
        self._hub_origin = ""       # 面板的来源页：返回时回到这里（"" = 回总览）
        v.addWidget(self.apps_stack)
        return page

    def _app_card_item(self, entry):
        store = self.prompt_hub.store(entry.id)
        n_prompt = len(store.items())
        n_set = len(self._app_settings(entry.id).schema())
        try:
            from ..core import storage
            files = len(list(storage.app_data_dir(entry.id).glob("*.json")))
        except OSError:
            files = 0
        bits = [f"{n_prompt} 条提示词"]
        bits.append(f"{n_set} 项设置" if n_set else "无配置项")
        bits.append(f"{files} 个数据文件" if files else "暂无数据")
        return {
            "id": entry.id,
            "icon": entry.icon,
            "name": entry.name,
            "desc": " · ".join(bits) + (f"　{entry.manifest.description}"
                                        if getattr(entry.manifest, "description", "") else ""),
            "builtin": False,
            "default": False,
            "changed": False,
        }

    def load_apps(self):
        items = [self._app_card_item(e) for e in self.app_entries]
        cur = self.apps_view.current_id() if hasattr(self, "apps_view") else ""
        self.apps_view.set_items(items)
        if cur:
            self.apps_view.select(cur)
        self.apps_count.setText(f"{len(items)} 个")
        self._filter_apps(self._query if self._page == "apps" else "")

    def _filter_apps(self, q):
        toks = search.tokens(q)
        shown = self.apps_view.filter(toks)
        total = self.apps_view.count()
        self.apps_count.setText(f"匹配 {shown} 项 / 共 {total} 项" if toks else f"{total} 个")

    def _app_menu(self, app_id, pos):
        entry = self._entry(app_id)
        if entry is None:
            return
        m = QMenu(self)
        m.addAction("打开应用").triggered.connect(lambda: self.goto(app_id))
        m.addSeparator()
        m.addAction("设置…").triggered.connect(lambda: self.open_app_hub(app_id, 0))
        m.addAction("提示词…").triggered.connect(lambda: self.open_app_hub(app_id, 1))
        m.addAction("数据与位置…").triggered.connect(lambda: self.open_app_hub(app_id, 2))
        m.exec_(pos)

    # ---------- 应用面板（内嵌在应用页，AL-2 / AL-7） ----------
    def open_app_hub(self, app_id, part=0, origin=None):
        """在应用页里打开某个应用的面板。

        `origin` 是来源页（应用内 `⚙` 会传自己），决定返回按钮回到哪里；
        不传则视为从平台进来，返回卡片总览。
        """
        if self._entry(app_id) is None:
            return
        self._hub_req = (app_id, int(part or 0), origin or "")
        if self._page == "apps":
            self._sync_apps_view()
        else:
            self.goto("apps")

    def close_app_hub(self):
        """关闭面板：回到卡片总览，或回到来源应用（AL-7）。"""
        origin = self._hub_origin
        self._unmount_hub()
        if origin and self._entry(origin) is not None:
            self.goto(origin)
        else:
            self.search.setVisible(True)
            self.search.setPlaceholderText(self._entry("apps").placeholder)
            self._apply_search(self.search.text())

    def _sync_apps_view(self):
        """消费一次打开请求（由 goto 调用）：有请求挂面板，无请求回总览。"""
        req, self._hub_req = self._hub_req, None
        if req:
            self._mount_hub(*req)
        else:
            self._unmount_hub()

    def _mount_hub(self, app_id, part, origin):
        self._unmount_hub()
        from .app_hub import AppHubPanel
        entry = self._entry(app_id)
        panel = AppHubPanel(
            entry.name, entry.icon,
            self.prompt_hub.store(app_id),
            self._app_settings(app_id),
            self._app_data_dir(app_id),
            parent=self.apps_panel_holder, part=part,
            is_chat=(app_id == "chat"),
        )
        back = "← 所有应用"
        if origin and origin != "apps":
            src = self._entry(origin)
            back = f"← 返回{src.name}" if src is not None else back
        panel.set_back_text(back)
        panel.back.connect(self.close_app_hub)
        panel.changed.connect(self._after_app_saved)
        self.apps_panel_holder_layout.addWidget(panel)
        self.apps_panel = panel
        self._hub_origin = "" if origin in ("", "apps") else origin
        self.apps_stack.setCurrentIndex(1)
        self.search.setVisible(False)        # AL-7：面板态不提供「搜索应用」
        self.status.setText("  ")
        self._page_hub_title(entry)

    def _unmount_hub(self):
        if self.apps_panel is None:
            return
        self.apps_panel.flush()              # 离开前落盘，不丢改动
        self.apps_panel_holder_layout.removeWidget(self.apps_panel)
        self.apps_panel.setParent(None)
        self.apps_panel.deleteLater()
        self.apps_panel = None
        if hasattr(self, "apps_stack"):
            self.apps_stack.setCurrentIndex(0)
        # 标题挂在页上而不是面板上：卸掉面板必须把它改回「应用管理」，
        # 否则点返回后顶栏还写着「应用管理 · 笔记」（实测踩到）。
        if self._page == "apps":
            apps_entry = self._entry("apps")
            if apps_entry is not None:
                self.page_title.setText(getattr(apps_entry, "title", apps_entry.name))
        self._after_app_saved()

    def _page_hub_title(self, entry):
        """面板态下把顶栏标题标成「应用管理 · 某应用」，避免上下面包屑打架。"""
        self.page_title.setText(f"应用管理 · {entry.name}")

    def _app_data_dir(self, app_id):
        from ..core import storage
        return storage.app_data_dir(app_id)

    def _app_settings(self, app_id):
        from ..core.settings import AppSettings
        return AppSettings(app_id)

    def _after_app_saved(self):
        """面板里改过东西后刷新受影响的地方：模板下拉、卡片统计、各应用的运行期设置。

        设置是「应用资产」，改的可能不是当前页，所以对**所有已构造页**调 apply_settings，
        而不是只调当前页（AS-4：不允许出现改了没反应）。
        """
        self.chat.reload_templates()
        self._reload_home_tpl()
        if hasattr(self, "apps_view"):
            self.load_apps()
        for page in list(self._pages.values()):
            if hasattr(page, "apply_settings"):
                try:
                    page.apply_settings()
                except Exception:                     # noqa: BLE001 - 单个应用失败不连累其他
                    pass

    # ================= 设置页 =================
    # 设置项排版统一参数：标签固定列宽 + 控件统一高度，保证各行左缘与基线对齐
    FIELD_LABEL_W = 104
    FIELD_H = 32

    def _form_row(self, parent, label, widget, hint=None, label_w=None, widget_w=None,
                  fill=False):
        """一行设置项：固定宽标签 + 控件（+ 可选说明），整体左对齐。

        统一标签列宽与控件高度，避免各行「标签长短不一 / 控件高低不齐」。
        fill=True 时控件吃掉行内剩余宽度（长文案的输入框/下拉不被截断）。
        """
        row = QWidget(parent)
        lay = QHBoxLayout(row)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(12)
        lb = QLabel(label, row, objectName="FieldLabel")
        lb.setFixedWidth(label_w or self.FIELD_LABEL_W)
        lb.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        lay.addWidget(lb)
        if widget_w:
            widget.setFixedWidth(widget_w)
        widget.setFixedHeight(self.FIELD_H)
        # 勾选框不该被拉宽成整行，其余控件按 fill 决定是否占满
        if fill and not isinstance(widget, QCheckBox):
            lay.addWidget(widget, 1)
        else:
            lay.addWidget(widget)
            lay.addStretch(1)
        if hint:
            hl = QLabel(hint, row, objectName="Tiny")
            hl.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            lay.addWidget(hl)
        return row

    def _action_row(self, parent, *buttons):
        """操作按钮行：左缘与控件列对齐，与输入框成一列。"""
        row = QHBoxLayout()
        row.setContentsMargins(self.FIELD_LABEL_W + 12, 6, 0, 0)
        row.setSpacing(8)
        for b in buttons:
            row.addWidget(b)
        row.addStretch(1)
        return row

    def _build_set_page_wrapped(self):
        """设置页内容较高（约 900px），用滚动容器承载，避免被布局压扁/裁切。"""
        inner = self._build_set_page()
        sa = QScrollArea(self.stack)
        sa.setWidgetResizable(True)
        sa.setFrameShape(QFrame.NoFrame)
        sa.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        sa.setWidget(inner)
        return sa

    def _build_app_assets_card(self, page):
        """设置页只留一句指路：应用资产在「应用」页或应用内 ⚙，不在这里重复一份。"""
        card = QFrame(page, objectName="Card")
        v = QVBoxLayout(card)
        v.setContentsMargins(16, 14, 16, 14)
        v.setSpacing(8)
        v.addWidget(QLabel("应用资产", card, objectName="SectionTitle"))
        tip = QLabel("每个应用的提示词与设置都归它自己：在应用内点 ⚙，或在「应用」页点开应用。"
                     "改动只影响该应用。", card, objectName="Tiny")
        tip.setWordWrap(True)
        v.addWidget(tip)
        b = QPushButton("打开应用页", card, objectName="Ghost")
        b.clicked.connect(lambda: self.goto("apps"))
        v.addLayout(self._action_row(card, b))
        return card

    def _build_set_page(self):
        page = QWidget(self.content)
        v = QVBoxLayout(page)
        v.setContentsMargins(18, 14, 18, 12)
        v.setSpacing(10)

        # ---------- 通用 ----------
        card1 = QFrame(page, objectName="Card")
        c1 = QVBoxLayout(card1)
        c1.setContentsMargins(16, 14, 16, 14)
        c1.setSpacing(8)
        c1.addWidget(QLabel("通用", card1, objectName="SectionTitle"))
        c1.addSpacing(2)
        self.theme_combo = ComboBox(card1)
        self.theme_combo.addItem("亮色", "light")
        self.theme_combo.addItem("暗色", "dark")
        self.theme_combo.currentIndexChanged.connect(self._change_theme)
        c1.addWidget(self._form_row(card1, "主题", self.theme_combo, widget_w=150))
        self.autostart = QCheckBox("登录系统后自动启动", card1)
        self.autostart.stateChanged.connect(self._change_autostart)
        c1.addWidget(self._form_row(card1, "开机自启", self.autostart))
        # 悬浮球显隐（W4-R11）：球藏起来之后它自己的右键入口也没了，这条是
        # 与托盘菜单并列的第二条恢复路径，所以说明文字常驻、不靠 toast 一次性提示。
        self.show_ball = QCheckBox("在桌面显示悬浮球", card1)
        self.show_ball.stateChanged.connect(self._change_ball)
        c1.addWidget(self._form_row(card1, "悬浮球", self.show_ball))
        ball_tip = QLabel("隐藏后可在托盘右键菜单或本页重新显示；重启仍保持上次选择。",
                          card1, objectName="Tiny")
        ball_tip.setWordWrap(True)
        ball_tip.setContentsMargins(self.FIELD_LABEL_W + 12, 0, 0, 0)
        c1.addWidget(ball_tip)
        v.addWidget(card1)

        # ---------- 应用设置（每个应用自己的配置与提示词，§18.7） ----------
        v.addWidget(self._build_app_assets_card(page))

        # ---------- 热键 ----------
        card2 = QFrame(page, objectName="Card")
        c2 = QVBoxLayout(card2)
        c2.setContentsMargins(16, 14, 16, 14)
        c2.setSpacing(8)
        c2.addWidget(QLabel("热键", card2, objectName="SectionTitle"))
        c2.addSpacing(2)
        self.hk_edits = {}
        for key, label in (("quick", "快速提问"), ("selection", "划词提问"), ("main", "主窗口")):
            e = HotkeyEdit(card2)
            e.setToolTip("点击后按下组合键即可记录，Esc 取消")
            self.hk_edits[key] = e
            c2.addWidget(self._form_row(card2, label, e, widget_w=220))
        save_hk = QPushButton("保存热键", card2, objectName="Ghost")
        save_hk.clicked.connect(self._save_hotkeys)
        c2.addLayout(self._action_row(card2, save_hk))
        v.addWidget(card2)

        # ---------- 数据 ----------
        card3 = QFrame(page, objectName="Card")
        c3 = QVBoxLayout(card3)
        c3.setContentsMargins(16, 14, 16, 14)
        c3.setSpacing(8)
        c3.addWidget(QLabel("数据", card3, objectName="SectionTitle"))
        c3.addSpacing(2)
        prow = QHBoxLayout()
        prow.setContentsMargins(0, 0, 0, 0)
        prow.setSpacing(12)
        plb = QLabel("数据目录", card3, objectName="FieldLabel")
        plb.setFixedWidth(self.FIELD_LABEL_W)
        plb.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        prow.addWidget(plb)
        # 长路径不得撑宽整页（否则设置页横向溢出、右侧按钮被裁）；也**不能被硬切**：
        # 窗口收窄时 QLabel 直接把后半段裁掉、末字只剩半个，且看不出还有内容。
        # 用 ElideLabel 在中间省略（保留盘符与末级目录），全文进 tooltip；
        # 因此不再依赖「选中复制」——选中的是省略后的文本，会静默复制成半条路径
        # （v3.32），改成显式的「复制路径」按钮。
        self.data_path = ElideLabel(str(config.DATA_DIR), card3,
                                    objectName="Tiny", mode=Qt.ElideMiddle)
        self.data_path.setMinimumWidth(80)
        self.data_path.setToolTip(str(config.DATA_DIR))
        prow.addWidget(self.data_path, 1)
        copyb = QPushButton("复制路径", card3, objectName="GhostMini")
        copyb.setFixedHeight(self.FIELD_H)
        copyb.clicked.connect(self._copy_data_dir)
        prow.addWidget(copyb)
        openb = QPushButton("打开目录", card3, objectName="Ghost")
        openb.setFixedHeight(self.FIELD_H)
        openb.clicked.connect(self.c.open_data_dir)
        prow.addWidget(openb)
        c3.addLayout(prow)
        note = QLabel("全部数据仅存本地，API Key 以机器绑定密钥加密，不会上传。", card3, objectName="Tiny")
        note.setContentsMargins(self.FIELD_LABEL_W + 12, 0, 0, 0)
        c3.addWidget(note)
        v.addWidget(card3)

        # ---------- AI 文字助手统计（TA-16，只读） ----------
        # 复用宿主那一份 TextAssistant：日志由它写，统计也必须由它读，
        # 不能另建一个实例各看各的文件。
        self.text_ai_stats = AssistStatsCard(self.assist.assistant, page,
                                             toast=self.toast)
        v.addWidget(self.text_ai_stats)

        # ---------- 高级 ----------
        card4 = QFrame(page, objectName="Card")
        c4 = QVBoxLayout(card4)
        c4.setContentsMargins(16, 14, 16, 14)
        c4.setSpacing(8)
        c4.addWidget(QLabel("高级", card4, objectName="SectionTitle"))
        c4.addSpacing(2)
        self.spin_conc = QSpinBox(card4)
        self.spin_conc.setRange(1, 8)
        self.spin_timeout = QSpinBox(card4)
        self.spin_timeout.setRange(5, 60)
        self.spin_timeout.setSuffix(" s")
        self.spin_retry = QSpinBox(card4)
        self.spin_retry.setRange(0, 5)
        for label, w in (("探测并发", self.spin_conc), ("单模型探测超时", self.spin_timeout),
                         ("换模型重试次数", self.spin_retry)):
            c4.addWidget(self._form_row(card4, label, w, widget_w=110))
        save_a = QPushButton("保存高级设置", card4, objectName="Ghost")
        save_a.clicked.connect(self._save_advanced)
        c4.addLayout(self._action_row(card4, save_a))
        v.addWidget(card4)
        v.addWidget(self._build_error_policy_card())
        v.addStretch(1)

        self._load_settings()
        return page

    def sync_ball_setting(self):
        """把设置页勾选框对齐唯一状态真源（`settings.showBall`）。

        页面只在构造时 `_load_settings()` 回填一次，而球能从托盘 / 球右键直接
        隐藏；不同步就会出现「球没了、设置页还勾着」两套事实。必须 blockSignals，
        否则 `setChecked` 会反向触发 `_change_ball` → 再调一次 `set_ball_visible`。
        """
        w = getattr(self, "show_ball", None)
        if w is None:
            return
        w.blockSignals(True)
        w.setChecked(bool(store.get_settings().get("showBall", True)))
        w.blockSignals(False)

    def _load_settings(self):
        s = store.get_settings()
        i = self.theme_combo.findData(s.get("theme", "light"))
        self.theme_combo.blockSignals(True)
        self.theme_combo.setCurrentIndex(max(0, i))
        self.theme_combo.blockSignals(False)
        self.autostart.blockSignals(True)
        self.autostart.setChecked(bool(s.get("autoStart")))
        self.autostart.blockSignals(False)
        self.sync_ball_setting()
        hk = s.get("hotkeys") or config.DEFAULT_HOTKEYS
        for k, e in self.hk_edits.items():
            e.set_key(hk.get(k, ""))
        self.spin_conc.setValue(int(s.get("probe.concurrency", 4)))
        self.spin_timeout.setValue(int(s.get("probe.timeout", 15)))
        self.spin_retry.setValue(int(s.get("routing.retryMax", 3)))

    def _change_theme(self):
        name = self.theme_combo.currentData()
        self.c.apply_theme(name)
        self.toast(f"已切换到{'暗色' if name == 'dark' else '亮色'}主题", "ok")

    def _change_autostart(self, state):
        on = bool(state)
        self.c.set_autostart(on)
        self.toast("已开启开机自启" if on else "已关闭开机自启", "ok")

    def _change_ball(self, state):
        # 传目标值而不是「翻面」：状态真源在 Controller，UI 不持有第二份布尔值。
        self.c.set_ball_visible(bool(state))

    def _save_hotkeys(self):
        hk = {k: e.key() for k, e in self.hk_edits.items() if e.key()}
        ok, failed = self.c.register_hotkeys(hk)
        if failed:
            self.toast(f"{failed} 注册失败，可能被其他程序占用", "error")
        else:
            store.save_settings({"hotkeys": hk})
            self.toast("热键已保存", "ok")

    def _save_advanced(self):
        store.save_settings({
            "probe.concurrency": self.spin_conc.value(),
            "probe.timeout": self.spin_timeout.value(),
            "routing.retryMax": self.spin_retry.value(),
        })
        self.toast("高级设置已保存", "ok")


    # ================= 错误响应策略（PRD 3.9.7 / ERR-R5，设置页可配置） =================
    def _build_error_policy_card(self):
        card = QFrame(self.content, objectName="Card")
        c = QVBoxLayout(card)
        c.setContentsMargins(16, 14, 16, 14)
        c.setSpacing(8)
        head = QHBoxLayout()
        head.addWidget(QLabel("错误响应策略", card, objectName="SectionTitle"))
        head.addStretch(1)
        c.addLayout(head)
        hint = QLabel("级别与主操作只能从下拉选择；正文支持 {status} / {reason} / {n} 变量。",
                      card, objectName="Tiny")
        hint.setWordWrap(True)
        c.addWidget(hint)

        body = QHBoxLayout()
        body.setSpacing(14)
        self.err_list = QListWidget(card)
        self.err_list.setFixedWidth(200)
        self.err_list.currentItemChanged.connect(self._on_err_selected)
        body.addWidget(self.err_list)

        self.err_code_lbl = QLabel("", card, objectName="Tiny")
        self.err_level = ComboBox(card)
        self.err_kind = ComboBox(card)
        self.err_retry = QCheckBox("允许自动换模型重试", card)
        self.err_action = QLineEdit(card)
        self.err_prefix = QLineEdit(card)
        self.err_qualifier = QLineEdit(card)
        self.err_body = QLineEdit(card)
        for combo, ref in ((self.err_level, config.ERROR_LEVEL_REFERENCE),
                           (self.err_kind, config.ERROR_KIND_REFERENCE)):
            for val, desc in ref.items():
                # 折叠态只显示「取值 · 短语」，完整说明放 tooltip：
                # 有的条目说明是一整句，直接塞进下拉会永久截断
                brief = (desc.split("：")[0].split("（")[0].strip() or desc)[:10]
                combo.addItem(f"{val} · {brief}", val)
                combo.setItemData(combo.count() - 1, f"{val} · {desc}", Qt.ToolTipRole)
            if combo is self.err_kind:
                combo.insertItem(0, "无主操作（仅提示）", None)
            # 下拉项文案较长：按 16 字宽给足空间（8 字时会截成「retry · 重发上…」）
            combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            combo.setMinimumContentsLength(16)
            combo.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        for w in (self.err_level, self.err_kind, self.err_retry, self.err_action,
                  self.err_prefix, self.err_qualifier, self.err_body):
            if w is self.err_retry:
                w.stateChanged.connect(lambda *_: self._commit_err_form())
            else:
                w.currentIndexChanged.connect(lambda *_: self._commit_err_form()) if isinstance(w, QComboBox) \
                    else w.textChanged.connect(lambda *_: self._commit_err_form())
        right = QWidget(card)
        rv = QVBoxLayout(right)
        rv.setContentsMargins(0, 0, 0, 0)
        rv.setSpacing(8)
        for label, w in (("错误码", self.err_code_lbl), ("级别", self.err_level),
                         ("主操作", self.err_kind), ("自动重试", self.err_retry),
                         ("按钮文案", self.err_action), ("前缀", self.err_prefix),
                         ("标题", self.err_qualifier), ("正文", self.err_body)):
            # 与其它卡片同一套标签列宽；fill=True 让长文案输入框/下拉占满右列
            rv.addWidget(self._form_row(right, label, w, fill=True))
        rv.addStretch(1)
        body.addWidget(right, 1)
        c.addLayout(body)

        btns = QHBoxLayout()
        btns.setContentsMargins(self.FIELD_LABEL_W + 12 + 200 + 14, 6, 0, 0)
        addb = QPushButton("＋ 新增错误码", card, objectName="GhostMini")
        addb.clicked.connect(self._add_err_code)
        saveb = QPushButton("保存", card, objectName="Primary")
        saveb.clicked.connect(self._save_err_policy)
        resetb = QPushButton("恢复出厂默认", card, objectName="Danger")
        resetb.clicked.connect(self._reset_err_policy)
        for b in (addb, resetb, saveb):
            b.setFixedHeight(self.FIELD_H)      # 三个按钮同一高度，基线才对得齐
        btns.addWidget(addb)
        btns.addStretch(1)
        btns.addWidget(resetb)
        btns.addWidget(saveb)
        c.addLayout(btns)
        self.err_issues = QLabel("", card, objectName="Tiny")
        self.err_issues.setWordWrap(True)
        c.addWidget(self.err_issues)

        self.err_model = {}
        self._cur_err_code = None
        self._load_err_policy()
        return card

    def _load_err_policy(self):
        errors.reload()
        table = errors.get_table()
        policy = errors.get_policy()
        self.err_model = {}
        # 出厂码在前、用户新增码在后，便于定位
        for code in sorted(table.keys(), key=lambda x: (x in errors.FACTORY_TABLE, x)):
            row = table[code]
            pol = policy.get(code, [errors.FACTORY_FALLBACK["retryable"],
                                    errors.FACTORY_FALLBACK["kind"]])
            self.err_model[code] = {
                "prefix": row[0], "level": row[1], "qualifier": row[2],
                "body": row[3], "action": row[4],
                "retryable": bool(pol[0]), "kind": pol[1],
            }
        self.err_list.blockSignals(True)
        self.err_list.clear()
        for code in self.err_model:
            it = QListWidgetItem(code)
            it.setToolTip(code)      # 自定义错误码可能超出列表宽度，悬浮可见全名
            self.err_list.addItem(it)
        self.err_list.blockSignals(False)
        if self.err_list.count():
            self.err_list.setCurrentRow(0)
        else:
            self._cur_err_code = None

    def _on_err_selected(self, cur, prev):
        self._commit_err_form()  # 切走前先保存上一码编辑
        if cur is None:
            self._cur_err_code = None
            return
        code = cur.text()
        self._cur_err_code = code
        m = self.err_model.get(code, {})
        self.err_code_lbl.setText(code)
        # 填充期间屏蔽信号，避免逐字段 setX 触发 _commit_err_form 把未填字段误写成空
        for w in (self.err_level, self.err_kind, self.err_retry, self.err_action,
                  self.err_prefix, self.err_qualifier, self.err_body):
            w.blockSignals(True)
        li = self.err_level.findData(m.get("level"))
        self.err_level.setCurrentIndex(li if li >= 0 else 0)
        kind = m.get("kind")
        self.err_kind.setCurrentIndex(0 if kind is None else self.err_kind.findData(kind))
        self.err_retry.setChecked(bool(m.get("retryable")))
        self.err_action.setText(m.get("action") or "")
        self.err_prefix.setText(m.get("prefix") or "")
        self.err_qualifier.setText(m.get("qualifier") or "")
        self.err_body.setText(m.get("body") or "")
        for w in (self.err_level, self.err_kind, self.err_retry, self.err_action,
                  self.err_prefix, self.err_qualifier, self.err_body):
            w.blockSignals(False)

    def _commit_err_form(self):
        code = self._cur_err_code
        if not code or code not in self.err_model:
            return
        self.err_model[code].update({
            "level": self.err_level.currentData(),
            "kind": self.err_kind.currentData(),
            "retryable": self.err_retry.isChecked(),
            "action": self.err_action.text().strip(),
            "prefix": self.err_prefix.text().strip(),
            "qualifier": self.err_qualifier.text().strip(),
            "body": self.err_body.text().strip(),
        })

    def _add_err_code(self):
        d = InputDialog("新增错误码", "错误码（英文/数字/下划线，如 my_provider_err）", "", self)
        if d.exec_() != d.Accepted:
            return
        code = d.edit.text().strip()
        if not code or code in self.err_model:
            self.toast("错误码无效或已存在", "warn")
            return
        self.err_model[code] = dict(errors.FACTORY_FALLBACK)
        self.err_list.addItem(code)
        self.err_list.setCurrentRow(self.err_list.count() - 1)
        self.toast(f"已新增错误码「{code}」", "ok")

    def _save_err_policy(self):
        self._commit_err_form()
        raw = store.get_error_policy() or {}
        reference = raw.get("reference") or {
            "kinds": dict(config.ERROR_KIND_REFERENCE),
            "levels": dict(config.ERROR_LEVEL_REFERENCE),
        }
        _help = raw.get("_help") or (
            "错误响应策略覆盖文件（外部可配置）。仅在 codes 下写你想覆盖或新增的 code；"
            "未列出的 code 沿用内置出厂默认。行为字段（kind/level）必须来自文件内的 reference 对照表。")
        preserved = {
            "_help": _help, "reference": reference,
            "fallback": raw.get("fallback", {}),
            "config_codes": raw.get("config_codes", []),
            "config_http_codes": raw.get("config_http_codes", []),
        }
        # 仅写与出厂默认的差量：用户没动过的字段继续沿用内置默认（ERR-R5）
        codes = {}
        for code, m in self.err_model.items():
            if code in errors.FACTORY_TABLE:
                fr = errors.FACTORY_TABLE[code]
                fp = errors.FACTORY_POLICY[code]
                base = {"prefix": fr[0], "level": fr[1], "qualifier": fr[2],
                        "body": fr[3], "action": fr[4],
                        "retryable": bool(fp[0]), "kind": fp[1]}
            else:
                base = dict(errors.FACTORY_FALLBACK)
            diff = {k: m[k] for k in m if m[k] != base.get(k)}
            if diff:
                codes[code] = diff
        preserved["codes"] = codes
        store.save_error_policy(preserved)
        errors.reload()
        problems = errors.validate()
        if problems:
            self.err_issues.setText("⚠ 已保存，但有 " + str(len(problems)) +
                                    " 处需关注：" + "；".join(problems))
        else:
            self.err_issues.setText("✓ 已保存，所有策略校验通过")
        self.toast("错误响应策略已保存（仅记录与默认不同的部分）", "ok")

    def _reset_err_policy(self):
        if ConfirmDialog("恢复出厂默认", "将清除你对错误响应策略的全部自定义，恢复内置默认。确定吗？",
                         "恢复", self).exec_() != d.Accepted:
            return
        raw = store.get_error_policy() or {}
        preserved = {
            "_help": raw.get("_help") or "错误响应策略覆盖文件（外部可配置）。",
            "reference": raw.get("reference") or {
                "kinds": dict(config.ERROR_KIND_REFERENCE),
                "levels": dict(config.ERROR_LEVEL_REFERENCE),
            },
            "fallback": {}, "config_codes": [], "config_http_codes": [], "codes": {},
        }
        store.save_error_policy(preserved)
        errors.reload()
        self._load_err_policy()
        self.err_issues.setText("已恢复出厂默认")
        self.toast("已恢复出厂默认", "ok")


class SearchEdit(QLineEdit):
    """搜索框：Esc 第一次清空、第二次失焦（W1-R6 / HS-16）。"""

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
            if self.text():
                self.clear()
                QTimer.singleShot(0, self.setFocus)
            else:
                self.clearFocus()
            e.accept()
            return
        super().keyPressEvent(e)


class HotkeyEdit(QLineEdit):
    """点击后按组合键即记录（W1-S2）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setReadOnly(True)
        self.setPlaceholderText("点击后按组合键")
        self._keys = []

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key_Control, Qt.Key_Shift, Qt.Key_Alt, Qt.Key_Meta):
            return
        mods = []
        if e.modifiers() & Qt.ControlModifier:
            mods.append("Ctrl")
        if e.modifiers() & Qt.AltModifier:
            mods.append("Alt")
        if e.modifiers() & Qt.ShiftModifier:
            mods.append("Shift")
        key = e.text().upper() if e.text() else ""
        if not key:
            from PyQt5.QtGui import QKeySequence
            key = QKeySequence(e.key()).toString()
        if not mods or not key:
            return
        self.setText("+".join(mods + [key]))

    def set_key(self, text):
        self.setText(text or "")

    def key(self):
        return self.text().strip()
