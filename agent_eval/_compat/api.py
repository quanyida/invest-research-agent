"""Compatibility for agent_eval.api."""
import sys
from agent_eval.adapters import api as implementation

sys.modules[__name__] = implementation
