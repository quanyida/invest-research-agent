"""Execution and import adapters. No scorer or production runtime is imported at startup."""
from time import monotonic

from ..core import RuntimeAdapter, normalize_observation


class AgentScopeAdapter:
    """Reuse the project session driver and its optional live hooks."""

    def __init__(self, collectors=None):
        self.collectors = collectors

    def __call__(self, inputs):
        from .live import chat
        return chat(inputs, collectors=self.collectors)


class LiveCollector:
    def __init__(self, adapter: RuntimeAdapter, project=None):
        self.adapter = adapter
        self.project = project

    async def collect(self, case_id, inputs):
        previous = None
        i = 0
        async for row in self.adapter(inputs):
            if i >= len(inputs):
                raise ValueError("too many observations: " + case_id)
            obs = self.project(row, case_id, inputs[i], previous) if self.project else row
            yield normalize_observation(obs)
            previous = row
            i += 1


class HTTPCollector:
    """POST the step input as JSON. An endpoint returns one JSON observation per request."""

    def __init__(self, url):
        self.url = url

    async def collect(self, case_id, inputs):
        import httpx

        async with httpx.AsyncClient(trust_env=False, timeout=60) as client:
            for item in inputs:
                start = monotonic()
                try:
                    response = await client.post(self.url, json=item)
                    obs = normalize_observation(response.raise_for_status().json())
                except (httpx.HTTPError, ValueError) as exc:
                    obs = dict(status="error", error=type(exc).__name__)
                obs.setdefault("wall_ms", round((monotonic() - start) * 1000))
                yield obs


class OfflineCollector:
    """Read flat observations, old grouped rows or project driver exports."""

    def __init__(self, records, *, project=None):
        self.project = project
        self.rows = {}
        for record in records:
            cid = record.get("case", record.get("case_id", record.get("id")))
            if not cid:
                raise ValueError("missing frozen case id")
            rows = record.get("rows")
            if rows is None:
                has_previous = "question" in record and record.get("previous") is not None
                rows = [record["previous"], record] if has_previous else [record]
            if not isinstance(rows, list) or not rows:
                raise ValueError("expected a nonempty rows list")
            for i, row in enumerate(rows):
                if any(row.get(key, cid) != cid for key in ("case", "case_id")):
                    raise ValueError("frozen case mismatch")
                step = row.get("step", i)
                if type(step) is not int or step < 0:
                    raise ValueError("invalid frozen step")
                key = cid, step
                if key in self.rows:
                    raise ValueError("duplicate frozen observation")
                self.rows[key] = row

    def validate(self, cases):
        expected = {(c["id"], i) for c in cases for i in range(len(c["steps"]))}
        if self.rows.keys() - expected:
            raise ValueError("unknown frozen case or step")

    def unpack(self, row):
        return normalize_observation(row)

    async def collect(self, case_id, inputs):
        previous = None
        for i, item in enumerate(inputs):
            row = self.rows.get((case_id, i))
            if not row:
                obs = {"status": "missing"}
            elif "observation" in row:
                if row.get("input") != item:
                    raise ValueError("input mismatch: " + case_id)
                obs = self.unpack(row["observation"])
            elif "question" in row and "input" not in row and "request" not in row and self.project:
                if not isinstance(item, dict) or row["question"] != item.get("question"):
                    raise ValueError("question mismatch: " + case_id)
                obs = self.project(row, case_id, item, previous)
            else:
                obs = self.unpack(row)
                if "input" not in obs:
                    raise ValueError("missing frozen input: " + case_id)
            yield obs
            previous = row


class TraceCollector(OfflineCollector):
    """Import event lists or structured trace exports keyed by case and step."""

    def unpack(self, row):
        data = row.copy()
        trace = data.pop("trace", None)
        if trace is not None:
            fields = {"events": trace} if isinstance(trace, list) else trace
            if not isinstance(fields, dict) or fields.keys() & data.keys():
                raise ValueError("invalid or conflicting trace")
            data.update(fields)
        obs = normalize_observation(data)
        obs.setdefault("status", "observed")
        return obs
