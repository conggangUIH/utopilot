"""备忘录应用页面（PRD §18.4 MM-1~MM-8）。

左栏：快速新增 + 筛选 + 可勾选清单；右栏：标题 / 完成 / 重要 / 正文（编辑·预览）。
与笔记共用 `ListDetailPage` 与 `MarkdownView`，AI 能力则通过 §19 的文本面接入——
本页只声明「哪个控件是正文」和三条自己的动作，不再自己请求模型。
"""
import time
from pathlib import Path

from PyQt5.QtCore import QPoint, QSize, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QKeySequence, QTextCursor
from PyQt5.QtWidgets import (
    QButtonGroup, QCheckBox, QDialog, QFileDialog, QHBoxLayout, QLabel, QLineEdit,
    QListWidgetItem, QMenu, QPushButton, QShortcut, QStackedWidget,
    QVBoxLayout, QWidget,
)

from ... import media
from ...core.storage import now_ms
from ...core.text_ai import (
    MODE_APPEND, MODE_INSERT, MODE_REPORT, MODE_REPLACE, SCOPE_DOCUMENT,
    SCOPE_SELECTION, TextAction, TextSurface,
)
from ...core.uikit import ListDetailPage, insert_block_text
from ...ui.dialogs import ConfirmDialog
from ...ui.md_editor import MarkdownPreviewEditor
from ...ui.widgets import ElideLabel, EmptyState
from .data import (
    MemoRepo, display_title, from_checklist, plain_preview, sub_line, to_checklist,
)

# 声明与提示词必须一一对应：多声明一条就是「点了没反应的死按钮」（§19 TA-3 / PR-5）。
# 前三条与「查错」是整篇动作，其余三条是平台通用选区动作；清单类内容不做
# 「摘要 / 续写」——把待办压成要点或接着往下编，都是语义上不成立的动作。
MEMO_ACTIONS = (
    TextAction("format", "智能排版", ("排版",), SCOPE_DOCUMENT, MODE_REPLACE,
               hint="只调结构，信息不增不减"),
    TextAction("extract", "提取待办", ("待办", "extract"), SCOPE_DOCUMENT, MODE_APPEND,
               hint="把正文里的待办抽成清单，追加到末尾"),
    TextAction("tidy", "整理归类", ("整理", "tidy"), SCOPE_DOCUMENT, MODE_REPLACE,
               hint="同类合并、分好组，不删原意"),
    TextAction("polish", "润色", ("polish", "通顺", "改通顺"), SCOPE_SELECTION, MODE_REPLACE,
               hint="只改表达，条数与完成状态不动"),
    TextAction("rewrite", "重写", ("rewrite", "换个说法", "改写"), SCOPE_SELECTION, MODE_REPLACE,
               hint="可改结构，任务含义与条数不动"),
    # 查错是诊断动作：通读整篇清单、只输出问题清单，不写回（TA-20）。
    TextAction("proofread", "查错", ("错别字", "校对", "查错", "拼写", "语义"),
               SCOPE_DOCUMENT, MODE_REPORT,
               hint="通读全部待办列出错误清单，不改正文"),
    TextAction("translate", "翻译", ("translate", "译文"), SCOPE_SELECTION, MODE_REPLACE,
               hint="中英互译，勾选语法与专有名词不动"),
)
FILTERS = [("all", "全部"), ("open", "未完成"), ("done", "已完成")]


