"""Collectors only see execution inputs. Bind identity before persisting each row."""
from collections.abc import AsyncIterator
from copy import deepcopy
from typing import Any, Protocol

from .models import Observation, normalize_observation


class RuntimeAdapter(Protocol):
    """A session for one case, yielding one response per input in order."""

    def __call__(self, inputs: list[Any]) -> AsyncIterator[dict]: ...


class Collector(Protocol):
    def collect(self, case_id: str, inputs: list[Any]) -> AsyncIterator[Observation]: ...


async def collect_steps(collector: Collector, case_id: str, inputs: list[Any]):
    count = 0
    async for raw in collector.collect(case_id, deepcopy(inputs)):
        if count >= len(inputs):
            raise ValueError("too many observations: " + case_id)
        obs = normalize_observation(raw)
        identity = dict(case=case_id, step=count, input=inputs[count])
        for key, value in identity.items():
            if key in obs and obs[key] != value:
                raise ValueError(f"{key} mismatch: {case_id}")
        yield obs | identity
        count += 1
    if count != len(inputs):
        raise ValueError("incomplete collection: " + case_id)
