"""Public API, including the original dictionary-based evaluation entry points."""
from .core import (BUILTINS, Collector, RuntimeAdapter, EvaluationResult, Evaluator, EvaluatorRegistry, Observation,
                   Step, TestCase, assess, lookup, mean, model_judge, normalize_case,
                   normalize_observation, result, rule, threshold, validate, weight)
from .core.rubric import bind, validate_mode

# Resolve historical flat imports and python -m entry points only as a fallback.
from pathlib import Path
__path__.append(str(Path(__file__).parent / "_compat"))
