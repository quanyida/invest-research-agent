"""Compatibility for agent_eval.memory_review."""
import sys

if __name__ == "__main__":
    from runpy import run_module
    run_module("agent_eval.memory.review", run_name="__main__")
else:
    from agent_eval.memory import review as implementation
    sys.modules[__name__] = implementation
