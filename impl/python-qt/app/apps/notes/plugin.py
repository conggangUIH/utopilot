"""笔记应用入口：宿主只经此文件接触本应用（PRD APP-R2）。"""
from ...core.plugin import AppPlugin


def create_plugin(manifest):
    return NotesPlugin(manifest)


class NotesPlugin(AppPlugin):
    def create_page(self, ctx):
        from .page import NotesPage
        return NotesPage(ctx)

    # 切页时强制落盘（NS-4），避免「切走再切回」丢最后 800ms 的输入
    def on_activate(self, page):
        if hasattr(page, "on_activate"):
            page.on_activate()

    def on_deactivate(self, page):
        if hasattr(page, "on_deactivate"):
            page.on_deactivate()
