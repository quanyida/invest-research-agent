"""Compatibility for agent_eval.capture."""
import sys
from agent_eval.memory import capture as implementation

sys.modules[__name__] = implementation
