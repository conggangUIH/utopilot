"""备忘录应用入口（PRD APP-R2）。"""
from ...core.plugin import AppPlugin


def create_plugin(manifest):
    return MemoPlugin(manifest)


class MemoPlugin(AppPlugin):
    def create_page(self, ctx):
        from .page import MemoPage
        return MemoPage(ctx)

    def on_activate(self, page):
        if hasattr(page, "on_activate"):
            page.on_activate()

    def on_deactivate(self, page):
        if hasattr(page, "on_deactivate"):
            page.on_deactivate()
