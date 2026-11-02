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
from PyQt5.QtWidgets import QApplication             # noqa: E402

app = QApplication.instance() or QApplication([])

from app import config, theme                        # noqa: E402
from app.core import registry                        # noqa: E402
from app.core.ai import AIGateway                    # noqa: E402
from app.core.plugin import AppContext, Manifest, ManifestError  # noqa: E402
from app.core.storage import app_data_dir            # noqa: E402

theme.apply(app, "light")

RESULTS = []


def check(name, fn):
    try:
        fn()
        RESULTS.append((True, name, ""))
        print(f"  ✓ {name}")
    except Exception as e:                           # noqa: BLE001 - 自检需要继续跑完
        RESULTS.append((False, name, f"{type(e).__name__}: {e}"))
        print(f"  ✗ {name}  →  {type(e).__name__}: {e}")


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


def test_ai_panel_no_model_guidance():
    from app.apps.notes.page import NotesPage
    page = NotesPage(make_ctx("notes"))
    page.new_note()
    page.editor.setPlainText("一段待润色的文字")
    page.run_ai("polish")
    task = page.ai._task
    assert task is not None
    ok = wait_until(lambda: not task.is_running, 8)
    assert ok, "AI 面板未在 8s 内结束"
    wait_until(lambda: not page.ai.config_btn.isHidden(), 2)
    assert not page.ai.config_btn.isHidden(), "无模型时未给出「去配置模型」入口"
    page.ai.stop()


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

    def register_hotkeys(self, hk):
        return hk, ""

    def show_main(self, **k):
        pass


def test_main_window_nav_and_search():
    from app.ui.main_window import MainWindow
    w = MainWindow(_Ctl())
    nav = list(w.nav_btns.keys())
    assert nav[:3] == ["chat", "notes", "memo"], nav
    assert nav[3:] == ["fav", "models", "tpl", "set"], nav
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
    print("[4] AI 网关")
    check("网关 parent 容错", test_ai_gateway_parent_tolerance)
    check("无模型降级", test_ai_gateway_no_model)
    check("无模型引导入口", test_ai_panel_no_model_guidance)
    print("[5] 宿主")
    check("导航 / 搜索 / 主题", test_main_window_nav_and_search)
    check("应用反向依赖禁令", test_apps_do_not_depend_on_host)
    check("数据目录隔离", test_data_isolation)

    failed = [r for r in RESULTS if not r[0]]
    print(f"\n结果：{len(RESULTS) - len(failed)}/{len(RESULTS)} 通过")
    for _, name, err in failed:
        print(f"  ✗ {name}: {err}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
