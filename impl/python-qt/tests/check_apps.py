"""组件化平台自检（PRD §16.8）。

不依赖 pytest：

    cd impl/python-qt
    python tests/check_apps.py

覆盖：应用发现 / 契约校验 / 笔记与备忘录的持久化与导入导出 /
AI 网关降级 / 主窗口导航与搜索转发 / 应用层反向依赖禁令。
"""
import os
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["UTOPILOT_DATA_DIR"] = tempfile.mkdtemp(prefix="utopilot-check-")

from PyQt5.QtCore import QEventLoop, QTimer          # noqa: E402
from PyQt5.QtWidgets import QApplication, QWidget             # noqa: E402

app = QApplication.instance() or QApplication([])

from app import config, theme                        # noqa: E402
from app.core import registry                        # noqa: E402
from app.core.ai import AIGateway                    # noqa: E402
from app.core.plugin import AppContext, Manifest, ManifestError  # noqa: E402
from app.core.storage import app_data_dir            # noqa: E402
from app.core.prompts import load_defaults           # noqa: E402
from app.core.text_ai import (                       # noqa: E402
    CATALOG, MODE_CLIPBOARD, MODE_REPORT, SCOPE_DOCUMENT, SCOPE_PARAGRAPH,
    SCOPE_SELECTION, EmptyInput, MissingPrompt, TextAssistant, TextHub,
    TextSurface, UnknownAction, render_constraints, validate_constraints,
)

theme.apply(app, "light")

RESULTS = []


def _drop_visible_windows():
    """每条用例结束后收起遗留窗口。

    离屏环境下可见的 MainWindow 会一直累积（用例里的 w 都是局部变量，靠 GC 收），
    攒到第三个再 show 新窗口时 Qt 层直接崩掉：没有 traceback，进程 rc=127，
    stdout 停在上一行用例名（本次新增用例后稳定复现）。收掉可见窗口即稳定。
    """
    for w in list(app.topLevelWidgets()):
        if w.isVisible():
            w.hide()
    app.processEvents()


def check(name, fn):
    try:
        fn()
        RESULTS.append((True, name, ""))
        print(f"  ✓ {name}")
    except Exception as e:                           # noqa: BLE001 - 自检需要继续跑完
        RESULTS.append((False, name, f"{type(e).__name__}: {e}"))
        print(f"  ✗ {name}  →  {type(e).__name__}: {e}")
    finally:
        _drop_visible_windows()


def make_ctx(app_id):
    return AppContext(
        app_id=app_id,
        app_dir=registry.APPS_DIR / app_id,
        data_dir=app_data_dir(app_id),
        ai=AIGateway(),
        _toast=lambda *a, **k: None,
        _open_page=lambda *a, **k: None,
        _log=lambda *a, **k: None,
    )


# ---------------------------------------------------------------- 发现与契约
def test_discovery():
    reg = registry.discover()
    ids = [e.id for e in reg.entries]
    assert "notes" in ids and "memo" in ids, ids
    assert not reg.problems, reg.problems
    assert ids.index("notes") < ids.index("memo"), "order 未生效"
    for e in reg.entries:
        assert e.manifest.id == e.id and e.manifest.name
        assert e.plugin is not None


def test_manifest_validation():
    for bad in ({"id": "Bad-Id", "name": "x"}, {"id": "ok_id"}, {"id": "ok", "name": ""}):
        try:
            Manifest.from_dict(bad)
        except ManifestError:
            continue
        raise AssertionError(f"非法 manifest 未被拒绝：{bad}")
    m = Manifest.from_dict({"id": "ok_id", "name": "好"})
    assert m.searchable and m.placeholder == "搜索好"


def test_discovery_degrades(tmp=None):
    """坏 manifest / 缺 plugin 的目录被跳过，不抛异常。"""
    root = Path(tempfile.mkdtemp(prefix="utopilot-apps-")) / "apps"
    (root / "broken").mkdir(parents=True)
    (root / "broken" / "manifest.json").write_text("{ not json", "utf-8")
    (root / "empty").mkdir()
    (root / "empty" / "manifest.json").write_text('{"id":"empty","name":"空"}', "utf-8")
    reg = registry.discover(root)
    assert not reg.entries, [e.id for e in reg.entries]
    assert len(reg.problems) == 2, reg.problems


# ---------------------------------------------------------------- 笔记
def test_notes_persist_and_roundtrip():
    from app.apps.notes.data import (
        NoteRepo, display_title, from_json, from_markdown, to_markdown,
    )
    ctx = make_ctx("notes")
    repo = NoteRepo(ctx)
    n = repo.create(title="", body="# 从标题回退\n\n正文")
    assert display_title(n) == "从标题回退", display_title(n)
    repo.update(n["id"], title="会议纪要", tags=["项目"])

    fresh = NoteRepo(make_ctx("notes"))          # 模拟重启：重新读盘
    got = fresh.get(n["id"])
    assert got and got["title"] == "会议纪要" and got["tags"] == ["项目"], got

    md = to_markdown(got)
    assert md.startswith("---\ntitle: 会议纪要"), md[:40]
    back = from_markdown(md, "x.md")
    assert back["title"] == "会议纪要" and "正文" in back["body"], back

    js = from_json('[{"title":"导入1","body":"b"},{"title":"导入2"}]')
    assert [x["title"] for x in js] == ["导入1", "导入2"], js
    assert js[0]["id"] != js[1]["id"]


def test_notes_page_flow():
    from app.apps.notes.page import NotesPage
    page = NotesPage(make_ctx("notes"))
    page.new_note()
    page.editor.setPlainText("# 标题\n\n正文内容")
    page._flush(manual=True)
    assert page.list.count() >= 1
    assert page.on_search("正文内容") == 1, "搜索未命中"
    assert page.on_search("不存在的词") == 0
    page.on_search("")
    page.apply_theme()


# ---------------------------------------------------------------- 备忘录
def test_memo_persist_and_roundtrip():
    from app.apps.memo.data import MemoRepo, from_checklist, to_checklist
    ctx = make_ctx("memo")
    repo = MemoRepo(ctx)
    m = repo.create(title="买牛奶", body="- 全脂\n- 半脂", priority="high")
    repo.update(m["id"], done=True)

    fresh = MemoRepo(make_ctx("memo"))
    got = fresh.get(m["id"])
    assert got and got["done"] and got["priority"] == "high", got

    md = to_checklist(fresh.ordered())
    assert "- [x] ⭐ 买牛奶" in md, md
    back = from_checklist(md)
    assert back and back[0]["title"] == "买牛奶" and back[0]["done"], back
    assert back[0]["priority"] == "high", back[0]

    single = from_checklist("随手记一段没有清单的文字")
    assert len(single) == 1 and single[0]["title"].startswith("随手记"), single


def test_memo_page_flow():
    from app.apps.memo.page import MemoPage
    page = MemoPage(make_ctx("memo"))
    page.quick.setText("写周报")
    page.quick_add()
    assert page.list.count() >= 1
    page.done_chk.setChecked(True)
    assert page.repo.get(page._cur_id)["done"] is True
    page.set_filter("open")
    assert page._rows == [] or all(not x["done"] for x in page._rows)
    page.set_filter("all")
    assert page.on_search("周报") >= 1
    page.on_search("")


def test_new_item_visible_under_search():
    """搜索态 / 筛选态下新增的条目必须看得见（MM-9 / NS-11 的延伸）。

    真实场景：顶栏关键词跨页保留（PRD §16.8），用户在「报告」的搜索结果里新增
    「待机模式」——条目已落盘，但列表一行都不出现，用户只会以为没加上、再敲一遍，
    于是数据里堆出重复条目。这里锁住两条：搜索词豁免自身、筛选不含它时自动切换。
    """
    from PyQt5.QtCore import Qt
    from app.apps.memo.page import MemoPage
    from app.apps.notes.page import NotesPage

    def ctx_at(app_id):
        d = Path(tempfile.mkdtemp(prefix=f"utopilot-reveal-{app_id}-"))
        return AppContext(app_id=app_id, app_dir=registry.APPS_DIR / app_id, data_dir=d,
                          ai=AIGateway(), _toast=lambda *a, **k: None,
                          _open_page=lambda *a, **k: None, _log=lambda *a, **k: None)

    # ---------------- 备忘录：搜索态 ----------------
    page = MemoPage(ctx_at("memo"))
    page.quick.setText("报告系统")
    page.quick_add()
    page.on_search("报告")                       # 宿主把关键词转发进来
    page.quick.setText("待机模式")
    page.quick_add()
    titles = [page.list.itemWidget(page.list.item(i)).title.text()
              for i in range(page.list.count())]
    assert "待机模式" in titles, titles
    assert page._cur_id == page.repo.all()[0]["id"], "新增的那条应被选中"

    # ---------------- 备忘录：筛选态 ----------------
    page.on_search("")
    page.done_chk.setChecked(True)               # 当前条标记完成
    page.set_filter("done")
    page.quick.setText("还没做的新事")
    page.quick_add()
    assert page._filter == "open", page._filter
    assert page._filter_btns["open"].isChecked()
    new_id = page.repo.ordered()[0]["id"]
    assert page._cur_id == new_id, page._cur_id
    # 只比 id：行标题是 ElideLabel，窄宽度下会被省略（这里比文案会误判）
    assert any(page.list.item(i).data(Qt.UserRole + 2) == new_id
               for i in range(page.list.count()))

    # ---------------- 笔记：搜索态 ----------------
    np = NotesPage(ctx_at("notes"))
    old = np.repo.create(title="报告草稿", body="甲")
    np.refresh(select=old["id"])
    np.on_search("报告")
    np.new_note()
    assert np._cur_id not in ("", old["id"]), np._cur_id
    assert np.list.count() == 2, np.list.count()


def test_row_sync_after_edit():
    """编辑标题 / 正文后列表行必须同步：即时标题、落盘副行、离开时重排。

    对应 NS-11（编辑即同步）/ NS-12（离开时按 updated_at 重排）/ MM-9。
    这三条都在「用户改完抬头看列表」这一步被肉眼判生死，只看数据对不对是测不出来的。
    """
    from PyQt5.QtCore import Qt
    from app.apps.notes.page import NotesPage
    from app.apps.memo.page import MemoPage

    def ctx_at(app_id):
        """本用例用独立数据目录：共享目录里已有前序用例创建的条目，
        直接断言「恰好两条」会被别人的数据绊倒。"""
        d = Path(tempfile.mkdtemp(prefix=f"utopilot-rowsync-{app_id}-"))
        d.mkdir(parents=True, exist_ok=True)
        return AppContext(app_id=app_id, app_dir=registry.APPS_DIR / app_id, data_dir=d,
                          ai=AIGateway(), _toast=lambda *a, **k: None,
                          _open_page=lambda *a, **k: None, _log=lambda *a, **k: None)

    def ids(widget):
        return [widget.list.item(i).data(Qt.UserRole + 2) for i in range(widget.list.count())]

    # ---------------- 笔记 ----------------
    page = NotesPage(ctx_at("notes"))
    old = page.repo.create(title="旧标题", body="正文甲")
    other = page.repo.create(title="另一条", body="正文乙")
    page.refresh(select=old["id"])
    assert ids(page) == [other["id"], old["id"]], ids(page)

    row = page._row_of(old["id"])
    assert page.list.item(row).text() == "旧标题", page.list.item(row).text()
    caret = page.editor.textCursor().position()

    # 真实击键路径（QLineEdit.insert 会发 textEdited，setText 不会）
    page.title_edit.end(False)
    page.title_edit.insert("（新）")
    row = page._row_of(old["id"])            # 置顶后行号会变，按 id 重新取
    assert page.list.item(row).text() == "旧标题（新）", "标题击键后列表未同步"
    assert page.list.item(row).toolTip().startswith("旧标题（新）"), "tooltip 首行也该跟着变"
    assert page._save_timer.isActive(), "标题同步不该绕过 800ms 防抖落盘"
    assert ids(page)[0] == old["id"], "标题一改就该置顶（NS-12 实时重排）"
    assert page._cur_id == old["id"], "重排不该把选中挪走"
    assert page.editor.textCursor().position() == caret, "重排不该重置编辑器光标"

    # 正文改动 + 落盘：副行（字数）与 tooltip 一起更新
    page.editor.setPlainText("# 正文甲\n\n" + "内容" * 30)
    page._flush()
    it = page.list.item(page._row_of(old["id"]))
    assert "字" in it.data(Qt.UserRole + 1), it.data(Qt.UserRole + 1)
    assert "正文甲" in it.toolTip(), it.toolTip()

    # 清空标题按 NS-5 回退到正文一级标题，不显示空白行
    page.title_edit.selectAll()
    page.title_edit.del_()
    assert page.list.item(page._row_of(old["id"])).text() == "正文甲", \
        page.list.item(page._row_of(old["id"])).text()

    # 切到另一条：置顶不反弹（离开这条不再触发任何回退）
    page.list.setCurrentRow(1)                 # 现在第 0 行是刚编辑的 old，第 1 行才是 other
    assert ids(page)[0] == old["id"], ids(page)
    assert page._cur_id == other["id"], page._cur_id

    # 检索中把标题改成不再命中：编辑中它不该被抽走（右侧还开着它），切走后才消失
    p2 = NotesPage(ctx_at("notes"))
    x = p2.repo.create(title="甲笔记", body="alpha")
    y = p2.repo.create(title="甲乙笔记", body="beta")
    p2.on_search("甲")
    assert len(ids(p2)) == 2, ids(p2)
    p2._select_row(x["id"])
    p2.title_edit.selectAll()
    p2.title_edit.insert("丙笔记")
    assert len(ids(p2)) == 2, "编辑中不该把它从列表里抽走（右栏还在显示它）"
    idx = next(i for i in range(p2.list.count())
               if p2.list.item(i).data(Qt.UserRole + 2) == y["id"])
    p2.list.setCurrentRow(idx)                 # 切到还命中的那条
    assert ids(p2) == [y["id"]], ids(p2)
    assert p2._cur_id == y["id"], p2._cur_id

    # ---------------- 备忘录 ----------------
    mp = MemoPage(ctx_at("memo"))
    m1 = mp.repo.create(title="买菜")
    m2 = mp.repo.create(title="写周报")
    mp.refresh(select=m1["id"])
    assert ids(mp) == [m2["id"], m1["id"]], ids(mp)

    def row_widget(mid):
        for i in range(mp.list.count()):
            if mp.list.item(i).data(Qt.UserRole + 2) == mid:
                return mp.list.itemWidget(mp.list.item(i))
        return None

    w = row_widget(m1["id"])
    assert w is not None and w.title.full_text() == "买菜", w

    mp.title_edit.end(False)
    mp.title_edit.insert("（改）")
    w = row_widget(m1["id"])                   # 置顶会重建行，widget 要按 id 重新取
    assert w is not None and w.title.full_text() == "买菜（改）", "备忘录标题击键后列表未同步"
    assert w.toolTip().startswith("买菜（改）"), w.toolTip()
    assert ids(mp)[0] == m1["id"], "标题一改就该置顶（MM-9 实时重排）"
    assert mp._cur_id == m1["id"], "重排不该把选中挪走"

    mp._flush()
    assert mp.repo.get(m1["id"])["title"] == "买菜（改）", mp.repo.get(m1["id"])

    mp.list.setCurrentRow(1)                   # 切到「写周报」
    assert ids(mp)[0] == m1["id"], ids(mp)
    assert mp._cur_id == m2["id"], mp._cur_id
    # 重排走 reload=False，不能把编辑器内容重置成别的条目
    assert mp.body.text() == (mp.repo.get(m2["id"]) or {}).get("body", ""), \
        mp.body.text()


# ---------------------------------------------------------------- AI 网关
def wait_until(pred, timeout=8.0):
    """跑主线程事件循环直到条件成立（离屏自检用，避免依赖窗口显示）。"""
    import time as _t
    end = _t.time() + timeout
    while _t.time() < end:
        app.processEvents()
        if pred():
            return True
        _t.sleep(0.02)
    app.processEvents()
    return pred()


def test_ai_gateway_parent_tolerance():
    """宿主把普通 Controller 当 parent 传进来时不能启动即崩（真实启动路径）。"""
    from PyQt5.QtCore import QObject
    gw = AIGateway(object())
    assert isinstance(gw, QObject)
    assert gw.parent() is None


def test_ai_gateway_no_model():
    from app import store
    store.save_models([])
    gw = AIGateway()
    seen = {}
    task = gw.run([{"role": "user", "content": "hi"}], app_id="check")
    task.failed.connect(lambda e: seen.update(e))
    task.done.connect(lambda t, m: seen.update({"done": True}))
    task.start()
    ok = wait_until(lambda: bool(seen) and not task.is_running, 8)
    assert ok, "请求未在 8s 内结束"
    assert seen.get("code") == "no_model", seen
    assert not gw.available()


def test_assist_no_model_guidance():
    """无模型时结果卡必须给出「去配置模型」入口（ERR-R3 / §19 TA-9）。

    §19 把 AI 面板换成了浮层结果卡，这条断言跟着契约走：不再检查 AIPanel 的按钮，
    而是检查结果卡在 `no_model` 这类错误码上是否露出同一个出口。
    """
    from app.apps.notes.page import NotesPage
    from app.core.text_ai import TextAssistant
    from app.ui.assist import AssistHost
    ctx = make_ctx("notes")
    page = NotesPage(ctx)
    page.new_note()
    page.editor.setPlainText("一段待排版的文字")
    host = AssistHost(page, hub=ctx.text_ai,
                      assistant=TextAssistant(gateway=ctx.ai), toast=ctx.toast)
    try:
        task = host.run(page._surface, "format")
        assert task is not None, "没有发起请求"
        ok = wait_until(lambda: not task.is_running, 10)
        assert ok, "文字助手未在 10s 内结束"
        assert not host.review.config_btn.isHidden(), "无模型时未给出「去配置模型」入口"
    finally:
        host.detach()


# ---------------------------------------------------------------- 主窗口
class _Err:
    def show(self, *a, **k):
        pass


class _Ctl:
    def __init__(self):
        self.ai = AIGateway()
        self.error_center = _Err()

    def on_main_hidden(self):
        pass

    def open_data_dir(self):
        pass

    def apply_theme(self, name):
        pass

    def set_autostart(self, on):
        pass

    def set_ball_visible(self, on, notify=True):
        return bool(on)

    def register_hotkeys(self, hk):
        return hk, ""

    def show_main(self, **k):
        pass

    def show_quick(self, *a, **k):
        pass

    def capture_and_quick(self):
        pass

    def quit(self):
        pass


def test_main_window_nav_and_search():
    from app.ui.main_window import MainWindow
    w = MainWindow(_Ctl())
    nav = list(w.nav_btns.keys())
    assert nav[:3] == ["chat", "notes", "memo"], nav
    assert nav[3:] == ["fav", "models", "apps", "set"], nav
    assert all(w.nav_btns[k].text().strip() for k in nav)

    w.goto("notes")
    assert w._page == "notes"
    assert w.page_title.text() == "笔记"
    assert w.search.placeholderText() == "搜索笔记标题与正文"
    notes = w._pages["notes"]
    notes.new_note()
    notes.editor.setPlainText("组件化自检关键字")
    notes._flush(manual=True)

    w.search.setText("组件化自检")
    assert notes.list.count() == 1, notes.list.count()
    assert "匹配 1 项" in w.status.text(), w.status.text()
    w.search.clear()

    w.goto("set")
    assert not w.search.isVisibleTo(w), "设置页不应显示搜索框"
    w.goto("memo")
    assert w._page == "memo" and w._pages["memo"].list.count() >= 0
    w.refresh_theme()
    w.goto("chat")


def _clear_sessions():
    """会话相关用例共用一套全局 sessions.json：每条用例先清干净再断言条数。"""
    from app import store
    for s in store.get_sessions():
        store.delete_session(s["id"])


def test_home_history_entry():
    """首页态必须有进列表的显式入口（W1-C13）：有记录显示条数并可点进列表，无记录不显示。"""
    from app import store
    from app.ui.main_window import MainWindow

    _clear_sessions()

    w = MainWindow(_Ctl())
    w.show()
    w.goto("chat")
    wait_until(lambda: w.chat_stack.currentWidget() is w.home_page)
    assert w.home_history.isHidden(), "没有记录时不该摆一个点进去也空的入口"

    older = store.add_session({"source": "main", "title": "入口自检较早"})
    store.add_round(older["id"], {"question": "入口自检较早", "answer_md": "答"})
    newer = store.add_session({"source": "main", "title": "入口自检最近"})
    store.add_round(newer["id"], {"question": "入口自检最近", "answer_md": "答"})

    w.load_sessions()
    w._show_chat_home()
    assert not w.home_history.isHidden(), "有记录时首页必须给进列表的入口"
    assert "2 条" in w.home_history.text(), w.home_history.text()

    w.home_history.click()
    wait_until(lambda: w.chat_stack.currentWidget() is w.conv_page)
    assert (w.chat.session or {}).get("id") == newer["id"], "进列表应打开最近一条"
    assert w.sess_list.count() == 2, w.sess_list.count()


def test_quick_entries_have_apps():
    """托盘与悬浮球共用同一份「应用」子菜单（APP-R8）：两处入口不许分叉。

    托盘里有、球上没有，用户学会的路径换个入口就断——入口一致性不是「都有一份」，
    是「同一份」：条目顺序、文案、点击落点都得由注册表一次生成。
    """
    from main import Controller
    from app.ui.float_ball import FloatBall
    from app.ui.main_window import MainWindow

    ctl = _Ctl()
    w = MainWindow(ctl)
    ctl.main_win = w
    ctl.opened = []
    ctl.show_main = lambda page="chat", **kw: ctl.opened.append(page)
    ctl.app_menu = lambda parent=None: Controller.app_menu(ctl, parent)
    # 球右键菜单已整体委托给 Controller.quick_menu（APP-R8 / W5-R8）
    ctl.ball_visible = lambda: Controller.ball_visible(ctl)
    ctl.quick_menu = lambda parent=None: Controller.quick_menu(ctl, parent)

    want = [e.label for e in w.app_entries]
    assert len(want) >= 2, want                 # 至少有问答 + 一个组件应用

    tray = Controller.app_menu(ctl, None)       # 托盘侧
    assert tray is not None, "托盘应有一枚应用子菜单"
    assert [a.text() for a in tray.actions()] == want, [a.text() for a in tray.actions()]

    ball = FloatBall(ctl)                       # 悬浮球侧
    menu = ball._context_menu()
    subs = [a for a in menu.actions() if a.menu()]
    assert len(subs) == 1, [a.text() for a in menu.actions()]
    assert subs[0].menu().actions()[0].text() == want[0], "球上子菜单条目与注册表不一致"
    assert [a.text() for a in subs[0].menu().actions()] == want

    subs[0].menu().actions()[-1].trigger()
    assert ctl.opened == [w.app_entries[-1].id], ctl.opened

    ctl.main_win = None                         # 注册表为空：不摆空子菜单
    assert Controller.app_menu(ctl, None) is None


def test_session_delete_stays_in_list():
    """删除会话后必须留在列表（W1-C4）：删当前项接续相邻一条，删非当前项不动右栏。"""
    from app import store
    from app.ui import main_window as mw

    class _AutoOk:
        Accepted = 1

        def exec_(self):
            return 1                          # 二次确认一律确认

    old = mw.ConfirmDialog
    mw.ConfirmDialog = lambda *a, **k: _AutoOk()
    try:
        _clear_sessions()
        sids = []
        for i in range(3):
            s = store.add_session({"source": "main", "title": f"自检会话{i + 1}"})
            store.add_round(s["id"], {"question": f"问{i + 1}", "answer_md": "答"})
            sids.append(s["id"])
        w = mw.MainWindow(_Ctl())
        w.show()
        wait_until(lambda: w.sess_list.count() == 3)
        w.goto("chat")
        w.select_session(sids[1])              # 列表顺序：新→旧 = 会话3 / 会话2 / 会话1
        wait_until(lambda: w.chat_stack.currentWidget() is w.conv_page)
        assert (w.chat.session or {}).get("id") == sids[1], "会话未载入"

        w._delete_session(sids[1])             # 删当前项：原位置顶上来的「会话1」
        app.processEvents()
        assert w.chat_stack.currentWidget() is w.conv_page, "删当前会话被弹回首页态"
        assert w.sess_list.count() == 2, w.sess_list.count()
        assert (w.chat.session or {}).get("id") == sids[0], "未接续到相邻会话"
        assert w._cur_sid == sids[0], w._cur_sid

        w._delete_session(sids[2])             # 删非当前项：右栏不动
        app.processEvents()
        assert w.chat_stack.currentWidget() is w.conv_page, "删非当前会话被弹回首页态"
        assert (w.chat.session or {}).get("id") == sids[0], "删非当前项不该换右栏"

        w._delete_session(sids[0])             # 删到一条不剩：才回首页态（W1-C0）
        app.processEvents()
        assert w.sess_list.count() == 0, w.sess_list.count()
        assert w.chat_stack.currentWidget() is w.home_page, "列表空了应回首页态"
        assert not w._cur_sid, w._cur_sid
    finally:
        mw.ConfirmDialog = old


def test_stale_stream_lands_on_its_own_session():
    """切走 / 删掉会话后，旧生成被停止产生的半截答案不得写进当前会话（W1-C4 / W1-C8）。"""
    from app import store
    from app.ui import main_window as mw

    _clear_sessions()
    a = store.add_session({"source": "main", "title": "串味自检A"})
    store.add_round(a["id"], {"question": "A 原问题", "answer_md": "答"})
    b = store.add_session({"source": "main", "title": "串味自检B"})
    store.add_round(b["id"], {"question": "B 原问题", "answer_md": "答"})

    w = mw.MainWindow(_Ctl())
    w.show()
    wait_until(lambda: w.sess_list.count() == 2)
    w.goto("chat")
    w.select_session(a["id"])
    wait_until(lambda: (w.chat.session or {}).get("id") == a["id"])

    # A 在生成中切到 B：A 的半截答案要落回 A，不能算到 B 头上
    w.chat._run_ctx = {"sid": a["id"], "question": "A 的新问题", "template_id": None}
    w.select_session(b["id"])
    wait_until(lambda: (w.chat.session or {}).get("id") == b["id"])
    w.chat._on_aborted("A 的半截答案", {"model": "m"})
    app.processEvents()
    rounds_a = store.get_session(a["id"])["rounds"]
    assert len(rounds_a) == 2 and rounds_a[-1]["question"] == "A 的新问题", rounds_a
    assert rounds_a[-1].get("stopped") is True, rounds_a[-1]
    assert len(store.get_session(b["id"])["rounds"]) == 1, "半截答案串进了 B"


def test_app_icon_assets():
    """图标链完整（W5-R1 / W5-R7 / TH-16）：SVG 真源 → 多尺寸 ICO → 任务栏身份。

    这条用例防的是「图标悄悄没了」：`brand.py` 找不到 SVG 时给透明图不报错、
    ICO 少尺寸时系统只是把小图标缩糊，都不会抛异常——只能靠断言盯住。
    """
    from PyQt5.QtGui import QIcon
    import main as entry
    from app import brand, config

    assert brand.LOGO.exists(), f"Logo 真源缺失：{brand.LOGO}"
    ic = brand.icon()
    got = {(s.width(), s.height()) for s in ic.availableSizes()}
    for s in (16, 32, 48, 256):
        assert (s, s) in got, f"QIcon 缺 {s}px（实际 {sorted(got)}）"

    ico = Path(brand.ASSETS) / "uTopilot.ico"
    assert ico.exists(), "缺 uTopilot.ico（tools/make_ico.py 生成，打包与资源管理器要用）"
    sizes = {(s.width(), s.height()) for s in QIcon(str(ico)).availableSizes()}
    for s in (16, 24, 32, 48, 64, 128, 256):
        assert (s, s) in sizes, f"ICO 缺 {s}px（实际 {sorted(sizes)}）"

    assert config.APP_ID, "任务栏身份 AppID 不能为空"
    assert entry._claim_taskbar_identity() in (True, False)   # 平台不支持时 False，不许抛

    # 悬浮球必须是圆形：四角透明、圆心有内容、外圈 2px 白边（方形 tile 直接铺会变蓝方块）
    ball = brand.ball_pixmap(64).toImage()
    assert ball.pixelColor(1, 1).alpha() <= 8, "悬浮球四角必须透明（圆形裁切）"
    assert ball.pixelColor(32, 32).alpha() > 200, "悬浮球圆心必须有内容"
    edge = ball.pixelColor(32, 1)
    assert edge.lightness() > 200 and edge.alpha() > 200, "悬浮球外圈必须是白色描边"


def test_apps_do_not_depend_on_host():
    banned = ("main_window", "app.worker", "app.llm", "app.router",
              "app.store", "Controller")
    offenders = []
    for f in sorted((registry.APPS_DIR).rglob("*.py")):
        if f.name == "__init__.py":
            continue
        text = f.read_text("utf-8")
        for word in banned:
            if re.search(rf"(^|\W){re.escape(word)}(\W|$)", text):
                offenders.append(f"{f.relative_to(ROOT)} 含 {word}")
    assert not offenders, offenders


def test_data_isolation():
    notes_dir = app_data_dir("notes")
    assert notes_dir == config.DATA_DIR / "apps" / "notes", notes_dir
    assert (notes_dir / "notes.json").exists(), "笔记未按约定落盘"
    assert not (config.DATA_DIR / "notes.json").exists(), "笔记不应写入全局数据目录"


# ---------------------------------------------------------------- 提示词（§18.6）
def test_prompt_scope_isolation():
    from app.core.prompts import KIND_ACTION, PromptStore
    from app.apps.notes import prompts as notes_prompts
    from app.apps.memo import prompts as memo_prompts
    notes, memo, chat = PromptStore("notes"), PromptStore("memo"), PromptStore("chat")
    n_ids = [x["id"] for x in notes.items()]
    m_ids = [x["id"] for x in memo.items()]
    c_ids = [x["id"] for x in chat.items()]
    # 从出厂声明推导，不写死条数：以后补「重写 / 翻译」不该让本用例失效。
    want_n = {p["id"] for p in notes_prompts.DEFAULTS if p["kind"] == KIND_ACTION}
    want_m = {p["id"] for p in memo_prompts.DEFAULTS if p["kind"] == KIND_ACTION}
    assert set(n_ids) == want_n, (n_ids, sorted(want_n))
    assert set(m_ids) == want_m, (m_ids, sorted(want_m))
    assert not (set(n_ids) | set(m_ids)) & set(c_ids), "应用提示词与问答模板串了"
    for st in (notes, memo):
        assert all(x["kind"] == KIND_ACTION for x in st.items()), "应用提示词类型不对"
        assert all(x["app"] == st.app_id for x in st.items())
    assert all(x["kind"] == "template" for x in chat.items())


def test_prompt_override_restore():
    from app.core.prompts import PromptStore
    st = PromptStore("notes")
    base = st.get("polish")
    item = dict(base)
    item["system_prompt"] = "你是我的私人编辑，只输出结果。"
    st.save(item)
    cur = st.get("polish")
    assert cur["overridden"], "改写后未标记已改"
    p = st.prompt("polish", "原文")
    assert p["system"] == "你是我的私人编辑，只输出结果。", p["system"]
    assert "原文" in p["user"], "正文未填进用户模板"
    st.restore("polish")
    back = st.get("polish")
    assert not back["overridden"] and back["system_prompt"] == base["system_prompt"], back


def test_prompt_action_protected():
    from app.core.prompts import PromptStore
    st = PromptStore("memo")
    try:
        st.save({"id": "custom_action", "kind": "action", "name": "凭空多一个",
                 "system_prompt": "x"})
    except ValueError:
        pass
    else:
        raise AssertionError("动作类提示词被凭空新增（会变成死按钮）")
    assert not st.remove("extract"), "动作类提示词不应被删除"
    # 提示词彻底缺失时也不能变成死按钮：正文原样进 user
    assert st.prompt("不存在", "正文")["user"] == "正文"


def test_prompt_file_isolated():
    from app import store
    st_path = app_data_dir("notes") / "prompts.json"
    assert st_path.exists(), "笔记提示词未落在应用私有目录"
    ids = [x["id"] for x in store.get_templates()]
    assert "polish" not in ids, "应用动作提示词污染了问答模板文件"
    assert (config.DATA_DIR / "prompt_templates.json").exists(), "问答模板未落盘"


