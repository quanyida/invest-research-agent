"""Compatibility for agent_eval.investment_audit."""
import sys

if __name__ == "__main__":
    from runpy import run_module
    run_module("agent_eval.answer.investment_audit", run_name="__main__")
else:
    from agent_eval.answer import investment_audit as implementation
    sys.modules[__name__] = implementation
