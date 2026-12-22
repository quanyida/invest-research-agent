"""Compatibility for agent_eval.rubric."""
import sys
from agent_eval.core import rubric as implementation

sys.modules[__name__] = implementation