def test_prompt_legacy_migration():
    """出厂文案升级迁移：只认「完全等于某一版历史文案」，且绝不误伤用户改动。

    v3.31 修的两个 bug：
    - `LEGACY_PROMPTS` 值曾是裸字符串 + `in` 做**子串**判断 → 跨版本升级的老数据
      （文案是更早一版）永远命中不了，被当成「用户自定义」，于是用户在面板里看到
      自己没改过的模板被标成「已改」；
    - 用户把系统提示词清空后 `"" in "任意文案"` 恒为真 → 下次启动被静默还原成
      出厂，清空操作被吞掉且没有任何提示。
    """
    from app import store
    from app.core.prompts import PromptStore
    from app.templates import LEGACY_PROMPTS, builtins

    factory = {x["id"]: x for x in builtins()}

    def patch(**fields):
        lst = store.get_templates()
        for x in lst:
            if x["id"] == "tpl_general":
                x.update(fields)
        store.save_templates(lst)
        return next(x for x in store.get_templates() if x["id"] == "tpl_general")

    # 1) 存的是某一版历史出厂文案 → 视为未改，自动升级到当前出厂
    cur = patch(system_prompt=LEGACY_PROMPTS["tpl_general"][0],
                output_schema_hint="旧版输出规范")
    assert cur["system_prompt"] == factory["tpl_general"]["system_prompt"], "历史文案未升级"
    assert cur["output_schema_hint"] == factory["tpl_general"]["output_schema_hint"], \
        "历史文案升级时输出规范没跟上"

    # 2) 清空系统提示词 → 原样保留（不得静默还原）
    assert patch(system_prompt="")["system_prompt"] == "", "用户清空的提示词被静默还原成出厂"

    # 3) 历史文案的子串不算历史文案（防子串误判）
    assert patch(system_prompt="你是")["system_prompt"] == "你是", "子串被误判成历史出厂文案"

    # 4) 面板上的标记与真实状态一致：改过 = 自定义，恢复后不再标
    st = PromptStore("chat")
    assert st.get("tpl_general")["overridden"], "改动后未标记为自定义"
    st.restore("tpl_general")
    assert not st.get("tpl_general")["overridden"], "恢复出厂后仍标记为自定义"
    assert st.get("tpl_general")["system_prompt"] == factory["tpl_general"]["system_prompt"]

    # 5) 缺字形的历史图标自愈：🩻 在 Windows 的 Segoe UI Emoji 里没有字形（画成空方块）
    lst = store.get_templates()
    for x in lst:
        if x["id"] == "tpl_medical":
            x["icon"] = "🩻"
    store.save_templates(lst)
    cur = next(x for x in store.get_templates() if x["id"] == "tpl_medical")
    assert cur["icon"] == "🩺", f"缺字形图标未自愈：{cur['icon']}"


def test_prompt_default_and_delete():
    """默认模板（W1-T5）与删除（W1-T2）在应用面板里必须还能做到。

    平台「模板页」并入问答应用面板后，这两条设置入口一度丢失 ——
    `store.set_default_template()` 没有调用方，等于「默认模板永远设不了」。
    """
    from app import store
    from app.core.prompts import PromptStore
    chat = PromptStore("chat")
    ids = [x["id"] for x in chat.items()]
    assert chat.set_default(ids[1]), "问答模板应支持设为默认"
    assert (store.get_default_template() or {}).get("id") == ids[1]
    assert [x["id"] for x in chat.items() if x.get("is_default")] == [ids[1]], \
        "默认模板必须唯一"
    # 换一个：旧的自动取消
    chat.set_default(ids[2])
    assert [x["id"] for x in chat.items() if x.get("is_default")] == [ids[2]]
    # 取消
    chat.set_default("")
    assert store.get_default_template() is None
    # 动作类应用没有「默认」概念
    assert PromptStore("notes").set_default("polish") is False

    # 新建副本 → 可删除；内置项不可删
    before = len(chat.items())
    made = chat.save({"id": "", "name": "副本模板", "system_prompt": "只要结论",
                      "user_template": "{{input}}"})
    assert made.get("id") and len(chat.items()) == before + 1, "新建模板失败"
    assert chat.remove(made["id"]), "自定义模板应可删除"
    assert len(chat.items()) == before
    assert not chat.remove(ids[0]), "内置模板应改为「恢复默认」，不该被删除"
    assert len(store.get_templates()) == before


def test_apps_page_and_hub():
    """平台「应用」页的内嵌面板：分区覆盖 设置 / 提示词 / 数据（AL-2 / AL-7）。"""
    from app.ui.main_window import MainWindow
    w = MainWindow(_Ctl())
    w.goto("apps")
    assert w.page_title.text() == "应用管理", w.page_title.text()
    names = [c._name_raw for c in w.apps_view._cards]
    assert names == ["问答", "笔记", "备忘录"], names
    assert w.apps_panel is None and w.apps_stack.currentIndex() == 0, "默认应停在卡片总览"

    # 打开笔记面板 —— 内嵌在内容区，不是新窗口
    w.open_app_hub("notes", 0)
    panel = w.apps_panel
    assert panel is not None, "面板未挂载"
    assert w.apps_stack.currentIndex() == 1, "面板没有切到应用页的第二张视图"
    assert panel.isVisibleTo(w) and panel.parent() is w.apps_panel_holder
    assert not w.search.isVisibleTo(w), "面板态应隐藏顶部搜索框（AL-7）"
    assert w.page_title.text() == "应用管理 · 笔记", w.page_title.text()
    assert panel.btn_back.text() == "← 所有应用", panel.btn_back.text()
    assert len(panel.part_btns) == 3 and panel.stack.count() == 3
    from app.apps.notes import prompts as notes_prompts
    want = len([p for p in notes_prompts.DEFAULTS if p["kind"] == "action"])
    assert panel.list.count() == want, f"笔记面板提示词应含 {want} 条动作，实际 {panel.list.count()}"
    assert set(panel.settings_form._widgets) == {"autosave_ms", "export_frontmatter",
                                                 "default_preview", "live_preview"}, "设置分区未按声明渲染"
    panel.set_part(1)
    assert panel.btn_save.isVisibleTo(panel)

    # 没有第二个顶层窗口（弹窗会被 topLevelWidgets 抓到）
    titles = [x.windowTitle() for x in QApplication.topLevelWidgets()]
    assert not any(t.endswith("· 设置") for t in titles), titles

    # 换应用只留一张面板
    w.open_app_hub("memo", 2)
    assert w.apps_panel is not panel, "换应用应重建面板"
    assert w.apps_panel_holder_layout.count() == 1, w.apps_panel_holder_layout.count()
    assert w.apps_panel.stack.currentIndex() == 2

    # 返回 = 回卡片总览，搜索框回来，标题从「应用管理 · 笔记」改回去（实测踩过的坑）
    w.close_app_hub()
    assert w.apps_panel is None and w.apps_stack.currentIndex() == 0
    assert w.search.isVisibleTo(w)
    assert w.page_title.text() == "应用管理", w.page_title.text()

    # 从应用内 ⚙ 进来：返回按钮指回来源，返回后回到该应用
    w.goto("notes")
    w._pages["notes"].open_settings()
    assert w._page == "apps" and w.apps_panel is not None
    assert w.apps_panel.btn_back.text() == "← 返回笔记", w.apps_panel.btn_back.text()
    w.apps_panel.btn_back.click()
    assert w._page == "notes", f"返回后应在笔记页，实际 {w._page}"
    assert w.apps_panel is None

    # 问答没有配置项：设置分区不渲染表单，但仍能管理 7 条模板
    w.open_app_hub("chat", 1)
    assert w.apps_panel.settings_form is None, "无声明却渲染了设置表单"
    assert w.apps_panel.list.count() == 7, w.apps_panel.list.count()
    assert w.apps_panel.stack.currentIndex() == 1
    w.close_app_hub()

    # 列表标签的说法：改过的标「自定义」（描述它的属性），不写「已改」（归因到
    # 用户身上，用户没亲手改过时会被问住 —— v3.31 用户反馈「表达很奇怪」）
    from app.core.prompts import PromptStore
    st = PromptStore("chat")
    it = dict(st.get("tpl_ai"))
    it["system_prompt"] = it["system_prompt"] + "\n补充一条。"
    st.save(it)
    w.open_app_hub("chat", 1)
    texts = [w.apps_panel.list.item(i).text() for i in range(w.apps_panel.list.count())]
    assert any("自定义" in t for t in texts), texts
    assert not any("已改" in t for t in texts), texts
    assert w.apps_panel.state.text() != "", "编辑区没给出状态说明"

    # 「恢复默认」只在真改过时可用：未改动的条目点它没有任何变化，却会提示
    # 「已恢复出厂文案」——假的成功反馈
    panel = w.apps_panel
    panel.list.setCurrentRow(0)
    assert not panel.btn_restore.isEnabled(), "未改动的条目不该能「恢复默认」"
    changed_row = next(i for i in range(panel.list.count())
                       if "自定义" in panel.list.item(i).text())
    panel.list.setCurrentRow(changed_row)
    assert panel.btn_restore.isEnabled(), "改过的条目应能恢复默认"
    w.close_app_hub()
    st.restore("tpl_ai")


# ---------------------------------------------------------------- 应用设置（§18.7）
def test_settings_schema():
    from app.core.settings import AppSettings
    notes, memo = AppSettings("notes"), AppSettings("memo")
    assert [f["key"] for f in notes.schema()] == ["autosave_ms", "export_frontmatter",
                                                 "default_preview", "live_preview"]
    assert [f["key"] for f in memo.schema()] == ["default_filter", "autosave_ms",
                                                 "confirm_replace", "default_preview",
                                                 "live_preview"]
    assert notes.get("autosave_ms") == 800 and memo.get("default_filter") == "all"
    assert notes.get("default_preview") is True, "正文出厂默认就该是预览（NS-15）"
    assert memo.get("default_preview") is True, "备忘录与笔记各存一份，但默认值一致（MM-12）"
    assert AppSettings("chat").schema() == [], "未声明设置的应用不应凭空有配置项"


def test_settings_validation():
    from app.core.settings import AppSettings, SettingsError
    st = AppSettings("notes")
    st.set("autosave_ms", 10 ** 9)
    assert st.get("autosave_ms") == 5000, "超上限未裁剪"
    st.set("autosave_ms", "不是数字")
    assert st.get("autosave_ms") == 800, "非法值未退回默认"
    st.update({"no_such_key": 1, "default_preview": True})
    vals = st.values()
    assert "no_such_key" not in vals and vals["default_preview"] is True
    try:
        st.set("no_such_key", 1)
    except SettingsError:
        pass
    else:
        raise AssertionError("未知设置项被静默接受")
    st.reset()
    assert st.get("autosave_ms") == 800 and st.get("default_preview") is True


def test_settings_take_effect():
    from app.apps.notes.page import NotesPage
    from app.apps.notes.data import to_markdown
    ctx = make_ctx("notes")
    ctx.settings.update({"autosave_ms": 1200, "export_frontmatter": False})
    page = NotesPage(ctx)
    assert page._save_timer.interval() == 1200, "自动保存间隔没跟随设置"
    note = page.repo.create(title="设置自检", body="正文")
    assert not to_markdown(note, page._with_meta()).startswith("---"), "关掉元信息仍在导出 front-matter"
    ctx.settings.update({"export_frontmatter": True})
    assert to_markdown(note, page._with_meta()).startswith("---"), "打开元信息后未导出 front-matter"

    # 设置按应用隔离：改了笔记的自动保存延迟，不会影响备忘录
    from app.core.settings import AppSettings
    assert AppSettings("memo").get("autosave_ms") == 800

    from app.apps.memo.page import MemoPage
    mctx = make_ctx("memo")
    mctx.settings.update({"default_filter": "open", "autosave_ms": 600})
    mp = MemoPage(mctx)
    assert mp._filter == "open", mp._filter
    assert mp._save_timer.interval() == 600


def test_settings_ui_renders():
    from app.core.settings import AppSettings
    from app.ui.app_settings import SettingsForm
    st = AppSettings("notes")
    f = SettingsForm(st)
    assert set(f._widgets) == {"autosave_ms", "export_frontmatter",
                               "default_preview", "live_preview"}
    assert f.values()["autosave_ms"] == int(st.get("autosave_ms")), "表单未回填已保存的值"


def test_no_clipped_text():
    """界面文字不得被硬切：这些是 v3.32 实测踩到的四处。

    QLabel 不做省略，宽度不够就直接裁掉（末字只剩半个）；非可编辑 QComboBox
    同样不省略（Qt 用 drawItemText 画当前项）；列表一旦出现横向滚动条，条目就按
    全文宽度排版，文字在视口边缘被切且没有「…」。
    """
    from PyQt5.QtCore import Qt
    from PyQt5.QtWidgets import QLabel
    from app.core.settings import AppSettings
    from app.ui.app_settings import SettingsForm
    from app.ui.main_window import MainWindow
    from app.ui.widgets import ComboBox, ElideLabel

    # 1) 设置表单：标签列宽必须容得下每一条声明的 label（曾写死 76px，
    #    而「自动保存延迟」需要 78px，末字被切）
    for aid in ("notes", "memo"):
        st = AppSettings(aid)
        form = SettingsForm(st)
        form.show()
        app.processEvents()
        col = form._label_w
        for f in st.schema():
            need = form.fontMetrics().horizontalAdvance(f["label"])
            assert need <= col, f"{aid} 的「{f['label']}」需要 {need}px，列宽只有 {col}px"
        form.close()

    # 2) 声明更长的文案时列宽跟着长，不靠人肉调常量
    class _Long:
        def schema(self):
            return [{"key": "k", "label": "自动保存延迟毫秒数", "type": "bool",
                     "default": False}]
        def values(self):
            return {"k": False}
    long_form = SettingsForm(_Long())
    long_form.show()
    app.processEvents()
    need = long_form.fontMetrics().horizontalAdvance("自动保存延迟毫秒数")
    assert long_form._label_w >= need, f"列宽没跟着文案长：{long_form._label_w} < {need}"
    long_form.close()

    # 文案长到超过列宽上限时折行，绝不允许裁掉半个字
    class _TooLong:
        def schema(self):
            return [{"key": "k", "label": "这是一个远超列宽上限所以必须折行的设置项名称",
                     "type": "bool", "default": False}]
        def values(self):
            return {"k": False}
    f2 = SettingsForm(_TooLong())
    f2.show()
    app.processEvents()
    lb = [x for x in f2.findChildren(QLabel) if x.objectName() == "FieldLabel"][0]
    assert f2._label_w <= 132, f"列宽无上限：{f2._label_w}"
    assert lb.wordWrap(), "超长标签没折行，会被硬切"
    assert lb.toolTip() == lb.text() or lb.toolTip(), "超长标签缺全文 tooltip"
    f2.close()

    # 3) 侧栏导航：宽度写死 220px，任何应用名都不得超宽（超了就是硬切）
    w = MainWindow(_Ctl())
    w.resize(1120, 742)
    w.show()
    app.processEvents()
    for pid, b in w.nav_btns.items():
        need = b.fontMetrics().horizontalAdvance(b.text()) + 28   # #NavItem 左右内边距
        assert need <= b.width(), f"导航「{b.text()}」需要 {need}px，按钮只有 {b.width()}px"
        assert b.toolTip(), f"导航「{b.text()}」没有全名 tooltip"

    # 4) 提示词列表：关横向滚动、按 ElideRight 省略（否则长名在边缘被切）
    w.goto("apps")
    w.open_app_hub("chat", 1)
    app.processEvents()
    lst = w.apps_panel.list
    assert lst.horizontalScrollBarPolicy() == Qt.ScrollBarAlwaysOff, "列表仍可能出横向滚动条"
    assert lst.textElideMode() == Qt.ElideRight, "列表未按省略号收尾"
    long_name = "这是一个非常长的提示词名称用来测试列表项在窄列里会不会被硬切"
    w.apps_panel.prompts.save({"id": "", "kind": "template", "name": long_name,
                               "icon": "🧪", "system_prompt": "x", "user_template": "{{input}}"})
    w.apps_panel._reload_prompts()
    tipped = [lst.item(i).toolTip() for i in range(lst.count())]
    assert any(long_name in t for t in tipped), "长名条目没有全文 tooltip"
    w.close_app_hub()

    # 5) 设置页数据路径：中间省略（保留盘符与末级目录）+ 全文 tooltip + 复制按钮，
    #    不再靠「选中复制」——那会静默复制半条路径
    w.goto("set")
    app.processEvents()
    assert isinstance(w.data_path, ElideLabel), type(w.data_path).__name__
    assert w.data_path._mode == Qt.ElideMiddle, "路径应按中间省略"
    assert w.data_path.toolTip() == str(config.DATA_DIR), "路径 tooltip 不是全文"
    assert w.data_path.width() < 10 ** 6
    w.close()

    # 6) 下拉框：长项在 150px 里也必须带省略号（Qt 原生不省略）
    cb = ComboBox()
    cb.resize(150, 32)
    cb.addItem(long_name)
    cb.show()
    app.processEvents()
    from PyQt5.QtWidgets import QStyle, QStyleOptionComboBox
    opt = QStyleOptionComboBox()
    cb.initStyleOption(opt)
    rect = cb.style().subControlRect(QStyle.CC_ComboBox, opt, QStyle.SC_ComboBoxEditField, cb)
    out = cb.fontMetrics().elidedText(opt.currentText, Qt.ElideRight, max(0, rect.width() - 2))
    assert out.endswith("…"), f"下拉长文本没有省略号：{out!r}"
    assert cb.width() < cb.fontMetrics().horizontalAdvance(opt.currentText)
    cb.close()

    # 7) 左栏计数条：底栏只剩一百多像素，文案得自己短到放得下——写成
    #    「0 条未完成 · 共 0 条」实测 182px，1120 宽下仍被省略成「3 条未…」。
    #    ElideLabel 只是兜底，不能当成「文案可以随便长」的许可证。
    w = MainWindow(_Ctl())
    w.resize(1120, 742)
    w.show()
    w.goto("memo")
    app.processEvents()
    pg = w._pages["memo"]
    for i in range(3):
        pg.repo.create("买菜 %d" % i)
    pg.refresh()
    app.processEvents()
    for label, text in (("常规", ""), ("搜索", "菜")):
        pg.on_search(text)
        app.processEvents()
        assert pg.count.text() == pg.count.full_text(), (
            f"备忘录{label}态计数被省略：{pg.count.text()!r}"
            f"（全文 {pg.count.full_text()!r}）")
    w.close()


def test_text_fits_after_layout():
    """全量扫描：任意页、任意面板分区、三档窗口宽度下，可见控件的文字都不得超框。

    上一项是「已知四处」的定点断言；这一项不预设位置，把整棵树走一遍，将来新加
    控件也逃不掉。会自己省略的控件（ElideLabel / ComboBox）与可滚动的文本控件
    （QLineEdit 等）跳过宽度检查——但它们必须满足各自的可回看条件：
    ElideLabel 真的省略了却拿不到全文，就是把信息藏起来，同样算失败。
    """
    import math
    from PyQt5.QtCore import Qt
    from PyQt5.QtWidgets import (QAbstractButton, QComboBox, QLabel, QLineEdit,
                                 QPlainTextEdit, QPushButton, QStyle, QStyleOptionButton,
                                 QTextEdit, QWidget)
    from app.ui.main_window import MainWindow
    from app.ui.widgets import ComboBox, ElideLabel

    SCROLLABLE = (QLineEdit, QPlainTextEdit, QTextEdit)   # 内部可滚动，文字不丢
    bad = []

    def text_of(x):
        if isinstance(x, SCROLLABLE) or isinstance(x, QComboBox):
            return ""
        if isinstance(x, (QLabel, QAbstractButton)):
            return x.text()
        return ""

    def scan(where):
        for x in w.findChildren(QWidget):
            if not x.isVisibleTo(w):
                continue
            if isinstance(x, ElideLabel):
                full, shown = x.full_text(), x.text()
                if full and shown != full and not x.toolTip():
                    bad.append(f"{where} 「{full[:24]}」省略了却没有全文 tooltip")
                continue
            t = text_of(x)
            if not t:
                continue
            t = re.sub(r"<[^>]+>", "", t)
            if isinstance(x, QLabel) and x.wordWrap():
                continue          # 折行标签：宽度不够就换行，高度由布局给足
            fm = x.fontMetrics()
            need = fm.horizontalAdvance(t)
            if isinstance(x, QPushButton):
                # QSS 的 padding 不体现在 contentsRect 上，必须问样式要
                # 「文字区」——否则 GhostMini 左右各 9px 被算漏，写死 28px 的
                # ⚙ 按钮（可用区只剩 10px、字形 13px）会被判成合格。
                opt = QStyleOptionButton()
                x.initStyleOption(opt)
                avail = x.style().subElementRect(QStyle.SE_PushButtonContents, opt, x).width()
            else:
                avail = x.contentsRect().width()
            if need > avail + 1:
                bad.append(f"{where} {type(x).__name__}#{x.objectName()} "
                           f"「{t[:24]}」需 {need}px，只有 {avail}px")

    w = MainWindow(_Ctl())
    w.setAttribute(Qt.WA_DontShowOnScreen, True)
    w.show()
    pages = list(w.nav_btns.keys())
    assert len(pages) >= 7, pages
    for size in ((1120, 742), (980, 660), (900, 600)):
        w.resize(*size)
        app.processEvents()
        tag = f"{w.width()}x{w.height()}"
        for p in pages:
            w.goto(p)
            app.processEvents()
            scan(f"{tag}:{p}")
        for aid in ("chat", "notes", "memo"):
            for part in (0, 1, 2):
                w.open_app_hub(aid, part)
                app.processEvents()
                scan(f"{tag}:panel:{aid}:{part}")
            w.close_app_hub()
        app.processEvents()

    w.close()
    assert not bad, "文字被硬切 %d 处：\n    " % len(bad) + "\n    ".join(bad[:8])


def test_elide_label_keeps_full_text():
    """省略必须可回看：ElideLabel 省略后 tooltip 是全文，放得下时不留 tooltip。"""
    from app.ui.widgets import ElideLabel
    long = "这是一个足够长到必须在窄控件里被省略的文本内容，用来验证 tooltip 行为"
    lb = ElideLabel(long)
    lb.resize(120, 24)
    lb.show()
    app.processEvents()
    assert lb.text().endswith("…"), f"没有省略：{lb.text()!r}"
    assert lb.toolTip() == long, "省略后 tooltip 不是全文"
    lb.resize(2000, 24)
    app.processEvents()
    assert lb.text() == long, "放得下却没还原全文"
    assert not lb.toolTip(), "没省略还挂着 tooltip，会打扰"
    lb.close()


def test_search_field_modes():
    """单行 / 双行输入框的版式契约（IN-1~IN-6）。

    这两版式最容易「看着差不多、实际各走各的」：单行的下拉必须真的落在**框内**最右
    侧（掉到框外就变成两个并排控件），双行的下拉必须落在**编辑区下方**那一行（跑回
    第一行就又变成单行）。这类错位不会报错，只能量几何。
    """
    from PyQt5.QtCore import QPoint, Qt
    from PyQt5.QtWidgets import QFrame, QVBoxLayout, QWidget
    from app.ui.widgets import SearchField

    host = QWidget()
    host.resize(640, 300)
    v = QVBoxLayout(host)
    v.setContentsMargins(10, 10, 10, 10)
    v.setSpacing(12)

    single = SearchField(host, mode="single", placeholder="输入问题", combo_width=150)
    single.combo.addItem("💬 通用问答", "t1")
    v.addWidget(single)

    double = SearchField(host, mode="double", placeholder="输入问题", hint="Enter 发送")
    double.combo.addItem("💬 通用问答", "t1")
    v.addWidget(double)

    plain = SearchField(host, mode="single", show_combo=False, placeholder="搜索问答内容")
    v.addWidget(plain)

    host.setAttribute(Qt.WA_DontShowOnScreen, True)
    host.show()
    app.processEvents()

    # 单行：下拉在框内、贴最右，与编辑区同一水平带
    r = single.rect()
    c = single.combo.geometry()
    assert r.contains(c), f"单行下拉跑到框外：{c} / {r}"
    assert c.right() > r.width() - 12, f"单行下拉没贴右：{c.right()} / {r.width()}"
    mid_y = single.line.geometry().center().y()
    assert abs(mid_y - c.center().y()) <= 3, (mid_y, c.center().y())

    # 双行：下拉在第二行（编辑区下方），提示在它左侧且不重叠
    foot_top = double._foot.mapTo(double, QPoint(0, 0)).y()
    c2 = double.combo.geometry()
    assert foot_top >= double.ROW_H, f"第二行被压在编辑区内：{foot_top} < {double.ROW_H}"
    assert double.hint.geometry().right() <= c2.left(), "提示与下拉重叠"
    assert c2.right() > double._foot.width() - 16, f"双行下拉没贴右：{c2.right()}"
    assert double.rect().contains(double.combo.mapTo(double, QPoint(0, 0))), "下拉超出外壳"
    # 编辑区是主角：第一行不被第二行挤扁（QLineEdit 的 sizeHint 只有 20 出头）
    assert double.line.height() >= double.ROW_H - 2, double.line.height()

    # 两行之间不画分隔线（v3.42 / TH-21）：外壳已经是唯一的框，中间再补一条同色
    # 横线会把一个控件切成上下两格。判据是「两行相邻」——注意不能直接和 ROW_H 比，
    # 外壳那条 1px 边框也占一个像素（第二行从 y=47 起，不是 46）。
    assert not double.findChildren(QFrame, "FieldDivider"), "双行输入框里还留着分隔线"
    row_bottom = double._row.geometry().bottom()
    assert foot_top == row_bottom + 1, f"两行之间有缝：{foot_top} - {row_bottom}"

    # 单行没有提示行；显式关掉下拉时不建 combo（顶栏搜索只要输入）
    assert single.hint is None, "单行不该有第二行提示"
    assert plain.combo is None, "关掉下拉却建了 combo"
    assert plain.text() == "" and plain.placeholderText() == "搜索问答内容"

    # 提示语就是 placeholder：空内容才算「提示」，输入后让位给正文
    single.setText("你好")
    assert single.text() == "你好"
    single.clear()
    assert single.text() == "" and single.placeholderText() == "输入问题"

    # 焦点态落在外壳上（不是内部控件自己亮一下，那样就成了框里套框）。
    # 离屏平台拿不到窗口激活、focusWidget 恒为 None，只能盯样式契约 ——
    # 属性选择器一旦被写丢，控件就退回「点了没反应」，而这种失效不报错。
    assert single.property("focused") is False, "未聚焦却标成聚焦"
    qss = theme.stylesheet("dark")
    assert '#SearchField[focused="true"]' in qss, "焦点态样式丢了"
    assert '#SearchField[flat="true"]' in qss, "flat 样式丢了"
    assert "#FieldDivider" not in qss, "分隔线已删，样式规则却还在（死规则）"

    # flat：快速条整条就是输入区，外壳不画边框（否则框里套框）
    assert SearchField(host, flat=True).property("flat") is True

    host.close()
    host.deleteLater()
    app.processEvents()


def test_context_menu_matches_theme():
    """右键菜单的配色必须跟随主题，菜单项必须是中文（TH-25 / TH-26，v3.48）。

    这是用户实测报上来的两个问题：「右键菜单配色和主题不匹配」，以及中文界面里
    菜单项是英文的 `Copy` / `Select All`。

    配色那条的成因很隐蔽：`RoundWidget` 曾在 `QTextBrowser` 上写内联样式
    `background:transparent;border:none;`——**没有选择器的声明块按 Qt 规则会
    下传给所有子控件**，而 `createStandardContextMenu()` 造出来的菜单正是它的
    子控件。菜单作为顶层弹窗渲染时，`transparent` 退成纯黑 (0,0,0)：亮色主题下
    本该是白底，看着最刺眼。所以断言的是「任何能弹菜单的控件，其菜单底色等于
    theme card」，而不只是「某个控件没写内联样式」——后者换个写法就能绕过去。

    面板底色取**实际渲染的像素**，而不是 `menu.palette()`：QSS 生效后
    `QPalette.Window` 并不跟随（实测仍是 Fusion 默认的 `#696969`），
    只有真正画一次的像素才是用户看到的颜色。取四角之一，避开文字与圆角。
    """
    from PyQt5.QtCore import Qt
    from PyQt5.QtGui import QColor
    from PyQt5.QtWidgets import QPlainTextEdit, QTextBrowser

    from app.ui.widgets import MediaTextEdit, RoundWidget

    def menu_bg(menu):
        """离屏画一次菜单，取左上内的像素色（避开 1px 边框与圆角）。"""
        menu.setAttribute(Qt.WA_DontShowOnScreen, True)
        menu.show()
        app.processEvents()
        img = menu.grab().toImage()
        assert img.width() > 8 and img.height() > 8, "菜单没画出内容"
        best = None
        # 扫一条横带找最常见色：单点可能正好落在文字或边框上
        for y in range(3, min(img.height() - 2, 12)):
            for x in range(3, min(img.width() - 2, 12)):
                c = QColor(img.pixel(x, y))
                best = c if best is None else best
        return QColor(img.pixel(4, 4)).name().lower()

    for name, theme_name in (("亮色", "light"), ("暗色", "dark")):
        theme.apply(app, theme_name)
        want = QColor(theme.tokens()["card"]).name().lower()

        widgets = [
            ("答案正文", RoundWidget("问题").answer),
            ("Markdown 编辑器", MediaTextEdit()),
            ("纯文本编辑器", QPlainTextEdit()),
            ("正文视图", QTextBrowser()),
        ]
        for label, w in widgets:
            w.setPlainText("hello 世界")
            menu = w.createStandardContextMenu()
            assert menu is not None, f"{name} / {label} 没造出菜单"
            got = menu_bg(menu)
            assert got == want, (
                f"{name} / {label} 的右键菜单底色 {got} ≠ 卡片色 {want}"
                f"（内联样式又外溢到子控件了，见 TH-25）")
            # 菜单项文本必须已经是中文（TH-26）：翻译器没装上时这里是 Copy/Select All
            texts = [a.text() for a in menu.actions() if not a.isSeparator()]
            assert texts, f"{name} / {label} 的菜单是空的"
            joined = " ".join(texts)
            assert "复制" in joined or "撤销" in joined or "全选" in joined, (
                f"{name} / {label} 的菜单项还是英文：{texts}")
            for bad in ("Copy", "Select All", "Paste", "Undo"):
                assert bad not in joined, (
                    f"{name} / {label} 的菜单项残留英文 {bad}：{texts}")
            menu.hide()
            menu.deleteLater()
            w.deleteLater()

    theme.apply(app, "light")