class MemoRow(QWidget):
    """列表行：勾选框 + 标题（完成置灰删除线）+ 副行（MM-1）。"""

    toggled = pyqtSignal(str, bool)

    def __init__(self, memo, parent=None):
        super().__init__(parent)
        self.nid = memo["id"]
        h = QHBoxLayout(self)
        h.setContentsMargins(8, 6, 8, 6)
        h.setSpacing(10)

        self.chk = QCheckBox(self)
        self.chk.setChecked(bool(memo.get("done")))
        self.chk.stateChanged.connect(
            lambda s: self.toggled.emit(self.nid, s == Qt.Checked))
        h.addWidget(self.chk, 0, Qt.AlignVCenter)

        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(3)
        self.title = ElideLabel(display_title(memo), self, objectName="MemoTitle")
        self.title.setProperty("done", "true" if memo.get("done") else "false")
        col.addWidget(self.title)
        self.sub = ElideLabel(sub_line(memo), self, objectName="AppMeta")
        self.sub.setProperty("done", "true" if memo.get("done") else "false")
        col.addWidget(self.sub)
        h.addLayout(col, 1)
        self._apply_tip(memo)

    def _apply_tip(self, memo):
        tip = display_title(memo)
        preview = plain_preview(memo.get("body", ""), 200)
        if preview:
            tip += "\n" + preview
        # 只设行级 tooltip：标题自己的 tooltip 归 ElideLabel 管（省略时给全文），
        # 这里再设一遍会被它下一次 _apply 清空，形成「有时有、有时没有」。
        self.setToolTip(tip)

    def refresh_text(self, memo, live=False):
        """同步行文案（MM-9）：标题 / 副行 / 完成态样式。

        `live=True` 是击键路径：tooltip 只换首行标题，正文预览沿用旧值
        （正则扫全文，长正文每敲一个字都重算会掉字感），落盘后再整体重算。
        """
        title = display_title(memo)
        self.title.setText(title)
        self.sub.setText(sub_line(memo))
        if live:
            head, sep, rest = self.toolTip().partition("\n")
            self.setToolTip(title + (sep + rest if sep else ""))
        else:
            self._apply_tip(memo)
        done = "true" if memo.get("done") else "false"
        for w in (self.title, self.sub):
            w.setProperty("done", done)
            w.style().unpolish(w)
            w.style().polish(w)


