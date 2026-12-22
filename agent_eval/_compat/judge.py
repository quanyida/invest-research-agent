"""Compatibility for agent_eval.judge."""
import sys
from agent_eval.answer import judge as implementation

sys.modules[__name__] = implementation