def test_copy_chips():
    """悬停复制角标（CP-1 / CP-2 / CP-3 / CP-4，v3.48）。

    要守住三件事：**该有的都有**（问题 / 答案 / 每个代码块各一枚）、
    **平时藏起来**（常驻显示会让正文到处是「复制」）、**复制的是原样文本**
    （代码块不能把 U+2029 段落符带进剪贴板，答案不能复制到渲染后的 HTML）。
    """
    from PyQt5.QtWidgets import QApplication as _QApp

    from app.ui.widgets import CopyChip, RoundWidget

    md = ("开场一句。\n\n```python\nprint('甲')\nprint('乙')\n```\n\n"
          "中间一段。\n\n```bash\necho hi\n```\n\n收尾。")
    rw = RoundWidget("第一个问题？")
    rw.resize(720, 400)
    rw.show()
    app.processEvents()
    rw.set_answer(md, streaming=False)
    app.processEvents()
    # 代码块角标排到 QTimer(0)，必须让事件循环真的转一圈
    loop = QEventLoop()
    QTimer.singleShot(30, loop.quit)
    loop.exec_()

    # 1) 问题 / 答案各一枚，代码块两块各一枚
    assert isinstance(rw.q_copy, __import__("app.ui.widgets", fromlist=["x"]).HoverCopyBox)
    assert rw.q_copy.revealable().text() == "复制问题"
    assert rw.answer_box.revealable().text() == "复制答案"
    assert len(rw._code_chips) == 2, f"代码块应有 2 枚角标，实际 {len(rw._code_chips)}"

    # 2) 默认全都不可见（悬停才现形）
    assert not rw.q_copy.revealable().isVisible(), "问题角标默认就露出来了"
    assert not rw.answer_box.revealable().isVisible(), "答案角标默认就露出来了"
    for chip in rw._code_chips:
        assert not chip.isVisible(), "代码块角标默认就露出来了"

    # 3) 广播显隐：宿主 hover 时三处一起出来，移开一起收
    rw.answer_box._broadcast(True)
    rw.q_copy._broadcast(True)
    assert rw.answer_box.revealable().isVisible(), "hover 后答案角标没出现"
    for chip in rw._code_chips:
        assert chip.isVisible(), "hover 后代码块角标没出现"
    rw.answer_box._broadcast(False)
    rw.q_copy._broadcast(False)
    assert not rw.answer_box.revealable().isVisible(), "移开后答案角标没收起"

    # 4) 复制的是原样文本：答案 == 原始 Markdown，代码块 == 该块源码（无段落符）
    rw.answer_box._on_copy()
    assert _QApp.clipboard().text() == md, "「复制答案」拿到的不是原文"
    rw.q_copy._on_copy()
    assert _QApp.clipboard().text() == "第一个问题？", "「复制问题」文本不对"

    first, second = rw._code_chips[0], rw._code_chips[1]
    first.click()
    got = _QApp.clipboard().text()
    assert got == "print('甲')\nprint('乙')", f"第一块代码复制错了：{got!r}"
    assert "\u2029" not in got, "段落分隔符漏进剪贴板了"
    second.click()
    assert _QApp.clipboard().text() == "echo hi", "第二块代码复制错了"

    # 5) 角标在正文右侧、不压字：右侧边界之内且不侵入文字区
    for chip in rw._code_chips:
        g = chip.geometry()
        assert g.right() <= rw.answer.viewport().width() + 2, (
            f"代码块角标溢出右侧：{g.right()} > {rw.answer.viewport().width()}")
    box = rw.answer_box
    assert box.width() >= rw.answer.width(), "预留边距没生效（角标会压到首行文字）"

    # 6) 复制后短暂显示「✓ 已复制」，再复位（不新增控件，复用同一枚）
    assert first.text() == "✓ 已复制", first.text()
    first.setText("复制代码")

    # 7) 整段会话：标题 + 逐轮 Q/A（CP-3）
    from app.ui.chat_panel import ChatPanel

    class _Stub:
        """ChatPanel 构造期只存 controller，不调用它；会话文本也不碰它。"""
        def __getattr__(self, _name):
            return lambda *a, **k: None

    panel = ChatPanel(_Stub())
    panel.session = {"title": "标题甲", "rounds": [
        {"question": "问一", "answer_md": "答一"},
        {"question": "问二", "answer_md": "答二"},
    ]}
    txt = panel.session_text()
    assert txt == "标题甲\n\nQ：问一\n\n答一\n\nQ：问二\n\n答二", repr(txt)
    panel.copy_all()
    assert _QApp.clipboard().text() == txt, "「复制整段」内容不对"
    panel.deleteLater()

    # 8) 笔记「复制正文」必须与「导出为 .md」同源（CP-4）：同一篇笔记，
    #    复制出来和导出出来是一个样子，不能各拼一套格式化逻辑。
    #    导出入口要过文件对话框，测试里不点它，直接比对它用的那个表达式
    #    （`to_markdown(note, _with_meta())`）——两边一旦分家，这里就红。
    from app.apps.notes.page import NotesPage
    from app.apps.notes.data import to_markdown
    npage = NotesPage(make_ctx("notes"))
    npage.new_note()
    npage.editor.setPlainText("# 复制我\n\n正文一段")
    npage._flush(manual=True)
    npage.copy_body()
    copied = _QApp.clipboard().text()
    assert "# 复制我" in copied and "正文一段" in copied, f"复制正文内容不对：{copied!r}"
    same = to_markdown(npage.repo.get(npage._cur_id), npage._with_meta())
    assert copied == same, "复制正文与导出用的不是同一份文本（两套格式化）"
    npage.deleteLater()

    rw.close()
    rw.deleteLater()
    app.processEvents()


def test_markdown_forms():
    """Markdown 的六种表现形式 + 流程图（PRD §13.5 MD-1~MD-5 / v3.44）。

    用户要求「所有 markdown 支持的形式」：标题 / 列表 / 表格 / 引用 / 分隔线 /
    代码块，加上流程图。这里逐项断言渲染结果里有对应结构；流程图还要断言
    「有图没图」两条路都清楚——有图片通道时给 <img>，没有时降级代码块，
    绝不静默少一张图。
    """
    from app import mdrender

    md = """# 标题

正文段落，含 **粗体** 与 `行内代码`。

- 要点甲
- 要点乙

1. 第一步
2. 第二步

| 阶段 | 负责人 |
|---|---|
| 提测 | 张三 |

> 引用一句前提

---

```python
print(1)
```

```mermaid
flowchart TD
  A[开始] --> B{通过?}
  B -->|是| C[上线]
```
"""
    images = {}
    html = mdrender.render(md, images)
    assert "font-size" in html and "标题" in html, "标题未渲染"
    assert "要点甲" in html and "第一步" in html, "列表未渲染"
    assert "<table" in html and "提测" in html, "表格未渲染"
    assert "引用一句前提" in html, "引用未渲染"
    assert html.count("<pre") >= 1, "代码块未渲染"
    assert "height:1px" in html, "分隔线未渲染"
    assert images, "流程图没有产出图片"
    key = next(iter(images))
    assert f"<img src='{key}'" in html, "流程图未进 HTML"
    img = __import__("app.flow", fromlist=["to_image"]).to_image(images[key][1])
    assert img is not None and not img.isNull(), "流程图位图为空"
    assert img.width() > 100 and img.height() > 100, (img.width(), img.height())

    # 不给图片通道 -> 降级为代码块，源码仍可见
    plain = mdrender.render(md)
    assert "<img" not in plain, "无图片通道时不该出现 img"
    assert "flowchart TD" in plain, "降级后源码丢失"


def test_flowchart_degrade_and_layers():
    """流程图：不支持的图种必须降级；回边不能把起点顶到最底层。

    「打回重来」这种回边若参与分层，起点的层级会被一路推高，图里顺序整个反过来
    （实测：提交代码跑到最底下、判断跑到最上面）。所以分层只认无环子图。
    """
    from app import flow

    assert flow.parse("sequenceDiagram\n  A->>B: hi") is None, "非 flowchart 应降级"
    assert flow.parse("随便一段话") is None
    assert flow.svg("sequenceDiagram\n A->>B: hi") is None

    parsed = flow.parse("""flowchart TD
  A[提交代码] --> B{CI 通过?}
  B -->|是| C[合并主干]
  B -->|否| D[修问题]
  D --> A
  C --> E([上线])""")
    assert parsed is not None
    flow.layout(parsed)
    ys = {n: parsed["nodes"][n]["y"] for n in parsed["order"]}
    assert ys["A"] == min(ys.values()), f"起点不在最上层：{ys}"
    assert ys["E"] == max(ys.values()), f"终点不在最下层：{ys}"
    assert parsed["backups"], "回边没有被识别出来，绕行通道不会预留"
    svg_text, w, h = flow.svg("""flowchart LR
  A(需求) --> B[设计] --> C[开发] --> D((发布))""")
    assert len([n for n in ("需求", "设计", "开发", "发布") if n in svg_text]) == 4, "链式边漏节点"

    # 主题色跟着走：暗色下节点底色不能还是浅色
    from app import theme
    light = flow.svg("flowchart TD\n A[甲] --> B[乙]")[0]
    theme.apply(QApplication.instance() or QApplication([]), "dark")
    try:
        dark = flow.svg("flowchart TD\n A[甲] --> B[乙]")[0]
    finally:
        theme.apply(QApplication.instance() or QApplication([]), "light")
    assert light != dark, "暗色主题下流程图颜色没跟着变"


def test_image_assets():
    """图片：落盘去重 / 渲染缩放 / 缺失占位 / 粘贴与拖入 / 导出带资产（RD-11 / RD-12）。"""
    from PyQt5.QtCore import QMimeData, QUrl
    from PyQt5.QtGui import QColor, QImage

    from app import media, mdrender
    from app.core.uikit import MarkdownView
    from app.ui.widgets import MediaTextEdit

    data = tempfile.mkdtemp(prefix="img-data-")
    img = QImage(240, 120, QImage.Format_ARGB32)
    img.fill(QColor("#4A6CF7"))
    rel = media.save(img, data)
    assert rel.startswith("media/img-") and rel.endswith(".png"), rel
    assert media.save(img, data) == rel, "同一张图应复用同一个文件（内容哈希去重）"
    assert (Path(data) / rel).is_file(), "图片没有落盘"

    body = f"![设计稿]({rel})\n\n![丢了](media/nope.png)\n"
    images = {}
    html = mdrender.render(body, images, base=data)
    assert list(images) == ["mdimg:0"], images
    assert images["mdimg:0"][0] == "file", images
    assert "<img src='mdimg:0'" in html, "图片没进 HTML"
    assert "图片缺失" in html and "media/nope.png" in html, "缺图时没有占位"
    word = mdrender.render("![远程](https://example.com/a.png)\n", {}, base=data)
    assert "外链图片不会自动加载" in word and "<img" not in word, word
    plain = mdrender.render(body)
    assert "<img" not in plain and "图片未加载" in plain, "没有图片通道要出占位而不是空白"

    view = MarkdownView(base=data)
    view.resize(300, 400)
    view.set_markdown(body)
    got = view.document().resource(2, QUrl("mdimg:0"))
    assert got is not None and got.width() <= 300, "图片没按栏宽缩小"

    # 编辑器：粘贴位图、拖入图片文件都要落成 ![]() 引用；纯文本粘贴不能被抢走
    sink = tempfile.mkdtemp(prefix="img-sink-")
    ed = MediaTextEdit()
    ed.set_image_sink(lambda payload: "![图](%s)" % media.save(payload, sink))
    mime = QMimeData()
    mime.setImageData(img)
    assert ed.canInsertFromMimeData(mime), "剪贴板图片应该可以插入"
    ed.insertFromMimeData(mime)
    assert "![图](media/" in ed.toPlainText(), ed.toPlainText()

    drop = QMimeData()
    drop.setUrls([QUrl.fromLocalFile(str(Path(data) / rel))])
    drop.setText(str(Path(data) / rel))          # 资源管理器拖放同时带 text/plain
    ed.clear()
    ed.insertFromMimeData(drop)
    assert ed.toPlainText().startswith("![图](media/"), ed.toPlainText()

    text_only = QMimeData()
    text_only.setText("纯文本")
    ed.clear()
    ed.insertFromMimeData(text_only)
    assert ed.toPlainText() == "纯文本", "普通文本粘贴被图片分支抢走了"

    # 导出带上图片、导入收回来；删除后孤儿图片被清掉
    target = Path(tempfile.mkdtemp(prefix="img-exp-")) / "笔记.md"
    exported = media.export_assets(f"![图]({rel})", target, data)
    assert "笔记.assets/" in exported, exported
    assert (target.parent / "笔记.assets" / Path(rel).name).is_file(), "导出没带图片"
    assert f"]({rel})" in media.absorb(exported, target.parent, data), "导入没收回来"

    orphan = Path(data) / "media" / "img-orphan.png"
    orphan.write_bytes(b"x")
    media.sweep(data, [body], min_age=0)
    assert (Path(data) / rel).is_file(), "被引用的图片不该清掉"
    assert not orphan.exists(), "孤儿图片没被清理"

    from app.apps.notes.data import plain_preview as note_preview
    assert "img-" not in note_preview(f"![图]({rel}) 说明"), "副行摘要露出了图片路径"


def test_image_display_limits():
    """图片限宽限高：小图不放大 / 略高整体缩 / 长图裁上段并标注 / 点开看原图（RD-13）。"""
    from PyQt5.QtCore import QUrl
    from PyQt5.QtGui import QColor, QImage

    from app import media, mdrender
    from app.core import uikit
    from app.core.uikit import MarkdownView

    # fit()：不放大、轻微超出整体缩、超出太多裁上段
    assert mdrender.fit(300, 200, 600, 400) == (300, 200, False), "小图不该被放大"
    w2, h2, cut2 = mdrender.fit(1000, 1200, 600, 500)
    assert (h2, cut2) == (500, False) and w2 < 600, (w2, h2, cut2)
    assert mdrender.fit(1000, 4000, 600, 500) == (600, 500, True)
    assert mdrender.fit(1000, 4000, 600, 500, crop=False)[1] == 500, "流程图只缩不裁"
    assert mdrender.fit(10, 9000, 600, 500)[0] >= 1, "极窄长图不能缩成 0 宽"

    data = tempfile.mkdtemp(prefix="fit-data-")

    def mk(w, h):
        im = QImage(w, h, QImage.Format_ARGB32)
        im.fill(QColor("#4A6CF7"))
        return im

    normal = media.save(mk(1080, 700), data)
    tall = media.save(mk(1080, 3000), data)

    view = MarkdownView(base=data)
    view.resize(560, 620)
    view.set_markdown(f"![正常]({normal})\n\n![长图]({tall})\n")
    vw, vh = view.viewport().width(), view.viewport().height()
    cap = min(560, max(240, int(vh * 0.68)))
    limit = min(680, vw - 24)

    # 正常截图：略高于上限 → 整体缩到上限，比例不变、整张可见
    got0 = view.document().resource(2, QUrl("mdimg:0"))
    assert abs(got0.height() / got0.width() - 700 / 1080) < 0.02, "普通图被压扁/拉伸"
    assert got0.height() <= cap, (got0.height(), cap)

    # 长截图：超出上限 1.6 倍以上 → 裁上段；**按宽度铺满**再裁（宽度=限宽），
    # 而不是把整张压进上限（那会把字压成矮胖，正是这里要防的）
    full1 = view._img_full["mdimg:1"]
    got1 = view.document().resource(2, QUrl("mdimg:1"))
    assert full1.height() > cap, "长图原图本该比显示上限高"
    assert got1.height() == cap, (got1.height(), cap)
    assert abs(got1.width() - min(full1.width(), limit)) <= 1, (got1.width(), limit)
    assert "长图仅显示上段" in view.toHtml(), "裁了却没说明"

    # 点开看原图：交给宿主装配的查看器，拿到的是**原图**而不是缩过/裁过的那张
    seen = []
    old = uikit._image_viewer
    uikit.set_image_viewer(lambda img, parent: seen.append((img.width(), img.height())))
    try:
        assert view.show_image("mdimg:1") is True
        assert view.show_image("mdflow:9") is False, "不存在的资源不该弹空窗"
    finally:
        uikit.set_image_viewer(old)
    full = view._img_full["mdimg:1"]
    assert seen == [(full.width(), full.height())], seen
    assert seen[0][1] > cap, "查看器拿到的还是裁过的图"

    # 流程图同样受高度上限约束（只缩不裁）
    images = {}
    html = mdrender.render("```mermaid\nflowchart TD\n A[开始] --> B[结束]\n```",
                           images, max_w=600, max_h=80)
    assert "height='80'" in html, html[:200]

    # 宿主必须真的把查看器装上，否则点图是「死按钮」（内核不 import ui，
    # 只能靠 main_window 启动时这一步接上）
    from app.ui.main_window import MainWindow
    MainWindow(_Ctl())
    assert uikit._image_viewer is not None, "主窗口没装配图片查看器"


# ---------------- [11] AI 文字助手（§19 / TA-1~TA-12） ----------------

class _FakeSurface(TextSurface):
    """自检用最小 surface：不触碰任何真实页面，只验证契约。"""

    app_id = "notes"
    surface_id = "check.body"
    label = "检查正文"

    def __init__(self, text="", selection="", block="", constraints=None, readonly=False):
        self._t, self._s, self._b = text, selection, block
        self._c = constraints or {}
        self.readonly = readonly
        self.applied = []
        self._w = object()

    def widget(self):
        return self._w

    def text(self):
        return self._t

    def selection(self):
        return self._s

    def block(self):
        return self._b

    def constraints(self):
        return self._c

    def apply(self, text, mode):
        self.applied.append((text, mode))
        return True


def test_text_scope_fallback():
    """TA-5 / TA-21：有选中只取选中；无选中取整篇（v3.58 起不再退段落）。"""
    ta = TextAssistant(journal_path=config.DATA_DIR / "check_ta_scope.json")

    s = _FakeSurface(text="全文", selection="选中一段", block="光标段落")
    p = ta.plan(s, "polish")
    assert p.body == "选中一段" and p.scope_used == SCOPE_SELECTION, p

    s2 = _FakeSurface(text="整篇正文", selection="", block="光标段落")
    p2 = ta.plan(s2, "polish")
    assert p2.body == "整篇正文" and p2.scope_used == SCOPE_DOCUMENT, \
        "无选中必须取整篇：退到段落会让笔记里「润色整篇」变成「改一行」"

    s3 = _FakeSurface(text="", selection="", block="")
    try:
        ta.plan(s3, "polish")
    except EmptyInput:
        pass
    else:
        raise AssertionError("空文档应拒绝，不能发空请求")

    p4 = ta.plan(s2, "format")
    assert p4.body == "整篇正文" and p4.scope_used == SCOPE_DOCUMENT, p4
    # 选区里的 U+2029 段落符要换回换行，否则送给模型的是怪符号
    s5 = _FakeSurface(text="全文", selection="第一段\u2029第二段")
    assert ta.plan(s5, "polish").body == "第一段\n第二段"


def test_text_readonly_downgrade():
    """TA-8：只读文本的动作降级为 clipboard，且不调用 apply。"""
    ta = TextAssistant(journal_path=config.DATA_DIR / "check_ta_ro.json")
    s = _FakeSurface(text="答案正文", selection="答案正文", readonly=True)
    p = ta.plan(s, "polish")
    assert p.mode == MODE_CLIPBOARD, p.mode
    r = ta.adopt(p, "改写后的答案")
    assert r["ok"] is False and not s.applied, "只读 surface 不该被写入"


def test_text_constraints_render():
    """TA-6：内容要求由应用声明，渲染成自然语言；未知键要能被发现。"""
    txt = render_constraints(
        {"tone": "克制、书面", "length": "不超过原文",
         "format": "Markdown，保留标题与列表",
         "must_keep": ["数字", "代码块"], "must_avoid": "「以下是」"},
        "笔记正文")
    for word in ("语气：克制、书面", "篇幅：不超过原文", "格式：Markdown",
                 "必须保留：数字、代码块", "禁止出现：「以下是」", "笔记正文"):
        assert word in txt, (word, txt)
    assert render_constraints({}, "x") == ""
    assert validate_constraints({"tone": "x", "color": "红"}) == ["color"]


def test_text_action_prompts():
    """TA-4：动作 id 必须与应用提示词一一对应，缺一条就显式报错。"""
    ta = TextAssistant(journal_path=config.DATA_DIR / "check_ta_prompt.json")

    for app_id in ("notes", "memo"):
        ids = [x["id"] for x in load_defaults(app_id) if x.get("kind") == "action"]
        assert ids, f"{app_id} 没有动作类提示词"
        for pid in ids:
            if pid not in CATALOG:          # extract / tidy 这类应用专属动作
                continue
            s = _FakeSurface(text="正文", selection="选中的正文", block="光标段落")
            s.app_id = app_id
            p = ta.plan(s, pid)
            assert p.messages and p.messages[-1]["content"].strip(), pid

    s = _FakeSurface(text="正文", selection="正文", block="正文")
    # v3.55 起问答答案区有动作提示词（隐藏资产），这里换一个真正没有声明的应用，
    # 继续验证「接了 surface 却没有动作提示词」的兜底路径。
    s.app_id = "no_actions"
    try:
        ta.plan(s, "rewrite")               # 接了 surface 却没声明动作 → 必须显式报错
    except MissingPrompt:
        pass
    else:
        raise AssertionError("动作缺提示词时必须报 MissingPrompt（否则等于没加工）")

    try:
        ta.plan(s, "根本不存在的动作")
    except UnknownAction:
        pass
    else:
        raise AssertionError("未知动作应报 UnknownAction")


def test_text_journal():
    """TA-11：采纳日志只记元数据，环形截断，不落原文。"""
    path = config.DATA_DIR / "check_ta_log.json"
    if path.exists():
        path.unlink()
    ta = TextAssistant(journal_path=path, journal_limit=2)
    s = _FakeSurface(text="这段原文绝不能出现在日志里",
                     selection="这段原文绝不能出现在日志里")
    for _ in range(3):
        p = ta.plan(s, "polish")
        r = ta.adopt(p, "改写后的正文也不能进日志")
        assert r["ok"] is True and r["logged"] is True

    rows = ta.read_journal()
    assert len(rows) == 2, rows
    raw = path.read_text("utf-8")
    assert "绝不能出现在日志里" not in raw and "改写后的正文" not in raw, "日志里出现了正文"
    assert rows[-1]["action"] == "polish" and rows[-1]["adopted"] is True


def test_text_hub():
    """TA-2：surface 注册唯一、归属判定、非法声明被拦。"""
    hub = TextHub()
    s = _FakeSurface(text="x")
    assert hub.attach(s)
    assert hub.get("check.body") is s
    assert hub.owner_of(s._w) is s
    assert hub.owner_of(object()) is None

    assert not hub.attach(_FakeSurface()), "重复 surface_id 应被拒绝"
    assert hub.problems, "重复注册没被记录成问题"

    bad = _FakeSurface()
    bad.surface_id = ""
    assert not hub.attach(bad), "空 surface_id 应被拒绝"

    assert hub.detach(s) and hub.get("check.body") is None


def test_assist_bar_visibility():
    """TA-5 / TA-6：浮条只在有选中时出现，并且认准自己的 surface。"""
    from app.apps.notes.page import NotesPage
    from app.ui.assist import AssistHost
    ctx = make_ctx("notes")
    page = NotesPage(ctx)
    page.show()
    page.new_note()
    page.editor.setPlainText("第一段\n\n第二段")
    host = AssistHost(page, hub=ctx.text_ai, toast=ctx.toast)
    try:
        cur = page.editor.textCursor()
        cur.clearSelection()
        page.editor.setTextCursor(cur)
        host._maybe_show(page.editor)
        assert host.bar.isHidden(), "没有选中却弹出了浮条"

        page.editor.selectAll()
        host._maybe_show(page.editor)
        assert not host.bar.isHidden(), "选中后浮条没出现"
        assert host.bar.surface is page._surface, "浮条挂到了别人的 surface 上"
    finally:
        host.detach()


def test_assist_stale_guard():
    """TA-11：取文之后正文变了，结果不许写回。

    这正是「看着结果卡的十几秒里切了另一条笔记」的场景——不拦住的话，
    答案会盖到另一条笔记上，而且不可撤销。
    """
    from app.apps.notes.page import NotesPage
    ctx = make_ctx("notes")
    page = NotesPage(ctx)
    page.new_note()
    page.editor.setPlainText("原始内容")
    page._flush()
    ta = TextAssistant(journal_path=config.DATA_DIR / "check_ta_stale.json")

    plan = ta.plan(page._surface, "format")
    page.editor.setPlainText("用户在等待时改成了别的内容")
    res = ta.adopt(plan, "模型给的结果")
    assert res["stale"] is True and res["ok"] is False, res
    assert page.body.text().startswith("用户在等待时"), "正文被覆盖了"


def test_assist_apply_scope():
    """TA-5：替换范围跟着本次取文范围走，不能一律整篇替换。"""
    from app.apps.notes.page import NotesPage
    from PyQt5.QtGui import QTextCursor
    ctx = make_ctx("notes")
    page = NotesPage(ctx)
    page.new_note()
    # v4.0：主视图是富文本，灌文走 body.set_text()，text() 才是标准 Markdown
    page.body.set_text("第一段\n\n第二段", key="n1")
    page._flush()
    surf = page._surface

    cur = page.editor.textCursor()
    cur.movePosition(QTextCursor.Start)
    page.editor.setTextCursor(cur)
    surf.block()
    assert surf.apply("改过的第一段", "replace")
    body = page.body.text()
    assert "改过的第一段" in body and "第二段" in body, body

    surf.text()
    assert surf.apply("全新正文", "replace")
    assert page.body.text().strip() == "全新正文"

    # 插入必须独占一行：裸 insertText 会让「- 要点」粘在原句前面
    cur = page.editor.textCursor()
    cur.movePosition(QTextCursor.Start)
    page.editor.setTextCursor(cur)
    assert surf.apply("- 要点一", "insert")
    body = page.body.text()
    assert body.startswith("- 要点一\n"), repr(body)


def test_assist_menu_same_source():
    """TA-3：工具栏菜单与浮条共用同一份动作声明，不许各维护一套。"""
    from app.apps.notes.page import NotesPage
    from app.ui.assist import AssistHost, build_menu
    ctx = make_ctx("notes")
    page = NotesPage(ctx)
    host = AssistHost(page, hub=ctx.text_ai, toast=ctx.toast)
    try:
        acts = host.actions_for(page._surface)
        assert acts, "过滤后一个动作都不剩"
        menu = build_menu(page._surface, acts, parent=page)
        ids = [a.data() for a in menu.actions()]
        assert ids == [a.id for a in acts], (ids, [a.id for a in acts])
        assert len(ids) == len(set(ids)), f"动作 id 重复：{ids}"
    finally:
        host.detach()


def test_assist_wired_in_host():
    """端到端装配：主窗有 host、应用的 surface 进了注册表、应用拿得到动作菜单。

    前面几条只验证契约与部件本身；这条验证「真的接上了」——少一环，
    用户看到的就是「选中文字什么也没发生」。
    """
    from app.ui.main_window import MainWindow
    w = MainWindow(_Ctl())
    try:
        assert w.assist is not None, "主窗没有装配文字助手"
        assert w.assist.hub is w.text_hub, "助手与注册表不是同一份"
        w.goto("notes")
        page = w._pages["notes"]
        ids = {s.surface_id for s in w.text_hub.all()}
        assert "notes.body" in ids, ids
        # 默认预览态下正文控件是 MarkdownView，取菜单要交当前可见控件（TA-22）
        menu = page.ctx.text_menu_for(page.body.ai_widget(), page)
        assert menu is not None and menu.actions(), "应用拿不到动作菜单"
        picks = [a.data() for a in menu.actions()]
        assert picks and all(picks), f"菜单项缺少动作 id：{picks}"
    finally:
        w.assist.detach()


def test_app_surfaces_match_prompts():
    """每个接入的 surface，**实际可用动作**与出厂提示词必须一一对应（TA-3 / TA-4）。

    两个方向都要卡：多出来 = 死按钮（点了 MissingPrompt）；少了 =
    提示词用户改了半天却没有入口用到它。`actions_for` 负责这层对齐，
    所以断言要用它而不是 `available_actions()`（后者只是声明）。
    """
    from app.apps.memo.page import MemoPage
    from app.apps.notes.page import NotesPage
    from app.apps.memo import prompts as memo_prompts
    from app.apps.notes import prompts as notes_prompts
    from app.ui.assist import AssistHost

    cases = (
        (NotesPage, "notes", notes_prompts),
        (MemoPage, "memo", memo_prompts),
    )
    for page_cls, app_id, mod in cases:
        ctx = make_ctx(app_id)
        page = page_cls(ctx)
        host = AssistHost(page, hub=ctx.text_ai, toast=ctx.toast)
        try:
            got = [a.id for a in host.actions_for(page._surface)]
            want = [p["id"] for p in mod.DEFAULTS if p.get("kind") == "action"]
            assert sorted(got) == sorted(want), (app_id, got, want)
        finally:
            host.detach()


def test_assist_palette_lists_all_actions():
    """TA-14：浮条放不下的动作，命令面板要列全，且与菜单同源。"""
    from PyQt5.QtCore import Qt
    from app.apps.notes.page import NotesPage
    from app.ui.assist import AssistHost, build_menu
    ctx = make_ctx("notes")
    page = NotesPage(ctx)
    page.show()
    app.processEvents()
    host = AssistHost(page, hub=ctx.text_ai, toast=ctx.toast)
    try:
        host.open_palette()
        p = host.palette
        assert p.isVisible(), "命令面板没打开"
        assert not host.bar.isVisible(), "面板打开时浮条应收起"
        ids = [p.list.item(i).data(Qt.UserRole) for i in range(p.list.count())]
        acts = host.actions_for(page._surface)
        assert ids == [a.id for a in acts], (ids, [a.id for a in acts])
        assert len(ids) > 4, "面板没补上浮条 4 个按钮之外的动作"
        # v3.56 起内置动作有七条（「查错」，v3.57 由「纠错」改名并改为诊断型）：
        # 七项必须一屏列全，否则滚动条会吃掉副行宽度，把「/ 整篇」省略掉（TH-18 / TA-14）。
        assert len(ids) == 7, ids
        assert p.list.verticalScrollBar().maximum() == 0, "七项时不该出现滚动条"
        menu = build_menu(page._surface, acts, parent=page)
        assert [a.data() for a in menu.actions()] == ids, "菜单与面板不是同一份动作声明"
    finally:
        host.detach()


def test_assist_palette_search():
    """TA-14：中文名 / 英文 id / 别名都能搜到；无结果时不留下可执行项。"""
    from PyQt5.QtCore import Qt
    from app.apps.notes.page import NotesPage
    from app.ui.assist import AssistHost
    ctx = make_ctx("notes")
    page = NotesPage(ctx)
    page.show()
    app.processEvents()
    host = AssistHost(page, hub=ctx.text_ai, toast=ctx.toast)
    try:
        host.open_palette()
        p = host.palette

        def visible():
            return [p.list.item(i).data(Qt.UserRole) for i in range(p.list.count())
                    if not p.list.item(i).isHidden()]

        for word, want in (("润色", ["polish"]), ("polish", ["polish"]),
                           ("改写", ["rewrite"]), ("不存在的动作", [])):
            p.search.setText(word)
            assert visible() == want, (word, visible(), want)
    finally:
        host.detach()


def test_assist_palette_without_focus_and_selection():
    """TA-14：焦点不在编辑器、且没有选区时，整篇类动作仍要能发起。

    这正是命令面板存在的理由——浮条必须有选中才出现，排版 / 摘要 / 续写
    反而没有入口。
    """
    from PyQt5.QtGui import QTextCursor
    from PyQt5.QtWidgets import QLineEdit
    from app.apps.notes.page import NotesPage
    from app.ui.assist import AssistHost
    ctx = make_ctx("notes")
    page = NotesPage(ctx)
    page.new_note()
    page.editor.setPlainText("第一段\n\n第二段")
    page.show()
    app.processEvents()
    other = QLineEdit(page)                  # 模拟用户刚点过工具栏 / 列表
    other.setFocus()
    app.processEvents()
    host = AssistHost(page, hub=ctx.text_ai, toast=ctx.toast)
    try:
        host.open_palette()
        assert host.palette.surface is page._surface, "焦点不在编辑器时找不到文本面"
        cur = QTextCursor(page.editor.textCursor())
        cur.clearSelection()
        page.editor.setTextCursor(cur)
        plan = host.assistant.plan(page._surface, "format")
        assert plan.scope_used == SCOPE_DOCUMENT
        assert plan.body.strip() == "第一段\n\n第二段", plan.body
        assert plan.messages[-1]["content"], "整篇动作没拼出用户消息"
    finally:
        host.detach()


def test_assist_palette_preserves_selection():
    """TA-14：面板关掉后焦点归还编辑器，选区不能被清掉。"""
    from PyQt5.QtCore import QEvent, Qt
    from PyQt5.QtGui import QKeyEvent, QTextCursor
    from app.apps.notes.page import NotesPage
    from app.ui.assist import AssistHost
    ctx = make_ctx("notes")
    page = NotesPage(ctx)
    page.new_note()
    page.editor.setPlainText("第一段\n\n第二段")
    cur = page.editor.textCursor()
    cur.select(QTextCursor.BlockUnderCursor)
    page.editor.setTextCursor(cur)
    selected = page.editor.textCursor().selectedText()
    page.show()
    app.processEvents()
    host = AssistHost(page, hub=ctx.text_ai, toast=ctx.toast)
    try:
        calls = []
        host.run = lambda s, a, anchor=None: calls.append((s, a))
        host.open_palette()
        p = host.palette
        p._activate(p.list.currentItem())
        assert calls and calls[0][0] is page._surface, "面板没有走到执行入口"
        assert page.editor.textCursor().selectedText() == selected, "关面板时选区被清掉了"

        host.open_palette()
        ev = QKeyEvent(QEvent.KeyPress, Qt.Key_Escape, Qt.NoModifier)
        assert p.eventFilter(p.search, ev) is True, "Esc 没有被面板消费"
        assert not p.isVisible(), "Esc 没有关闭面板"
    finally:
        host.detach()


# ---------------------------------------------------------------- 就地建议
from PyQt5.QtCore import QObject, pyqtSignal       # noqa: E402


