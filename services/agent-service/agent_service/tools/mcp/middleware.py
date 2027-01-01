"""Run governance around AgentScope's native MCP execution, without tool wrappers."""
from contextlib import aclosing
import asyncio
import hashlib
import json
import logging
import re
import time
from datetime import datetime, timezone

from agentscope.event import ToolResultEndEvent
from agentscope.message import TextBlock, ToolResultState
from agentscope.tool import ToolChunk, ToolMiddlewareBase
from jsonschema import Draft202012Validator, ValidationError

from agent_service.agents.budget import BudgetExceeded
from agent_service.agents.evidence_collector import ToolOutcome
from agent_service.tools.validators import timeout_seconds
from packages.source_meta.presentation import structured_presentation
from packages.source_meta.source_identity import canonical_url

logger = logging.getLogger(__name__)
_SECRET_KEY = re.compile(
    r"api[_-]?key|token|secret|password|passwd|authorization|credential|cookie|private[_-]?key",
    re.IGNORECASE,
)
_SECRET_TEXT = re.compile(
    r"(?i)(?:\bbearer +\S+|[?&](?:api[_-]?key|token|secret|password|signature)=[^&\s]+)"
    r"|(?i:https?://[^/\s]+:[^/\s]+@)"
)


def _audit_args(value):
    if isinstance(value, dict):
        return {key: "[REDACTED]" if _SECRET_KEY.search(key) else _audit_args(item)
                for key, item in value.items()}
    if isinstance(value, list):
        return [_audit_args(item) for item in value]
    return _SECRET_TEXT.sub("[REDACTED]", value) if isinstance(value, str) else value


def _fields(name, policy):
    result_policy = policy.get("result_policy")
    if result_policy == "investment_data" and policy["tool"] in {"get_data", "read_document"}:
        return dict(channel="mcp", source_type="mcp", tool_id=name, source_kind="structured",
                    source_kind_label="金融数据中台", source_name="金融数据中台")
    channel = "web" if result_policy == "aktools" and policy["tool"] == "get_data" else "catalog"
    return dict(channel=channel, source_type="mcp", tool_id=name, source_kind=channel)


def _error_code(policy, suffix):
    prefix = {"aktools": "AKTOOLS_", "investment_data": "INVESTMENT_DATA_"}.get(policy.get("result_policy"), "")
    return prefix + suffix


def _investment_payload(raw, args, action):
    envelope = json.loads(raw)
    if not isinstance(envelope, dict):
        raise ValueError("Invalid data platform envelope")
    meta, data, quality, source = (
        envelope.get(field) for field in ("meta", "data", "quality", "source")
    )
    if not all(isinstance(value, dict) for value in (meta, data, quality, source)):
        raise ValueError("Invalid data platform envelope fields")
    if quality.get("status") not in {"valid", "empty"}:
        raise ValueError("Invalid data platform quality status")
    provider = str(source.get("provider") or source.get("source") or "investment_data")[:100]
    interface = str(source.get("interface") or meta.get("interface") or action)[:150]
    if action == "get_data" and (interface != args.get("name") or meta.get("interface") != interface):
        raise ValueError("Data platform interface mismatch")
    if action == "read_document" and (
        data.get("document_id") != args.get("document_id") or data.get("type") != "document_excerpt"
    ):
        raise ValueError("Data platform document mismatch")
    url = canonical_url(source.get("url") or source.get("source_url"))
    # The old get_data contract returned the catalog's example URL. Only a
    # declared query-subject link is safe; read_document keeps its real URL.
    link_kind = None
    if action == "get_data":
        url = canonical_url(source.get("source_url")) if source.get("source_link_kind") == "query_subject" else None
        link_kind = "query_subject" if url else None
    title = str(source.get("title") or f"金融数据中台 / {interface}")[:240]
    base = {
        "source_title": title,
        "source_url": url,
        "source_provider": provider,
        "source_interface": interface,
        "source_published_at": source.get("published_at"),
        "source_retrieved_at": meta.get("retrieved_at"),
        "source_reporting_scope": source.get("reporting_scope"),
        "source_currency": source.get("currency"),
        "source_unit": source.get("unit"),
    }
    if action == "get_data":
        base["source_link_kind"] = link_kind
    return envelope, base


def _investment_document_evidences(envelope, base):
    data, src = envelope["data"], envelope["source"]
    for section in data.get("sections") or ():
        if not isinstance(section, dict) or not isinstance(section.get("text"), str):
            raise ValueError("Invalid section")
        body = section["text"].strip()
        if not body:
            continue
        location = section.get("locator")
        if not isinstance(location, dict):
            location = {k: section[k] for k in ("page", "sheet", "line", "row") if section.get(k) is not None}
        page = location.get("page") or section.get("page")
        doc_url = base["source_url"]
        url = doc_url.split("#", 1)[0] + f"#page={page}" if doc_url and type(page) is int and page > 0 else doc_url
        yield {
            **base,
            "source_url": url,
            "source_document_url": doc_url,
            "source_document_title": base["source_title"],
            "_file_reference": data["document_id"],
            "file_sha256": src.get("file_sha256"),
            "file_version": src.get("file_version"),
            "file_location": location,
            "raw_text": body,
            "raw_excerpt": body[:1200],
        }


