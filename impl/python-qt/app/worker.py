"""问答专用工作线程（薄封装）。

请求管线（路由 → 流式 → 失败换模型 → 事件上报）已下沉到 `app/core/ai.py::StreamWorker`，
问答只是它的一个使用者：把「模板 + 历史 + 问题」拼成 messages 即可。
"""
from . import llm
from .core.ai import StreamWorker


class ChatWorker(StreamWorker):
    def __init__(self, question, template, history=None, context=None,
                 provider_id=None, mode=None, parent=None):
        self.question = question
        self.template = template or {}
        messages = llm.build_messages(self.template, question, history, context)
        super().__init__(messages, provider_id=provider_id, mode=mode, parent=parent)