class _FakeTask(QObject):
    """不联网的 AITask：done / failed 手动发，覆盖建议与放弃两条路径。"""

    done = pyqtSignal(str, dict)
    failed = pyqtSignal(dict)
    delta = pyqtSignal(str)             # 结果卡流式显示要接（v3.68 自动写回也挂 done）

    def __init__(self):
        super().__init__()
        self.is_running = False
        self.started = 0

    def start(self):
        self.started += 1
        self.is_running = True

    def stop(self):
        self.is_running = False


class _FakeGateway:
    def __init__(self):
        self.task = _FakeTask()
        self.messages = []

    def run(self, messages, app_id=None):
        self.messages.append((messages, app_id))
        return self.task


def _ghost_case():
    """真实内核链路（plan / start / adopt）+ 假网关，只有网络是假的。"""
    from PyQt5.QtGui import QTextCursor
    from app.ui.assist import GhostSuggestion
    from app.ui.widgets import MediaTextEdit

    gw = _FakeGateway()
    ta = TextAssistant(gateway=gw, journal_path=config.DATA_DIR / "check_ta_ghost.json")
    surface = _FakeSurface(text="原文一段")
    surface.ghost_action = "continue"
    surface._rev = "r1"
    surface.revision = lambda: surface._rev
    ed = MediaTextEdit()
    ed.setPlainText("原文一段")
    cur = ed.textCursor()
    cur.movePosition(QTextCursor.End)
    ed.setTextCursor(cur)
    ghost = GhostSuggestion(ta, toast=lambda *a, **k: None)
    return gw, ta, surface, ed, ghost


def test_ghost_declaration_and_filter():
    """TA-15：由应用声明，且「声明 ∩ 真有提示词 ∩ 可写」才给入口。"""
    from app.apps.memo.page import MemoPage
    from app.apps.notes.page import NotesPage
    from app.core.text_ai import validate_surface
    from app.ui.md_editor import MarkdownAI

    # v3.66：声明不再是类属性，而是应用交给控件的一份 MarkdownAI 元数据
    np = NotesPage(make_ctx("notes"))
    mp = MemoPage(make_ctx("memo"))
    try:
        assert np._surface.ghost_action == "continue"
        assert mp._surface.ghost_action == ""
    finally:
        np.hide()
        mp.hide()
    src = (ROOT / "app/apps/_template/page.py").read_text("utf-8")
    assert not re.search(r"ghost_action\s*=", src), "脚手架模板不该默认开启就地建议"
    assert MarkdownAI().ghost_action == "", "控件默认也不开启就地建议"

    ta = TextAssistant(journal_path=config.DATA_DIR / "check_ta_ghost_a.json")
    ok = _FakeSurface(text="正文")
    ok.ghost_action = "continue"
    act = ta.ghost_action_for(ok)
    assert act is not None and act.id == "continue", act

    no_prompt = _FakeSurface(text="正文")
    no_prompt.app_id = "memo"          # 备忘录出厂没有 continue 提示词
    no_prompt.ghost_action = "continue"
    assert ta.ghost_action_for(no_prompt) is None, "没提示词却放行了入口"

    ro = _FakeSurface(text="正文", readonly=True)
    ro.ghost_action = "continue"
    assert ta.ghost_action_for(ro) is None, "只读文本不能就地写入"
    assert ta.ghost_action_for(_FakeSurface(text="正文")) is None

    bad = _FakeSurface(text="正文")
    bad.ghost_action = "not_an_action"
    assert any("ghost_action" in e for e in validate_surface(bad))


def test_ghost_preview_does_not_touch_document():
    """TA-15：预览只画，不进正文 / 撤销栈 / textChanged / 落盘。"""
    from PyQt5.QtGui import QTextCursor
    from app.ui.widgets import MediaTextEdit

    ed = MediaTextEdit()
    ed.setPlainText("第一行")
    before = ed.toPlainText()
    undo_before = ed.document().isUndoAvailable()
    changes = []
    ed.textChanged.connect(lambda: changes.append(1))
    cur = ed.textCursor()
    cur.movePosition(QTextCursor.End)
    ed.setTextCursor(cur)

    ed.set_ghost("这是续写建议\n第二段", "#6B7280", "Tab 采纳 · Esc 放弃")
    assert ed.toPlainText() == before, "预览写进了文档"
    assert ed.document().isUndoAvailable() == undo_before, "预览动了撤销栈"
    assert not changes, "预览触发了 textChanged，会被页面当成改稿落盘"
    assert ed.ghost_text() == "这是续写建议\n第二段", "应保留完整建议而不是省略后的预览"
    assert ed.ghost_paintable() is True

    cur = ed.textCursor()
    cur.movePosition(QTextCursor.Start)
    cur.movePosition(QTextCursor.Right)
    ed.setTextCursor(cur)
    assert not ed.ghost_paintable(), "光标在句中不该画灰字"
    cur = ed.textCursor()
    cur.select(QTextCursor.BlockUnderCursor)
    ed.setTextCursor(cur)
    assert not ed.ghost_paintable(), "有选区时不该盖住高亮"
    ed.setReadOnly(True)
    assert not ed.ghost_paintable()
    ed.setReadOnly(False)
    ed.set_ghost("")
    assert ed.ghost_text() == "" and not ed.ghost_paintable()
    assert ed.toPlainText() == before


def test_ghost_request_gate():
    """TA-15：焦点 / 声明 / 行尾 / 防连发四道门，备忘录不响应。"""
    from PyQt5.QtGui import QTextCursor
    from app.apps.memo.page import MemoPage
    from app.apps.notes.page import NotesPage
    from app.ui.assist import AssistHost

    def probe(page_cls, app_id):
        ctx = make_ctx(app_id)
        page = page_cls(ctx)
        page._set_mode(False)               # 就地建议只属于编辑态（TA-15 / TA-22）
        page.editor.setPlainText("第一行\n\n第二行")
        cur = page.editor.textCursor()
        cur.movePosition(QTextCursor.End)
        page.editor.setTextCursor(cur)
        page.show()
        app.processEvents()
        page.editor.setFocus()
        app.processEvents()
        host = AssistHost(page, hub=ctx.text_ai, toast=ctx.toast)
        calls = []
        host.ghost.begin = lambda s, a, e: calls.append((s, a, e))
        return page, host, calls

    page, host, calls = probe(NotesPage, "notes")
    try:
        assert host.hub.owner_of(app.focusWidget()) is page._surface, "焦点没落在笔记正文"
        host.request_ghost()
        assert len(calls) == 1 and calls[0][1] == "continue", calls

        host.ghost.active = lambda: True
        host.request_ghost()
        assert len(calls) == 1, "请求中不该再发一条"
        host.ghost.active = lambda: False

        # 离屏平台下 setFocus 不保证改变 QApplication.focusWidget()，
        # 直接替换归属判定来验证这道门，而不是赌焦点切换的时序。
        saved = host.hub.owner_of
        host.hub.owner_of = lambda w: None
        host.request_ghost()
        assert len(calls) == 1, "焦点不在文本面时不该发请求"
        host.hub.owner_of = saved

        page.editor.setFocus()
        cur = page.editor.textCursor()
        cur.movePosition(QTextCursor.Start)
        cur.movePosition(QTextCursor.Right)
        page.editor.setTextCursor(cur)
        host.request_ghost()
        assert len(calls) == 1, "光标不在行尾时不该发请求"
    finally:
        host.detach()

    _mpage, mhost, mcalls = probe(MemoPage, "memo")
    try:
        mhost.request_ghost()
        assert not mcalls, "清单类文本不该有就地续写"
    finally:
        mhost.detach()


def test_ghost_accept_and_dismiss():
    """Tab / Esc 走既有 adopt / dismiss，放弃也记账（采纳率有分母）。"""
    from app.core.text_ai import MODE_APPEND

    gw, ta, surface, ed, ghost = _ghost_case()
    plan = ghost.begin(surface, "continue", ed)
    assert plan.mode == MODE_APPEND, plan.mode
    assert not ed.ghost_text(), "请求途中不该先画占位文字"
    gw.task.done.emit("续写的一句。\n第二段续写。", {})
    assert ghost.ready() and ed.ghost_text().startswith("续写的一句")
    assert ed.toPlainText() == "原文一段", "显示建议动了正文"

    result = ghost.accept()
    assert result["ok"] is True, result
    assert surface.applied and surface.applied[0][1] == MODE_APPEND, surface.applied
    assert ed.ghost_text() == "" and not ghost.active()
    assert ta.read_journal()[-1]["adopted"] is True

    ghost.begin(surface, "continue", ed)
    gw.task.done.emit("另一句建议", {})
    ghost.dismiss()
    assert ed.toPlainText() == "原文一段" and ed.ghost_text() == ""
    assert not ghost.active()
    assert ta.read_journal()[-1]["adopted"] is False, "放弃没记账，采纳率没有分母"
    assert len(surface.applied) == 1, "放弃不该写回"


def test_ghost_stale_guard():
    """请求期间正文变了 → Tab 拒绝写回（TA-12 / TA-15）。"""
    gw, ta, surface, ed, ghost = _ghost_case()
    ghost.begin(surface, "continue", ed)
    surface._rev = "r2"
    gw.task.done.emit("基于旧正文的建议", {})
    result = ghost.accept()
    assert result["stale"] is True and result["ok"] is False, result
    assert not surface.applied, "旧建议盖到了新正文上"
    assert ed.toPlainText() == "原文一段"
    assert ta.read_journal()[-1]["adopted"] is False


def test_ghost_append_keeps_cursor_and_undo():
    """采纳后光标留在末尾、写入可撤销（不能跳回开头且不可撤销）。"""
    from app.core.text_ai import MODE_APPEND
    from app.ui.md_editor import MarkdownPreviewEditor

    # v3.66：surface 由控件内建；没有条目标识时 apply() 应拒绝写回
    w = MarkdownPreviewEditor()
    w.set_text("原文一段")
    assert w.surface().apply("不该写回", MODE_APPEND) is False
    w.set_document_key("n1")
    surface = w.surface()
    assert surface.apply("续写的一句", MODE_APPEND) is True
    ed = w.editor
    # v4.0：主视图 toPlainText() 是渲染文字；text() 才是标准 Markdown
    assert w.text().startswith("原文一段")
    assert "续写的一句" in w.text()
    assert "续写的一句" in ed.toPlainText()
    assert ed.textCursor().position() == ed.document().characterCount() - 1, \
        "采纳后光标跳走了"
    assert ed.document().isUndoAvailable(), "采纳结果无法撤销"
    w.hide()



# ---------------------------------------------------------------- 采纳率统计（TA-16）
def _stats_case():
    import tempfile
    from app.core.text_ai import TextAssistant
    path = Path(tempfile.mkdtemp(prefix="utopilot-stats-")) / "log.json"
    return TextAssistant(journal_path=path), path


def _rec(action, adopted, app="notes", ms=1000, chars_in=80,
         ts="2026-11-09T10:00:00"):
    return {"ts": ts, "app": app, "surface": app + ".body", "action": action,
            "scope": "selection", "chars_in": chars_in, "chars_out": chars_in,
            "ms": ms, "adopted": adopted, "mode": "replace"}


def test_text_stats_aggregation():
    """stats 是只读聚合：放弃计入分母、按次数排序、未知动作显示 id。"""
    ta, path = _stats_case()
    for r in (
        _rec("polish", True, ms=1000), _rec("polish", True, ms=2000),
        _rec("polish", False, ms=3000),
        _rec("continue", False, app="memo", ms=1000),
        _rec("continue", False, app="memo", ms=1000),
        _rec("format", True, ms=1000),
        _rec("extract", True, app="memo", ms=1000),
    ):
        ta._append(r)

    s = ta.stats()
    assert s["total"] == 7 and s["adopted"] == 4 and s["dismissed"] == 3, s
    assert abs(s["rate"] - 4 / 7) < 1e-9, s["rate"]
    assert s["apps"] == 2 and s["avg_ms"] == 1428, s
    assert [x["id"] for x in s["by_action"]] == [
        "polish", "continue", "extract", "format"], s["by_action"]
    polish, cont, custom = s["by_action"][0], s["by_action"][1], s["by_action"][2]
    assert polish["label"] == "润色" and polish["total"] == 3
    assert abs(polish["rate"] - 2 / 3) < 1e-9
    assert cont["rate"] == 0.0, "全是放弃的动作采纳率必须是 0，不是缺失"
    assert custom["label"] == "extract", "应用自定义动作不该被内置目录吃掉"
    assert s["by_app"][0]["total"] == 4, s["by_app"]
    assert s["last_ts"] and s["limit"] == 500, s
    before = path.read_text("utf-8")
    ta.stats()
    assert path.read_text("utf-8") == before, "stats 不该写盘"


def test_text_stats_bad_journal():
    """缺文件 / 坏 JSON / 脏字段都按空表或 0 处理，绝不抛给设置页。"""
    import json
    ta, path = _stats_case()
    assert ta.stats()["total"] == 0 and ta.stats()["rate"] is None
    path.write_text("{bad json", encoding="utf-8")
    assert ta.stats()["total"] == 0
    assert path.read_text(encoding="utf-8") == "{bad json", "读坏文件不该顺手改写它"
    path.write_text(json.dumps([
        {"action": None, "ms": "abc", "chars_in": -5, "adopted": True},
        "not-a-dict", None, {"action": "polish", "adopted": False, "ms": 500},
    ]), encoding="utf-8")
    s = ta.stats()
    assert s["total"] == 2 and s["avg_ms"] == 250, s
    assert s["by_action"], "未知 id 也要能聚合成一行"


def test_text_stats_clear():
    """清空写回空数组、统计归零，之后仍可继续记账。"""
    import json
    ta, path = _stats_case()
    ta._append(_rec("polish", True))
    assert ta.stats()["total"] == 1
    assert ta.clear_journal() is True
    assert json.loads(path.read_text("utf-8")) == [], "清空后必须是合法 JSON 数组"
    assert ta.stats()["total"] == 0
    ta._append(_rec("polish", False))
    assert ta.stats()["total"] == 1 and ta.stats()["dismissed"] == 1


def test_text_stats_card_renders():
    """设置页统计卡只渲染 stats 返回值：数字对齐、条形有序、不放加工入口、不裁字。"""
    from PyQt5.QtCore import Qt
    from PyQt5.QtWidgets import QLabel, QPushButton, QStyle, QStyleOptionButton
    from app.ui.assist_stats import AssistStatsCard
    from app.ui.main_window import MainWindow
    from app.ui.widgets import ElideLabel

    ta, path = _stats_case()
    for r in (_rec("polish", True), _rec("polish", True), _rec("polish", False),
              _rec("continue", False), _rec("format", True)):
        ta._append(r)

    w = MainWindow(_Ctl())
    w.setAttribute(Qt.WA_DontShowOnScreen, True)
    w.show()
    # 卡片与宿主共用同一个 assistant：日志由它写，统计也必须由它读。
    w.assist.assistant.journal_path = path
    w.goto("set")
    app.processEvents()
    card = w.text_ai_stats
    assert isinstance(card, AssistStatsCard)
    assert card._values["total"].text() == "5"
    assert card._values["rate"].text() == "60%"
    assert card._values["adopted"].text() == "3"
    assert card._values["dismissed"].text() == "2"
    assert "润色" in card.conclusion.text() and "3 次" in card.conclusion.text()

    rows = [(name, bar, val) for row, name, bar, val in card._rows
            if row.isVisibleTo(w)]
    assert len(rows) == 3, rows
    assert rows[0][0].full_text() == "润色" and rows[0][2].text() == "3 次 · 67%"
    assert rows[0][1]._total == 3 and rows[0][1]._adopted == 2
    assert rows[1][0].full_text() == "续写" and rows[1][1]._adopted == 0
    assert rows[0][1]._max == 3, "条长按次数最多的动作归一化"
    for row, name, bar, _val in [(r, n, b, v) for r, n, b, v in card._rows
                                 if r.isVisibleTo(w)]:
        assert name.geometry().right() < bar.geometry().left(), \
            f"动作名与条形重叠：{name.geometry()} / {bar.geometry()}"

    btns = [b.text() for b in card.findChildren(QPushButton)]
    assert set(btns) == {"刷新", "清空记录"}, btns
    assert not w.assist.bar.isVisible(), "设置页不该弹选中浮条（TA-9）"
    assert all("这段正文" not in x.text() for x in card.findChildren(QLabel)), \
        "统计卡里出现了正文片段"

    # TH-18：所有可见单行文字都实测一次，条形里的数字比空态更容易超框。
    bad = []
    for x in card.findChildren(QLabel) + card.findChildren(QPushButton):
        if not x.isVisibleTo(w) or isinstance(x, ElideLabel):
            continue
        txt = x.text()
        if not txt:
            continue
        if isinstance(x, QLabel) and x.wordWrap():
            continue
        need = x.fontMetrics().horizontalAdvance(txt)
        if isinstance(x, QPushButton):
            opt = QStyleOptionButton()
            x.initStyleOption(opt)
            avail = x.style().subElementRect(QStyle.SE_PushButtonContents, opt, x).width()
        else:
            avail = x.contentsRect().width()
        if need > avail + 1:
            bad.append((txt, need, avail))
    assert not bad, f"统计卡文字被裁：{bad}"


def test_text_stats_confirm_and_theme():
    """清空必须二次确认；条形颜色随主题 token 变化，不是构造期写死。"""
    import json
    from PyQt5.QtGui import QImage, QPainter
    from app import theme as th
    from app.ui.assist_stats import AssistBarChart, AssistStatsCard

    ta, path = _stats_case()
    ta._append(_rec("polish", True))
    calls = []
    card = AssistStatsCard(ta, confirm=lambda *a: calls.append(a) or False)
    card._on_clear()
    assert len(calls) == 1 and ta.stats()["total"] == 1, "取消不该删日志"
    card._confirm = lambda *a: True
    card._on_clear()
    assert ta.stats()["total"] == 0
    assert json.loads(path.read_text("utf-8")) == []

    bar = AssistBarChart()
    bar.resize(120, 10)
    bar.set_values(3, 2, 3)

    def pixel():
        img = QImage(120, 10, QImage.Format_ARGB32)
        img.fill(0)
        p = QPainter(img)
        bar.render(p)
        p.end()
        return img.pixelColor(4, 5).rgb()

    try:
        th.apply(app, "light")
        light = pixel()
        th.apply(app, "dark")
        dark = pixel()
        assert light != dark, "切主题后条形没换色"
        card.apply_theme()                  # 宿主切主题会调它，不能抛异常
    finally:
        th.apply(app, "light")


# ---------------------------------------------------------------- 用户自建动作（TA-17）
CUSTOM_APP = "custom_probe"


def _custom_store():
    """独立应用 id：用例不碰 notes / memo 的提示词文件，避免污染既有断言。"""
    from app.core.prompts import PromptStore
    st = PromptStore(CUSTOM_APP)
    st.doc.save({"overrides": {}, "custom": []})
    return st


def _custom_item(pid="custom_table", name="改成表格", scope="selection",
                 mode="replace", **kw):
    d = {"id": pid, "kind": "action", "name": name, "icon": "✨",
         "system_prompt": "把正文整理成 Markdown 表格", "user_template": "{{input}}",
         "output_schema_hint": "", "action_scope": scope, "action_mode": mode}
    d.update(kw)
    return d


def test_custom_action_store_roundtrip():
    """DT-14：自建动作声明要能往返，坏数据拒收，编辑不丢声明，删除只删用户项。"""
    from app.core.prompts import PromptStore
    st = _custom_store()
    st.save(_custom_item())
    it = st.get("custom_table")
    assert it and it["action_scope"] == "selection" and it["action_mode"] == "replace"
    assert it["isBuiltin"] is False and it["kind"] == "action"
    assert "custom_table" in {x["id"] for x in st.items("action")}

    # 模拟编辑区只回传文案字段（PromptForm.collect 不认识 scope/mode）
    st.save({"id": "custom_table", "kind": "action", "name": "改成表格 v2",
             "system_prompt": "新文案", "user_template": "{{input}}"})
    it2 = st.get("custom_table")
    assert it2["name"] == "改成表格 v2"
    assert it2["action_scope"] == "selection" and it2["action_mode"] == "replace", it2

    for bad in (_custom_item(pid="custom_bad", mode=""),
                _custom_item(pid="custom_bad", scope="whole"),
                _custom_item(pid="custom_bad", mode="delete"),
                _custom_item(pid="polish")):
        try:
            st.save(bad)
        except ValueError:
            pass
        else:
            raise AssertionError(f"非法声明不该落盘：{bad}")
    assert st.get("custom_bad") is None and st.get("polish") is None

    assert st.remove("custom_table") is True
    assert st.get("custom_table") is None
    assert PromptStore("notes").remove("polish") is False, "出厂动作仍不可删"


def test_custom_action_kernel_pool():
    """TA-17：内核解析坏条目不成死按钮，动作按应用隔离。"""
    from app.core.text_ai import parse_custom_actions
    good = _custom_item()
    raw = [
        dict(good, isBuiltin=False),
        {"id": "custom_bad", "kind": "action", "isBuiltin": False,
         "action_scope": "selection"},                       # 缺 mode
        dict(_custom_item(pid="custom_what", scope="whole"), isBuiltin=False),
        dict(_custom_item(pid="custom_why", mode="delete"), isBuiltin=False),
        dict(_custom_item(pid="polish"), isBuiltin=False),  # 撞出厂 id / 前缀
        dict(good, id="custom_builtin", isBuiltin=True),    # 出厂项不进自建池
        None, "not-a-dict",
    ]
    acts = parse_custom_actions(raw)
    assert [a.id for a in acts] == ["custom_table"], [a.id for a in acts]
    assert acts[0].label == "改成表格" and acts[0].scope == SCOPE_SELECTION

    st = _custom_store()
    st.save(good)
    ta = TextAssistant(journal_path=config.DATA_DIR / "check_custom_pool.json")
    s = _FakeSurface(text="全文", selection="选中", block="段落")
    s.app_id = CUSTOM_APP
    assert [a.id for a in ta.actions_for(s)] == ["custom_table"]
    n = _FakeSurface(text="全文", selection="选中", block="段落")
    n.app_id = "notes"
    assert "custom_table" not in [a.id for a in ta.actions_for(n)], "动作不能跨应用串味"


def test_custom_action_plan_and_apply():
    """自建动作走同一条 plan/start/adopt 链：声明决定范围与回写，只读自动降级。"""
    import json
    st = _custom_store()
    st.save(_custom_item(scope="document", mode="append"))
    path = config.DATA_DIR / "check_custom_plan.json"
    if path.exists():
        path.unlink()
    ta = TextAssistant(journal_path=path)

    s = _FakeSurface(text="全文内容", selection="选中", block="段落")
    s.app_id = CUSTOM_APP
    p = ta.plan(s, "custom_table")
    assert p.action.label == "改成表格" and p.scope_used == SCOPE_DOCUMENT
    assert p.mode == "append" and p.body == "全文内容"
    assert "全文内容" in p.messages[-1]["content"]
    assert "把正文整理成" in p.messages[0]["content"], p.messages[0]
    assert ta.plan(s, "改成表格").action.id == "custom_table", "中文名也要能解析"

    r = ta.adopt(p, "表格结果")
    assert r["ok"] is True and r["mode"] == "append"
    assert s.applied == [("表格结果", "append")], s.applied
    raw = path.read_text("utf-8")
    log = json.loads(raw)
    assert log[0]["action_label"] == "改成表格", log[0]
    assert "全文内容" not in raw and "表格结果" not in raw, "日志不记原文"

    ro = _FakeSurface(text="全文内容", selection="选中", block="段落", readonly=True)
    ro.app_id = CUSTOM_APP
    assert ta.plan(ro, "custom_table").mode == MODE_CLIPBOARD

    try:
        ta.plan(s, "custom_missing")
    except UnknownAction:
        pass
    else:
        raise AssertionError("没写提示词的动作必须报 UnknownAction")


def test_custom_action_menu_and_palette():
    """TA-17：✨ 菜单、浮条动作池与命令面板都读同一份 actions_for。"""
    from PyQt5.QtCore import Qt
    from PyQt5.QtWidgets import QWidget
    from app.ui.assist import AssistHost

    st = _custom_store()
    st.save(_custom_item())
    win = QWidget()
    win.resize(900, 600)
    s = _FakeSurface(text="全文", selection="选中", block="段落")
    s.app_id = CUSTOM_APP
    s.surface_id = "custom_probe.body"
    s.label = "自检正文"
    hub = TextHub()
    assert hub.attach(s)
    host = AssistHost(win, hub=hub,
                      assistant=TextAssistant(
                          journal_path=config.DATA_DIR / "check_custom_host.json"))
    try:
        acts = host.actions_for(s)
        assert [a.id for a in acts] == ["custom_table"], [a.id for a in acts]
        menu = host.menu_for(s.widget(), win)
        assert [a.data() for a in menu.actions()] == ["custom_table"]
        host.palette.show_for(s, [s], acts)
        labels = [host.palette.list.item(i).data(Qt.UserRole + 1)
                  for i in range(host.palette.list.count())]
        assert labels == ["改成表格"], labels
        # 搜索别名同样命中自建动作
        host.palette.search.setText("改成表格")
        host.palette._filter("改成表格")
        assert host.palette.list.count() == 1
    finally:
        host.detach()
        hub.detach(s)


def test_custom_action_dialog_and_hub():
    """表单校验 + 组件应用才有「＋ 新增动作」，列表标出「自建动作」。"""
    from PyQt5.QtWidgets import QPushButton
    from app.core.prompts import PromptStore
    from app.core.settings import AppSettings
    from app.ui.app_hub import AppHubPanel
    from app.ui.prompt_dialog import CustomActionDialog

    dlg = CustomActionDialog()
    dlg.accept()
    assert dlg.result() != 1, "名称为空不该创建"
    dlg.name.setText("改成表格")
    dlg.accept()
    assert dlg.result() != 1, "动作要求为空不该创建"
    dlg.req.setPlainText("把文本改成表格")
    dlg.accept()
    v = dlg.values()
    assert dlg.result() == 1 and v["name"] == "改成表格"
    assert v["scope"] == "selection" and v["mode"] == "replace", v

    st = _custom_store()
    panel = AppHubPanel("自检应用", "🧩", st, AppSettings(CUSTOM_APP),
                        app_data_dir(CUSTOM_APP))
    assert "＋ 新增动作" in [b.text() for b in panel.findChildren(QPushButton)]
    st.save(_custom_item())
    panel._reload_prompts()
    labels = [panel.list.item(i).text() for i in range(panel.list.count())]
    assert any("改成表格" in x and "自建动作" in x for x in labels), labels

    chat = AppHubPanel("问答", "💬", PromptStore("chat"), AppSettings("chat"),
                       app_data_dir("chat"), is_chat=True)
    assert "＋ 新增动作" not in [b.text() for b in chat.findChildren(QPushButton)],         "问答是模板应用，不该出现自建动作入口"


def test_custom_action_stats_label():
    """统计卡显示用户起的名字；旧日志没有 label 字段时照常回退 id。"""
    ta, _path = _stats_case()
    ta._append(dict(_rec("custom_table", True), action_label="改成表格"))
    ta._append(dict(_rec("custom_table", False), action_label="改成表格"))
    row = next(x for x in ta.stats()["by_action"] if x["id"] == "custom_table")
    assert row["label"] == "改成表格" and row["total"] == 2 and row["rate"] == 0.5, row
    ta._append(_rec("extract", True))
    old = next(x for x in ta.stats()["by_action"] if x["id"] == "extract")
    assert old["label"] == "extract", "旧日志缺 label 不该炸"


# ---------------------------------------------------------------- 只读答案区（TA-18）
def _chat_surface_fixture():
    """两轮可见答案，不启动问答逻辑：只验证 surface 的取文与归属。"""
    from PyQt5.QtCore import Qt
    from PyQt5.QtWidgets import QTextBrowser, QVBoxLayout, QWidget
    from app.ui.chat_surface import ChatAnswerSurface

    root = QWidget()
    v = QVBoxLayout(root)

    class _Round:
        def __init__(self, md):
            self._md = md
            self.answer = QTextBrowser(root)
            self.answer.setPlainText(md)
            v.addWidget(self.answer)

    class _Transcript:
        rounds = []

    class _Panel:
        transcript = None

    tr = _Transcript()
    tr.rounds = [_Round("第一轮答案正文"), _Round("第二轮答案正文")]
    panel = _Panel()
    panel.transcript = tr
    root.setAttribute(Qt.WA_DontShowOnScreen, True)
    root.show()
    app.processEvents()
    return ChatAnswerSurface(panel), tr, root


def test_chat_answer_prompts_hidden():
    """DT-15：答案动作是隐藏资产，不进模板下拉、不写 templates.json。"""
    import json
    from app import store
    from app.core.prompts import PromptStore, CHAT_ANSWER_ACTIONS
    from app.core.storage import app_data_dir

    ps = PromptStore("chat")
    ids = {x["id"] for x in CHAT_ANSWER_ACTIONS}
    assert ids == {"rewrite", "summary", "translate"}
    assert {x["id"] for x in ps.items("action")} == ids
    assert all(x["kind"] == "template" for x in ps.items()), "默认视图不该掺动作"
    assert not (ids & {t.get("id") for t in store.get_templates()}),         "答案动作绝不能出现在模板下拉里"

    before = json.dumps(store.get_templates(), ensure_ascii=False, sort_keys=True)
    ps.save({"id": "rewrite", "kind": "action", "name": "重写答案",
             "system_prompt": "改过的答案重写文案", "user_template": "{{input}}",
             "output_schema_hint": ""})
    assert json.dumps(store.get_templates(), ensure_ascii=False, sort_keys=True) == before
    it = ps.get("rewrite")
    assert it["system_prompt"] == "改过的答案重写文案" and it["overridden"] is True
    assert ps.set_default("rewrite") is False, "动作不能被设成默认模板"
    assert ps.remove("rewrite") is False, "出厂动作不可删"
    assert (app_data_dir("chat") / "prompts.json").exists(),         "差异应落在应用自己的 prompts.json"
    ps.restore("rewrite")
    assert ps.get("rewrite")["system_prompt"] != "改过的答案重写文案"


def test_chat_answer_surface_contract():
    """TA-18：取文是渲染前的 Markdown，选中哪轮加工哪轮，apply 恒为 False。"""
    from PyQt5.QtGui import QTextCursor
    s, tr, _root = _chat_surface_fixture()
    assert s.readonly is True and s.surface_id == "chat.answer"
    assert [a.id for a in s.available_actions()] == ["rewrite", "summary", "translate"]
    assert s.text() == "第二轮答案正文", s.text()
    assert s.widget() is tr.rounds[-1].answer
    assert s.owns(tr.rounds[0].answer) and s.owns(tr.rounds[-1].answer)

    cur = tr.rounds[0].answer.textCursor()
    cur.select(QTextCursor.Document)
    tr.rounds[0].answer.setTextCursor(cur)
    assert s.text() == "第一轮答案正文", "选中历史轮时应加工历史轮"
    assert "第一轮答案正文" in s.selection(), s.selection()
    assert s.apply("任何结果", "replace") is False
    assert s.apply("任何结果", "clipboard") is False
    assert s.text() == "第一轮答案正文", "只读文本永不被改写"
    assert "编造事实" in "".join(s.constraints()["must_avoid"])


def test_chat_answer_wired_in_main_window():
    """主窗装配：surface 进注册表、入口按钮存在、没有答案时入口有明确提示。"""
    from app.ui.main_window import MainWindow
    w = MainWindow(_Ctl())
    try:
        s = w.chat.answer_surface
        assert s is not None and s in w.text_hub.all()
        btn = w.chat.ai_answer_btn
        assert btn.text() == "✨ 加工答案"
        assert btn.sizeHint().width() >= btn.fontMetrics().width(btn.text()), \
            "按钮文字不能被裁半个字（TH-18）"
        menu = w.assist.menu_for(None, w)
        assert menu.actions() and not menu.isEnabled(), "无答案时菜单应给出禁用提示"
        assert s.widget() is None
        assert w.assist.actions_for(s), "动作应来自隐藏的出厂提示词"
        assert [a.id for a in w.assist.actions_for(s)] == [
            "rewrite", "summary", "translate"]
    finally:
        w.assist.detach()


