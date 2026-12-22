"""Compatibility for agent_eval.live."""
import sys
from agent_eval.adapters import live as implementation

sys.modules[__name__] = implementation
