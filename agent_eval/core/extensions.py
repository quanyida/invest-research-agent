"""Explicit domain composition. Files can reference registered names only."""
from dataclasses import dataclass, field
from typing import Callable

from .evaluator import Evaluator, EvaluatorRegistry, model_judge


@dataclass(frozen=True)
class DomainPack:
    name: str
    evaluators: dict[str, Evaluator] = field(default_factory=dict)
    formats: dict[str, Callable] = field(default_factory=dict)
    project: Callable | None = None
    validate_input: Callable | None = None

    def registry(self, verdicts=None):
        registry = EvaluatorRegistry({"judge": model_judge(verdicts)} if verdicts is not None else None)
        for name, evaluator in self.evaluators.items():
            registry.register(name, evaluator)
        return registry
