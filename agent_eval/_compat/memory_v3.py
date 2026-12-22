"""Compatibility for agent_eval.memory_v3."""
import sys

if __name__ == "__main__":
    from runpy import run_module
    run_module("agent_eval.memory.v3", run_name="__main__")
else:
    from agent_eval.memory import v3 as implementation
    sys.modules[__name__] = implementation
