"""Compatibility for agent_eval.reference."""
import sys
from agent_eval.answer import reference as implementation

sys.modules[__name__] = implementation
