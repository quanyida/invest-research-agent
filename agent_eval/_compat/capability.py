"""Compatibility for agent_eval.capability."""
import sys

if __name__ == "__main__":
    from runpy import run_module
    run_module("agent_eval.answer.capability", run_name="__main__")
else:
    from agent_eval.answer import capability as implementation
    sys.modules[__name__] = implementation
