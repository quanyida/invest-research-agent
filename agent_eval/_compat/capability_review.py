"""Compatibility for agent_eval.capability_review."""
import sys

if __name__ == "__main__":
    from runpy import run_module
    run_module("agent_eval.answer.capability_review", run_name="__main__")
else:
    from agent_eval.answer import capability_review as implementation
    sys.modules[__name__] = implementation
