"""全局热键（基于 keyboard 库），通过 Qt 信号切回主线程。

register() 返回失败的动作名（PRD HK-3：不静默丢弃，明确提示）。
"""
from PyQt5.QtCore import QObject, pyqtSignal


class HotkeyBus(QObject):
    quick = pyqtSignal()
    selection = pyqtSignal()
    main = pyqtSignal()


def _to_combo(acc):
    return (acc or "").lower().replace("control", "ctrl").strip()


class HotkeyManager:
    def __init__(self):
        self.bus = HotkeyBus()
        self._handles = []
        self.failed = None

    def register(self, hotkeys):
        self.unregister_all()
        self.failed = None
        try:
            import keyboard
        except Exception as e:
            print("[hotkeys] keyboard 不可用:", e)
            self.failed = next(iter((hotkeys or {})), None)
            return
        mapping = {"quick": self.bus.quick, "selection": self.bus.selection, "main": self.bus.main}
        for key, acc in (hotkeys or {}).items():
            sig = mapping.get(key)
            if not sig or not acc:
                continue
            try:
                h = keyboard.add_hotkey(_to_combo(acc), lambda s=sig: s.emit())
                self._handles.append(h)
            except Exception as e:
                print("[hotkeys] 注册失败", acc, e)
                self.failed = self.failed or key

    def unregister_all(self):
        try:
            import keyboard
        except Exception:
            self._handles = []
            return
        for h in self._handles:
            try:
                keyboard.remove_hotkey(h)
            except Exception:
                pass
        self._handles = []
