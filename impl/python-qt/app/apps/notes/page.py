"""笔记应用页面（PRD §18.3 NS-1~NS-10）。

结构：左列表（新建 / 导入 / 计数 / 导出全部）+ 右详情（标题 + 编辑/预览 + AI 面板）。
落盘：800ms 防抖自动保存，切换条目 / 切页 / 关闭前强制保存。
"""
import time
from pathlib import Path

from PyQt5.QtCore import QPoint, Qt, QTimer
from PyQt5.QtGui import QKeySequence, QTextCursor
from PyQt5.QtWidgets import (
    QApplication, QDialog, QFileDialog, QHBoxLayout, QLabel, QLineEdit,
    QListWidgetItem, QMenu, QPushButton, QShortcut, QStackedWidget, QVBoxLayout, QWidget,
)

from ... import media
from ...core.storage import now_ms
from ...core.text_ai import MODE_APPEND, MODE_INSERT, MODE_REPLACE, TextSurface
from ...core.uikit import ListDetailPage, insert_block_text
from ...ui.dialogs import ConfirmDialog, InputDialog
from ...ui.md_editor import MarkdownPreviewEditor
from ...ui.widgets import ElideLabel, EmptyState, TwoLineDelegate
from .data import (
    NoteRepo, display_title, from_json, from_markdown, plain_preview,
    safe_filename, sub_line, to_markdown, unique_name,
)