class MemoPage(ListDetailPage):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.repo = MemoRepo(ctx)
        self.data_dir = ctx.data_dir               # 图片资产的基准目录（media/ 在它下面）
        self._cur_id = ""
        self._dirty = False
        self._loading = False
        self._query = ""
        self._filter = "all"
        self._last_toast = 0.0
        self._rows = []
        self._mode_applied = False          # 构造期按设置定一次态（MM-12）

        self._build_left()
        self._build_right()
        QShortcut(QKeySequence("Ctrl+S"), self, activated=self.manual_save)

        # 文本面注册（§19 TA-2）：动作在本页声明，链路在宿主
        self._rev = 0
        self._surface = MemoBodySurface(self)
        self.ctx.text_ai.attach(self._surface)

        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(800)
        self._save_timer.timeout.connect(lambda: self._flush())

        hint = self.repo.corrupt_backup()
        self.refresh()
        self.apply_settings()
        if hint:
            self.ctx.toast(f"备忘录数据损坏，已备份为 {hint.name}", "warn")

    # ================= 应用设置（§18.7） =================
    def apply_settings(self):
        st = self.ctx.settings
        self._save_timer.setInterval(max(300, int(st.get("autosave_ms", 800) or 800)))
        # 构造期定一次态（refresh 可能已经选中第一条，不能用 _cur_id 当哨兵），
        # 之后用户手动切过模式就不再被「保存设置」抢回去（MM-12 / APP-R15）。
        if self._mode_applied and self._cur_id:
            return
        self._set_mode(bool(st.get("default_preview", True)))
        self._mode_applied = True
        key = str(st.get("default_filter", "all") or "all")
        btn = self._filter_btns.get(key)
        if btn is not None:
            btn.setChecked(True)
        self.set_filter(key)

    def open_settings(self):
        """本应用的可调项（设置 / 提示词 / 数据）——交给宿主在「应用」页内嵌呈现。"""
        self.ctx.open_app_settings(0)

    # ================= 左栏 =================
    def _build_left(self):
        self.quick = QLineEdit(self)
        self.quick.setObjectName("Search")
        self.quick.setPlaceholderText("输入待办，回车添加")
        self.quick.returnPressed.connect(self.quick_add)
        self.left_header.addWidget(self.quick, 1)
        btn_add = QPushButton("＋", self, objectName="Primary")
        btn_add.setFixedHeight(30)
        btn_add.setFixedWidth(52)          # 主色按钮左右各 16px 内边距，太窄会把「＋」裁掉
        btn_add.setToolTip("新增备忘录")
        btn_add.clicked.connect(self.quick_add)
        self.left_header.addWidget(btn_add)

        # 筛选行插在「快速新增」与列表之间（MM-2）
        row = QWidget(self)
        rh = QHBoxLayout(row)
        rh.setContentsMargins(0, 0, 0, 0)
        rh.setSpacing(4)
        self.filter_group = QButtonGroup(self)
        self.filter_group.setExclusive(True)
        self._filter_btns = {}
        for i, (key, label) in enumerate(FILTERS):
            b = QPushButton(label, row, objectName="GhostMini")
            b.setCheckable(True)
            b.setChecked(key == "all")
            b.clicked.connect(lambda _, k=key: self.set_filter(k))
            self.filter_group.addButton(b)
            self._filter_btns[key] = b
            rh.addWidget(b)
        rh.addStretch(1)
        btn_set = QPushButton("⚙", row, objectName="GhostMini")
        # 宽度不能写死：⚙ 字形 13px + GhostMini 左右各 9px 内边距 = 31px，
        # 原来写 28px 只留 10px 可用区，齿轮被裁掉一块（TH-18）。
        btn_set.setFixedSize(btn_set.sizeHint())
        btn_set.setToolTip("备忘录应用设置")
        btn_set.clicked.connect(self.open_settings)
        rh.addWidget(btn_set)
        self.left_layout.insertWidget(1, row)

        self.list.itemSelectionChanged.connect(self._on_select)
        self.list.customContextMenuRequested.connect(self._menu)

        self.count = ElideLabel("", self, objectName="AppCount", natural=True)
        self.left_footer.addWidget(self.count)
        self.left_footer.addStretch(1)
        btn_import = QPushButton("导入", self, objectName="GhostMini")
        btn_import.clicked.connect(self.import_memos)
        self.left_footer.addWidget(btn_import)
        btn_export = QPushButton("导出", self, objectName="GhostMini")
        btn_export.clicked.connect(self.export_all)
        self.left_footer.addWidget(btn_export)

    # ================= 右栏 =================
    def _build_right(self):
        self.stack = QStackedWidget(self)
        self.right_layout.addWidget(self.stack, 1)

        empty = QWidget(self)
        ev = QVBoxLayout(empty)
        ev.setContentsMargins(0, 0, 0, 0)
        self.empty = EmptyState("🗒️", "暂无备忘录",
                                "在上方输入框写下待办，回车即可添加；选中条目可编辑正文", empty)
        ev.addWidget(self.empty, 1)
        self.empty_page = empty

        editor = QWidget(self)
        v = QVBoxLayout(editor)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(10)
        self.editor_page = editor

        top = QHBoxLayout()
        top.setSpacing(8)
        self.title_edit = QLineEdit(editor, objectName="AppTitle")
        self.title_edit.setPlaceholderText("未命名备忘")
        self.title_edit.textEdited.connect(self._on_title_edited)
        top.addWidget(self.title_edit, 1)
        self.meta = QLabel("", editor, objectName="AppMeta")
        top.addWidget(self.meta)
        v.addLayout(top)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.done_chk = QCheckBox("已完成", editor)
        self.done_chk.stateChanged.connect(self._on_done_toggle)
        bar.addWidget(self.done_chk)
        self.prio_btn = QPushButton("⭐ 重要", editor, objectName="GhostMini")
        self.prio_btn.setCheckable(True)
        self.prio_btn.clicked.connect(self._on_priority)
        bar.addWidget(self.prio_btn)

        self.ai_btn = QPushButton("✨ AI", editor, objectName="GhostMini")
        self.ai_btn.setToolTip("对选中的文字或整条正文做 AI 加工")
        # 每次点击现向宿主要菜单：动作清单以 surface 声明为准（§19 TA-3）
        self.ai_btn.clicked.connect(self._show_ai_menu)
        bar.addWidget(self.ai_btn)

        # 模式按钮由共享控件提供（APP-R15 / MM-12）：默认预览，点「编辑」才进编辑态。
        self.body = MarkdownPreviewEditor(editor, base=self.data_dir, default_preview=True)
        self.body.modeChanged.connect(self._on_mode_changed)
        bar.addWidget(self.body.mode_button())
        bar.addStretch(1)
        self.btn_del = QPushButton("删除", editor, objectName="Danger")
        self.btn_del.clicked.connect(self.delete_current)
        bar.addWidget(self.btn_del)
        v.addLayout(bar)

        self.body.set_image_sink(self.insert_image)
        self.body.editor.setPlaceholderText(
            "补充说明、链接、子任务……支持 Markdown；截图可直接粘贴，图片文件可拖进来")
        self.body.editor.textChanged.connect(self._touch)
        # 别名：保存 / 导出 / 复制 / TextSurface 仍按老名字取正文（APP-R15）
        self.editor = self.body.editor
        self.preview = self.body.preview
        self.body_stack = self.body.stack
        v.addWidget(self.body, 1)

        self.stack.addWidget(empty)
        self.stack.addWidget(editor)

    # ================= 列表 =================
    def _in_filter(self, memo):
        if self._filter == "open" and memo.get("done"):
            return False
        if self._filter == "done" and not memo.get("done"):
            return False
        return True

    def _visible(self, keep=None):
        """当前检索 + 筛选下的展示序列（顺序即列表顺序）。

        筛选是硬条件，任何条目都不豁免（切到「已完成」就该只看到已完成）；
        `keep` 只对搜索词生效，且只有重排路径会传——正在编辑的备忘录如果把标题
        改到不再命中搜索词，立刻把它抽走、右栏还开着它，两栏就各说各话了。
        用户主动搜索时（不传 keep）仍然严格过滤。
        """
        q = (self._query or "").strip().lower()
        rows = [m for m in self.repo.ordered() if self._in_filter(m)]
        if not q:
            return rows
        return [m for m in rows
                if q in f"{m.get('title','')} {m.get('body','')}".lower()
                or (keep and m["id"] == keep)]

    def refresh(self, select=None, reload=True, keep=None):
        q = (self._query or "").strip().lower()
        rows = self._visible(keep)
        self._rows = rows

        self._loading = True
        self.list.clear()
        for m in rows:
            it = QListWidgetItem()
            it.setData(Qt.UserRole + 2, m["id"])
            it.setSizeHint(QSize(0, 64))
            self.list.addItem(it)
            row = MemoRow(m, self.list)
            row.toggled.connect(self._toggle_from_row)
            self.list.setItemWidget(it, row)
        self._loading = False

        total, open_n = len(self.repo.all()), self.repo.open_count()
        # 左栏底栏只剩 ~176px（还要放导入/导出），「0 条未完成 · 共 0 条」实测 182px
        # 装不下，1120 宽下也会被省略成「3 条未…」。去掉量词后约 120px，常规即可完整显示；
        # 条数涨到五六位时仍由 ElideLabel 兜底（省略 + 全文 tooltip）。
        if q:
            self.count.setText(f"命中 {len(rows)} · 共 {total}")
        else:
            self.count.setText(f"未完成 {open_n} · 共 {total}")

        ids = [m["id"] for m in rows]
        target = select or self._cur_id
        if target in ids:
            self._select_row(target, reload=reload)
        elif ids:
            self._select_row(ids[0], reload=reload)
        else:
            self._load(None)
            if q:
                self.empty.set_text("🔍", "没有匹配的备忘录",
                                    f"没有找到包含「{self._query}」的备忘录 · 清空搜索")
            elif self._filter == "open":
                self.empty.set_text("✅", "没有未完成的待办", "全部完成了，休息一下")
            elif self._filter == "done":
                self.empty.set_text("🗒️", "还没有已完成的备忘录", "勾选左侧条目即出现在这里")
            else:
                self.empty.set_text("🗒️", "暂无备忘录",
                                    "在上方输入框写下待办，回车即可添加；选中条目可编辑正文")

    def set_filter(self, key):
        self._flush()
        self._filter = key
        self.refresh(select=self._cur_id)

    def _select_row(self, mid, reload=True):
        self._loading = True
        for i in range(self.list.count()):
            if self.list.item(i).data(Qt.UserRole + 2) == mid:
                self.list.setCurrentRow(i)
                break
        self._loading = False
        if reload:
            self._load(self.repo.get(mid))

    def _on_title_edited(self, _text):
        """标题击键：立即同步列表行并置顶，不等 800ms 防抖（MM-9）。"""
        self._touch()
        self._sync_typing()

    def _sync_typing(self):
        """把击键结果先写进**内存**条目，再刷新本行并实时重排。

        排序键含 `updated_at`，只等落盘才更新它，「置顶」就得等 800ms；这里把
        内存里的时间戳一并提前，落盘时 `repo.update` 会再写一次真实时间。
        """
        memo = self.repo.get(self._cur_id)
        if memo is None:
            return
        memo["title"] = self.title_edit.text()
        memo["body"] = self.editor.toPlainText()
        memo["updated_at"] = now_ms()
        self._resort(keep=self._cur_id)     # 顺序变了就重建，重建读到的是上面这份新值
        self._refresh_row(memo, live=True)  # 顺序没变则就地更新；重建后这句是幂等的

    def _order_ids(self, keep=None):
        return [m["id"] for m in self._visible(keep)]

    def _resort(self, keep=None):
        """按真实排序重排列表（MM-9）。

        排序键含 `updated_at`，正在编辑的这条一改就是最新的，应当**立刻置顶**——
        列表顺序本身就是一条信息（「最近动过什么」），让它滞后等于给用户看旧账。

        行是 `setItemWidget` 挂的 QWidget，搬 item 会连带把 widget 一起删掉，
        所以这里走 `reload=False` 的重建：只重排并选回 `keep`，不重新加载编辑器
        （不重置光标与正文）。`keep` 同时让这条豁免搜索词，避免打字打到一半、
        正在写的那条从列表里消失。
        """
        keep = keep or self._cur_id
        cur = [self.list.item(i).data(Qt.UserRole + 2) for i in range(self.list.count())]
        if self._order_ids(keep) == cur:
            return False
        self.refresh(select=keep, reload=False, keep=keep)
        return True

    def _on_select(self):
        if self._loading:
            return
        self._flush()
        it = self.list.currentItem()
        mid = it.data(Qt.UserRole + 2) if it is not None else ""
        # 先切过去再重排：`_cur_id` 换人之后，上一条的「搜索豁免」才到期
        self._load(self.repo.get(mid) if mid else None)
        self._resort(keep=mid)

    def _load(self, memo):
        self._loading = True
        self._save_timer.stop()
        self._dirty = False
        self._cur_id = memo["id"] if memo else ""
        self._rev += 1                     # 换了一条也算内容变了（§19 TA-11）
        if memo is None:
            self.stack.setCurrentWidget(self.empty_page)
        else:
            self.stack.setCurrentWidget(self.editor_page)
            self.title_edit.setText(memo.get("title") or "")
            self.body.set_text(memo.get("body") or "")
            self.done_chk.setChecked(bool(memo.get("done")))
            self.prio_btn.setChecked(memo.get("priority") == "high")
            self._update_meta(memo)
        self._loading = False

    def _update_meta(self, memo):
        dt = time.strftime("%m-%d %H:%M", time.localtime(memo.get("updated_at", 0) / 1000))
        state = "已完成" if memo.get("done") else "未完成"
        self.meta.setText(f"{state} · 更新 {dt}")

    # ================= 编辑与保存 =================
    def _touch(self):
        if self._loading or not self._cur_id:
            return
        self._dirty = True
        self._rev += 1                     # 内容版本，采纳前用它比对
        self.meta.setText("未保存…")
        self._save_timer.start()

    def _flush(self, manual=False):
        if not self._cur_id or not self._dirty:
            if manual and self._cur_id:
                self.ctx.toast("没有需要保存的修改", "info")
            return
        body = self.editor.toPlainText()
        memo = self.repo.update(self._cur_id, title=self.title_edit.text(), body=body)
        self._dirty = False
        if memo is None:
            return
        self._update_meta(memo)
        self._refresh_row(memo)
        # 正文改动走防抖（不在击键路径重排），落盘时补一次置顶
        self._resort(keep=self._cur_id)
        if self.body.is_preview():
            self.preview.set_markdown(body)
        now = time.time()
        if manual or now - self._last_toast > 3:
            self._last_toast = now
            self.ctx.toast("已保存", "ok")

    def manual_save(self):
        self._flush(manual=True)

    def _refresh_row(self, memo, live=False):
        for i in range(self.list.count()):
            it = self.list.item(i)
            if it.data(Qt.UserRole + 2) != memo["id"]:
                continue
            w = self.list.itemWidget(it)
            if w is not None:
                w.refresh_text(memo, live=live)
            return

    def _is_preview(self):
        """当前正文是不是只读渲染态（TA-22）。"""
        return self.body.is_preview()

    def _on_mode_changed(self, preview):
        if preview:
            self._flush()

    def _set_mode(self, preview):
        self.body.set_mode(bool(preview))

    # ================= 动作 =================
    def quick_add(self):
        title = self.quick.text().strip()
        if not title:
            self.ctx.toast("先输入一条待办", "warn")
            return
        self._flush()
        memo = self.repo.create(title=title)
        self.quick.clear()
        moved = self._reveal(memo)
        # 新增必须「看得见」：搜索词归宿主（切页保留关键词，PRD §16.8），页面无权清空，
        # 只能像 MM-9 那样让这条豁免；否则搜着「报告」新增「待机模式」，条目落盘了却
        # 一行都不出现，用户只会以为没加上、再敲一遍（重复条目的来源）。
        self.refresh(select=memo["id"], keep=memo["id"])
        self._set_mode(False)
        self.editor.setFocus()
        self.ctx.toast(f"已添加备忘录 · 已切到「{moved}」" if moved else "已添加备忘录", "ok")

    def _reveal(self, memo):
        """让新条目落在当前筛选能看见的一档里，返回切换后的档名（没切返回空串）。

        筛选取严格条件（MM-9）：在「已完成」里新增一条未完成待办，它不属于这个
        筛选，硬塞进去等于篡改筛选语义。正确做法是把筛选切到能容纳它的一档。
        """
        if self._in_filter(memo):
            return ""
        key = "done" if memo.get("done") else "open"
        btn = self._filter_btns.get(key)
        if btn is not None:
            btn.setChecked(True)          # setChecked 不发 clicked，不会递归回 set_filter
        self._filter = key
        return dict(FILTERS)[key]

    def _toggle_from_row(self, mid, done):
        self._loading = True                 # 刷新会重建行，避免触发选中回调
        self.repo.update(mid, done=done)
        self._loading = False
        self.refresh(select=mid)
        self.ctx.toast("已标记完成" if done else "已取消完成", "ok")

    def _on_done_toggle(self, state):
        if self._loading or not self._cur_id:
            return
        done = state == Qt.Checked
        self.repo.update(self._cur_id, done=done)
        memo = self.repo.get(self._cur_id)
        if memo:
            self._update_meta(memo)
        self.refresh(select=self._cur_id)

    def _on_priority(self):
        if self._loading or not self._cur_id:
            return
        high = self.prio_btn.isChecked()
        self.repo.update(self._cur_id, priority="high" if high else "normal")
        self.refresh(select=self._cur_id)
        self.ctx.toast("已标记为重要" if high else "已取消重要", "ok")

    def delete_current(self):
        if not self._cur_id:
            self.ctx.toast("请先选择一条备忘录", "warn")
            return
        memo = self.repo.get(self._cur_id)
        dlg = ConfirmDialog("删除备忘录", f"确定删除「{display_title(memo)}」？删除后不可恢复。",
                            parent=self)
        if dlg.exec_() != QDialog.Accepted:
            return
        mid = self._cur_id
        current = self.editor.toPlainText()
        self._dirty = False
        self.repo.delete(mid)
        self._cur_id = ""
        self.refresh()
        media.sweep(self.data_dir, [m.get("body") or "" for m in self.repo.all()] + [current])
        self.ctx.toast("已删除备忘录", "ok")

    # ================= AI =================
    # ================= AI（§19 TA-1~TA-12） =================
    def _show_ai_menu(self):
        """工具栏 ✨：动作清单来自本页的 `MemoBodySurface` 声明。

        旧版在这里直接把三条动作写进 `QMenu`，于是「菜单里有哪些」和
        「提示词里有哪些」靠人记着同步；现在两处由同一份声明生成。
        """
        menu = self.ctx.text_menu_for(self.body.ai_widget(), self)
        if menu is None:
            self.ctx.toast("文字助手不可用", "warn")
            return
        if not menu.actions():
            return
        menu.exec_(self.ai_btn.mapToGlobal(QPoint(0, self.ai_btn.height() + 4)))
        menu.deleteLater()          # 每次点击都新建菜单，用完就回收

    # ================= 图片（RD-12） =================
    def insert_image(self, payload):
        """把剪贴板截图 / 本地图片收进 media/，返回要插入的 Markdown（与笔记一致）。"""
        try:
            rel = media.save(payload, self.data_dir)
        except Exception as e:                      # noqa: BLE001 - 单张图失败不阻断编辑
            self.ctx.toast(f"图片插入失败：{e}", "error")
            return ""
        alt = Path(payload).stem if isinstance(payload, Path) else "截图"
        self.ctx.toast(f"已插入图片 · {Path(rel).name}", "ok")
        return f"![{alt}]({rel})"

    # ================= 导入 / 导出 =================
    def export_all(self):
        memos = self.repo.ordered()
        if not memos:
            self.ctx.toast("还没有可导出的备忘录", "warn")
            return
        self._flush()
        default = str(Path.home() / f"备忘录-{time.strftime('%Y%m%d')}.md")
        path, _ = QFileDialog.getSaveFileName(self, "导出备忘录", default, "Markdown (*.md)")
        if not path:
            return
        try:
            target = Path(path)
            text = media.export_assets(to_checklist(memos), target, self.data_dir)
            target.write_text(text, encoding="utf-8")
        except OSError as e:
            self.ctx.toast(f"导出失败：{e}", "error")
            return
        self.ctx.toast(f"已导出 {len(memos)} 条备忘录", "ok")

    def import_memos(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self, "导入备忘录", str(Path.home()),
            "Markdown (*.md *.markdown);;所有文件 (*.*)")
        if not paths:
            return
        imported, failed = [], []
        for p in paths:
            try:
                text = Path(p).read_text("utf-8", errors="replace")
                got = from_checklist(text, p)
                for memo in got:
                    memo["body"] = media.absorb(memo.get("body") or "", Path(p).parent, self.data_dir)
                imported.extend(got)
            except Exception as e:              # noqa: BLE001 - 单文件失败不阻断其它文件
                failed.append(f"{Path(p).name}（{e}）")
        if imported:
            self.repo.append_many(imported)
            self.refresh(select=imported[0]["id"], keep=imported[0]["id"])
        if failed:
            self.ctx.toast(f"导入完成 {len(imported)} 条，{len(failed)} 个文件失败：{failed[0]}", "warn")
        elif imported:
            self.ctx.toast(f"已导入 {len(imported)} 条备忘录", "ok")
        else:
            self.ctx.toast("没有可导入的内容", "warn")

    # ================= 菜单 =================
    def _menu(self, pos):
        it = self.list.itemAt(pos)
        if it is None:
            return
        mid = it.data(Qt.UserRole + 2)
        memo = self.repo.get(mid)
        if memo is None:
            return
        menu = QMenu(self)
        a_open = menu.addAction("查看这条备忘录")
        a_done = menu.addAction("取消完成" if memo.get("done") else "标记完成")
        a_copy = menu.addAction("复制正文")
        menu.addSeparator()
        a_del = menu.addAction("删除")
        act = menu.exec_(self.list.mapToGlobal(pos))
        if act is None:
            return
        if act is a_open:
            self._select_row(mid)
        elif act is a_done:
            self._toggle_from_row(mid, not memo.get("done"))
        elif act is a_copy:
            from PyQt5.QtWidgets import QApplication
            QApplication.clipboard().setText(display_title(memo) + "\n\n" + (memo.get("body") or ""))
            self.ctx.toast("已复制到剪贴板", "ok")
        elif act is a_del:
            self._select_row(mid)
            self.delete_current()

    # ================= 宿主钩子 =================
    def on_search(self, text):
        self._query = text or ""
        self.refresh()
        return len(self._rows)

    def on_activate(self):
        pass

    def on_deactivate(self):
        self._flush()
        self._resort()

    def apply_theme(self):
        self.body.apply_theme()
        self.list.viewport().update()