def test_chat_answer_clipboard_adopt():
    """TA-18：只读结果卡按钮为「复制结果」，点后复制 + 记账，但不动答案。"""
    import json
    from PyQt5.QtCore import QPoint, Qt
    from PyQt5.QtWidgets import QApplication
    from app.ui.assist import AssistHost, AssistReview

    s, tr, root = _chat_surface_fixture()
    ta, path = _stats_case()
    plan = ta.plan(s, "rewrite")
    assert plan.mode == MODE_CLIPBOARD and plan.body == "第二轮答案正文"

    review = AssistReview(root)
    review.begin(plan, QPoint(0, 0))
    assert review.apply_btn.text() == "复制结果"
    assert review.copy_btn.isVisible() is False, "只读模式不该摆两个复制按钮"
    review.finish("重写后的答案", {})

    host = AssistHost(root, assistant=ta)
    try:
        host.review = review
        host._plan = plan
        host._accept("重写后的答案")
        assert QApplication.clipboard().text() == "重写后的答案"
        assert s.text() == "第二轮答案正文", "答案不许被写回"
        log = json.loads(path.read_text("utf-8"))
        assert log[-1]["adopted"] is True and log[-1]["mode"] == "clipboard", log[-1]
        assert log[-1]["app"] == "chat" and log[-1]["surface"] == "chat.answer"
        assert "第二轮答案正文" not in path.read_text("utf-8"), "日志不记原文"
    finally:
        host.detach()


def test_chat_answer_dismiss_logged():
    """关闭只读结果卡记一条放弃，且不会重复记账。"""
    import json
    from app.ui.assist import AssistHost

    s, _tr, root = _chat_surface_fixture()
    ta, path = _stats_case()
    plan = ta.plan(s, "summary")
    host = AssistHost(root, assistant=ta)
    try:
        host._plan = plan
        host.review.close_card()
        rows = json.loads(path.read_text("utf-8"))
        assert len(rows) == 1 and rows[0]["adopted"] is False, rows
        host.review.close_card()
        assert len(json.loads(path.read_text("utf-8"))) == 1, "不能重复记放弃"
        assert s.text() == "第二轮答案正文"
    finally:
        host.detach()


def test_chat_answer_palette_and_no_bar():
    """菜单 / 命令面板同源；只读答案选中后绝不弹浮条。"""
    from PyQt5.QtCore import Qt
    from PyQt5.QtGui import QTextCursor
    from app.ui.assist import AssistHost

    s, tr, root = _chat_surface_fixture()
    r = tr.rounds[-1]
    cur = r.answer.textCursor()
    cur.select(QTextCursor.Document)
    r.answer.setTextCursor(cur)
    assert s.widget() is r.answer and s.selection().strip()

    hub = TextHub()
    assert hub.attach(s)
    host = AssistHost(root, hub=hub, assistant=TextAssistant(
        journal_path=config.DATA_DIR / "check_chat_host.json"))
    try:
        acts = host.actions_for(s)
        assert [a.id for a in acts] == ["rewrite", "summary", "translate"]
        menu = host.menu_for(r.answer, root)
        assert [a.data() for a in menu.actions()] == [a.id for a in acts]
        host.palette.show_for(s, [s], acts)
        labels = [host.palette.list.item(i).data(Qt.UserRole + 1)
                  for i in range(host.palette.list.count())]
        assert labels == ["重写答案", "提炼要点", "中英互译"], labels
        host.palette.hide()

        host.bar.show()
        host._maybe_show(r.answer)
        assert not host.bar.isVisible(), "只读答案区不该弹浮条"
        # 同一段选区换成可写 surface，浮条就该出现——证明门只在 readonly 上。
        s.readonly = False
        host._maybe_show(r.answer)
        assert host.bar.isVisible(), "可写文本面仍要能弹浮条"
    finally:
        host.detach()
        hub.detach(s)


# ---------------------------------------------------------------- [30] v4.0 打字即排版（APP-R23）
def _type(w, text):
    """模拟真实击键：让 MediaTextEdit 的 keyPressEvent 钩子参与。"""
    from PyQt5.QtCore import Qt
    from PyQt5.QtGui import QKeyEvent
    for ch in text:
        if ch == " ":
            key, digit = Qt.Key_Space, " "
        elif ch == "\n":
            key, digit = Qt.Key_Return, "\r"
        else:
            key, digit = ord(ch), ch
        w.editor.keyPressEvent(QKeyEvent(QKeyEvent.KeyPress, key, Qt.NoModifier, digit))


def test_md_trigger_conversion():
    """APP-R23：行首 `#`/`-`/`>` 触发符即时转换，Ctrl+Z 一步回到原文。"""
    from PyQt5.QtGui import (QFont, QInputMethodEvent, QTextCursor,
                             QTextFormat)
    from app.ui.md_editor import MarkdownPreviewEditor
    w = MarkdownPreviewEditor()
    w.show()
    app.processEvents()
    try:
        w.set_text("", key="n1")
        _type(w, "# 标题")
        b = w.editor.document().firstBlock()
        assert w.text() == "# 标题" and b.text() == "标题"
        # 真正变成标题样式：后输入的正文继承字号 + 加粗，而不是只改语义属性。
        c = QTextCursor(b)
        c.movePosition(QTextCursor.Right, QTextCursor.KeepAnchor)
        assert c.charFormat().fontWeight() >= QFont.Bold, "标题正文没有加粗"
        assert c.charFormat().fontPointSize() > w.editor.font().pointSizeF(), \
            "标题正文没有放大"
        w.editor.undo()
        assert w.text() == "# ", "转换一步可撤，回到原始字符"

        # 中文输入法整段上屏：没有独立的空格 keyPressEvent，也必须转换且不吞正文。
        w.set_text("", key="n1")
        ev = QInputMethodEvent()
        ev.setCommitString("# 输入法标题")
        w.editor.inputMethodEvent(ev)
        b = w.editor.document().firstBlock()
        assert b.text() == "输入法标题", b.text()
        assert int(b.blockFormat().property(QTextFormat.UserProperty + 1) or 0) == 1
        assert int(b.blockFormat().property(QTextFormat.UserProperty + 2) or 0) == 1
        assert w.text() == "# 输入法标题", w.text()

        w.set_text("", key="n1")
        _type(w, "- 项目")
        assert w.text() == "- 项目"
        b = w.editor.document().firstBlock()
        assert b.text() == "项目" and b.textList() is not None, "无序列表项要有符号"

        w.set_text("", key="n1")
        _type(w, "> 引用")
        assert w.text() == "> 引用" and w.editor.document().firstBlock().text() == "引用"
    finally:
        w.hide()


def test_md_list_keyboard():
    """APP-R23：列表回车续接 / 空项退出 / Tab 升降级。"""
    from PyQt5.QtCore import Qt
    from PyQt5.QtGui import QKeyEvent, QTextCursor
    from app.ui.md_editor import MarkdownPreviewEditor
    w = MarkdownPreviewEditor()
    w.show()
    app.processEvents()
    try:
        w.set_text("- 第一项", key="n1")
        cur = w.editor.textCursor()
        cur.movePosition(QTextCursor.End)
        w.editor.setTextCursor(cur)
        _type(w, "\n第二项")
        assert w.text() == "- 第一项\n- 第二项", w.text()

        # Tab 升降级：当前块缩进 +1 / -1
        bf = w.editor.textCursor().block().blockFormat()
        before = int(bf.property(1048576 + 10) or 0)
        ev = QKeyEvent(QKeyEvent.KeyPress, Qt.Key_Tab, Qt.NoModifier)
        w.editor.keyPressEvent(ev)
        after = int(w.editor.textCursor().block().blockFormat().property(1048576 + 10) or 0)
        assert after == before + 1, (before, after)
        ev = QKeyEvent(QKeyEvent.KeyPress, Qt.Key_Backtab, Qt.NoModifier)
        w.editor.keyPressEvent(ev)
        assert int(w.editor.textCursor().block().blockFormat().property(1048576 + 10) or 0) == before
    finally:
        w.hide()


def test_md_clear_and_setext():
    """APP-R23：「正文」清块格式 / 行内开关 / Setext 读入输出 ATX。"""
    from PyQt5.QtGui import QTextCursor
    from app.ui.md_editor import MarkdownPreviewEditor
    w = MarkdownPreviewEditor()
    w.show()
    app.processEvents()
    try:
        w.set_text("## 二级标题", key="n1")
        cur = w.editor.textCursor()
        cur.setPosition(2)
        w.editor.setTextCursor(cur)
        w._format("para")
        assert w.text() == "二级标题" and w.editor.document().firstBlock().text() == "二级标题"

        w.set_text("加粗原文", key="n1")
        cur = w.editor.textCursor()
        cur.select(QTextCursor.Document)
        w.editor.setTextCursor(cur)
        w._format("bold")
        assert w.text() == "**加粗原文**"
        w._format("bold")
        assert w.text() == "加粗原文", "再次点 B 取消加粗（开关语义）"

        w.set_text("Setext 标题\n===\n\n正文", key="n1")
        assert w.editor.document().firstBlock().text() == "Setext 标题"
        assert w.text() == "# Setext 标题\n\n正文", w.text()
    finally:
        w.hide()


def test_md_nested_and_ai_render():
    """APP-R23：嵌套列表序列化 / 触发插入 / AI 写回 Markdown 即时渲染。"""
    from PyQt5.QtGui import QTextCursor
    from app.ui.md_editor import MarkdownPreviewEditor
    from app.core.text_ai import MODE_REPLACE
    w = MarkdownPreviewEditor()
    w.show()
    app.processEvents()
    try:
        w.set_text("- 父\n  - 子\n    - 孙", key="n1")
        back = w.text()
        assert back == "- 父\n  - 子\n    - 孙", repr(back)

        w.set_text("原文", key="n1")
        s = w.surface()
        s.text()
        assert s.apply("## 新标题\n\n**粗体**", MODE_REPLACE)
        assert w.editor.document().firstBlock().text() == "新标题"
        assert w.text() == "## 新标题\n\n**粗体**"
    finally:
        w.hide()


def main():
    print("组件化平台自检")
    print(f"数据目录：{config.DATA_DIR}")
    print("[1] 内核")
    check("应用发现与排序", test_discovery)
    check("manifest 校验", test_manifest_validation)
    check("坏应用降级", test_discovery_degrades)
    print("[2] 笔记")
    check("持久化与导入导出", test_notes_persist_and_roundtrip)
    check("页面交互与搜索", test_notes_page_flow)
    print("[3] 备忘录")
    check("持久化与 checklist 往返", test_memo_persist_and_roundtrip)
    check("页面交互与筛选", test_memo_page_flow)
    check("编辑后列表行同步", test_row_sync_after_edit)
    check("新增条目在搜索/筛选下可见", test_new_item_visible_under_search)
    print("[4] AI 网关")
    check("网关 parent 容错", test_ai_gateway_parent_tolerance)
    check("无模型降级", test_ai_gateway_no_model)
    check("无模型引导入口", test_assist_no_model_guidance)
    print("[5] 宿主")
    check("导航 / 搜索 / 主题", test_main_window_nav_and_search)
    check("首页有进列表的入口", test_home_history_entry)
    check("托盘与悬浮球应用入口同源", test_quick_entries_have_apps)
    check("图标链与任务栏身份", test_app_icon_assets)
    check("删除会话后留在列表", test_session_delete_stays_in_list)
    check("停止生成的答案不串会话", test_stale_stream_lands_on_its_own_session)
    check("应用反向依赖禁令", test_apps_do_not_depend_on_host)
    check("数据目录隔离", test_data_isolation)
    print("[6] 提示词")
    check("按应用隔离", test_prompt_scope_isolation)
    check("改写与恢复默认", test_prompt_override_restore)
    check("出厂文案升级迁移", test_prompt_legacy_migration)
    check("动作类保护与兜底", test_prompt_action_protected)
    check("落盘位置隔离", test_prompt_file_isolated)
    check("默认模板与删除", test_prompt_default_and_delete)
    check("应用页与内嵌面板", test_apps_page_and_hub)
    print("[7] 应用设置")
    check("声明与默认值", test_settings_schema)
    check("越界/非法/未知键", test_settings_validation)
    check("设置真正生效且互相隔离", test_settings_take_effect)
    check("设置界面按声明渲染", test_settings_ui_renders)
    print("[8] 文字与图标")
    check("文字不被硬切", test_no_clipped_text)
    check("全量扫描无文字超框", test_text_fits_after_layout)
    check("省略可回看", test_elide_label_keeps_full_text)
    check("单行 / 双行输入框", test_search_field_modes)
    check("右键菜单跟随主题且为中文", test_context_menu_matches_theme)
    print("[9] Markdown 表现形式")
    check("六种形式与流程图", test_markdown_forms)
    check("流程图降级与分层", test_flowchart_degrade_and_layers)
    check("图片插入 / 渲染 / 导出", test_image_assets)
    check("图片尺寸上限与看原图", test_image_display_limits)
    print("[10] 复制与菜单")
    check("悬停复制角标与整段复制", test_copy_chips)
    print("[11] AI 文字助手")
    check("取文范围：有选中取选中 / 无选中取整篇", test_text_scope_fallback)
    check("只读文本降级为复制", test_text_readonly_downgrade)
    check("内容要求渲染", test_text_constraints_render)
    check("动作与提示词一一对应", test_text_action_prompts)
    check("采纳日志不记原文", test_text_journal)
    check("surface 注册与归属", test_text_hub)
    check("浮条只在有选中时出现", test_assist_bar_visibility)
    check("正文变动后不写回", test_assist_stale_guard)
    check("替换范围跟随取文范围", test_assist_apply_scope)
    check("菜单与浮条同源", test_assist_menu_same_source)
    check("宿主装配与 surface 注册", test_assist_wired_in_host)
    check("动作声明与提示词一致", test_app_surfaces_match_prompts)
    print("[12] 命令面板")
    check("命令面板列全动作且与菜单同源", test_assist_palette_lists_all_actions)
    check("命令面板搜索与别名", test_assist_palette_search)
    check("无焦点无选区仍可发起整篇动作", test_assist_palette_without_focus_and_selection)
    check("关面板后选区不丢 / Esc 关闭", test_assist_palette_preserves_selection)
    print("[13] 就地建议（TA-15）")
    check("就地建议由应用声明且入口侧过滤", test_ghost_declaration_and_filter)
    check("预览不进正文 / 撤销栈 / 落盘", test_ghost_preview_does_not_touch_document)
    check("四道门：焦点 / 声明 / 行尾 / 防连发", test_ghost_request_gate)
    check("Tab 采纳与 Esc 放弃都记账", test_ghost_accept_and_dismiss)
    check("正文变化后 Tab 拒绝写回", test_ghost_stale_guard)
    check("追加不跳光标且可撤销", test_ghost_append_keeps_cursor_and_undo)
    print("[14] 采纳率统计（TA-16）")
    check("stats 聚合与采纳率分母", test_text_stats_aggregation)
    check("坏日志与脏字段安全回退", test_text_stats_bad_journal)
    check("清空后统计归零且可续写", test_text_stats_clear)
    check("设置页统计卡渲染与不裁字", test_text_stats_card_renders)
    check("清空二次确认与主题换色", test_text_stats_confirm_and_theme)
    print("[15] 用户自建动作（TA-17）")
    check("自建动作声明往返与非法回退", test_custom_action_store_roundtrip)
    check("内核解析与跨应用隔离", test_custom_action_kernel_pool)
    check("执行链、只读降级与日志标签", test_custom_action_plan_and_apply)
    check("菜单与命令面板同源", test_custom_action_menu_and_palette)
    check("表单校验与应用面板入口", test_custom_action_dialog_and_hub)
    check("统计显示用户起的动作名", test_custom_action_stats_label)
    print("[16] 问答答案区只读接入（TA-18）")
    check("答案动作提示词不进模板下拉", test_chat_answer_prompts_hidden)
    check("只读 surface 取文与归属", test_chat_answer_surface_contract)
    check("主窗装配与无答案提示", test_chat_answer_wired_in_main_window)
    check("复制结果按钮与采纳记账", test_chat_answer_clipboard_adopt)
    check("关闭结果卡记放弃", test_chat_answer_dismiss_logged)
    check("菜单与面板同源 / 只读不弹浮条", test_chat_answer_palette_and_no_bar)
    print("[17] 改写动作边界与查错（TA-19）")
    check("无选中重写与润色都取整篇", test_rewrite_no_selection_takes_document)
    check("整篇替换保留撤销栈", test_whole_document_replace_is_undoable)
    check("查错四入口同源 / 只读不含", test_proofread_same_source_all_entries)
    check("三动作提示词正交且不压缩", test_three_rewrite_prompts_distinct)
    check("自建动作与出厂动作取文同源", test_custom_action_scope_same_as_builtin)
    check("范围在提示与结果卡可见", test_fallback_scope_visible_in_ui)
    print("[18] 查错报告（TA-20 / v3.57）")
    check("report 计划拒绝写回正文", test_proofread_report_never_writes_back)
    check("复制清单记账 mode=report", test_proofread_adopt_clipboard_logs_report)
    check("结果卡按钮为复制清单", test_report_review_card_copy_only)
    check("宿主采纳 report 即复制并记账", test_report_host_accept_copies_and_logs)
    check("自建动作可声明 report", test_custom_action_report_mode)
    check("report 枚举三处同源", test_report_mode_contract_everywhere)
    print("[19] 无选中即整篇（TA-21 / v3.58）")
    check("内置目录无段落类动作", test_all_catalog_actions_take_document)
    check("两个应用无选中都取整篇", test_both_apps_take_document_without_selection)
    check("有选中时仍只取选区", test_selection_still_wins)
    check("段落范围改成显式声明", test_paragraph_scope_is_opt_in)
    check("面板文案写明整篇", test_scope_copy_says_whole_document)
    check("fallback_scope 已彻底移除", test_no_fallback_scope_left)
    print("[20] 打包与安装包（PK-1~PK-10 / v3.59~v3.61）")
    check("spec 带图标/版本/资源/动态导入", test_packaging_spec_contract)
    check("安装包脚本按用户装且保留数据", test_installer_script_contract)
    check("版本号三处同源", test_version_single_source)
    check("可执行文件名带 uih 前缀且单源", test_exe_name_is_single_source)
    check("安装包用同一份 exe 名", test_installer_uses_exe_name)

    print("[21] 资源内嵌（TH-27 / v3.60）")
    check("qrc 清单与 rc_assets.py 同步", test_qrc_covers_all_assets)
    check("图标与悬浮球真的渲染出像素", test_brand_icon_renders_pixels)
    check("QSS 图标只指 qrc 里的 PNG", test_qss_icons_are_qrc_png)

    print("[22] 悬浮球显隐（W4-R11/R12 / W5-R8 / v3.62）")
    check("showBall 默认显示且启动按状态显隐", test_ball_visibility_setting)
    check("托盘与球右键菜单同源且文案随状态", test_ball_menus_share_one_construction)
    check("菜单点击只执行文案写的那个动作", test_ball_toggle_from_menus)
    check("隐藏不销毁不丢位置 / 重显重校验位置", test_ball_hide_keeps_position_and_window)
    check("设置页勾选框回填与接线", test_ball_settings_checkbox)

    print("[23] 源码启动的任务栏身份（W5-R9 / PK-9 / v3.63）")
    check("自注册幂等且不接管正式安装版", test_dev_appid_plan_is_safe)
    check("非冻结才注册 / 先登记再声明", test_dev_appid_wiring)

    print("[24] Markdown 预览编辑控件（APP-R15 / NS-15 / MM-12 / TA-22 / v3.64）")
    check("三应用共用控件且出厂默认预览", test_md_editor_default_preview)
    check("按钮 / 双击 / 空态入口都能进编辑", test_md_editor_mode_switch)
    check("预览态文字面仍可见可用", test_md_editor_surface_in_preview)
    check("设置可回到编辑优先 / 新建例外", test_md_editor_settings_and_new)

    print("[25] 仓库结构（IM-1 / v3.65）")
    check("只有一套实现且活跃文档无残留引用", test_repo_single_implementation)

    print("[26] 控件内建 AI 文本面（APP-R16 / TA-23 / v3.66）")
    check("控件自注册 surface / 两应用元数据不串", test_md_ai_self_registers)
    check("预览态点自带的 ✨ AI 能拿到动作菜单", test_md_ai_button_opens_menu)
    check("三种采纳回写刷新预览 / 发信号落盘", test_md_ai_apply_modes)
    check("revision 防误写 / 应用侧无 surface 残留", test_md_ai_revision_and_clean_pages)

    print("[27] Markdown 通用编辑基座（APP-R17~R20 / TA-24~TA-26 / v3.67）")
    check("三视图与源文件 / 文本面不回退", test_md_three_views_and_source)
    check("同屏首击即渲染 / 300ms 防抖", test_md_live_render_debounce)
    check("窄栏改上下分栏 / 主题两处同色", test_md_narrow_orientation_and_theme)
    check("一行绑定四类回调 / 应用零胶水", test_md_one_line_binding_and_clean_apps)
    check("AI 工具栏复用菜单动作不新开链路", test_md_ai_bar_reuses_menu)
    check("无 ctx 时 AI 按钮显式降级", test_md_ai_bar_degrades_without_ctx)
    check("八种格式都一次可撤", test_md_format_tools_are_undoable)
    check("还原到原文且本身可撤销", test_md_revert_and_undo_redo)
    check("同屏设置按应用隔离 / 不被 early return 吞", test_md_live_preview_setting_not_swallowed)
    check("两态采纳都刷新 / 不切态 / 可撤销", test_md_ai_apply_refreshes_both_views)
    check("模板参数注入 / 保留字 / 旧 surface 兼容", test_md_template_variables)
    check("脚手架与设置 schema / SDD 登记", test_md_scaffold_and_settings_schema)

    print("[28] AI 结果直接写回（APP-R21 / TA-27 / v3.68）")
    check("完成即覆盖 / 落盘 / 记账 / 可撤销", test_md_auto_apply_overwrites_and_undoable)
    check("打字与停止都不覆盖 / 卡片留原地", test_md_auto_apply_guards_stale_abort)
    check("报告类与旧 surface 不自动写回", test_md_auto_apply_off_for_report_and_legacy)

    print("[29] 真正所见即所得 / 双向保真（APP-R22 / TA-28 / v4.0）")
    check("主视图富文本无标记 / Markdown 逐字保真", test_md_styled_editing)
    check("工具带写语义属性 / 一次可撤 / 源码可改", test_md_styled_editing_keeps_contracts)

    print("[30] 打字即排版 · Typora 对齐（APP-R23 / v4.0）")
    check("行首触发符即时转换块类型 / 一步撤销", test_md_trigger_conversion)
    check("列表回车续接 / 空项退出 / Tab 升降级", test_md_list_keyboard)
    check("正文清除格式 / 开关语义 / Setext 读入", test_md_clear_and_setext)
    check("嵌套列表序列化 / 图片占位 / AI 写回渲染", test_md_nested_and_ai_render)

    print("[31] 统一输入分流（§20 / v4.1）")
    check("规则与问句启发式（0 网络）", test_dispatch_rules)
    check("分类 JSON 契约与非法回退", test_dispatch_parse_contract)
    check("分类只发一次 / 失败与超时回退", test_dispatch_classifier)
    check("笔记 ingest：正文不改写 / 搜索态可见 / 撤销", test_dispatch_ingest_notes)
    check("备忘 ingest：标题拆分 / 筛选可见 / 撤销", test_dispatch_ingest_memo)
    check("决策日志不含正文与标题", test_dispatch_log_no_body)
    check("快速条回执与撤销回填", test_dispatch_receipt_and_routing)
    check("答案下方一键存（建议条）", test_dispatch_suggestions)
    check("控制器接线：问句零分类 / 笔记落库", test_dispatch_controller_wiring)
    check("低置信 / 无模型 / 强制改判", test_dispatch_policy_fallback)
    check("双入口重叠：旧分类作废且解锁", test_dispatch_pending_isolation)

    failed = [r for r in RESULTS if not r[0]]
    print(f"\n结果：{len(RESULTS) - len(failed)}/{len(RESULTS)} 通过")
    for _, name, err in failed:
        print(f"  ✗ {name}: {err}")
    return 1 if failed else 0


# ---------------------------------------------------------------- [17] v3.56 改写边界与纠错
def test_rewrite_no_selection_takes_document():
    """TA-5 / TA-19 / TA-20 / TA-21：无选中时重写、润色都取整篇，
    查错固定整篇（诊断对象是整份文档，与选区无关）。"""
    ta = TextAssistant(journal_path=config.DATA_DIR / "check_ta_v356_scope.json")
    whole = "第一段讲背景。\n第二段讲方案。\n第三段讲验收。"
    s = _FakeSurface(text=whole, selection="", block="第二段讲方案。")

    p_rw = ta.plan(s, "rewrite")
    assert p_rw.scope_used == SCOPE_DOCUMENT, p_rw.scope_used
    assert p_rw.body == whole, repr(p_rw.body)          # 旧行为只拿到 10 字的一行
    p_pf = ta.plan(s, "proofread")
    assert p_pf.scope_used == SCOPE_DOCUMENT and p_pf.body == whole
    assert p_pf.mode == MODE_REPORT, p_pf.mode          # TA-20：诊断型，不写回
    p_po = ta.plan(s, "polish")
    assert p_po.scope_used == SCOPE_DOCUMENT and p_po.body == whole, \
        "润色无选中同样取整篇，否则「润色整篇」会变成「润色一行」"

    # 有选中时重写仍优先选区，绝不因为兜底而整篇替换；
    # 查错哪怕有选中也取整篇——它读的是整份文档，不是选区。
    s2 = _FakeSurface(text="全文", selection="选中一句", block="光标段落")
    assert ta.plan(s2, "rewrite").scope_used == SCOPE_SELECTION
    assert ta.plan(s2, "proofread").scope_used == SCOPE_DOCUMENT
    # 兜底只在全文非空时生效，空文档仍按 EmptyInput 拒绝
    s3 = _FakeSurface(text="", selection="", block="")
    try:
        ta.plan(s3, "rewrite")
    except EmptyInput:
        pass
    else:
        raise AssertionError("空文档不该发起重写请求")


def test_whole_document_replace_is_undoable():
    """TA-12 / TA-19：整篇替换走 QTextCursor，保留撤销栈。"""
    from app.apps.notes.page import NotesPage
    ctx = make_ctx("notes")
    page = NotesPage(ctx)
    page.new_note()
    ed = page.editor
    whole = "第一段讲背景。\n第二段讲方案。\n第三段讲验收。"
    ed.setPlainText(whole)
    page._flush()
    ta = TextAssistant(journal_path=config.DATA_DIR / "check_ta_v356_undo.json")
    plan = ta.plan(page._surface, "rewrite")
    assert plan.scope_used == SCOPE_DOCUMENT, plan.scope_used
    newer = "重写后的第一段。\n重写后的第二段。\n重写后的第三段。"
    res = ta.adopt(plan, newer)
    assert res["ok"] is True, res
    assert ed.toPlainText() == newer, ed.toPlainText()
    assert ed.document().isUndoAvailable(), "setPlainText 会清空撤销栈，整篇采纳必须可撤回"
    ed.undo()
    assert ed.toPlainText() == whole, "Ctrl+Z 应能撤回整篇重写"


def test_proofread_same_source_all_entries():
    """TA-13 / TA-17 / TA-20：查错在四个入口同源，只读答案区不提供。"""
    from PyQt5.QtCore import Qt
    from app.apps.notes.page import NotesPage
    from app.apps.memo.page import MemoPage
    from app.ui.assist import AssistHost, build_menu
    from app.ui.chat_surface import ChatAnswerSurface

    pf = CATALOG["proofread"]
    assert pf.scope == SCOPE_DOCUMENT and pf.mode == MODE_REPORT, (pf.scope, pf.mode)
    assert pf.scope == SCOPE_DOCUMENT, "查错固定整篇，不看有没有选中"
    assert pf.label == "查错", pf.label
    for cls, aid in ((NotesPage, "notes"), (MemoPage, "memo")):
        ctx = make_ctx(aid)
        page = cls(ctx)
        page.show()
        app.processEvents()
        host = AssistHost(page, hub=ctx.text_ai, toast=ctx.toast)
        try:
            acts = host.actions_for(page._surface)
            assert "proofread" in [a.id for a in acts], aid
            menu = build_menu(page._surface, acts, parent=page)
            assert "proofread" in [a.data() for a in menu.actions()], aid
            host.open_palette()
            p = host.palette
            ids = [p.list.item(i).data(Qt.UserRole) for i in range(p.list.count())]
            assert "proofread" in ids, (aid, ids)
            assert "整篇" in p._sub_of(CATALOG["rewrite"]), "面板副行要显示无选中时的范围"
            assert "整篇" in p._sub_of(pf) and "不改正文" in p._sub_of(pf), p._sub_of(pf)
            p.search.setText("拼写")
            visible = [p.list.item(i).data(Qt.UserRole) for i in range(p.list.count())
                       if not p.list.item(i).isHidden()]
            assert visible == ["proofread"], (aid, visible)
        finally:
            host.detach()
    assert "proofread" not in [a.id for a in ChatAnswerSurface.actions], \
        "只读答案区由模型生成，不给它加查错"


def test_three_rewrite_prompts_distinct():
    """TA-19 / TA-20：润色 / 重写是正交的改写维度且都不压缩正文，
    查错是诊断动作——只输出错误清单、不改写原文。"""
    from app.apps.notes import prompts as np
    from app.apps.memo import prompts as mp
    d = {p["id"]: p for p in np.DEFAULTS}
    assert {"proofread", "polish", "rewrite"} <= set(d)
    pf = d["proofread"]["system_prompt"]
    assert "拼写" in pf and "语义" in pf, "清单要覆盖拼写与语义两类错误"
    assert "不改写原文" in pf and "未发现错误" in pf, pf
    assert "修改后的全文" in pf, "必须明令禁止输出修改后全文"
    assert "校对后的正文" not in pf, "v3.56 的「改正并替换」语义必须清干净"
    assert "不改句子顺序" in d["polish"]["system_prompt"]
    assert "重排段落" in d["rewrite"]["system_prompt"]
    assert "查错不改正文" in d["polish"]["system_prompt"], "边界句要指向查错的新语义"
    for pid in ("polish", "rewrite"):                    # 查错不改正文，谈不上压缩
        assert "{{input}}" in d[pid]["user_template"], pid
        assert "一句 / 一行" in d[pid]["system_prompt"], (pid, "必须禁止压缩成一行")
    m = {p["id"]: p for p in mp.DEFAULTS}
    assert "proofread" in m and "不改写任何条目" in m["proofread"]["system_prompt"]
    assert "未发现错误" in m["proofread"]["system_prompt"]
    assert "不把" in m["polish"]["system_prompt"] and "不把" in m["rewrite"]["system_prompt"]
    # v3.58：不再用 fallback_scope 区分动作，取文统一按 TA-21
    assert not hasattr(CATALOG["rewrite"], "fallback_scope")
    for aid in ("polish", "rewrite", "translate"):
        assert CATALOG[aid].scope == SCOPE_SELECTION, aid


def test_custom_action_scope_same_as_builtin():
    """TA-17 / TA-21：自建动作与出厂动作同源——无选中都取整篇。

    v3.58 之前自建动作被限制成「无选中只改一段」，结果用户自己写的动作
    也会踩「只应答一行」，而且这种差异在界面上完全看不出来。
    """
    from app.core.text_ai import parse_custom_actions, resolve_body
    items = [{"id": "custom_check", "kind": "action", "name": "自建校对",
              "action_scope": "selection", "action_mode": "replace", "isBuiltin": False}]
    acts = parse_custom_actions(items)
    assert len(acts) == 1, acts
    s = _FakeSurface(text="整篇正文", selection="", block="光标段落")
    body, used = resolve_body(s, acts[0].scope)
    assert body == "整篇正文" and used == SCOPE_DOCUMENT, (body, used)
    # 显式声明 paragraph 的动作才只看一段
    body2, used2 = resolve_body(s, "paragraph")
    assert body2 == "光标段落" and used2 == SCOPE_PARAGRAPH, (body2, used2)