class NotesPage(ListDetailPage):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.repo = NoteRepo(ctx)
        self.data_dir = ctx.data_dir               # 图片资产的基准目录（media/ 在它下面）
        self._cur_id = ""
        self._dirty = False
        self._loading = False
        self._query = ""
        self._last_toast = 0.0
        self._rows = []                     # 当前列表展示的笔记（已过滤排序）
        self._mode_applied = False          # 构造期按设置定一次态（NS-15）

        self._build_left()
        self._build_right()
        self._bind_shortcuts()

        # 文本面注册（§19 TA-2）：本页只声明「这段文字是什么」，
        # 浮条 / 动作菜单 / 命令面板 / 结果卡全由宿主装配，页面只声明 TextSurface。
        # `_rev` 是内容的版本号，采纳前用它拦住「看结果的功夫里正文被换掉了」。
        self._rev = 0
        self._surface = NotesBodySurface(self)
        self.ctx.text_ai.attach(self._surface)

        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(800)
        self._save_timer.timeout.connect(lambda: self._flush())

        hint = self.repo.corrupt_backup()
        self.refresh()
        self.apply_settings()
        if hint:
            self.ctx.toast(f"笔记数据损坏，已备份为 {hint.name}", "warn")

    # ================= 应用设置（§18.7） =================
    def apply_settings(self):
        """把本应用的设置落到实际行为上（保存设置后由页面自己重新应用）。"""
        st = self.ctx.settings
        ms = int(st.get("autosave_ms", 800) or 800)
        self._save_timer.setInterval(max(300, ms))
        # 构造期必须定一次态：refresh() 可能已经选中第一条笔记（_cur_id 非空），
        # 只用 _cur_id 当哨兵会让「默认预览」被整段跳过。之后用户手动切过模式，
        # 保存设置时就不该再把它抢回去（NS-15 / APP-R15）。
        if self._mode_applied and self._cur_id:
            return
        preview = bool(st.get("default_preview", True))
        self._set_mode(preview)
        self._mode_applied = True

    def open_settings(self):
        """本应用的可调项（设置 / 提示词 / 数据）——交给宿主在「应用」页内嵌呈现。

        应用不自己造窗口：面板的返回按钮会回到笔记页（PRD AL-2 / AL-7）。
        """
        self.ctx.open_app_settings(0)

    # ================= 左栏 =================
    def _build_left(self):
        btn_new = QPushButton("＋ 新建", self, objectName="Primary")
        btn_new.setFixedHeight(30)
        btn_new.clicked.connect(self.new_note)
        self.left_header.addWidget(btn_new)
        self.left_header.addStretch(1)
        btn_import = QPushButton("导入", self, objectName="GhostMini")
        btn_import.setToolTip("导入 .md / .json 笔记")
        btn_import.clicked.connect(self.import_notes)
        self.left_header.addWidget(btn_import)
        btn_set = QPushButton("⚙", self, objectName="GhostMini")
        # 同备忘录：按 sizeHint（字形 + QSS 内边距）给宽，不写死 32px 这种
        # 「刚好够、改个字号就切」的魔数（TH-18）。
        btn_set.setFixedSize(btn_set.sizeHint())
        btn_set.setToolTip("笔记应用设置")
        btn_set.clicked.connect(self.open_settings)
        self.left_header.addWidget(btn_set)

        self.list.setItemDelegate(TwoLineDelegate(self.list))
        self.list.itemSelectionChanged.connect(self._on_select)
        self.list.customContextMenuRequested.connect(self._menu)

        self.count = ElideLabel("", self, objectName="AppCount", natural=True)
        self.left_footer.addWidget(self.count)
        self.left_footer.addStretch(1)
        btn_all = QPushButton("导出全部", self, objectName="GhostMini")
        btn_all.clicked.connect(self.export_all)
        self.left_footer.addWidget(btn_all)

    # ================= 右栏 =================
    def _build_right(self):
        self.stack = QStackedWidget(self)
        self.right_layout.addWidget(self.stack, 1)

        empty = QWidget(self)
        ev = QVBoxLayout(empty)
        ev.setContentsMargins(0, 0, 0, 0)
        self.empty = EmptyState("📝", "还没有笔记",
                               "点左上角「＋ 新建」写下第一条；支持 Markdown，Ctrl+S 立即保存", empty)
        ev.addWidget(self.empty, 1)
        self.empty_page = empty

        editor = QWidget(self)
        v = QVBoxLayout(editor)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(10)
        self.editor_page = editor

        head = QHBoxLayout()
        head.setSpacing(8)
        self.title_edit = QLineEdit(editor, objectName="AppTitle")
        self.title_edit.setPlaceholderText("未命名笔记")
        self.title_edit.textEdited.connect(self._on_title_edited)
        head.addWidget(self.title_edit, 1)
        self.meta = QLabel("", editor, objectName="AppMeta")
        head.addWidget(self.meta)
        v.addLayout(head)

        # 动作行单独一行：最小窗宽下（右侧仅约 400px）六个按钮与标题挤在一起会溢出
        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.ai_btn = QPushButton("✨ AI", editor, objectName="GhostMini")
        self.ai_btn.setToolTip("对选中的文字或整篇做 AI 加工")
        # 不 setMenu：动作菜单在每次点击时才向宿主生成。菜单是静态对象的话，
        # 「有没有可加工的文字」这种状态会停在页面构造那一刻（§19 TA-3）。
        self.ai_btn.clicked.connect(self._show_ai_menu)

        # 模式按钮由共享控件提供（APP-R15）：默认预览，点「编辑」才进编辑态。
        # 页面只负责把它摆进本页动作行，控件不认识本页布局、也不碰落盘。
        self.body = MarkdownPreviewEditor(editor, base=self.data_dir, default_preview=True)
        self.body.modeChanged.connect(self._on_mode_changed)

        self.btn_export = QPushButton("导出", editor, objectName="GhostMini")
        self.btn_export.clicked.connect(self.export_current)
        # 复制正文（CP-4）：导出要落文件、还要选路径，而「拿去贴到别处」是更常见的
        # 动作。整篇 Markdown 原样复制（含标题层级 / 图片相对路径），与导出同源。
        self.btn_copy = QPushButton("复制正文", editor, objectName="GhostMini")
        self.btn_copy.setToolTip("把这篇笔记的 Markdown 正文复制到剪贴板")
        self.btn_copy.clicked.connect(self.copy_body)
        self.btn_del = QPushButton("删除", editor, objectName="Danger")
        self.btn_del.clicked.connect(self.delete_current)

        bar.addWidget(self.ai_btn)
        bar.addWidget(self.body.mode_button())
        bar.addStretch(1)
        bar.addWidget(self.btn_copy)
        bar.addWidget(self.btn_export)
        bar.addWidget(self.btn_del)
        v.addLayout(bar)

        self.body.set_image_sink(self.insert_image)
        self.body.editor.setPlaceholderText(
            "支持 Markdown：# 标题　- 列表　**粗体**　| 表格 |　``` 代码块 ```\n"
            "截图可直接 Ctrl+V 粘贴，图片文件可拖进来（右键也能插入）")
        self.body.editor.textChanged.connect(self._touch)
        # 别名：保存 / 导出 / 复制 / TextSurface 仍按老名字取正文，
        # 换成平台控件不该逼着整页改写（APP-R15）。
        self.editor = self.body.editor
        self.preview = self.body.preview
        self.body_stack = self.body.stack
        v.addWidget(self.body, 1)

        self.stack.addWidget(empty)
        self.stack.addWidget(editor)

    def _bind_shortcuts(self):
        QShortcut(QKeySequence("Ctrl+S"), self, activated=self.manual_save)

    # ================= 列表 =================
    def _visible(self, keep=None):
        """当前检索下的展示序列（顺序即列表顺序，refresh / 重排共用）。

        `keep` 指定「**不许被搜索词踢出去**」的那一条，只有重排路径会传：
        正在编辑的笔记如果把标题改到不再命中搜索词，立刻把它从左栏抽走、
        右栏编辑器却还开着它，就成了两栏各说各话。用户主动搜索时（不传 keep）
        仍然严格过滤——搜索是「我在找东西」，不该被当前页兜住。
        """
        q = (self._query or "").strip().lower()
        notes = self.repo.ordered()
        if not q:
            return notes
        return [n for n in notes
                if q in self._hit_text(n) or (keep and n["id"] == keep)]

    def refresh(self, select=None, reload=True, keep=None):
        q = (self._query or "").strip().lower()
        notes = self._visible(keep)
        self._rows = notes

        self._loading = True
        self.list.clear()
        for n in notes:
            title, sub, tip = self._row_texts(n)
            self.list.addItem(_list_item(title, sub, n["id"], tip=tip))
        self._loading = False

        self.count.setText(f"命中 {len(notes)} / 共 {len(self.repo.all())} 条" if q
                           else f"{len(notes)} 条笔记")
        target = select or self._cur_id
        ids = [n["id"] for n in notes]
        if target in ids:
            self._select_row(target, reload=reload)
        elif ids:
            self._select_row(ids[0], reload=reload)
        else:
            self._load(None)
            if q:
                self.empty.set_text("🔍", "没有匹配的笔记", f"没有找到包含「{self._query}」的笔记 · 清空搜索")
            else:
                self.empty.set_text("📝", "还没有笔记",
                                    "点左上角「＋ 新建」写下第一条；支持 Markdown，Ctrl+S 立即保存")

    @staticmethod
    def _hit_text(n):
        return f"{n.get('title','')} {n.get('body','')} {' '.join(n.get('tags') or [])}".lower()

    def _select_row(self, nid, reload=True):
        self._loading = True
        for i in range(self.list.count()):
            if self.list.item(i).data(Qt.UserRole + 2) == nid:
                self.list.setCurrentRow(i)
                break
        self._loading = False
        if reload:
            self._load(self.repo.get(nid))

    def _on_select(self):
        if self._loading:
            return
        self._flush()
        it = self.list.currentItem()
        nid = it.data(Qt.UserRole + 2) if it is not None else ""
        # 先切过去再重排：`_cur_id` 换人之后，上一条的「搜索豁免」才到期，
        # 该被过滤掉的才会真正从列表消失
        self._load(self.repo.get(nid) if nid else None)
        self._resort(keep=nid)

    def _load(self, note):
        self._loading = True
        self._save_timer.stop()
        self._dirty = False
        self._cur_id = note["id"] if note else ""
        self._rev += 1                     # 换了一条笔记也算内容变了
        if note is None:
            self.stack.setCurrentWidget(self.empty_page)
        else:
            self.stack.setCurrentWidget(self.editor_page)
            self.title_edit.setText(note.get("title") or "")
            self.body.set_text(note.get("body") or "")
            self._update_meta(note)
        self._loading = False

    def _update_meta(self, note):
        dt = time.strftime("%m-%d %H:%M", time.localtime(note.get("updated_at", 0) / 1000))
        self.meta.setText(f"{len(note.get('body') or '')} 字 · 更新 {dt}")

    # ================= 编辑与保存 =================
    def _touch(self):
        if self._loading or not self._cur_id:
            return
        self._dirty = True
        # 内容版本号：AI 结果卡在你「看结果」的时候如果正文被改过，
        # 采纳时会被这个号拦住（§19 TA-11），不会把答案盖到别的笔记上。
        self._rev += 1
        self.meta.setText("未保存…")
        self._save_timer.start()

    def _flush(self, manual=False):
        if not self._cur_id or not self._dirty:
            if manual and self._cur_id:
                self.ctx.toast("没有需要保存的修改", "info")
            return
        body = self.editor.toPlainText()
        note = self.repo.update(self._cur_id, title=self.title_edit.text(), body=body)
        self._dirty = False
        if note is None:
            return
        self._update_meta(note)
        self._refresh_row(note)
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

    # ---------- 列表行同步（NS-11） ----------
    def _row_of(self, nid):
        """按业务 id 找列表行号（找不到返回 -1）。"""
        for i in range(self.list.count()):
            if self.list.item(i).data(Qt.UserRole + 2) == nid:
                return i
        return -1

    @staticmethod
    def _row_texts(note, with_preview=True):
        """列表行三段文案：标题 / 副行 / tooltip。

        refresh 建行与编辑后就地同步共用这一份，避免「重建时对、就地更新时少一段」
        这种只有肉眼才能发现的分叉（NS-11）。`with_preview=False` 用于击键路径：
        正文预览要正则扫全文，长笔记每敲一个字都重算会掉字感。
        """
        title = display_title(note)
        sub = sub_line(note)
        if note.get("pinned"):
            sub = "📌 " + sub
        body = note.get("body") or ""
        tip = title + ("\n" + plain_preview(body, 160)
                       if with_preview and body else "")
        return title, sub, tip

    def _on_title_edited(self, _text):
        """标题击键：立即同步列表标题并置顶，不等 800ms 防抖。

        标题是列表的主展示文本，防抖是「什么时候落盘」的优化，不该顺带把
        列表刷新也推迟——用户改完标题抬头看列表还是旧字，就是数据没保存。
        """
        self._touch()
        self._sync_typing()

    def _sync_typing(self):
        """把击键结果先写进**内存**条目，再就地刷新本行并实时重排。

        排序键是 `updated_at`，只等落盘才更新它的话，「置顶」就要等 800ms；
        这里把内存里的时间戳一并提前——落盘时 `repo.update` 会再写一次真实时间，
        两者只差几百毫秒，磁盘数据不会因此变脏（中途崩溃也只是回退到旧时间）。
        """
        note = self.repo.get(self._cur_id)
        if note is None:
            return
        note["title"] = self.title_edit.text()
        note["body"] = self.editor.toPlainText()
        note["updated_at"] = now_ms()
        self._resort(keep=self._cur_id)   # 顺序变了就重建，重建读到的是上面这份新值
        self._refresh_row(note, live=True)  # 顺序没变则就地更新；重建后这句是幂等的

    def _refresh_row(self, note, live=False):
        """同步该行：标题 + 副行 + tooltip（NS-11）。

        `live=True` 是击键路径：tooltip 只换首行标题，正文预览沿用旧值，
        等落盘（`live=False`）再整体重算。
        """
        i = self._row_of(note["id"])
        if i < 0:
            return
        title, sub, tip = self._row_texts(note, with_preview=not live)
        it = self.list.item(i)
        it.setData(Qt.DisplayRole, title)
        it.setData(Qt.UserRole + 1, sub)
        if live:
            head, sep, rest = it.toolTip().partition("\n")
            tip = title + (sep + rest if sep else "")
        it.setToolTip(tip)
        # 副行字数变化可能改变折行数 → 行高要重算；延迟布局不动滚动位置（TH-20）
        self.list.scheduleDelayedItemsLayout()

    def _order_ids(self, keep=None):
        return [n["id"] for n in self._visible(keep)]

    def _resort(self, keep=None):
        """按真实排序重排列表（NS-12）。

        排序键是 `updated_at`，正在编辑的这条一改就是最新的，应当**立刻置顶**——
        列表顺序本身就是一条信息（「最近动过什么」），让它滞后等于给用户看旧账。

        走 `refresh(reload=False)` 而不是搬行：改标题可能让这条不再命中当前检索词，
        搬行只会把它留在原地。`keep` 把当前条目排除在搜索过滤之外，避免「打字打到
        一半，正在写的那条从列表里消失」；`reload=False` 只重排与选回，不重新
        `setPlainText`——重排绝不该重置编辑器光标与正文。
        """
        keep = keep or self._cur_id
        cur = [self.list.item(i).data(Qt.UserRole + 2) for i in range(self.list.count())]
        if self._order_ids(keep) == cur:
            return False
        self.refresh(select=keep, reload=False, keep=keep)
        return True

    def _is_preview(self):
        """当前正文是不是只读渲染态（TA-22）。"""
        return self.body.is_preview()

    def _on_mode_changed(self, preview):
        """控件切态后页面补业务动作：回预览前把未落盘的改动收掉。"""
        if preview:
            self._flush()

    def _set_mode(self, preview):
        self.body.set_mode(bool(preview))

    # ================= 动作 =================
    def new_note(self):
        self._flush()
        note = self.repo.create()
        # 同 MM-9：搜索词归宿主、切页保留关键词，页面无权清空，只能让新建的这条
        # 豁免，否则搜索态下新建笔记会「消失」——列表里看不到，用户只能再建一条。
        self.refresh(select=note["id"], keep=note["id"])
        self._set_mode(False)
        self.title_edit.setFocus()
        self.title_edit.selectAll()
        self.ctx.toast("已新建笔记", "ok")

    def delete_current(self):
        if not self._cur_id:
            self.ctx.toast("请先选择一条笔记", "warn")
            return
        note = self.repo.get(self._cur_id)
        dlg = ConfirmDialog("删除笔记", f"确定删除「{display_title(note)}」？删除后不可恢复。", parent=self)
        if dlg.exec_() != QDialog.Accepted:
            return
        nid = self._cur_id
        current = self.editor.toPlainText()      # 未落盘的那条也算「仍在用」
        self._dirty = False
        self.repo.delete(nid)
        self._cur_id = ""
        self.refresh()
        # 图片是按内容哈希命名的，可能被多条笔记共用，所以按「全库引用」清理而不是按本条
        media.sweep(self.data_dir, [n.get("body") or "" for n in self.repo.all()] + [current])
        self.ctx.toast("已删除笔记", "ok")

    def toggle_pin(self, nid):
        note = self.repo.get(nid)
        if note is None:
            return
        self.repo.update(nid, pinned=not note.get("pinned"))
        self.refresh(select=nid)
        self.ctx.toast("已置顶" if not note.get("pinned") else "已取消置顶", "ok")

    def rename(self, nid):
        note = self.repo.get(nid)
        if note is None:
            return
        dlg = InputDialog("重命名笔记", "输入新的标题", note.get("title") or display_title(note), parent=self)
        if dlg.exec_() != QDialog.Accepted:
            return
        title = dlg.edit.text().strip()
        self.repo.update(nid, title=title)
        self.refresh(select=nid)
        self.ctx.toast("已重命名", "ok")

    # ================= AI（§19 TA-1~TA-12） =================
    def _show_ai_menu(self):
        """工具栏 ✨：向宿主要一份动作菜单，在按钮下方弹出。

        本页不知道有哪些动作、也不知道点了之后怎么请求——那些都在宿主。
        它只回答一件事：哪个控件是本页的正文（`NotesBodySurface`）。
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
        """把剪贴板截图 / 本地图片收进 media/，返回要插入的 Markdown。

        落盘失败只 toast，不抛给编辑器：一张图读不出来不该打断正在写的正文。
        """
        try:
            rel = media.save(payload, self.data_dir)
        except Exception as e:                      # noqa: BLE001 - 单张图失败不阻断编辑
            self.ctx.toast(f"图片插入失败：{e}", "error")
            return ""
        alt = Path(payload).stem if isinstance(payload, Path) else "截图"
        self.ctx.toast(f"已插入图片 · {Path(rel).name}", "ok")
        return f"![{alt}]({rel})"

    # ================= 导入 / 导出 =================
    def _with_meta(self):
        """导出是否带 front-matter（应用设置 export_frontmatter）。"""
        return bool(self.ctx.settings.get("export_frontmatter", True))

    def copy_body(self):
        """复制这篇笔记的 Markdown 正文（CP-4）。

        先 `_flush()`：用户可能刚敲完还没等防抖落盘，直接读 repo 会复制到旧内容。
        文本走 `to_markdown`，与「导出为 .md」完全同源——同一篇笔记，复制出来和
        导出出来必须是一个样子，不能各拼一套。
        """
        note = self.repo.get(self._cur_id)
        if note is None:
            self.ctx.toast("请先选择一条笔记", "warn")
            return
        self._flush()
        note = self.repo.get(self._cur_id) or note
        text = to_markdown(note, self._with_meta())
        if not text.strip():
            self.ctx.toast("这篇笔记还是空的", "warn")
            return
        QApplication.clipboard().setText(text)
        self.ctx.toast("已复制正文", "ok")

    def export_current(self):
        note = self.repo.get(self._cur_id)
        if note is None:
            self.ctx.toast("请先选择一条笔记", "warn")
            return
        self._flush()
        suggested = str(Path.home() / f"{safe_filename(display_title(note))}.md")
        path, _ = QFileDialog.getSaveFileName(self, "导出笔记", suggested, "Markdown (*.md)")
        if not path:
            return
        try:
            target = Path(path)
            text = media.export_assets(to_markdown(note, self._with_meta()), target, self.data_dir)
            target.write_text(text, encoding="utf-8")
        except OSError as e:
            self.ctx.toast(f"导出失败：{e}", "error")
            return
        self.ctx.toast(f"已导出 {Path(path).name}", "ok")

    def export_all(self):
        notes = self.repo.ordered()
        if not notes:
            self.ctx.toast("还没有可导出的笔记", "warn")
            return
        self._flush()
        folder = QFileDialog.getExistingDirectory(self, "选择导出目录", str(Path.home()))
        if not folder:
            return
        used, ok = set(), 0
        base = Path(folder)
        for n in notes:
            name = unique_name(safe_filename(display_title(n)), used) + ".md"
            try:
                target = base / name
                text = media.export_assets(to_markdown(n, self._with_meta()), target, self.data_dir)
                target.write_text(text, encoding="utf-8")
                ok += 1
            except OSError:
                continue
        self.ctx.toast(f"已导出 {ok}/{len(notes)} 条笔记", "ok" if ok == len(notes) else "warn")

    def import_notes(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self, "导入笔记", str(Path.home()),
            "笔记文件 (*.md *.markdown *.json);;Markdown (*.md *.markdown);;JSON (*.json);;所有文件 (*.*)")
        if not paths:
            return
        imported, failed = [], []
        for p in paths:
            try:
                text = Path(p).read_text("utf-8", errors="replace")
                notes = from_json(text) if p.lower().endswith(".json") else [from_markdown(text, p)]
                # 导出时图片被搬到 `<笔记名>.assets/`；导回来要把它们收进 media/ 并改链接，
                # 否则笔记里还指着导入来源机器上的旧路径（RD-11 / RD-12）
                for note in notes:
                    note["body"] = media.absorb(note.get("body") or "", Path(p).parent, self.data_dir)
                imported.extend([n for n in notes if (n.get("body") or n.get("title"))])
            except Exception as e:                  # noqa: BLE001 - 单文件失败不阻断其它文件
                failed.append(f"{Path(p).name}（{e}）")
        if imported:
            self.repo.append_many(imported)
            self.refresh(select=imported[0]["id"])
        if failed:
            self.ctx.toast(f"导入完成 {len(imported)} 条，{len(failed)} 个文件失败：{failed[0]}", "warn")
        elif imported:
            self.ctx.toast(f"已导入 {len(imported)} 条笔记", "ok")
        else:
            self.ctx.toast("没有可导入的内容", "warn")

    # ================= 菜单 =================
    def _menu(self, pos):
        it = self.list.itemAt(pos)
        if it is None:
            return
        nid = it.data(Qt.UserRole + 2)
        note = self.repo.get(nid)
        if note is None:
            return
        menu = QMenu(self)
        a_open = menu.addAction("查看这条笔记")
        a_copy = menu.addAction("复制正文")
        menu.addSeparator()
        a_pin = menu.addAction("取消置顶" if note.get("pinned") else "置顶")
        a_ren = menu.addAction("重命名")
        a_exp = menu.addAction("导出为 .md")
        menu.addSeparator()
        a_del = menu.addAction("删除")
        act = menu.exec_(self.list.mapToGlobal(pos))
        if act is None:
            return
        if act is a_open:
            self._select_row(nid)
        elif act is a_copy:
            # 右键那条不一定已被选中：先切过去再复制，否则复制到的是「上一次打开」的
            self._select_row(nid)
            self.copy_body()
        elif act is a_pin:
            self.toggle_pin(nid)
        elif act is a_ren:
            self.rename(nid)
        elif act is a_exp:
            self._select_row(nid)
            self.export_current()
        elif act is a_del:
            self._select_row(nid)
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


class NotesBodySurface(TextSurface):
    """笔记正文的文本面（§19 TA-1）。

    五个取文方法 + 一个回写方法就是全部契约。页面不再拼 messages、不再建面板，
    也不再自己记「该插入还是该替换」——那些由动作声明与本次取文范围决定。
    """

    app_id = "notes"
    surface_id = "notes.body"
    label = "笔记正文"
    # 笔记是连续写作：光标后接一句续写成立，因此声明就地建议（TA-15）。
    # 复用已有的 `continue` 提示词，不新增动作，也不改取文与回写语义。
    ghost_action = "continue"

    def __init__(self, page):
        self.page = page
        self._sel = None          # 选区快照
        self._blk = None          # 段落快照
        self._scope = ""          # 最近一次取文实际用的范围

    # ---------- 取文 ----------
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
        self._sel = QTextCursor(cur)      # 快照：点浮条按钮时焦点会动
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

    # ---------- 语义 ----------
    def constraints(self):
        """笔记正文是 Markdown，输出必须仍是 Markdown。

        不声明这一条，模型会把「- 三项待办」润成一段散文——贴回编辑器就毁版了。
        """
        return {
            "format": "Markdown（标题层级、列表、代码块按原文保留）",
            "must_keep": ["原文的 Markdown 结构",
                          "图片引用（形如 ![说明](media/xxx.png)）"],
            "must_avoid": ["「以下是…」这类前后缀", "正文之外的说明"],
        }

    def revision(self):
        return f"{self.page._cur_id}:{self.page._rev}"

    # ---------- 回写 ----------
    def apply(self, text, mode):
        ed = self.page.editor
        if not self.page._cur_id:
            return False

        if mode == MODE_REPLACE:
            # 按本次实际取文范围决定替换哪儿：整篇、选区、还是一段。
            # 只看 mode 不够——`polish` 在没选中时降级成段落，若这里当成
            # 整篇替换，用户会看着光标所在的一句把整篇笔记换掉。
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
            sep = "" if not body or body.endswith("\n") else "\n\n"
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


def _list_item(title, sub, nid, tip=""):
    """列表项：DisplayRole=标题，UserRole+1=副行，UserRole+2=业务 id。"""
    it = QListWidgetItem(title)
    it.setData(Qt.UserRole + 1, sub)
    it.setData(Qt.UserRole + 2, nid)
    it.setToolTip(tip or title)
    return it
