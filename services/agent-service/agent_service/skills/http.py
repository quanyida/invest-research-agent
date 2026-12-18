"""Declarative, read-only requests. Endpoint authority stays in deployment config."""
import asyncio
import json
import os
import re
import time
from functools import partial
from urllib.parse import urlsplit

import httpx
from agentscope.message import TextBlock, ToolResultState
from agentscope.permission import PermissionBehavior, PermissionDecision
from agentscope.tool import FunctionTool, ToolChunk, ToolMiddlewareBase
from jsonschema import Draft202012Validator, ValidationError

from agent_service.agents.budget import BudgetExceeded
from agent_service.agents.evidence_collector import ToolOutcome, args_hash

IDENTITY = {"user_id", "tenant_id", "conversation_id"}
FIELDS = {"name", "description", "service", "path", "method", "parameters", "body", "response"}


def parse_operations(config):
    if config.get("version") != 1 or set(config) != {"version", "operations"}:
        raise ValueError("unsupported config")
    ops = {}
    services = connections(None)
    for op in config["operations"]:
        name = op["name"]
        connection = services.get(op["service"], {})
        if f"{op['method']} {op['path']}" not in connection.get("allow", []):
            raise ValueError("service or path not authorized")
        if (not isinstance(op["body"], dict) or set(op) != FIELDS or not re.fullmatch("[a-z][a-z0-9_]{0,63}", name)
                or name in ops or name in {"skill", "reset_tools"} or not op["description"]
                or not re.fullmatch("/[a-zA-Z0-9/_-]+", op["path"]) or "//" in op["path"]
                or op["method"] not in {"GET", "POST"}):
            raise ValueError("invalid operation")
        schema = op["parameters"]
        Draft202012Validator.check_schema(schema)
        props = schema["properties"]
        if any(not isinstance(spec, dict) for spec in props.values()):
            raise ValueError("invalid parameter")
        if (schema["type"] != "object" or schema.get("additionalProperties") is not False
                or IDENTITY.intersection(props) or any(k in json.dumps(schema) for k in ("$ref", "$dynamicRef", "$recursiveRef"))
                or IDENTITY.intersection(op["body"])):
            raise ValueError("invalid schema")
        for value in op["body"].values():
            if isinstance(value, str) and value.startswith("$") and (
                not value.startswith("$args.") or value[6:] not in props
            ):
                raise ValueError("unknown argument")
        if not isinstance(op["response"], dict) or not op["response"] or not all(
            re.fullmatch(r"\$response\.[a-zA-Z0-9_]+", v) for v in op["response"].values()
        ):
            raise ValueError("invalid response mapping")
        ops[name] = op
    if not ops:
        raise ValueError("empty skill")
    return ops


def connections(settings):
    try:
        extra = json.loads(os.getenv("SKILL_SERVICES_JSON") or "{}")
    except ValueError:
        extra = {}
    if not isinstance(extra, dict):
        extra = {}
    return {
        **{key: spec for key, spec in extra.items() if isinstance(spec, dict)
           and isinstance(spec.get("url"), str) and isinstance(spec.get("allow"), list)},
        "tavily": {"url": "https://api.tavily.com", "token_env": "TAVILY_API_KEY",
                   "allow": ["POST /search"]},
        "memory": {"url": getattr(settings, "memory_service_url", ""),
                   "allow": ["POST /v3/search", "POST /v3/knowledge/search",
                             "POST /v3/knowledge/page", "POST /v3/session/overview"]},
        "api": {"url": getattr(settings, "api_service_url", ""),
                "allow": ["POST /internal/v1/messages/search", "POST /internal/v1/messages/by-ids"]},
    }


def source_fields(op):
    private = op["service"] in {"api", "memory"}
    return dict(source_type="skill", tool_id=op["name"],
                source_kind="memory" if private else "web",
                source_kind_label="个人记忆" if private else "网页搜索")


async def request(ctx, op, connection, /, **args):
    service = op["service"]
    headers = {}
    body = {}
    for key, value in op["body"].items():
        if isinstance(value, str) and value.startswith("$args."):
            if value[6:] not in args:
                continue
            value = args[value[6:]]
        body[key] = value
    if service in {"api", "memory"}:
        ids = {key: str(getattr(ctx.run, key, "") or "") for key in IDENTITY}
        if not ids["user_id"] or not ids["tenant_id"]:
            raise PermissionError
        if service == "memory":
            body.update(user_id=ids["user_id"], tenant_id=ids["tenant_id"])
            if op["path"] == "/v3/session/overview":
                body["conversation_id"] = ids["conversation_id"]
        else:
            token = getattr(ctx.settings, "agent_internal_token", "")
            if not token:
                raise PermissionError
            headers = {"x-internal-token": token, "x-user-id": ids["user_id"],
                       "x-tenant-id": ids["tenant_id"]}
            if op["path"].endswith("/search") and body.pop("scope", "current") != "all":
                body["conversation_id"] = ids["conversation_id"]
        if "conversation_id" in body and not body["conversation_id"]:
            raise PermissionError
    elif connection.get("token_env"):
        token = os.getenv(connection["token_env"])
        if not token:
            raise PermissionError
        headers["Authorization"] = "Bearer " + token
    target = connection["url"].rstrip("/") + op["path"]
    options = {"params" if op["method"] == "GET" else "json": body}
    async with httpx.AsyncClient(trust_env=False, follow_redirects=False, timeout=None) as client:
        response = await client.request(op["method"], target, headers=headers, **options)
        data = response.raise_for_status().json()
    if not isinstance(data, dict) or data.get("error") or data.get("status_code", 200) not in (0, 200, "0", "200"):
        raise ValueError("invalid upstream response")
    result = {key: data[path[10:]] for key, path in op["response"].items() if path[10:] in data}
    if not result or (service == "tavily" and not isinstance(result.get("results"), list)):
        raise ValueError("missing result")
    return ToolChunk(content=[], metadata={"data": result}, state=ToolResultState.SUCCESS)


