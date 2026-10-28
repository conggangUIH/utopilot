"""划词捕获：向焦点窗口发送 Ctrl+C，读取剪贴板并还原。"""
import time


def capture_selection():
    try:
        from PyQt5.QtWidgets import QApplication
        import keyboard
    except Exception:
        return ""
    cb = QApplication.clipboard()
    prev = cb.text() or ""
    try:
        keyboard.send("ctrl+c")
    except Exception:
        return ""
    time.sleep(0.22)
    sel = cb.text() or ""
    if sel == prev:
        sel = ""
    try:
        cb.setText(prev)
    except Exception:
        pass
    return sel.strip()
