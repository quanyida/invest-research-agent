"""执行编排层：决定一条 run 用哪种执行形态。"""

from agent_service.application.dispatchers.dispatch import dispatch_stream

__all__ = ["dispatch_stream"]
