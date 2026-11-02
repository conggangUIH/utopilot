"""__APP_NAME__ 应用入口（脚手架生成，PRD APP-R2）。"""
from ...core.plugin import AppPlugin


def create_plugin(manifest):
    return AppPluginImpl(manifest)


class AppPluginImpl(AppPlugin):
    def create_page(self, ctx):
        from .page import AppPage
        return AppPage(ctx)

    def on_activate(self, page):
        if hasattr(page, "on_activate"):
            page.on_activate()

    def on_deactivate(self, page):
        if hasattr(page, "on_deactivate"):
            page.on_deactivate()