def test_fallback_scope_visible_in_ui():
    """TA-20 / TA-21：范围要在 tooltip 与结果卡标题里写明。

    选区类动作必须同时写出「选中时改选中、没选中改整篇」两档——
    只写「选中文本」会让用户以为没选中时点了没反应。
    """
    from PyQt5.QtCore import QPoint
    from PyQt5.QtWidgets import QWidget
    from app.ui.assist import AssistReview, action_tip
    for aid in ("polish", "rewrite", "translate"):
        tip = action_tip(CATALOG[aid])
        assert "选中" in tip and "整篇" in tip, (aid, tip)
    assert "整篇" in action_tip(CATALOG["proofread"])
    assert "不改正文" in action_tip(CATALOG["proofread"])
    s = _FakeSurface(text="第一段\n第二段", selection="", block="第二段")
    ta = TextAssistant(journal_path=config.DATA_DIR / "check_ta_v356_card.json")
    plan = ta.plan(s, "polish")
    root = QWidget()
    root.setFixedSize(760, 520)
    review = AssistReview(root)
    review.begin(plan, QPoint(380, 180))
    # ElideLabel 在布局前会按当前宽度先省略一次，全文用公开的 full_text() 读
    # 润色现在无选中也取整篇，标题必须如实写出来（TA-21）
    assert "整篇" in review.title.full_text(), review.title.full_text()
    assert review.apply_btn.isEnabled() is False, "预览生成前不能采纳"


# ---------------------------------------------------------------- [18] v3.57 查错报告
def test_proofread_report_never_writes_back():
    """TA-20：report 计划哪怕 surface 可写、apply 可用，adopt 也拒绝写回。"""
    from app.apps.notes.page import NotesPage
    ctx = make_ctx("notes")
    page = NotesPage(ctx)
    page.new_note()
    ed = page.editor
    whole = "第一段按装服务器。\n第二段说下周三上线。\n第三段又说周四上线。"
    ed.setPlainText(whole)
    page._flush()
    ta = TextAssistant(journal_path=config.DATA_DIR / "check_ta_v357_adopt.json")
    plan = ta.plan(page._surface, "proofread")
    assert plan.mode == MODE_REPORT and plan.scope_used == SCOPE_DOCUMENT, \
        (plan.mode, plan.scope_used)
    res = ta.adopt(plan, "1. **[拼写]** 第 1 段「按装」→ 建议：「安装」")
    assert res["ok"] is False and "报告" in res["error"], res
    assert ed.toPlainText() == whole, "查错的清单绝不能写进正文"


def test_proofread_adopt_clipboard_logs_report():
    """TA-20：点「复制清单」= 采纳，日志记 mode=report、adopted=true、scope=document。"""
    ta = TextAssistant(journal_path=config.DATA_DIR / "check_ta_v357_log.json")
    s = _FakeSurface(text="有错别的文本。")
    plan = ta.plan(s, "proofread")
    res = ta.adopt_clipboard(plan, "1. **[拼写]**「错别」→ 建议：「错的」")
    assert res["ok"] is True and res["mode"] == MODE_REPORT, res
    log = ta.read_journal()
    assert log and log[-1]["action"] == "proofread", log[-1]
    assert log[-1]["mode"] == "report" and log[-1]["adopted"] is True
    assert log[-1]["scope"] == "document", log[-1]


def test_report_review_card_copy_only():
    """TA-20：查错的结果卡主按钮是「复制清单」，副「复制」隐藏，标题标明整篇。"""
    from PyQt5.QtCore import QPoint
    from PyQt5.QtWidgets import QWidget
    from app.ui.assist import AssistReview
    ta = TextAssistant(journal_path=config.DATA_DIR / "check_ta_v357_card.json")
    s = _FakeSurface(text="第一段\n第二段")
    plan = ta.plan(s, "proofread")
    root = QWidget()
    root.setFixedSize(760, 520)
    review = AssistReview(root)
    review.begin(plan, QPoint(380, 180))
    assert review.title.full_text().startswith("查错 · 整篇"), review.title.full_text()
    assert review.apply_btn.text() == "复制清单", review.apply_btn.text()
    assert review.copy_btn.isVisibleTo(review) is False, "报告卡不该再摆第二个复制按钮"
    assert review.apply_btn.isEnabled() is False, "预览生成前不能采纳"
    review.close_card()


def test_report_host_accept_copies_and_logs():
    """TA-20：宿主采纳 report 计划 = 复制到剪贴板 + adopt_clipboard 记账。"""
    from app.apps.notes.page import NotesPage
    from app.ui.assist import AssistHost
    ctx = make_ctx("notes")
    page = NotesPage(ctx)
    page.new_note()
    page.editor.setPlainText("第一段按装服务器。\n第二段说下周三上线。")
    page._flush()
    page.show()
    app.processEvents()
    ta = TextAssistant(journal_path=config.DATA_DIR / "check_ta_v357_host.json")
    host = AssistHost(page, hub=ctx.text_ai, assistant=ta, toast=lambda *a, **k: None)
    try:
        plan = ta.plan(page._surface, "proofread")
        host._plan = plan
        host._accept("1. **[拼写]** 第 1 段「按装」→ 建议：「安装」")
        from PyQt5.QtWidgets import QApplication as _QApp
        assert _QApp.clipboard().text().startswith("1. **[拼写]**"), _QApp.clipboard().text()
        log = ta.read_journal()
        assert log[-1]["mode"] == "report" and log[-1]["adopted"] is True, log[-1]
        assert host.review.isVisible() is False, "采纳后结果卡应收起"
    finally:
        host.detach()


def test_custom_action_report_mode():
    """TA-17 / TA-20 / DT-14：自建动作可声明 report，同样走「只复制不写回」链路。"""
    st = _custom_store()
    st.save(_custom_item(scope="document", mode="report"))
    ta = TextAssistant(journal_path=config.DATA_DIR / "check_ta_v357_custom.json")
    s = _FakeSurface(text="待审查的全文", selection="选中", block="段落")
    s.app_id = CUSTOM_APP
    p = ta.plan(s, "custom_table")
    assert p.mode == MODE_REPORT, p.mode
    r = ta.adopt(p, "审查发现：……")
    assert r["ok"] is False and "报告" in r["error"], r
    assert s.applied == [], "report 自建动作也不得写回正文"


def test_report_mode_contract_everywhere():
    """TA-20 / DT-14：report 枚举在内核、自建动作表单与 PRD 三处同源。"""
    from app.core.prompts import ACTION_MODES
    from app.core.text_ai import is_readonly_result
    from app.ui.prompt_dialog import CustomActionDialog
    assert "report" in ACTION_MODES and "report" in dict(CustomActionDialog.MODES)
    assert dict(CustomActionDialog.MODES)["report"] == "输出审查报告，只复制不写回"
    assert is_readonly_result(MODE_REPORT) and is_readonly_result(MODE_CLIPBOARD)
    assert not is_readonly_result("replace") and not is_readonly_result("append")
    prd = (Path(__file__).resolve().parents[3] / "docs" / "PRD-uTopilot.md").read_text("utf-8")
    assert "| `proofread` | 查错 | document | report |" in prd, "PRD §19.4 动作表必须与实现一致"
    assert "action_mode` ∈ `replace/insert/append/clipboard/report`" in prd, "DT-14 枚举要含 report"


# ---------------------------------------------------------------- [19] v3.58 无选中即整篇
def test_all_catalog_actions_take_document():
    """TA-21：内置目录里没有任何动作会在无选中时退到段落。"""
    ta = TextAssistant(journal_path=config.DATA_DIR / "check_ta_v358_catalog.json")
    whole = "第一段讲背景。\n第二段讲方案。\n第三段讲验收。"
    s = _FakeSurface(text=whole, selection="", block="第二段讲方案。")
    for act in CATALOG.values():
        if act.scope != SCOPE_SELECTION:
            continue
        p = ta.plan(s, act.id)
        assert p.scope_used == SCOPE_DOCUMENT, (act.id, p.scope_used)
        assert p.body == whole, (act.id, p.body)
    assert not [a for a in CATALOG.values() if a.scope == SCOPE_PARAGRAPH], \
        "没有任何出厂动作该声明 paragraph：段落范围要用户选中才算数"


def test_both_apps_take_document_without_selection():
    """TA-21：笔记与备忘录的所有动作，无选中时都取整篇（真实页面验证）。"""
    from app.apps.memo.page import MemoPage
    from app.apps.notes.page import NotesPage
    whole = "第一条：整理目录。\n第二条：统一命名。\n第三条：做备份。"
    ta = TextAssistant(journal_path=config.DATA_DIR / "check_ta_v358_pages.json")
    for app_id, Cls in (("notes", NotesPage), ("memo", MemoPage)):
        ctx = make_ctx(app_id)
        page = Cls(ctx)
        if hasattr(page, "new_note"):
            page.new_note()
        else:
            page._cur_id = "check-v358"
        page.editor.setPlainText(whole)
        cur = page.editor.textCursor()
        cur.movePosition(cur.Start)
        cur.movePosition(cur.NextBlock)      # 光标停在第二段，但一个字符都没选
        page.editor.setTextCursor(cur)
        for act in page._surface.actions:
            p = ta.plan(page._surface, act.id)
            assert p.scope_used == SCOPE_DOCUMENT, (app_id, act.id, p.scope_used)
            assert p.body == whole, (app_id, act.id, p.body)


def test_selection_still_wins():
    """TA-5：有选中时只取选中——document 类动作除外（它本来就整篇）。"""
    ta = TextAssistant(journal_path=config.DATA_DIR / "check_ta_v358_sel.json")
    whole = "第一段。\n第二段。\n第三段。"
    s = _FakeSurface(text=whole, selection="第二段。", block="第二段。")
    for act in CATALOG.values():
        p = ta.plan(s, act.id)
        if act.scope == SCOPE_DOCUMENT:
            assert p.scope_used == SCOPE_DOCUMENT, act.id
        else:
            assert p.scope_used == SCOPE_SELECTION, (act.id, p.scope_used)
            assert p.body == "第二段。", (act.id, p.body)


def test_paragraph_scope_is_opt_in():
    """TA-21：`scope=paragraph` 保留但必须显式声明，且只认光标段落。"""
    from app.core.text_ai import TextAction, resolve_body
    act = TextAction("custom_para", "只改本段", scope=SCOPE_PARAGRAPH, mode="replace")
    body, used = resolve_body(_FakeSurface(text="全文", selection="", block="光标段落"),
                              act.scope)
    assert body == "光标段落" and used == SCOPE_PARAGRAPH, (body, used)
    # 段落为空时退回选区，不偷偷扩成整篇
    body2, used2 = resolve_body(_FakeSurface(text="全文", selection="选中", block=""),
                               act.scope)
    assert body2 == "选中" and used2 == SCOPE_SELECTION


def test_scope_copy_says_whole_document():
    """TA-21：面板状态条与副行都要写明「未选中则整篇」，不能让用户以为只改一行。"""
    from PyQt5.QtCore import Qt
    from app.apps.notes.page import NotesPage
    from app.ui.assist import AssistHost
    ctx = make_ctx("notes")
    page = NotesPage(ctx)
    page.new_note()
    page.editor.setPlainText("第一段。\n第二段。")
    page.show()
    app.processEvents()
    host = AssistHost(page, hub=ctx.text_ai, toast=ctx.toast)
    try:
        host.open_palette()
        p = host.palette
        assert "整篇" in p.status.text(), p.status.text()
        for aid in ("polish", "rewrite", "translate"):
            assert "整篇" in p._sub_of(CATALOG[aid]), (aid, p._sub_of(CATALOG[aid]))
    finally:
        host.detach()


def test_no_fallback_scope_left():
    """TA-21：`fallback_scope` 这个「有的动作有兜底、有的没有」的概念已彻底移除。"""
    root = Path(__file__).resolve().parents[1] / "app"
    hits = []
    for py in root.rglob("*.py"):
        if "fallback_scope" in py.read_text("utf-8", errors="ignore"):
            hits.append(py.name)
    assert not hits, f"仍残留 fallback_scope：{hits}"


# ---------------------------------------------------------------- [20] v3.59 打包与安装
def _pkg_dir() -> Path:
    """impl/python-qt/packaging（自检文件在 impl/python-qt/tests/ 下）。"""
    return Path(__file__).resolve().parents[1] / "packaging"


def test_packaging_spec_contract():
    """PK-2 / PK-3 / PK-7：spec 少一样东西，产物就是错的（而且大多不报错）。

    这几条都是「漏了不崩、只表现为图标空了 / 应用没了」的静默失败，
    所以必须静态钉住，不能靠「装一遍看看」。
    """
    spec = (_pkg_dir() / "uTopilot.spec").read_text(encoding="utf-8")
    assert "icon=ICON" in spec, "exe 图标必须来自 app/assets/uTopilot.ico（PK-2）"
    assert "version=VERSION_FILE" in spec, "exe 版本资源缺失，属性页会是空白（PK-3）"
    assert '"app/assets"' in spec, "漏带 assets → 运行期图标变透明（PK-7）"
    assert 'app/apps/{manifest.parent.name}' in spec, "漏带 manifest → 应用整块消失（PK-7）"
    assert 'collect_submodules("app")' in spec, "动态导入的应用模块必须显式收集（PK-7）"
    assert "console=False" in spec, "窗口程序不能带控制台黑框（PK-1）"
    # 图标文件本身要在，且是真 ico（PNG 会被 make_ico 生成，纯手画的 ico 常缺 alpha）
    ico = Path(__file__).resolve().parents[1] / "app" / "assets" / "uTopilot.ico"
    assert ico.exists() and ico.stat().st_size > 10_000, "uTopilot.ico 缺失或过小"


def test_installer_script_contract():
    """PK-4 / PK-5 / PK-6：安装包的关键承诺都写在 iss 里，改坏了要能被发现。"""
    iss = (_pkg_dir() / "uTopilot.iss").read_text(encoding="utf-8")
    assert "PrivilegesRequired=lowest" in iss, "按用户安装、不弹 UAC（PK-4）"
    assert r"{localappdata}\Programs" in iss, "默认装到用户目录（PK-4）"
    assert "SetupIconFile=" in iss and "UninstallDisplayIcon=" in iss, "安装向导与卸载项都要有图标（PK-2）"
    assert "CloseApplications=yes" in iss, "运行中安装要提示关闭，不能静默失败（PK-6）"
    # 卸载保留数据：必须只在用户明确选择后才 DelTree 数据目录（PK-5）
    assert "MB_DEFBUTTON2" in iss, "删数据的询问必须默认「否」"
    assert "uih.topilot" in iss and "DelTree" in iss
    assert "Files: {app}" not in iss and "uih.topilot" not in iss.split("[Files]")[1].split("[Icons]")[0],         "安装步骤不得把数据目录写进 [Files]（程序与数据必须分离）"
    lang = _pkg_dir() / "languages" / "ChineseSimplified.isl"
    assert lang.exists(), "官方 Inno Setup 不带简体中文，语言文件必须随仓库"
    # 任务栏认「这是谁」靠 AppUserModelID：只调 API 不注册，按钮就没名没图标
    assert f'#define AppUserModelId "{config.APP_ID}"' in iss, \
        f"iss 里的 AppUserModelId 必须与 config.APP_ID（{config.APP_ID}）一致"
    assert 'Subkey: "Software\\Classes\\AppUserModelId\\{#AppUserModelId}"' in iss, \
        "必须在注册表登记 AppUserModelId，否则任务栏按钮是空白/黑块"
    assert '"DisplayName"' in iss and '"IconUri"' in iss, "AppUserModelId 要有显示名与图标"
    assert 'AppUserModelID: "{#AppUserModelId}"' in iss, "快捷方式要带 AppUserModelID 才能正确归组"


def test_version_single_source():
    """PK-3：exe 版本、安装包文件名、界面左下角都来自 config.VERSION，不许第二份。"""
    import re as _re
    root = Path(__file__).resolve().parents[1]
    ver = config.VERSION
    assert _re.fullmatch(r"\d+\.\d+\.\d+", ver), ver
    info = (root / "packaging" / "version_info.txt").read_text(encoding="utf-8")
    assert f"FileVersion', u'{ver}'" in info, "version_info.txt 与 config.VERSION 不一致，重跑 build_exe.py"
    assert f"ProductVersion', u'{ver}'" in info
    iss = (root / "packaging" / "uTopilot.iss").read_text(encoding="utf-8")
    assert "#define AppVersion \"0.0.0\"" in iss, "iss 里只能有占位默认值，真版本由 /DAppVersion 传入"
    build = (root / "tools" / "build_exe.py").read_text(encoding="utf-8")
    assert '/DAppVersion={ver}' in build, "构建脚本必须把版本传给 Inno Setup"


# ---------------------------------------------------------------- [22] v3.61 可执行文件名（PK-10）
def test_exe_name_is_single_source():
    """PK-10：可执行文件名必须以 `uih` 开头，且只有 `config.APP_NAME` 一个真源。

    这条挡的是「改了一处忘另一处」：spec 里写 `name="uTopilot"` 时产物叫
    `uTopilot.exe`、iss 里 `AppExe` 却写着 `uih.topilot.exe`，安装包找不到主程序
    只会在**装到一半**报错，或者更糟——装完了但快捷方式指向不存在的文件。
    """
    assert config.APP_NAME.startswith("uih"), \
        f"可执行文件主名必须以 uih 开头：{config.APP_NAME}"
    assert config.APP_EXE == f"{config.APP_NAME}.exe", "APP_EXE 必须由 APP_NAME 派生"
    root = Path(__file__).resolve().parents[1]
    spec = (root / "packaging" / "uTopilot.spec").read_text(encoding="utf-8")
    # EXE 与 COLLECT 两处都得用 APP_NAME，少一处就会一半产物叫旧名
    assert spec.count("name=APP_NAME") == 2, \
        "spec 的 EXE 与 COLLECT 必须都用 config.APP_NAME 作产物名"
    assert 'name="uTopilot"' not in spec, "spec 里不许再硬编码产物名"
    assert "from app.config import APP_NAME" in spec, "spec 必须从 config 取名字"
    build = (root / "tools" / "build_exe.py").read_text(encoding="utf-8")
    assert '_config_str("APP_NAME")' in build, "构建脚本必须从 config 读 APP_NAME"
    assert 'EXE_DIR = ROOT / "dist" / APP_NAME' in build, "dist 目录名要跟着 APP_NAME"
    # 代码里不该再有旧的 exe 名（ico 名是 uTopilot.ico，不在此列）
    stale = []
    for pat in ("*.py", "*.spec", "*.iss"):
        for f in list(root.glob(pat)) + list((root / "packaging").glob(pat)) + list((root / "tools").glob(pat)):
            if f.name == "rc_assets.py":
                continue
            if "uTopilot.exe" in f.read_text(encoding="utf-8", errors="replace"):
                stale.append(str(f.relative_to(root)))
    assert not stale, f"这些文件里还写着旧的可执行文件名 uTopilot.exe：{stale}"


def test_installer_uses_exe_name():
    """PK-10：安装包的目录名 / 主程序名 / 安装包文件名都走 `{#AppDirName}`。

    显示名是另一回事：开始菜单、卸载列表、属性页的 `ProductName` 仍是 `uTopilot`，
    改名只发生在文件名层面 —— 用户不该因为改名而找不到自己的程序。
    """
    root = Path(__file__).resolve().parents[1]
    iss = (root / "packaging" / "uTopilot.iss").read_text(encoding="utf-8")
    assert f'#define AppDirName "{config.APP_NAME}"' in iss, \
        f"iss 的 AppDirName 默认值必须与 config.APP_NAME（{config.APP_NAME}）一致"
    assert f'#define AppExe "{config.APP_EXE}"' in iss, \
        f"iss 的 AppExe 默认值必须与 config.APP_EXE（{config.APP_EXE}）一致"
    assert "DefaultDirName={localappdata}\\Programs\\{#AppDirName}" in iss, \
        "安装目录要跟 exe 同名（PK-10），不能一个叫 uih.topilot 一个叫 uTopilot"
    assert "OutputBaseFilename={#AppDirName}-{#AppVersion}-setup" in iss, \
        "安装包文件名也要带 uih 前缀"
    assert 'Source: "..\\dist\\{#AppDirName}\\*"' in iss, \
        "[Files] 必须从 dist/{#AppDirName} 取文件，否则打包机换了目录名就装不进东西"
    # 显示名保持产品名（改名不该改到用户看得见的地方）
    assert f'#define AppName "{config.APP_TITLE}"' in iss, "开始菜单等显示名仍是产品名"
    assert config.APP_TITLE == "uTopilot"


# ---------------------------------------------------------------- [21] v3.60 资源内嵌（TH-27）
def test_qrc_covers_all_assets():
    """qrc 里列的每个文件，都必须真的编进 `app/rc_assets.py`。

    挡的是「加了图标 / 改了 logo，忘了跑 tools/build_rc.py」：这种时候开发环境
    还看得见（`brand.renderer()` 会退回读磁盘文件），只有打包后才全空 ——
    装完才发现的那种失败，靠眼睛是发现不了的。
    """
    import re
    from PyQt5.QtCore import QFile
    import app.rc_assets  # noqa: F401  触发 qInitResources()
    root = Path(__file__).resolve().parents[1]
    qrc = (root / "app" / "assets" / "assets.qrc").read_text(encoding="utf-8")
    files = re.findall(r"<file>([^<]+)</file>", qrc)
    assert files, "assets.qrc 里一个文件都没有"
    missing = [f for f in files if not QFile(f":/assets/{f}").exists()]
    assert not missing, f"这些文件没编进 rc_assets.py（跑 tools/build_rc.py）：{missing}"
    gone = [f for f in files if not (root / "app" / "assets" / f).exists()]
    assert not gone, f"assets.qrc 引用了不存在的文件：{gone}"


def test_brand_icon_renders_pixels():
    """图标「非空」不等于「看得见」：全透明的图标在任务栏上就是一块空白。

    这条同时钉住取图走的是 qrc —— 打包后磁盘上的 `.svg` 是密文（本机透明加密
    系统按写入进程加密），只有 qrc 那条路通。
    """
    from app import brand
    ic = brand.icon()
    assert not ic.isNull(), "brand.icon() 返回空图标"
    assert sorted(s.width() for s in ic.availableSizes()) == sorted(brand.ICON_SIZES), \
        f"图标尺寸集不对：{ic.availableSizes()}"
    assert not brand._blank(ic.pixmap(32, 32)), \
        "32px 图标全透明 —— 任务栏会显示成白块/黑块"
    assert not brand._blank(brand.ball_pixmap(60)), \
        "悬浮球 60px 贴图全透明 —— 球会整颗消失"
    assert not brand._blank(brand.pixmap(24, outline=True)), "深色界面用的线稿版全透明"


def test_qss_icons_are_qrc_png():
    """QSS 的 `url()` 只允许指 `:/assets/qss/*.png`。

    两个坑都踩过，规则必须写死在自检里：
    - 指磁盘 `.svg`：打包后是密文，下拉箭头与勾选中对勾**静默消失**；
    - 指 qrc 里的 `.svg`：PyQt5 的 qsvg 插件在 resource engine 上**硬崩**
      （`QPixmap(":/assets/x.svg")` 直接退出，退出码 127，没有 traceback）。
    PNG 走 QtGui 内建解码，两端都安全。
    """
    import re
    from PyQt5.QtCore import QFile
    from app import theme
    urls = []
    for th in ("light", "dark"):
        qss = theme.stylesheet(th)
        assert "$" not in qss, f"{th} 主题里还有没替换掉的占位符"
        urls += re.findall(r'url\("([^"]+)"\)', qss)
    assert urls, "QSS 里一个图标都没有"
    bad = [u for u in urls if not (u.startswith(":/assets/qss/") and u.endswith(".png"))]
    assert not bad, f"QSS 图标必须指 :/assets/qss/*.png：{bad}"
    for u in sorted(set(urls)):
        assert QFile(u).exists(), f"QSS 引用了不存在的资源：{u}"


# ---------------------------------------------------------------- [22] v3.62 悬浮球显隐（W4-R11/R12 / W5-R8）
class _TrayStub:
    """托盘最小替身：只记菜单与气泡，不碰系统托盘（离屏环境没有托盘）。"""

    def __init__(self):
        self.menu = None
        self.messages = []

    def setContextMenu(self, m):
        self.menu = m

    def isVisible(self):
        return True

    def showMessage(self, *args):
        self.messages.append(args)


class _SettingsPageStub(QWidget):
    """设置页最小替身：只关心显隐状态有没有被同步过来。

    继承 QWidget 是为了和真实主窗口一样，能当托盘菜单的 parent（QMenu 只收
    QWidget，不收 QObject）——测试路径与运行路径必须走同一条所有权链。
    """

    def __init__(self):
        super().__init__()
        self.synced = 0
        self.toasts = []

    def sync_ball_setting(self):
        self.synced += 1

    def isVisible(self):
        return True

    def toast(self, *args):
        self.toasts.append(args)


def _ball_ctl():
    """只装配显隐链路，不跑 Controller._boot()（那会一次开出五个窗口）。"""
    from types import SimpleNamespace
    from main import Controller
    from app.ui.float_ball import FloatBall

    ctl = SimpleNamespace()
    ctl.ball = FloatBall(ctl)
    ctl.ball.show()
    ctl.tray = _TrayStub()
    ctl.main_win = _SettingsPageStub()
    ctl.app_menu = lambda parent=None: None
    ctl.ball_visible = lambda: Controller.ball_visible(ctl)
    ctl.set_ball_visible = lambda on, notify=True: Controller.set_ball_visible(ctl, on, notify)
    ctl.quick_menu = lambda parent=None: Controller.quick_menu(ctl, parent)
    ctl.refresh_tray_menu = lambda: Controller.refresh_tray_menu(ctl)
    ctl.show_quick = lambda *a, **k: None
    ctl.capture_and_quick = lambda *a, **k: None
    ctl.show_main = lambda *a, **k: None
    ctl.quit = lambda *a, **k: None
    return ctl


def test_ball_visibility_setting():
    """`showBall` 是唯一状态真源：默认显示、落盘生效、启动按它决定显隐。

    最后两条是源码断言——挡的是「设置页做得挺好，但 _boot 里还是无条件
    ball.show()」：这种错在开发环境里要改一次 settings.json 才看得出来。
    """
    from app import store
    from main import Controller

    assert config.SETTINGS_DEFAULTS.get("showBall") is True, "出厂必须显示悬浮球"
    try:
        store.save_settings({"showBall": False})
        assert Controller.ball_visible(None) is False
        store.save_settings({"showBall": True})
        assert Controller.ball_visible(None) is True
    finally:
        store.save_settings({"showBall": True})
    src = (ROOT / "main.py").read_text(encoding="utf-8")
    assert "self.ball.setVisible(self.ball_visible())" in src, "启动必须读持久状态"
    assert "self.ball.show()" not in src, "不该再留一个无条件的 show()"
    assert "sync_ball_setting" in src, "切换显隐必须同步已打开的设置页"


def test_ball_menus_share_one_construction():
    """托盘与球右键是同一份构造；状态一变，托盘菜单必须立刻重建。

    显隐文案随状态变，正是「两处各写一遍」最容易分叉的地方：球已经没了，
    托盘还写着「隐藏悬浮球」，用户就会再点一次、什么也没发生。
    """
    from app import store
    from main import BALL_HIDE_TEXT, BALL_SHOW_TEXT, Controller

    ctl = _ball_ctl()
    try:
        # 菜单必须留住 Python 引用：QMenu(parent=None) 的 wrapper 一被 GC，
        # C++ 对象会连同它的 QAction 一起删掉，再遍历 actions() 就抛 RuntimeError。
        tray_menu = Controller.quick_menu(ctl, None)
        ball_menu = ctl.ball._context_menu()
        tray = [a.text() for a in tray_menu.actions()]
        ball = [a.text() for a in ball_menu.actions()]
        assert tray == ball, (tray, ball)
        assert BALL_HIDE_TEXT in tray and BALL_SHOW_TEXT not in tray
        assert "⏻ 退出 uTopilot" in tray, "退出项不能在这轮收编里丢掉"

        ctl.set_ball_visible(False, notify=False)
        assert ctl.ball.isVisible() is False
        assert ctl.main_win.synced >= 1, "状态变了，已打开的设置页必须同步"
        tray_menu2 = Controller.quick_menu(ctl, None)
        ball_menu2 = ctl.ball._context_menu()
        tray2 = [a.text() for a in tray_menu2.actions()]
        ball2 = [a.text() for a in ball_menu2.actions()]
        assert tray2 == ball2 and BALL_SHOW_TEXT in tray2 and BALL_HIDE_TEXT not in tray2
        assert BALL_SHOW_TEXT in [a.text() for a in ctl.tray.menu.actions()], \
            "托盘菜单没立刻刷新：球没了托盘还写着隐藏"
    finally:
        ctl.ball.hide()
        store.save_settings({"showBall": True})


def test_ball_toggle_from_menus():
    """菜单项执行的是「打开那一刻写下的动作」，不是点击当时的翻面。

    顺带钉住 QTimer 延后一拍：在球自己的右键菜单里当场 hide() 会把正在
    弹出的菜单一起带走，所以 trigger 返回时切换还没发生是正常的。
    """
    from app import store
    from main import BALL_HIDE_TEXT, BALL_SHOW_TEXT

    ctl = _ball_ctl()
    try:
        calls = []
        real = ctl.set_ball_visible
        ctl.set_ball_visible = lambda on, notify=True: (calls.append(on), real(on, notify))[1]

        m = ctl.quick_menu(None)
        item = next(a for a in m.actions() if a.text() == BALL_HIDE_TEXT)
        store.save_settings({"showBall": False})   # 模拟菜单开着时设置页先改了状态
        item.trigger()
        assert calls == [], "切换必须延后一拍，不能当场 hide()"
        assert wait_until(lambda: bool(calls), timeout=2.0), "QTimer 没把切换跑起来"
        assert calls == [False], f"菜单写着「隐藏」却执行了别的动作：{calls}"
        assert ctl.ball.isVisible() is False

        m2 = ctl.quick_menu(None)
        item2 = next(a for a in m2.actions() if a.text() == BALL_SHOW_TEXT)
        item2.trigger()
        assert wait_until(lambda: len(calls) >= 2, timeout=2.0), "「显示」没生效"
        assert calls == [False, True], calls
        assert ctl.ball.isVisible() is True, "托盘/球上的显示项要真把球找回来"
    finally:
        ctl.ball.hide()
        store.save_settings({"showBall": True})


def test_ball_hide_keeps_position_and_window():
    """隐藏只改可见性：窗口对象、ballPos 都不动；重显还要重校验位置。

    显示器拔掉 / 改分辨率之后旧坐标可能在屏幕外，直接 show() 的表现是
    「点了显示却什么都没出现」——这条比「没写盘」更像灵异故障。
    """
    from PyQt5.QtCore import QPoint
    from app import store

    ctl = _ball_ctl()
    ball0 = ctl.ball
    try:
        store.save_settings({"ballPos": {"x": 300, "y": 240}})
        ball0.restore_position()
        before = (ball0.x(), ball0.y())
        ctl.set_ball_visible(False, notify=False)
        assert ball0.isVisible() is False
        assert ctl.ball is ball0, "隐藏不该销毁 / 重建窗口"
        assert store.get_settings().get("ballPos") == {"x": 300, "y": 240}, "位置被清掉了"
        assert store.get_settings().get("showBall") is False
        ctl.set_ball_visible(True, notify=False)
        assert ball0.isVisible() is True
        assert (ball0.x(), ball0.y()) == before, "重新显示应回到原位置"

        store.save_settings({"ballPos": {"x": 99000, "y": 99000}})
        ctl.set_ball_visible(False, notify=False)
        ctl.set_ball_visible(True, notify=False)
        g = QApplication.primaryScreen().availableGeometry()
        assert g.adjusted(-6, -6, 6, 6).contains(QPoint(ball0.x(), ball0.y())), \
            f"屏幕外坐标没回默认位：{(ball0.x(), ball0.y())} / {g}"
    finally:
        ctl.ball.hide()
        store.save_settings({"showBall": True, "ballPos": {"x": 300, "y": 240}})


def test_ball_settings_checkbox():
    """设置页是球之外的第二条恢复路径：回填不写盘，勾选才传给控制器。"""
    from app import store
    from app.ui.main_window import MainWindow

    ctl = _Ctl()
    calls = []
    ctl.set_ball_visible = lambda on, notify=True: calls.append(on)
    w = MainWindow(ctl)
    try:
        assert w.show_ball.isChecked() is True, "出厂默认应勾选"
        store.save_settings({"showBall": False})
        w._load_settings()
        assert w.show_ball.isChecked() is False, "设置页没读到持久状态"
        assert calls == [], "单纯进设置页 / 回填不该写一次盘"
        w.show_ball.setChecked(True)
        assert calls == [True], f"勾选没把目标值交给 Controller：{calls}"
        # 球从托盘 / 右键被隐藏时，已打开的设置页必须跟着变，且不反向触发一次保存
        store.save_settings({"showBall": False})
        w.sync_ball_setting()
        assert w.show_ball.isChecked() is False
        assert calls == [True], "同步不该再触发 _change_ball"
        w.show_ball.setChecked(True)       # UI 临时与磁盘不一致
        store.save_settings({"showBall": False})
        w.goto("set")                     # 进设置页必须重新对齐磁盘状态
        assert w.show_ball.isChecked() is False
    finally:
        store.save_settings({"showBall": True})
        w.hide()