class MCPGovernance(ToolMiddlewareBase):
    def __init__(self, ctx, *, internal_tools=()):
        self.ctx = ctx
        self.internal_tools = frozenset(internal_tools)

    def _error(self, name, policy, args, code, started):
        record = self.ctx.collector.add_error(
            name, _audit_args(args), code, code,
            latency_ms=int((time.monotonic() - started) * 1000), **_fields(name, policy),
        )
        return ToolChunk(content=[TextBlock(text=record.observation)], state=ToolResultState.ERROR)

    def observe(self, agent, event):
        """Audit arguments blocked by AgentScope before the tool's hook runs."""
        if not isinstance(event, ToolResultEndEvent) or event.metadata.get("mcp_governed"):
            return
        if event.state not in {ToolResultState.ERROR, ToolResultState.DENIED}:
            return
        for msg in reversed(agent.state.context):
            if msg.id != event.reply_id:
                continue
            for call in msg.get_content_blocks("tool_call"):
                if call.id != event.tool_call_id or call.name not in self.ctx.mcp_policies:
                    continue
                policy = self.ctx.mcp_policies[call.name]
                try:
                    args = json.loads(call.input)
                except (TypeError, ValueError):
                    args = {}
                code = "TOOL_NOT_ALLOWED" if event.state == ToolResultState.DENIED else "INVALID_ARGUMENTS"
                self._error(call.name, policy, args if isinstance(args, dict) else {}, code, time.monotonic())
                return
            return

    async def on_tool_call(self, tool, input_kwargs, next_handler):
        name = tool.name
        policy = self.ctx.mcp_policies[name]
        # Toolkit has already repaired the model's JSON arguments; audit
        # and validate what the native tool actually sends to the server.
        args = input_kwargs
        started = time.monotonic()
        limit = int(getattr(self.ctx.settings, "tool_result_limit", 32000))
        try:
            if "read" not in self.ctx.allowed_permissions or (name not in self.ctx.allowed_tools and name not in self.internal_tools):
                raise BudgetExceeded("TOOL_NOT_ALLOWED")
            self.ctx.budget.take_tool()
            Draft202012Validator(tool.input_schema).validate(args)
            result = None
            async with asyncio.timeout(min(self.ctx.budget.remaining(), timeout_seconds(self.ctx, policy["execution"]))):
                async with aclosing(next_handler(**args)) as native:
                    async for item in native:
                        if item.is_last:
                            result = item
            if result is None:
                raise ValueError("Missing native MCP result")
            if result.state in {ToolResultState.DENIED, ToolResultState.INTERRUPTED, ToolResultState.ERROR}:
                code = {
                    ToolResultState.DENIED: "TOOL_NOT_ALLOWED",
                    ToolResultState.INTERRUPTED: "TOOL_INTERRUPTED",
                    ToolResultState.ERROR: _error_code(policy, "UPSTREAM_ERROR"),
                }[result.state]
                chunk = self._error(name, policy, args, code, started)
            else:
                raw = "\n".join(block.text for block in result.content if isinstance(block, TextBlock))
                chunk = self._result(name, policy, args, raw, limit, started)
        except BudgetExceeded as exc:
            chunk = self._error(name, policy, args, str(exc), started)
        except ValidationError:
            chunk = self._error(name, policy, args, "INVALID_ARGUMENTS", started)
        except TimeoutError:
            chunk = self._error(name, policy, args, "TOOL_TIMEOUT", started)
        except Exception as exc:
            logger.warning("MCP %s call failed (%s)", policy["server"], type(exc).__name__)
            chunk = self._error(name, policy, args, _error_code(policy, "MCP_ERROR"), started)
        yield chunk.model_copy(update={"metadata": {"mcp_governed": True}})

    def _result(self, name, policy, args, raw, limit, started):
        if not raw.strip():
            raise ValueError("Empty native MCP payload")
        if policy.get("result_policy") == "investment_data" and policy["tool"] in {"get_data", "read_document"}:
            return self._investment_result(name, policy, args, raw, limit, started)
        fields = _fields(name, policy)
        evidence = None
        if fields["channel"] == "web":
            data = json.loads(raw)
            rows = data["rows"]
            if not isinstance(rows, list) or data["name"] != args.get("name"):
                raise ValueError("Unexpected AKTools result")
            evidence = {
                "source_title": "AKTools / " + data["name"], "empty_result": not rows,
                "source_provider": "AKTools", "source_interface": data["name"],
                "source_snapshot_sha256": hashlib.sha256(raw.encode("utf-8")).hexdigest(),
                # Persist the actual MCP response separately from the bounded model text.
                **({"source_raw_json": raw} if rows else {}),
            }
            try:
                if rows:
                    evidence["presentation"] = structured_presentation(
                        raw, title=data["name"], provider="AKShare", interface=data["name"],
                        fetched_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    )
            except Exception:
                # A display failure does not change the tool state, raw payload or citations.
                logger.warning("AKTools evidence presentation unavailable")
        record = self.ctx.collector.add_outcome(
            name, _audit_args(args), ToolOutcome(
                "ok", evidence, None, int((time.monotonic() - started) * 1000), False, "",
                [policy["server"]], raw[:limit] if evidence is not None else None,
            ), **fields,
        )
        text = record.observation if evidence is not None else raw
        state = ToolResultState.SUCCESS if record.status == "ok" else ToolResultState.ERROR
        return ToolChunk(content=[TextBlock(text=text[:limit])], state=state)

    def _investment_result(self, name, policy, args, raw, limit, started):
        action = policy["tool"]
        # Independent FunctionTools omit the generic MCP "name" argument from
        # their public schemas. Validate the response against the bound endpoint.
        expected = {"name": policy["interface"]} if "interface" in policy else args
        envelope, base = _investment_payload(raw, expected, action)
        data, meta, quality = envelope["data"], envelope["meta"], envelope["quality"]
        elapsed = int((time.monotonic() - started) * 1000)
        cache = meta.get("cache")
        cached = isinstance(cache, dict) and cache.get("hit") is True
        if action == "get_data" and data.get("type") == "document_reference":
            # A result that only identifies documents is not the document itself.
            record = self.ctx.collector.add_outcome(
                name, _audit_args(args), ToolOutcome("ok", None, None, elapsed, cached, "", [policy["server"]], None),
                channel="catalog", source_type="mcp", tool_id=name, source_kind="catalog",
            )
            state = ToolResultState.SUCCESS if record.status == "ok" else ToolResultState.ERROR
            return ToolChunk(content=[TextBlock(text=raw[:limit])], state=state)
        if quality["status"] == "empty" or (data.get("type") in {"table", "time_series"} and not data.get("rows")):
            payloads = [{**base, "empty_result": True}]
            excerpt = raw[:limit]
        elif action == "read_document":
            payloads = list(_investment_document_evidences(envelope, base))
            excerpt = None
            if not payloads:
                payloads = [{**base, "empty_result": True}]
                excerpt = raw[:limit]
        else:
            payloads = [{**base, "source_raw_json": raw,
                         "source_snapshot_sha256": hashlib.sha256(raw.encode("utf-8")).hexdigest()}]
            excerpt = raw[:limit]
            if data.get("type") in {"table", "time_series"} and isinstance(data.get("rows"), list):
                try:
                    table = json.dumps({
                        "columns": data.get("columns") or [], "rows": data["rows"],
                        "total_rows": (data.get("page") or {}).get("total_rows", len(data["rows"])),
                        "returned_rows": len(data["rows"]),
                        "truncated": bool((data.get("page") or {}).get("truncated")),
                    }, ensure_ascii=False)
                    payloads[0]["presentation"] = structured_presentation(
                        table, title=base["source_title"], provider=base["source_provider"],
                        interface=base["source_interface"], fetched_at=meta.get("retrieved_at"),
                    )
                except Exception:
                    logger.warning("Investment data evidence presentation unavailable")

        observations = []
        state = ToolResultState.SUCCESS
        if action == "read_document":
            document_meta = {k: v for k, v in data.items() if k != "sections"}
            observations.append(json.dumps({"data": document_meta, "source": envelope["source"],
                                            "quality": quality}, ensure_ascii=False))
        for evidence in payloads:
            record = self.ctx.collector.add_outcome(
                name, _audit_args(args),
                ToolOutcome("ok", evidence, None, elapsed, cached, "", [policy["server"]], excerpt),
                **_fields(name, policy),
            )
            if action == "read_document" and evidence.get("file_location"):
                prefix = json.dumps({"locator": evidence["file_location"]}, ensure_ascii=False)
                observations.append(prefix + "\n" + record.observation)
            else:
                eid = (record.evidence or {}).get("citation_id")
                structured = action == "get_data" and data.get("type") in {"table", "time_series"}
                if structured and record.status == "ok" and eid and not evidence.get("empty_result"):
                    # Keep the existing ID and facts untouched. A note next to
                    # the observation works in both the native and legacy paths.
                    observations.append(
                        f"引用提示：此表能支持的事实，在该事实后标注 [{eid}]；"
                        "不要用本编号引用未取到或表中不支持的数据。"
                    )
                observations.append(record.observation)
            if record.status != "ok":
                state = ToolResultState.ERROR
        return ToolChunk(content=[TextBlock(text="\n".join(observations)[:limit])], state=state)