class Audit(ToolMiddlewareBase):
    def __init__(self, ctx, op):
        self.ctx = ctx
        self.private = op["service"] in {"memory", "api"}
        self.fields = source_fields(op)
        self.fields["channel"] = "memory" if self.private else "web"
        self.locks = {}
        self.cache = {}

    async def on_tool_call(self, tool, input_kwargs, next_handler):
        ctx = self.ctx
        start = time.monotonic()
        args = dict(input_kwargs)
        code = "HTTP_ERROR"
        try:
            if tool.name not in ctx.allowed_tools or "read" not in ctx.allowed_permissions:
                raise PermissionError
            ctx.budget.take_tool()
            for key, spec in tool.input_schema["properties"].items():
                if "default" in spec:
                    args.setdefault(key, spec["default"])
            Draft202012Validator(tool.input_schema).validate(args)
            key = args_hash(args)
            timeout = min(ctx.budget.remaining(), getattr(ctx.settings, "tool_timeout_seconds", 30))
            async with asyncio.timeout(timeout), self.locks.setdefault(key, asyncio.Lock()):
                cached = key in self.cache
                if not cached:
                    async for chunk in next_handler(**args):
                        data = chunk.metadata["data"]
                else:
                    data = self.cache[key][0]
            raw = json.dumps(data, ensure_ascii=False)
            if self.private and not cached and any(
                data.get(k) for k in ("hits", "items", "pages", "topics", "last_conclusion",
                                      "knowledge_pages", "discussed_stocks", "turn_count")
            ):
                ctx.memory_hits += 1
                # Only text visible to the model can support a recalled numeric claim.
                ctx.recalled_text.append(raw[:getattr(ctx.settings, "tool_result_limit", 32000)])
            outcome = ToolOutcome("ok", None, None, int((time.monotonic()-start)*1000),
                                  cached, "" if self.private else args.get("query", ""), [],
                                  None if self.private or cached else raw)
            record = ctx.collector.add_outcome(tool.name, {} if self.private else args, outcome, **self.fields)
            if self.private:
                record.observation = "private recall"
            if cached:
                record.observation = self.cache[key][1]
            elif record.status == "ok":
                self.cache[key] = (data, record.observation)
            text = raw if self.private else record.observation
            yield ToolChunk(content=[TextBlock(text=text[:getattr(ctx.settings, "tool_result_limit", 32000)])],
                            state=ToolResultState.SUCCESS if record.status == "ok" else ToolResultState.ERROR)
            return
        except asyncio.CancelledError:
            ctx.collector.add_error(tool.name, {}, "CANCELLED", "CANCELLED",
                                    latency_ms=int((time.monotonic()-start)*1000), **self.fields)
            raise
        except BudgetExceeded as exc:
            code = str(exc)
        except (TimeoutError, httpx.TimeoutException):
            code = "TOOL_TIMEOUT"
        except httpx.HTTPStatusError as exc:
            code = f"HTTP_{exc.response.status_code}"
        except PermissionError:
            code = "TOOL_DENIED"
        except ValidationError:
            code = "INVALID_ARGUMENTS"
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            code = "HTTP_ERROR"
        ctx.collector.add_error(tool.name, {}, code, code,
                                latency_ms=int((time.monotonic()-start)*1000), **self.fields)
        yield ToolChunk(content=[TextBlock(text=code)], state=ToolResultState.ERROR)


def functions(ctx):
    services = connections(ctx.settings)
    for name, op in ctx.operations.items():
        connection = services.get(op["service"], {})
        try:
            url = urlsplit(connection.get("url") or "")
        except ValueError:
            continue
        if (not url.hostname or url.scheme not in {"http", "https"} or url.username or url.query
                or url.fragment or f"{op['method']} {op['path']}" not in connection.get("allow", [])):
            continue
        permitted = name in ctx.allowed_tools and "read" in ctx.allowed_permissions
        yield FunctionTool(
            partial(request, ctx, op, connection), name=name, description=op["description"],
            input_schema=op["parameters"], is_read_only=True,
            permission=PermissionDecision(
                behavior=PermissionBehavior.ALLOW if permitted else PermissionBehavior.DENY,
                message="trusted read-only Skill" if permitted else "read permission required",
            ),
            middlewares=[Audit(ctx, op)],
        )