class MemoBodySurface(TextSurface):
    """备忘录正文的文本面（§19 TA-1）。

    与笔记的差别在内容要求：备忘录是「一条一条」的，模型按清单格式输出才贴得回去。
    `extract` 动作要的是可以勾选的 `- [ ]` 条目，不是散文。
    """

    app_id = "memo"
    surface_id = "memo.body"
    label = "备忘正文"
    actions = MEMO_ACTIONS
    # 不声明 ghost_action（TA-15）：备忘录是「一条一行」的清单，
    # 在某一条后面就地续写在语义上不成立，宿主不会在这里响应 Ctrl+Shift+G。

    def __init__(self, page):
        self.page = page
        self._sel = None
        self._blk = None
        self._scope = ""

    def widget(self):
        # TA-22：预览态必须返回当前可见控件，否则 visible_surfaces() 把
        # 整个文本面判为不可见，命令面板 / 浮条 / AI 菜单会一起消失。
        return self.page.body.ai_widget()

    def text(self):
        self._scope = "document"
        return self.page.editor.toPlainText()

    def selection(self):
        if self.page._is_preview():
            # 渲染文档回不到源码位置：预览态一律「无选中 → 整篇」（TA-21）。
            self._scope = "document"
            self._sel = None
            return ""
        cur = self.page.editor.textCursor()
        if not cur.hasSelection():
            self._sel = None
            return ""
        self._scope = "selection"
        self._sel = QTextCursor(cur)
        return cur.selectedText()

    def block(self):
        if self.page._is_preview():
            self._scope = "document"
            self._blk = None
            return ""
        cur = self.page.editor.textCursor()
        self._scope = "paragraph"
        self._blk = QTextCursor(cur)
        self._blk.select(QTextCursor.BlockUnderCursor)
        return cur.block().text()

    def constraints(self):
        return {
            "format": "Markdown；一条待办一行，用 - [ ] / - [x] 表示未完成与已完成",
            "tone": "简短直白，一条只讲一件事",
            "must_avoid": ["合并成一段散文", "「以下是…」这类前后缀"],
        }

    def revision(self):
        return f"{self.page._cur_id}:{self.page._rev}"

    def apply(self, text, mode):
        ed = self.page.editor
        if not self.page._cur_id:
            return False

        if mode == MODE_REPLACE:
            # 范围决定替换哪儿，理由同笔记（§19 TA-5）
            if self._scope == "selection" and self._sel is not None:
                QTextCursor(self._sel).insertText(text)
            elif self._scope == "paragraph" and self._blk is not None:
                QTextCursor(self._blk).insertText(text)
            else:
                # 不用 setPlainText：它会清空撤销栈，让「采纳整篇重写」无法撤回，
                # 还会把光标弹回文档开头（TA-12 / TA-19）。
                cur = QTextCursor(ed.document())
                cur.select(QTextCursor.Document)
                cur.insertText(text)
        elif mode == MODE_INSERT:
            insert_block_text(ed, text)
        elif mode == MODE_APPEND:
            # 用光标追加，不用 setPlainText：后者会把光标重置到文档开头、
            # 清空撤销栈——就地建议按 Tab 采纳后用户会突然「跳回开头」，
            # 而且这一次采纳无法撤销（TA-15）。
            body = ed.toPlainText()
            sep = "" if not body.strip() or body.endswith("\n") else "\n\n"
            cur = QTextCursor(ed.document())
            cur.movePosition(QTextCursor.End)
            cur.insertText(sep + text.strip() + "\n")
            ed.setTextCursor(cur)
        else:
            return False

        self._sel = None
        self._blk = None
        self.page._touch()
        self.page._flush()
        return True
