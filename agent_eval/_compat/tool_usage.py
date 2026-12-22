"""Compatibility for agent_eval.tool_usage."""
import sys
from agent_eval.answer import tool_usage as implementation

sys.modules[__name__] = implementation