# ------------------------------------------------- [23] v3.63 源码启动的任务栏身份
def test_dev_appid_plan_is_safe():
    """W5-R9：源码自注册必须幂等、不接管正式安装版、仓库搬走能校正。

    只调纯函数 `_dev_appid_plan()`，全程不碰测试机的注册表 —— 自检永远不该
    为了测一条规则去改 HKCU。
    """
    import main as entry
    from app import brand, config

    ico = (brand.ASSETS / "uTopilot.ico").resolve()
    assert ico.is_file(), "IconUri 指向的仓库 ico 不存在"
    assert ico.read_bytes()[:4] == b"\x00\x00\x01\x00", \
        "IconUri 必须是 Windows 可读的明文 ICO（本机加密系统写出的读不了）"

    want = {"DisplayName": config.APP_TITLE, "IconUri": str(ico)}
    assert entry._dev_appid_plan("", ico) == want, "键缺失时要写全两项"
    assert entry._dev_appid_plan(None, ico) == want
    assert entry._dev_appid_plan(str(ico), ico) is None, "同路径必须幂等，别每次启动都写盘"
    assert entry._dev_appid_plan(str(ico.parent / "moved" / "uTopilot.ico"), ico) == want, \
        "仓库移动后要能校正旧 ico 路径"
    assert entry._dev_appid_plan("C:/gone/uih.topilot.exe", ico) == want, \
        "指向已失效 exe 时允许接管"
    assert entry._dev_appid_plan(sys.executable, ico) is None, \
        "指向有效 exe = 正式安装版，源码启动绝不能抢"


def test_dev_appid_wiring():
    """W5-R9 / PK-9：只在非冻结进程生效，先登记再声明，声明 API 要有显式签名。"""
    src = (ROOT / "main.py").read_text("utf-8")
    assert 'getattr(sys, "frozen", False)' in src, "打包后的 exe 必须跳过运行期自注册"
    assert "import winreg" in src and "HKEY_CURRENT_USER" in src, "只写 HKCU，不需 UAC"
    body = src[src.index("def main()"):]
    assert "_ensure_dev_appid()" in body and "_claim_taskbar_identity()" in body
    assert body.index("_ensure_dev_appid()") < body.index("_claim_taskbar_identity()"), \
        "必须先登记显示名/图标，再声明进程身份"
    assert "app.setWindowIcon(brand.icon())" in body, "窗口图标仍是任务栏取图的最后一层"
    assert "argtypes = [ctypes.c_wchar_p]" in src, "声明 API 要显式 Unicode 签名"
    assert "fn(config.APP_ID) == 0" in src, "声明 API 要检查 HRESULT，失败不能报成功"


# --------------------------------------- [24] v3.64 Markdown 预览编辑控件
def _md_pages():
    from app.apps.notes.page import NotesPage
    from app.apps.memo.page import MemoPage
    from app.apps._template.page import AppPage
    return [NotesPage(make_ctx("notes")), MemoPage(make_ctx("memo")),
            AppPage(make_ctx("_template"))]


def test_md_editor_default_preview():
    """APP-R15 / NS-15 / MM-12 / APP-R22：三应用共用平台控件，出厂默认排版视图。"""
    from app.ui.md_editor import MarkdownPreviewEditor
    pages = _md_pages()
    try:
        for p in pages:
            assert isinstance(p.body, MarkdownPreviewEditor), "应用没接入共享控件"
            assert p.body.is_preview() is True, "默认态应是排版视图（可直接写）"
            assert p.body.mode_button().text() == "源码", "默认态按钮应指向源码"
            assert p.body.ai_widget() is p.editor, "排版视图的正文控件就是编辑器"
            assert not p.editor.isHidden() and p.body.editor.document() is p.body._rich_doc, \
                "主视图必须是富文本编辑器（APP-R22）"
            assert p.editor is p.body.editor and p.preview is p.body.preview, \
                "页面别名必须指向控件成员"
    finally:
        for p in pages:
            p.hide()


def test_md_editor_mode_switch():
    """APP-R15 / APP-R22：排版视图可直接写，按钮在排版与源码间切换。"""
    from app.ui.md_editor import MarkdownPreviewEditor
    w = MarkdownPreviewEditor(default_preview=True)
    w.show()
    app.processEvents()
    try:
        assert w.is_preview() and w.mode_button().text() == "源码"
        assert w.empty_row.isVisible(), "空正文要给出可行动的提示"
        w.empty_edit_btn.click()
        assert w.is_preview(), "空态按钮不再切视图：排版视图本身就能写（APP-R22）"

        w.mode_button().click()
        assert not w.is_preview() and w.view() == "source", "点按钮要进源码视图"
        assert w.editor.document() is w._source_doc, "源码视图是纯 Markdown 文档"
        w.mode_button().click()
        assert w.is_preview() and w.editor.document() is w._rich_doc, "再点回到排版视图"

        w.set_text("# 标题\n\n正文")
        assert not w.empty_row.isVisible(), "有正文就不该再压一行空态提示"
        from PyQt5.QtGui import QTextCursor
        hb = w.editor.document().firstBlock()
        hc = QTextCursor(hb)
        head_fmts = []
        while hc.position() < hb.position() + hb.length() - 1:
            head_fmts.append(hc.charFormat())
            hc.movePosition(QTextCursor.Right)
        assert any(f.fontWeight() >= 60 for f in head_fmts), \
            "set_text 后标题真实带粗体格式（APP-R22）"
        w.apply_theme()                          # 主题切换要能重绘图标 + 重排版
        assert w.mode_button().icon().isNull() is False, "模式按钮要有图标"
    finally:
        w.hide()

    uikit = (ROOT / "app/core/uikit.py").read_text("utf-8")
    body = uikit.split("class MarkdownView")[1].split("class ListDetailPage")[0]
    assert "def mouseDoubleClickEvent" in body and "self.anchorAt(e.pos())" in body, \
        "双击要排除图片 / 外链"
    assert "def mousePressEvent" not in body, "预览不该接管单击（选中复制 / 点图要保留）"


def test_md_editor_surface_in_preview():
    """TA-22 / TA-28：排版视图文本面可见可写、无选中按整篇、有选中按选区。"""
    from app.apps.notes.page import NotesPage
    from app.core.text_ai import MODE_REPLACE
    from app.ui.assist import AssistHost

    ctx = make_ctx("notes")
    p = NotesPage(ctx)
    p.show()
    app.processEvents()
    try:
        note = p.repo.create(title="预览自检", body="# 标题\n\n正文一段")
        p.refresh(select=note["id"])
        app.processEvents()
        from PyQt5.QtGui import QTextCursor
        s = p._surface
        assert s.widget() is p.editor, "排版视图的 widget 就是编辑器（APP-R22）"
        assert s.widget().isVisible(), "surface 判不可见会让 AI 入口全空"
        assert s.text() == "# 标题\n\n正文一段", "正文唯一真源仍是 editor"
        assert s.selection() == "" and s._scope == "document", "无选中按整篇（TA-21）"
        cur = p.editor.textCursor()
        cur.setPosition(0)
        cur.setPosition(3, QTextCursor.KeepAnchor)
        p.editor.setTextCursor(cur)
        # v4.0：主视图是渲染文字，但取文按 Markdown 语义序列化，
        # 选区落在标题块上就得到带 `#` 的 Markdown（AI 拿到的是可写回的格式）
        assert s.selection() == "# 标题" and s._scope == "selection", \
            "排版视图按选区取 Markdown 语义文本（TA-22 / TA-28）"
        p.editor.textCursor().clearSelection()

        host = AssistHost(p, hub=ctx.text_ai, toast=ctx.toast)
        try:
            assert s in host.visible_surfaces(), "visible_surfaces 要收进预览态 surface"
        finally:
            host.detach()

        s.text()                     # 本次取文范围 = 整篇
        s.apply("改好的正文", MODE_REPLACE)
        assert p.body.is_preview() is True, "采纳不该把用户踢出排版视图"
        assert p.body.text() == "改好的正文"
        assert p.body.editor.document() is p.body._rich_doc, "写回后仍在富文本主视图"
    finally:
        p.hide()


def test_md_editor_settings_and_new():
    """NS-15 / MM-12：设置可回到编辑优先；新建是唯一例外；两应用默认值独立。"""
    from app.apps.notes.page import NotesPage
    from app.apps.memo.page import MemoPage

    ctx = make_ctx("notes")
    ctx.settings.update({"default_preview": False})
    p = NotesPage(ctx)
    try:
        assert p.body.is_preview() is False, "显式关掉预览后应打开即编辑"
        p.new_note()
        assert p.body.is_preview() is False, "新建笔记直接给光标"
    finally:
        ctx.settings.reset()                 # 别把临时值留给同批次其它用例
        p.hide()

    mctx = make_ctx("memo")
    mp = MemoPage(mctx)
    try:
        assert mp.body.is_preview() is True, "备忘录默认值与笔记各自独立"
    finally:
        mp.hide()


def test_repo_single_implementation():
    """IM-1 / v3.65：仓库只留一套实现；活跃文档不得再指向已删除的实现。

    为什么钉住文档而不是只删目录：删掉 `archive/` 之后，指向它的 README 链接
    不会报错，只会变成 404；「改契约请同步 templates.js」这类约束更阴——文件
    都不存在了，指令还留在文档里，每个改契约的人都会白做一遍。PRD 头部变更
    说明与 `docs/SDD-uTopilot.md` 是历史追溯材料，不在这条约束内。
    """
    import subprocess

    repo = Path(__file__).resolve().parents[3]
    assert not (repo / "archive").exists(), "归档目录应已删除（IM-1）"

    active = [
        "README.md", "docs/README.md", "docs/ARCHITECTURE.md",
        "docs/INTERACTION.md", "docs/SHARED-CONTRACT.md",
        "docs/APP-PLATFORM.md", "docs/AI-TEXT-ASSISTANT.md",
        "docs/prompt-optimization.md", "impl/README.md",
        "impl/python-qt/README.md", "shared/README.md",
        "shared/prompt-templates.json", ".gitignore",
    ]
    for rel in active:
        text = (repo / rel).read_text("utf-8")
        assert "electron" not in text.lower(), f"{rel} 仍残留第二套实现的名字"
        assert "archive/electron" not in text, f"{rel} 仍指向已删除的归档目录"
        assert "impl/electron" not in text, f"{rel} 仍指向已删除的实现目录"
        # `templates.json` / `prompt-templates.json` 是合法文件名且含 `templates.js`
        # 前缀，用负向先行断言只抓真正指向 templates.js 的失效引用。
        assert not re.search(r"templates\.js(?!on)", text), \
            f"{rel} 仍要求同步不存在的运行时副本"
        assert "多套实现" not in text and "两个实现" not in text, \
            f"{rel} 仍按双实现组织"

    sdd = (repo / "docs/SDD-uTopilot.md").read_text("utf-8")
    assert "不作为实现依据" in sdd, "历史设计文档要明确标注已失效"

    out = subprocess.run(["git", "-C", str(repo), "ls-files"],
                         capture_output=True, text=True)
    if out.returncode == 0:
        bad = [line for line in out.stdout.splitlines()
               if "electron" in line.lower() or line.startswith("archive/")]
        assert not bad, f"版本库里仍有归档实现：{bad[:3]}"


# --------------------------------------- [26] v3.66 控件内建 AI 文本面
def test_md_ai_self_registers():
    """APP-R16：文本面由控件声明并自注册，应用只给五项元数据。"""
    from app.apps.memo.page import MemoPage
    from app.apps.notes.page import NotesPage
    from app.ui.md_editor import MarkdownSurface

    cases = (
        (NotesPage, "notes", "notes.body", "笔记正文", "continue"),
        (MemoPage, "memo", "memo.body", "备忘正文", ""),
    )
    for cls, app_id, sid, label, ghost in cases:
        ctx = make_ctx(app_id)
        page = cls(ctx)
        try:
            s = page._surface
            assert isinstance(s, MarkdownSurface), "应用还在自己写 surface"
            assert ctx.text_ai.get(sid) is s, "控件没有自注册到宿主注册表"
            assert s.app_id == app_id and s.surface_id == sid and s.label == label
            assert s.ghost_action == ghost, "就地建议声明串到别的应用了"
            assert page.body.surface() is s, "page._surface 应是控件 surface 的别名"
            assert page.body.ai_button().text() == "✨ AI"
            assert not hasattr(page, "ai_btn"), "应用不该再自造 AI 按钮"
            assert page.body.ai_button().toolTip() == "对选中的文字或整篇做 AI 加工"
            assert s.widget() is page.body.ai_widget()
            assert "Markdown" in s.constraints().get("format", "")
        finally:
            page.hide()

    # 备忘录动作清单仍是它自己的（TA-13），模板会按 __APP_ID__ 自注册
    mctx = make_ctx("memo")
    mp = MemoPage(mctx)
    try:
        ids = [a.id for a in mp._surface.actions]
        assert "extract" in ids and "format" in ids, ids
    finally:
        mp.hide()
    src = (ROOT / "app/apps/_template/page.py").read_text("utf-8")
    assert 'surface_id="__APP_ID__.body"' in src and "ctx=self.ctx" in src, \
        "脚手架模板没把上下文交给控件"


def test_md_ai_button_opens_menu():
    """TA-22 / TA-23：预览态点控件自带的 ✨，菜单按当前可见控件生成。

    用一份不会真正弹出模态窗口的假菜单，既验证接线又不在离屏自检里卡住。
    """
    from app.apps.notes.page import NotesPage

    class _Menu:
        def __init__(self, widget, parent):
            self.widget, self.parent = widget, parent
            self.opened = False
            self.deleted = False

        def actions(self):
            return ["format"]

        def exec_(self, pos):
            self.opened = True
            self.pos = pos

        def deleteLater(self):
            self.deleted = True

    ctx = make_ctx("notes")
    calls = []
    ctx.text_menu = lambda widget, parent=None: (calls.append(_Menu(widget, parent))
                                                 or calls[-1])
    page = NotesPage(ctx)
    page.show()
    app.processEvents()
    try:
        note = page.repo.create(title="菜单自检", body="# 标题\n\n正文一段")
        page.refresh(select=note["id"])
        app.processEvents()
        assert page.body.is_preview()
        page.body.ai_button().click()
        assert len(calls) == 1, "点 ✨ 没有向宿主要菜单"
        m = calls[0]
        assert m.widget is page.editor, "排版视图必须交可见编辑器（TA-22 / TA-28）"
        assert m.parent is page.body
        assert m.opened and m.deleted, "菜单要弹出并回收"
    finally:
        page.hide()


def test_md_ai_apply_modes():
    """TA-23：三种回写都刷新预览、不切态、可撤销，并只发信号交页面落盘。"""
    from app.apps.notes.page import NotesPage
    from app.core.text_ai import MODE_APPEND, MODE_INSERT, MODE_REPLACE

    ctx = make_ctx("notes")
    page = NotesPage(ctx)
    page.show()
    app.processEvents()
    applied = []
    page.body.aiApplied.connect(lambda: applied.append(True))
    try:
        note = page.repo.create(title="回写自检", body="原文一段")
        page.refresh(select=note["id"])
        app.processEvents()
        s = page._surface
        assert page.body.is_preview()

        s.text()                       # 本次取文范围 = 整篇
        assert s.apply("整篇替换", MODE_REPLACE) is True
        assert page.body.text() == "整篇替换"
        assert page.body.is_preview(), "采纳不该把用户踢出排版视图"
        assert applied, "aiApplied 必须发出，页面才立即落盘"
        assert page.editor.document().isUndoAvailable(), "整篇替换要能撤销"

        s.text()
        assert s.apply("插入的一段", MODE_INSERT) is True
        assert "插入的一段" in page.body.text()

        s.text()
        before = page.body.text()
        assert s.apply("续写的一句", MODE_APPEND) is True
        assert page.body.text().startswith(before)
        assert "续写的一句" in page.body.text()
        assert page.body.is_preview()

        # 采纳即落盘：aiApplied → 页面 _flush()，repo 里就是新正文
        assert page.repo.get(note["id"])["body"] == page.body.text()
        assert s.apply("不该写回", MODE_REPLACE) is True   # 仍在编辑同一条
    finally:
        page.hide()


def test_md_ai_revision_and_clean_pages():
    """TA-11 / TA-23：版本号收进控件后，旧结果卡仍会被拒绝；应用侧无残留。"""
    from app.apps.notes.page import NotesPage

    ctx = make_ctx("notes")
    page = NotesPage(ctx)
    page.show()
    app.processEvents()
    ta = TextAssistant(journal_path=config.DATA_DIR / "check_ta_v366_revision.json")
    try:
        note = page.repo.create(title="防误写", body="原文一段")
        page.refresh(select=note["id"])
        app.processEvents()
        s = page._surface
        plan = ta.plan(s, "format")
        assert plan.stamp == s.revision(), "计划要记下控件维护的版本号"

        other = page.repo.create(title="另一条", body="别的正文")
        page.refresh(select=other["id"])
        app.processEvents()
        assert s.revision() != plan.stamp, "换条目必须让版本号变化"
        res = ta.adopt(plan, "排版结果")
        assert res["ok"] is False, "旧结果卡不该写回新条目"
        assert page.body.text() == "别的正文", "正文被旧结果覆盖了"
    finally:
        page.hide()

    for app_id in ("notes", "memo", "_template"):
        src = (ROOT / f"app/apps/{app_id}/page.py").read_text("utf-8")
        assert not re.search(r"class\s+\w*BodySurface", src), \
            f"{app_id} 仍在自己定义 TextSurface 子类"
        assert "_show_ai_menu" not in src and "text_ai.attach" not in src, \
            f"{app_id} 仍在做控件该做的 AI 接线"
        assert "MarkdownAI(" in src and "key=self._cur_id" in src, \
            f"{app_id} 没有用 set_text(md, key=...) 把正文与条目标识交给控件（APP-R17）"
        assert ".bind(" in src, f"{app_id} 没走一行接入（APP-R17）"


# ---------------------------------------------------------------- [27] v3.67 通用编辑基座
def _md_box(ctx=None, default_preview=True):
    from app.ui.md_editor import MarkdownPreviewEditor
    w = MarkdownPreviewEditor(default_preview=default_preview, ctx=ctx)
    w.show()
    app.processEvents()
    return w


def test_md_three_views_and_source():
    """APP-R22：排版（可直接写）/ 对照 / 源码；文本面恒指可见编辑器；源码可复制。"""
    from PyQt5.QtWidgets import QApplication
    w = _md_box()
    try:
        w.set_text("# 标题\n\n正文", key="n1")
        s = w.surface()
        assert w.view() == "preview" and w.is_preview()
        assert s.widget() is w.editor and s.widget().isVisible()
        assert w.editor.document() is w._rich_doc and not w.live.isVisible(), "主视图是富文本文档"

        w.set_view("split")
        assert w.view() == "split" and not w.is_preview()
        assert w.editor.isVisible() and w.live.isVisible()
        assert w.live.markdown() == "# 标题\n\n正文", "对照视图要出真渲染"
        assert s.widget() is w.editor and s.widget().isVisible()

        w.set_view("source")
        assert w.view() == "source" and not w.live.isVisible()
        assert w.editor.isVisible() and w.text() == "# 标题\n\n正文"
        assert w.editor.document() is w._source_doc, "源码视图是纯 Markdown 文档"
        cb = QApplication.clipboard()
        if cb is not None:
            w.copy_source()
            assert cb.text() == w.text(), "复制源码要与保存的 .md 正文同源"

        w.set_view("preview")
        assert w.is_preview() and w.editor.document() is w._rich_doc
        assert w._view_actions["preview"].isChecked()
    finally:
        w.hide()


def test_md_styled_editing():
    """APP-R22 / TA-28：主视图是富文本，标记不出现，text() 仍是标准 Markdown。"""
    from PyQt5.QtGui import QFont, QTextCursor

    def _block_formats(block):
        """v4.0 格式属于文档本身（非高亮器临时层），逐字符读 charFormat。"""
        cur = QTextCursor(block)
        out = []
        while cur.position() < block.position() + block.length() - 1:
            out.append(cur.charFormat())
            cur.movePosition(QTextCursor.Right)
        return out

    w = _md_box()
    try:
        md = "# 标题\n\n正文 **粗体** 与 `代码`\n\n---\n\n- 条目"
        w.set_text(md, key="n1")
        assert w.is_preview() and w.editor.document() is w._rich_doc
        assert w.text() == md, "双向转换必须逐字保真"

        doc = w.editor.document()
        head = doc.firstBlock()
        assert head.text() == "标题", "主视图不能出现 # 标记"
        fmts = _block_formats(head)
        assert max(f.fontPointSize() for f in fmts) > doc.defaultFont().pointSizeF(), \
            "标题必须真放大字号"
        assert any(f.fontWeight() == QFont.Bold for f in fmts), "标题必须加粗"

        body = head.next().next()      # 标题与正文之间隔着一个空行块
        marks = _block_formats(body)
        assert any(f.fontWeight() == QFont.Bold for f in marks), "**粗体** 要真加粗"
        assert any(f.fontFamily() == "Consolas" for f in marks), "行内代码要换等宽字体"

        w.set_view("source")
        assert w.text() == md and w.editor.document() is w._source_doc
        assert "# 标题" in w.editor.toPlainText(), "源码视图必须是原样 Markdown"
        w.set_view("preview")
        assert w.text() == md and w.editor.document() is w._rich_doc
    finally:
        w.hide()


def test_md_styled_editing_keeps_contracts():
    """APP-R22 / TA-28：工具带写语义属性，一次可撤；源码视图可精确改。"""
    from PyQt5.QtGui import QTextCursor
    w = _md_box()
    try:
        w.set_text("原文", key="n1")
        assert not w.editor.document().isUndoAvailable(), "set_text 后不该有撤销记录"

        cur = w.editor.textCursor()
        cur.select(QTextCursor.Document)
        w.editor.setTextCursor(cur)
        w._format("bold")
        assert w.text() == "**原文**" and w.view() == "preview", \
            "主视图点 B 写语义属性，序列化得到 **，且不切视图"
        assert "**" not in w.editor.toPlainText(), "主视图不出现标记字符"
        w.editor.undo()
        assert w.text() == "原文", "一次 Ctrl+Z 回到原文"

        w.set_view("source")
        w.editor.setPlainText("- 源码一行")
        w.set_view("preview")
        assert w.text() == "- 源码一行"
        assert w.editor.document().firstBlock().text() == "源码一行"
    finally:
        w.hide()


def test_md_live_render_debounce():
    """APP-R18：首击立即同屏渲染，后续击键交给 300ms 单发防抖。"""
    w = _md_box()
    try:
        w.set_view("split")
        w.set_text("原文", key="n1")
        w._live_timer.stop()
        w.editor.insertPlainText("A")
        assert w.live.markdown() == w.text(), "首击要立刻看到排版"
        assert w._live_timer.isActive(), "要起防抖而不是每次击键都重渲染"
        w.editor.insertPlainText("B")
        w._live_timer.timeout.emit()
        assert w.live.markdown() == w.text()
        assert w.LIVE_DELAY == 300
    finally:
        w.hide()


def test_md_narrow_orientation_and_theme():
    """APP-R18：窄栏改上下分栏；主题切换两处视图都不丢内容。"""
    from PyQt5.QtCore import Qt
    w = _md_box()
    try:
        w.set_text("# 标题\n\n正文", key="n1")
        w.set_view("split")
        w.resize(900, 500)
        app.processEvents()
        assert w.splitter.orientation() == Qt.Horizontal
        w.resize(500, 500)
        app.processEvents()
        assert w.splitter.orientation() == Qt.Vertical, "窄栏要自动改上下分栏"
        w.apply_theme()
        assert w.preview.markdown() == w.live.markdown() == "# 标题\n\n正文"
        assert not w.mode_button().icon().isNull(), "主题重绘不能丢模式图标"
    finally:
        w.hide()


def test_md_one_line_binding_and_clean_apps():
    """APP-R17：bind 一次接好四类回调；应用侧胶水清零。"""
    from app.apps.notes.page import NotesPage
    ctx = make_ctx("notes")
    p = NotesPage(ctx)
    p.show()
    app.processEvents()
    try:
        note = p.repo.create(title="接线", body="原文")
        p.refresh(select=note["id"])
        p.body.set_view("split")
        p.editor.insertPlainText("改稿")
        assert p._dirty is True, "textChanged 没有接到 _touch"
        p.body.aiApplied.emit()
        assert p.repo.get(note["id"])["body"] == p.body.text(), "aiApplied 没有接到 _flush"
    finally:
        p.hide()

    for app_id in ("notes", "memo", "_template"):
        src = (ROOT / f"app/apps/{app_id}/page.py").read_text("utf-8")
        for bad in ("ai_button()", "mode_button()", "aiApplied.connect",
                    "set_document_key", "modeChanged.connect", "set_image_sink",
                    "editor.textChanged.connect"):
            assert bad not in src, f"{app_id} 仍留着接入胶水：{bad}"
        assert ".bind(" in src and "key=self._cur_id" in src


def test_md_ai_bar_reuses_menu():
    """TA-25：工具栏按钮来自菜单动作，点击只 emit 原菜单的 triggered。"""
    from PyQt5.QtWidgets import QAction, QMenu
    picked = []

    def real_menu(widget, parent=None):
        m = QMenu(parent)
        for aid, label in (("format", "智能排版"), ("polish", "润色"),
                           ("rewrite", "重写")):
            a = m.addAction(label)
            a.setData(aid)
        m.triggered.connect(lambda a: picked.append(a.data()))
        return m

    from app.core.text_ai import CATALOG
    ctx = make_ctx("notes")
    ctx.text_menu = real_menu
    ctx.text_actions = lambda surface: [CATALOG["format"], CATALOG["polish"], CATALOG["rewrite"]]
    w = _md_box(ctx=ctx)
    try:
        w.refresh_ai_actions()
        assert len(w._ai_dynamic) == 3, "AI 工具栏按钮数要等于菜单动作数"
        assert [a.data() for a in w._ai_dynamic] == ["format", "polish", "rewrite"]
        assert all(isinstance(a, QAction) for a in w._ai_dynamic)
        w._ai_dynamic[1].trigger()
        assert picked == ["polish"], "点击要走菜单自己的 on_pick，不新开请求链"
    finally:
        w.hide()


def test_md_ai_bar_degrades_without_ctx():
    """APP-R17 / APP-R12：无 ctx 时 ✨ 显式禁用，其余能力照样可用。"""
    w = _md_box()
    try:
        assert not w.ai_button().isEnabled()
        assert "缺少应用上下文" in w.ai_button().toolTip()
        w._show_ai_menu()                     # 不抛异常、不静默崩溃
        w.set_view("split")
        w.set_text("# 标题", key="n1")
        assert w.live.markdown() == "# 标题" and w.editor.isVisible()
        assert not w.ai_bar.isVisible()
    finally:
        w.hide()


def test_md_format_tools_are_undoable():
    """APP-R19：八种格式都改源码，且一次 Ctrl+Z 能整块撤回。"""
    from PyQt5.QtGui import QTextCursor
    w = _md_box()
    try:
        w.set_view("split")
        cases = (("bold", "**原文**"), ("italic", "*原文*"),
                 ("heading", "## 原文"), ("ulist", "- 原文"),
                 ("olist", "1. 原文"), ("quote", "> 原文"),
                 ("code", "`原文`"), ("link", "[原文](https://)"))
        for kind, expected in cases:
            w.set_text("原文", key="n1")
            cur = w.editor.textCursor()
            cur.select(QTextCursor.Document)
            w.editor.setTextCursor(cur)
            w._format(kind)
            assert w.text() == expected, f"{kind} 的格式不对：{w.text()}"
            w.editor.undo()
            assert w.text() == "原文", f"{kind} 没能一次撤销"
        assert len(w._format_actions) == 9, "v4.0 多一个「正文」清格式（APP-R23）"
    finally:
        w.hide()


def test_md_revert_and_undo_redo():
    """APP-R19：还原到打开时原文，且还原本身也可撤销回来。"""
    from PyQt5.QtGui import QTextCursor
    w = _md_box()
    try:
        w.set_view("split")
        w.set_text("原文", key="n1")
        cur = w.editor.textCursor()
        cur.movePosition(QTextCursor.End)
        w.editor.setTextCursor(cur)
        w.editor.insertPlainText("改了")
        assert w.text() == "原文改了"
        w._revert()
        assert w.text() == "原文"
        w.editor.undo()
        assert w.text() == "原文改了", "还原要保留撤销栈"
        assert w.undo_act.isEnabled() or w.editor.document().isUndoAvailable()
    finally:
        w.hide()


def test_md_live_preview_setting_not_swallowed():
    """APP-R18 / AS-2：设置按应用隔离，且不被构造期 early return 吞掉。"""
    from app.apps.memo.page import MemoPage
    from app.apps.notes.page import NotesPage
    ctx = make_ctx("notes")
    ctx.settings.update({"live_preview": False})
    p = NotesPage(ctx)
    p.show()
    app.processEvents()
    try:
        assert p.body.live_preview() is False
        note = p.repo.create(title="设置", body="原文")
        p.refresh(select=note["id"])
        ctx.settings.update({"live_preview": True})
        p.apply_settings()
        assert p.body.live_preview() is True, "已打开条目后改设置也要生效"
    finally:
        ctx.settings.reset()
        p.hide()
    mctx = make_ctx("memo")
    mp = MemoPage(mctx)
    try:
        assert mp.body.live_preview() is True, "备忘录与笔记各存一份（AS-2）"
    finally:
        mp.hide()


def test_md_ai_apply_refreshes_both_views():
    """TA-24 / TA-28：排版与对照两态采纳后都刷新、都不切态、都可撤销。"""
    from app.apps.notes.page import NotesPage
    from app.core.text_ai import MODE_REPLACE
    ctx = make_ctx("notes")
    p = NotesPage(ctx)
    p.show()
    app.processEvents()
    try:
        note = p.repo.create(title="两态采纳", body="原文")
        p.refresh(select=note["id"])
        s = p._surface
        for view in ("preview", "split"):
            p.body.set_view(view)
            s.text()
            assert s.apply("改好的正文", MODE_REPLACE) is True
            assert p.body.view() == view, "采纳不该切模式"
            if view == "split":
                assert p.body.live.markdown() == "改好的正文", "对照视图没刷新"
            assert p.body.text() == "改好的正文"
            assert p.editor.document().isUndoAvailable(), "采纳要能撤销"
    finally:
        p.hide()


def test_md_template_variables():
    """APP-R20 / TA-26：变量填模板、保留字不可覆盖、旧 surface 兼容、只进内存。"""
    from app.apps.notes.page import NotesPage
    from app.core.prompts import fill_vars
    from app.core.text_ai import (CATALOG, TextAssistant, render_variable_hint,
                                  surface_variables)
    assert fill_vars("语气={{tone}} 正文={{input}}", {"tone": "正式"}) == \
        "语气=正式 正文={{input}}", "{{input}} 必须留给 fill()"
    assert fill_vars("{{missing}}", {}) == "", "缺变量不能把占位符发给模型"
    assert "tone：正式" in render_variable_hint({"tone": "正式"})

    ctx = make_ctx("notes")
    p = NotesPage(ctx)
    p.show()
    app.processEvents()
    try:
        assert p.body.variables()["tone"] == "保持作者原有语气"
        p.body.set_variable("tone", "学术论文")
        assert p._surface.variables()["tone"] == "学术论文"
        note = p.repo.create(title="参数", body="原文一段")
        p.refresh(select=note["id"])
        ta = TextAssistant(journal_path=config.DATA_DIR / "check_ta_v367_vars.json")
        plan = ta.plan(p._surface, "format")
        system = plan.messages[0]["content"]
        assert "本次参数" in system and "学术论文" in system, "参数要进 system"

        p.body.set_variables({"input": "坏值", "label": "坏值", "tone": "正式"})
        app_vars, merged = surface_variables(p._surface, CATALOG["format"])
        assert "input" not in app_vars and "label" not in app_vars
        assert merged["label"] == "笔记正文" and merged["app_id"] == "notes"

        class _Legacy(TextSurface):
            def text(self):
                return "正文"
        legacy_vars, _ = surface_variables(_Legacy(), CATALOG["format"])
        assert legacy_vars == {}, "旧 surface 没有 variables() 也要能跑"
    finally:
        p.hide()


