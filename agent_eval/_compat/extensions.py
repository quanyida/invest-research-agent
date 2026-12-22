"""Compatibility for agent_eval.extensions."""
import sys
from agent_eval.core import extensions as implementation

sys.modules[__name__] = implementation