def test_md_scaffold_and_settings_schema():
    """SDD §7：脚手架模板与三应用设置都带同屏预览项，文档登记完备。"""
    from app.core.settings import AppSettings
    for app_id in ("notes", "memo", "_template"):
        keys = [f["key"] for f in AppSettings(app_id).schema()]
        assert "live_preview" in keys, f"{app_id} 缺 live_preview 设置"
        assert AppSettings(app_id).get("live_preview") is True
    sdd = (ROOT.parent.parent / "docs/SDD-MARKDOWN-EDITOR.md")
    assert sdd.exists() and "F7" in sdd.read_text("utf-8")
    prd = (ROOT.parent.parent / "docs/PRD-uTopilot.md").read_text("utf-8")
    assert "APP-R20" in prd and "TA-26" in prd


# ---------------------------------------------------------------- [28] v3.68 AI 结果直接写回
def _auto_case(app_id="notes", journal="check_ta_auto.json"):
    from app.apps.notes.page import NotesPage
    from app.ui.assist import AssistHost
    ctx = make_ctx(app_id)
    page = NotesPage(ctx)
    note = page.repo.create(title="自动写回", body="原文一段")
    page.refresh(select=note["id"])
    page.show()
    app.processEvents()
    gw = _FakeGateway()
    ta = TextAssistant(gateway=gw,
                       journal_path=config.DATA_DIR / journal)
    host = AssistHost(page, hub=ctx.text_ai, assistant=ta,
                      toast=lambda *a, **k: None)
    return page, host, gw, note


def test_md_auto_apply_overwrites_and_undoable():
    """TA-27 / APP-R21：可写回动作收完直接覆盖正文，走同一条 adopt() 链路。"""
    from app.core.text_ai import MODE_REPLACE
    page, host, gw, note = _auto_case(journal="check_ta_auto1.json")
    try:
        s = page._surface
        assert s.auto_apply() is True
        assert page.body.text() == "原文一段"
        host.run(s, "format")
        assert page.body.text() == "原文一段", "生成途中不该先写"
        gw.task.done.emit("改好的正文", {})
        assert page.body.text() == "改好的正文", "完成即写回，不需要点「替换」"
        assert page.repo.get(note["id"])["body"] == "改好的正文", "aiApplied 没有落盘"
        assert page.body.view() == "preview", "写回不该切模式"
        assert page.body.preview.markdown() == "改好的正文", "预览要同步刷新"
        entry = host.assistant.read_journal()[-1]
        assert entry["adopted"] is True, "自动写回也要记账（TA-16）"
        assert entry["mode"] == MODE_REPLACE
        page.editor.undo()
        assert page.body.text() == "原文一段", "写回必须可撤销"
        page.editor.redo()
        assert page.body.text() == "改好的正文"
    finally:
        host.detach()
        page.hide()


def test_md_auto_apply_guards_stale_abort():
    """TA-27：生成期间打字 / 点「停止」都不覆盖，卡片留在原地。"""
    page, host, gw, note = _auto_case(journal="check_ta_auto2.json")
    try:
        s = page._surface
        host.run(s, "format")
        page.editor.setPlainText("用户改了")      # 生成期间继续编辑
        gw.task.done.emit("旧正文的新版本", {})
        assert page.body.text() == "用户改了", "旧 revision 不能盖到新正文上"
        assert host.review.isVisible(), "stale 时卡片留在原地可复制重试"
        assert "正文已变化" in host.review.hint.text()
        assert host.assistant.read_journal()[-1]["adopted"] is False
        host.review.close_card()

        host.run(s, "format")
        gw.task.done.emit("停止前的半成品", {"aborted": True})
        assert page.body.text() == "用户改了", "点「停止」不该自动写回"
        assert host.review.isVisible(), "停止后卡片保留，可手动采纳或复制"
    finally:
        host.detach()
        page.hide()


def test_md_auto_apply_off_for_report_and_legacy():
    """TA-27：报告类动作与未声明 auto_apply 的旧 surface 不自动写回。"""
    page, host, gw, note = _auto_case(journal="check_ta_auto3.json")
    try:
        s = page._surface
        host.run(s, "proofread")                 # 查错 = 报告类（TA-20）
        gw.task.done.emit("1. 错别字：xxx\n2. 语句不通：yyy", {})
        assert page.body.text() == "原文一段", "报告类不能覆盖正文"
        assert host.review.isVisible(), "报告类仍出结果卡"
        host.review.close_card()

        legacy = _FakeSurface(text="原文一段")
        legacy._w = page.editor            # anchor_of 需要真控件取坐标
        assert legacy.auto_apply() is False, "默认必须是手动确认（旧 surface 零改动）"
        host.run(legacy, "format")
        gw.task.done.emit("不该自动写", {})
        assert legacy.applied == [], "未声明 auto_apply 必须仍走手动采纳"
    finally:
        host.detach()
        page.hide()

# ---------------------------------------------------------------- [31] 统一输入分流（§20 / v4.1）
def _dispatch_task_cls():
    from PyQt5.QtCore import QObject, pyqtSignal

    class FakeTask(QObject):
        done = pyqtSignal(str, dict)
        failed = pyqtSignal(dict)

        def __init__(self, reply="", fail=False, emit=True):
            super().__init__()
            self.reply = reply
            self.fail = fail
            self.emit = emit

        def start(self):
            if not self.emit:
                return
            # 走一次事件循环再 emit：贴近真实 AIGateway（queued 信号），
            # 不再让「分类在 submit_input 调用栈内同步完成」掩盖状态机问题
            QTimer.singleShot(0, self._fire)

        def _fire(self):
            if self.fail:
                self.failed.emit({"code": "fake"})
            else:
                self.done.emit(self.reply, {})

        def stop(self):
            pass

    return FakeTask


class _DispatchGateway:
    def __init__(self, reply="", fail=False, emit=True):
        self.reply, self.fail, self.emit = reply, fail, emit
        self.calls = []
        self.tasks = []
        self._task_cls = _dispatch_task_cls()

    def available(self):
        return True

    def run_once(self, messages, app_id="", timeout=None, **_kw):
        self.calls.append(messages)
        self.last_kwargs = dict(_kw)
        task = self._task_cls(self.reply, self.fail, self.emit)
        self.tasks.append(task)
        return task


def _dispatch_wait(ms):
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec_()


def test_dispatch_rules():
    from app.core.dispatch import quick_route

    cases = [
        ("记一下：FFR 的分歧点在指标口径", "note", "FFR 的分歧点在指标口径"),
        ("备忘：周五前把文档发给张总", "memo", "周五前把文档发给张总"),
        ("#笔记 今天和张总聊了", "note", "今天和张总聊了"),
        ("- [ ] 回邮件", "memo", "回邮件"),
        ("问一下：FFR 现在什么状态", "ask", "FFR 现在什么状态"),
        ("FFR 现在什么状态？", "ask", None),
        ("帮我解释一下这个报错", "ask", None),
        # 泛记录按内容分：未来安排 → memo；已发生的事 → note
        ("记一下：下周三下午三点和影像科对齐标注规范", "memo", "下周三下午三点和影像科对齐标注规范"),
        ("记一下：昨天开会决定采用方案 B", "note", "昨天开会决定采用方案 B"),
        ("先记下来：为什么 FFR 指标要分设备", "note", "为什么 FFR 指标要分设备"),
        ("帮我把这段记到笔记里：今天聊了 FFR 分歧", "note", "今天聊了 FFR 分歧"),
        ("记到备忘里：周五前交周报", "memo", "周五前交周报"),
    ]
    for text, kind, body in cases:
        route = quick_route(text)
        assert route is not None, text
        assert route.kind == kind, (text, route.kind)
        assert route.decision in ("rule", "heuristic"), route
        if body is not None:
            assert route.body == body, (route.body, body)
    assert quick_route("今天和张总聊了 FFR 的分歧点") is None
    assert quick_route("记一下：") is None, "只有前缀不构成捕获"
    assert quick_route("   ") is None


def test_dispatch_parse_contract():
    from app.core.dispatch import parse_reply

    route = parse_reply('{"kind":"note","confidence":0.82,"title":"  FFR   分歧  "}')
    assert route is not None and route.kind == "note"
    assert abs(route.confidence - 0.82) < 1e-6 and route.title == "FFR 分歧"
    fenced = parse_reply('```json\n{"kind":"memo","confidence":1.7,"title":""}\n```')
    assert fenced is not None and fenced.confidence == 1.0, fenced
    assert parse_reply('{"kind":"ask","confidence":0.4,"title":"x"}').title == ""

    mixed = parse_reply(
        '{"actions":[{"type":"answer","confidence":0.9},'
        '{"type":"note","confidence":0.8,"title":"X","body":"X"}],"reason":"mixed"}')
    assert mixed is not None and mixed.kind == "ask", mixed
    assert [a.type for a in mixed.actions] == ["ask", "note"]

    for bad in ("not json", '{"kind":"other","confidence":0.9}',
                '{"kind":"note"}', '{"kind":"note","confidence":true,"title":""}', "[]",
                '{"actions":[]}',
                '{"actions":[{"type":"note","confidence":0.9},{"type":"note","confidence":0.8}]}',
                '{"actions":[{"type":"note","confidence":0.9},{"type":"memo","confidence":0.8}]}',
                '{"actions":[{"type":"answer","confidence":0.9},{"type":"note","confidence":0.8},'
                '{"type":"memo","confidence":0.8}]}'):
        assert parse_reply(bad) is None, bad


def test_dispatch_classifier():
    from PyQt5.QtCore import QObject, pyqtSignal
    from app.core import dispatch as dispatch_mod

    got = []
    gw = _DispatchGateway('{"kind":"note","confidence":0.8,"title":"FFR"}')
    clf = dispatch_mod.Classifier(gw)
    clf.routed.connect(got.append)
    clf.classify("今天和张总聊了 FFR")
    _dispatch_wait(40)
    assert got and got[0].kind == "note" and got[0].decision == "llm", got
    assert len(gw.calls) == 1, "分类只允许一次请求"
    assert gw.calls[0][0]["role"] == "system" and "分诊器" in gw.calls[0][0]["content"]
    assert len(gw.calls[0][1]["content"]) <= dispatch_mod.MAX_INPUT_CHARS

    for reply, fail in (("不是 JSON", False), ("", True)):
        got.clear()
        gw2 = _DispatchGateway(reply, fail=fail)
        clf2 = dispatch_mod.Classifier(gw2)
        clf2.routed.connect(got.append)
        clf2.classify("今天和张总聊了 FFR")
        _dispatch_wait(40)
        assert got and got[0].kind == "ask" and got[0].decision == "fallback", (reply, fail, got)

    # 低置信（CD-6）：note 0.3 必须回退问答
    got.clear()
    gw3 = _DispatchGateway('{"kind":"note","confidence":0.3,"title":"x"}')
    clf3 = dispatch_mod.Classifier(gw3)
    clf3.routed.connect(got.append)
    clf3.classify("今天和张总聊了 FFR")
    _dispatch_wait(40)
    assert got and got[0].kind == "ask" and got[0].confidence == 0.0, got

    # 超时（CD-5）：30ms 内没有终态 → 回退
    old = dispatch_mod.CLASSIFY_TIMEOUT_MS
    dispatch_mod.CLASSIFY_TIMEOUT_MS = 30
    try:
        got.clear()
        gw4 = _DispatchGateway(emit=False)
        clf4 = dispatch_mod.Classifier(gw4)
        clf4.routed.connect(got.append)
        clf4.classify("今天和张总聊了 FFR")
        _dispatch_wait(150)
        assert got and got[0].kind == "ask" and got[0].decision == "fallback", got
    finally:
        dispatch_mod.CLASSIFY_TIMEOUT_MS = old

    # 输入取样：长材料取「头 + 尾」，末尾指令不能被截掉
    gw5 = _DispatchGateway(emit=False)
    clf5 = dispatch_mod.Classifier(gw5)
    clf5.classify("头" * 600 + "尾" * 100)
    sampled = gw5.calls[0][1]["content"]
    assert "尾" * 10 in sampled, "长输入的末尾指令必须进入分类取样"
    assert len(sampled) <= dispatch_mod.MAX_INPUT_CHARS + 10, len(sampled)
    assert gw5.last_kwargs.get("temperature") == 0.0, "分类必须用确定性温度"
    clf5.cancel()

    # 旧 attempt 的终态必须作废（cancel/被新输入顶掉后再迟到）
    class _ManualTask(QObject):
        done = pyqtSignal(str, dict)
        failed = pyqtSignal(dict)

        def start(self):
            pass

        def stop(self):
            pass

    class _ManualGateway:
        def __init__(self):
            self.tasks = []

        def available(self):
            return True

        def run_once(self, *_a, **_k):
            task = _ManualTask()
            self.tasks.append(task)
            return task

    mgw = _ManualGateway()
    got2 = []
    clf6 = dispatch_mod.Classifier(mgw)
    clf6.routed.connect(got2.append)
    clf6.classify("第一段")
    clf6.classify("第二段")
    mgw.tasks[0].done.emit('{"kind":"note","confidence":0.9,"title":"A"}', {})
    assert got2 == [], "旧 attempt 的终态必须作废"
    mgw.tasks[1].done.emit('{"kind":"memo","confidence":0.9,"title":"B"}', {})
    assert got2 and got2[0].kind == "memo", got2

    # aborted（用户停止 / 超时停表）→ 回退问答
    got2.clear()
    mgw2 = _ManualGateway()
    clf7 = dispatch_mod.Classifier(mgw2)
    clf7.routed.connect(got2.append)
    clf7.classify("第三段")
    mgw2.tasks[0].done.emit("", {"aborted": True})
    assert got2 and got2[0].kind == "ask" and got2[0].decision == "fallback", got2

    # 网关同步抛异常：classify() 返回时不得已同步 settle，回退走下一拍
    class _RaisingGateway:
        def available(self):
            return True

        def run_once(self, *_a, **_k):
            raise RuntimeError("boom")

    got2.clear()
    clf8 = dispatch_mod.Classifier(_RaisingGateway())
    clf8.routed.connect(got2.append)
    clf8.classify("第四段")
    assert got2 == [], "异常回退不得在 classify 调用栈内同步发出"
    _dispatch_wait(40)
    assert got2 and got2[0].kind == "ask" and got2[0].decision == "fallback", got2

    # actions[]：answer + memo 混合
    got.clear()
    gw9 = _DispatchGateway(
        '{"actions":[{"type":"answer","confidence":0.93},'
        '{"type":"memo","confidence":0.86,"title":"交周报","body":"明天交周报"}],"reason":"mixed"}')
    clf9 = dispatch_mod.Classifier(gw9)
    clf9.routed.connect(got.append)
    clf9.classify("明天交周报，顺便告诉我怎么写得快一点")
    _dispatch_wait(40)
    assert got and got[0].kind == "ask", got
    assert [a.type for a in got[0].actions] == ["ask", "memo"], got


def test_dispatch_ingest_notes():
    from PyQt5.QtCore import Qt
    from app.apps.notes.page import NotesPage

    page = NotesPage(make_ctx("notes"))
    try:
        nid, title = page.ingest("FFR 的分歧点在指标口径")
        note = page.repo.get(nid)
        assert note is not None and note["body"] == "FFR 的分歧点在指标口径", note
        assert note["title"] == "FFR 的分歧点在指标口径"

        # 搜索态下新增必须可见（NS-13），否则「存了却消失」
        page.on_search("不存在的词")
        nid2, _ = page.ingest("第二条")
        ids = [page.list.item(i).data(Qt.UserRole + 2) for i in range(page.list.count())]
        assert nid2 in ids, (ids, nid2)
        page.on_search("")

        assert page.discard(nid2) is True
        assert page.repo.get(nid2) is None
    finally:
        page.hide()


def test_dispatch_ingest_memo():
    from app.apps.memo.page import MemoPage

    page = MemoPage(make_ctx("memo"))
    try:
        mid, title = page.ingest("周五前把文档发给张总")
        memo = page.repo.get(mid)
        assert memo["title"] == "周五前把文档发给张总" and memo["body"] == "", memo

        mid2, _ = page.ingest("买牛奶\n顺便买鸡蛋")
        memo2 = page.repo.get(mid2)
        assert memo2["title"] == "买牛奶" and memo2["body"] == "顺便买鸡蛋", memo2

        # 「已完成」筛选下新增未完成条目：必须切到能看见的一档（MM-10）
        page.set_filter("done")
        mid3, _ = page.ingest("回邮件")
        assert page._filter == "open", page._filter
        assert page.repo.get(mid3)["done"] is False

        # 单行超 40 字：标题截断，但标题 + 正文必须还原原文（CD-7 不能丢字）
        long_text = "长" * 100
        mid4, _ = page.ingest(long_text)
        memo4 = page.repo.get(mid4)
        assert len(memo4["title"]) == 40, memo4["title"]
        assert memo4["title"] + memo4["body"] == long_text, "超长单行不得丢正文"
        assert page.discard(mid4) is True

        # 分类给的短标题是首行前缀：首行余下部分进正文，不重复也不丢
        mid5, _ = page.ingest("周五把报告发出去，记得抄送", title="周五把报告发出去")
        memo5 = page.repo.get(mid5)
        assert memo5["title"] == "周五把报告发出去"
        assert memo5["body"] == "，记得抄送", memo5["body"]
        assert page.discard(mid5) is True

        assert page.discard(mid3) is True
        assert page.repo.get(mid3) is None
    finally:
        page.hide()


def test_dispatch_log_no_body():
    from app.core.dispatch import CaptureLog

    path = Path(tempfile.mkdtemp(prefix="ut-dispatch-")) / "dispatch.json"
    log = CaptureLog(path, limit=5)
    for i in range(7):
        log.append(source="quick", kind="note", confidence=0.8, decision="llm",
                   latency_ms=12, text=f"秘密正文 {i}")
    rows = log.entries()
    assert len(rows) == 5, rows
    assert set(rows[0]) == {"ts", "event", "source", "kind", "confidence",
                            "decision", "latency_ms", "text_sha1_12"}, set(rows[0])
    raw = path.read_text("utf-8")
    assert "秘密正文" not in raw and "title" not in raw, "日志不得含正文或标题"

    # 结构合法但不是数组：先备份 .corrupt，再按空数组重建（DT-16）
    import json as _json
    broken = Path(tempfile.mkdtemp(prefix="ut-dispatch-")) / "dispatch.json"
    broken.write_text('{"a": 1}', encoding="utf-8")
    log2 = CaptureLog(broken)
    log2.append(source="quick", kind="ask", confidence=0.0, decision="fallback", text="x")
    assert broken.with_name(broken.name + ".corrupt").exists(), "畸形文件必须留证"
    assert isinstance(_json.loads(broken.read_text(encoding="utf-8")), list)
    broken.write_text('{"b": 2}', encoding="utf-8")
    log2.append(source="quick", kind="ask", confidence=0.0, decision="fallback", text="y")
    assert any(p.name.startswith(broken.name + ".corrupt-") for p in broken.parent.iterdir()), \
        "第二次损坏不得覆盖上一次证据"


def test_dispatch_receipt_and_routing():
    from app.ui.quick_window import QuickWindow

    class _Ctl:
        def __init__(self):
            self.undone = 0
            self.opened = 0
            self.snapshots = []
            self.status = "ok"

        def undo_capture(self, *_a):
            self.undone += 1
            return True, "记一下：FFR 分歧 "

        def open_capture(self, *_a):
            self.opened += 1

        def show_main(self, **_k):
            pass

        def open_queue(self):
            pass

        def cancel_capture(self):
            pass

        def submit_input(self, snap):
            self.snapshots.append(dict(snap))
            return self.status

    ctl = _Ctl()
    w = QuickWindow(ctl)
    try:
        w.show()
        w.show_capture_receipt("note", "FFR 分歧", on_open=ctl.open_capture,
                               on_undo=ctl.undo_capture, text="记一下：FFR 分歧 ")
        assert w._state == "receipt" and w.receipt.isVisible()
        assert "已存为笔记" in w.receipt_label.text()
        assert not w.send.isEnabled(), "回执态输入框已清空，发送键应禁用"

        # 回执期间用户已经在打下一句：6s 超时只能收回报执，不能清掉新输入（W2-R18）
        w.input.setText("下一句")
        w._on_receipt_timeout()
        assert w.input.text() == "下一句" and w._state == "shown", w.input.text()
        assert not w.receipt.isVisible()

        # 回执态 Esc：有文字就保留（W2-R11 / 不丢输入）
        from PyQt5.QtGui import QKeyEvent
        from PyQt5.QtCore import QEvent, Qt
        w.show_capture_receipt("note", "FFR 分歧", on_open=ctl.open_capture,
                               on_undo=ctl.undo_capture, text="记一下：FFR 分歧 ")
        w.input.setText("保留这句")
        w.keyPressEvent(QKeyEvent(QEvent.KeyPress, Qt.Key_Escape, Qt.NoModifier))
        assert w._state == "hidden" and w.input.text() == "保留这句", w.input.text()
        w.show()

        # 撤销：原文回填，并置一次性 force_ask
        w.show_capture_receipt("note", "FFR 分歧", on_open=ctl.open_capture,
                               on_undo=ctl.undo_capture, text="记一下：FFR 分歧 ")
        w._on_receipt_undo()
        assert ctl.undone == 1 and w.input.text() == "记一下：FFR 分歧 ", w.input.text()

        # 失败分支不能丢掉改判标志：重按 Enter 仍应走问答
        ctl.status = "no_model"
        w._do_submit()
        assert w._force_text, "no_model 后必须保留 force_ask"
        assert w.input.text() == "记一下：FFR 分歧", w.input.text()
        ctl.status = "ok"
        w._do_submit()
        assert ctl.snapshots[-1]["force_ask"] is True, ctl.snapshots
        assert w._force_text == "", "成功派发后才结束这次改判"

        w.input.setText("随便一句")
        w.enter_routing()
        assert w._state == "routing" and w.input.isReadOnly()
        w.end_routing()
        assert not w.input.isReadOnly()
    finally:
        w.hide()

    # 同步给出回执时（假网关同栈完成），routing 不得覆盖 receipt
    class _SyncCtl:
        win = None

        def submit_input(self, snap):
            self.win.show_capture_receipt("note", "同步回执", on_open=lambda: None,
                                          on_undo=lambda: (True, snap["question"]),
                                          text=snap["question"])
            return "routing"

    sync_ctl = _SyncCtl()
    w2 = QuickWindow(sync_ctl)
    sync_ctl.win = w2
    try:
        w2.show()
        w2.input.setText("记一下：同步完成")
        w2._do_submit()
        assert w2._state == "receipt", w2._state
        assert w2.receipt.isVisible()
    finally:
        w2.hide()


def test_dispatch_suggestions():
    """答案下方的一键存：按建议显示按钮、点击只发 kind、可收起。"""
    from app.ui.session_window import SessionWindow

    class _C:
        def __init__(self):
            self.ai = None
            self.error_center = type("E", (), {"show": lambda *a, **k: None})()

        def __getattr__(self, _name):
            return lambda *a, **k: None

    w = SessionWindow(_C())
    try:
        w.show()
        w.show_suggestions(("note", "memo"))
        assert w.suggest.isVisible()
        assert w.btn_note.isVisible() and w.btn_memo.isVisible()
        got = []
        w.save_requested.connect(got.append)
        w.btn_note.click()
        assert got == ["note"], got

        w.show_suggestions(("note",))
        assert w.btn_note.isVisible() and not w.btn_memo.isVisible()
        w.hide_suggestions()
        assert not w.suggest.isVisible()
    finally:
        w.hide()


def _dispatch_controller(reply=""):
    """装一个只差 `Controller.__init__` 的控制器：真窗口 + 假网关（只假网络）。"""
    from main import Controller
    from app.core.dispatch import CaptureLog, Classifier
    from app.ui.main_window import MainWindow
    from app.ui.quick_window import QuickWindow

    ctl = object.__new__(Controller)
    ctl.ai = _DispatchGateway(reply)
    ctl.dispatch_log = CaptureLog(Path(tempfile.mkdtemp(prefix="ut-dispatch-")) / "dispatch.json")
    ctl.classifier = Classifier(ctl.ai)
    ctl.classifier.routed.connect(ctl._on_dispatched)
    ctl._pending_input = None
    ctl._suggestion = None
    ctl.main_win = MainWindow(_Ctl())
    ctl.quick_win = QuickWindow(ctl)
    return ctl


def test_dispatch_controller_wiring():
    ctl = _dispatch_controller('{"kind":"note","confidence":0.85,"title":"FFR 分歧"}')
    try:
        page = ctl.main_win._ensure_page("notes")
        ctx_id, _ = page.ingest("上下文标题甲")
        before = len(page.repo.all())
        status = ctl.submit_input({"question": "今天和张总聊了 FFR 的分歧点", "source": "quick"})
        assert status == "routing", status
        assert len(ctl.ai.calls) == 1
        assert "上下文标题甲" in ctl.ai.calls[0][0]["content"], "最近笔记标题应作为分类上下文"
        _dispatch_wait(60)
        notes = page.repo.all()
        assert len(notes) == before + 1, (before, len(notes))
        assert any(n["title"] == "FFR 分歧" for n in notes), "分类给的标题要采用"
        assert ctl.quick_win._state == "receipt"
        assert "已存为笔记" in ctl.quick_win.receipt_label.text()

        # 回执「打开」：切到笔记页并选中
        nid = notes[0]["id"]
        assert ctl.open_capture("note", nid) is True
        assert ctl.main_win._page == "notes"

        ok, text = ctl.undo_capture("note", nid, "今天和张总聊了 FFR 的分歧点",
                                    confidence=0.85, decision="llm", source="quick")
        assert ok and text == "今天和张总聊了 FFR 的分歧点"
        assert ctl.dispatch_log.entries()[-1]["event"] == "undo"
        assert len(page.repo.all()) == before

        # 划词纯文本：只按规则，未命中直接问答，不发起分类（保住「划词提问」）
        ctl.request_dispatch = lambda _snapshot: "ok"
        ctl.ai.calls.clear()
        assert ctl.submit_input({"question": "今天和张总聊了 FFR", "source": "selection"}) == "ok"
        assert ctl.ai.calls == [], "划词未命中前缀不得进入分类"
        assert ctl.dispatch_log.entries()[-1]["source"] == "selection"
        assert ctl.dispatch_log.entries()[-1]["kind"] == "ask"

        # 划词显式前缀：仍然落库，日志 source=selection（DT-17）
        status = ctl.submit_input({"question": "记一下：来自选区的内容", "source": "selection"})
        assert status == "captured"
        rows = page.repo.all()
        assert len(rows) == before + 1
        sel_id = rows[0]["id"]
        assert ctl.dispatch_log.entries()[-1]["source"] == "selection"
        assert ctl.undo_capture("note", sel_id, "记一下：来自选区的内容",
                                source="selection")[0] is True
        assert len(page.repo.all()) == before

        # 问句直达（CD-4）：不发起分类请求
        ctl.ai.calls.clear()
        assert ctl.submit_input({"question": "FFR 现在什么状态？", "source": "quick"}) == "ok"
        assert ctl.ai.calls == [], "问句不得发起分类请求"
        assert ctl.dispatch_log.entries()[-1]["decision"] == "heuristic"

        # force_ask（撤销后按 Enter 改判）：跳过规则，直接问答、不落库
        ctl.ai.calls.clear()
        assert ctl.submit_input({"question": "记一下：不应落库", "source": "quick",
                                 "force_ask": True}) == "ok"
        assert len(page.repo.all()) == before
        assert ctl.ai.calls == []
        last = ctl.dispatch_log.entries()[-1]
        assert last["kind"] == "ask" and last["decision"] == "forced", last
    finally:
        ctl.classifier.cancel()
        ctl.quick_win.hide()
        ctl.main_win.hide()


def test_dispatch_policy_fallback():
    """低置信不落库（CD-6）、无模型回退（CD-12）、强制改判（CD-10）、混合意图。"""
    from app.core.dispatch import Classifier
    ctl = _dispatch_controller('{"kind":"note","confidence":0.3,"title":"x"}')
    try:
        notes = ctl.main_win._ensure_page("notes")
        before = len(notes.repo.all())
        ctl.request_dispatch = lambda _snapshot: "ok"
        status = ctl.submit_input({"question": "今天和张总聊了 FFR 的分歧点", "source": "quick"})
        assert status == "routing", status
        _dispatch_wait(60)
        assert len(notes.repo.all()) == before, "低置信不得落库"
        assert ctl.quick_win._state != "receipt"
        assert ctl._suggestion and "note" in ctl._suggestion["kinds"], "低置信必须留一键存"

        # 无模型：回退问答，且同时给“存为笔记 / 备忘”两个出口（CD-12）
        ctl.ai.available = lambda: False
        ctl.ai.calls.clear()
        before2 = len(notes.repo.all())
        assert ctl.submit_input({"question": "今天和张总聊了 FFR", "source": "quick"}) == "ok"
        assert ctl.ai.calls == [] and len(notes.repo.all()) == before2
        last = ctl.dispatch_log.entries()[-1]
        assert last["kind"] == "ask" and last["decision"] == "fallback", last
        assert set(ctl._suggestion["kinds"]) == {"note", "memo"}

        # force_ask（撤销后 Enter）：跳过规则与分类，不落库
        before3 = len(notes.repo.all())
        assert ctl.submit_input({"question": "记一下：不应落库", "source": "quick",
                                 "force_ask": True}) == "ok"
        assert len(notes.repo.all()) == before3
        assert ctl.dispatch_log.entries()[-1]["decision"] == "forced"

        # 混合意图：answer + note → 只答题，note 变成“一键存”，不自动落库
        ctl.classifier.cancel()
        ctl.ai = _DispatchGateway(
            '{"actions":[{"type":"answer","confidence":0.9},'
            '{"type":"note","confidence":0.9,"title":"混存","body":"混存"}],"reason":"mixed"}')
        ctl.classifier = Classifier(ctl.ai)
        ctl.classifier.routed.connect(ctl._on_dispatched)
        ctl.request_dispatch = lambda _snapshot: "ok"
        ctl.ai.calls.clear()
        before4 = len(notes.repo.all())
        ctl._suggestion = None
        assert ctl.submit_input({"question": "混存，并解释一下", "source": "quick"}) == "routing"
        _dispatch_wait(60)
        assert len(notes.repo.all()) == before4, "混合意图不得自动落库"
        assert ctl._suggestion and "note" in ctl._suggestion["kinds"]
        assert ctl.dispatch_log.entries()[-1]["kind"] == "ask"

        ctl.save_suggestion("note")
        assert len(notes.repo.all()) == before4 + 1
        assert ctl.dispatch_log.entries()[-1]["event"] == "correction"
        assert ctl.undo_capture("note", notes.repo.all()[0]["id"],
                                "混存，并解释一下", source="quick")[0] is True
    finally:
        ctl.classifier.cancel()
        ctl.quick_win.hide()
        ctl.main_win.hide()


def test_dispatch_pending_isolation():
    """新的冷启动输入必须作废旧分类，不让旧结果串到新输入上。"""
    ctl = _dispatch_controller('{"kind":"note","confidence":0.9,"title":"旧输入"}')
    try:
        notes = ctl.main_win._ensure_page("notes")
        before = len(notes.repo.all())
        assert ctl.submit_input({"question": "今天和张总聊了 FFR", "source": "quick"}) == "routing"

        status = ctl.submit_input({"question": "记一下：快速条新输入", "source": "quick"})
        assert status == "captured", status
        assert ctl.quick_win._state == "receipt"

        _dispatch_wait(60)                              # 旧分类迟到：必须作废
        rows = notes.repo.all()
        assert len(rows) == before + 1, rows
        assert rows[0]["title"] == "快速条新输入"
        assert len(ctl.ai.calls) == 1
        assert [e["kind"] for e in ctl.dispatch_log.entries()] == ["note"]
        assert ctl.undo_capture("note", rows[0]["id"], "记一下：快速条新输入",
                                source="quick")[0] is True
    finally:
        ctl.classifier.cancel()
        ctl.quick_win.hide()
        ctl.main_win.hide()


if __name__ == "__main__":
    sys.exit(main())
