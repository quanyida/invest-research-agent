"""Expose a bounded set of verified native FunctionTools per Run."""
import asyncio
from functools import partial
import json
import logging
import os
from time import perf_counter

from agentscope.middleware import MiddlewareBase
from agentscope.message import TextBlock, ToolResultState
from agentscope.permission import PermissionBehavior, PermissionDecision
from agentscope.tool import FunctionTool, ToolChunk, ToolGroup

from .official import official_registry


log = logging.getLogger(__name__)
FALLBACK_GROUP = "investment_data_fallback"
_PLATFORM_PREFIX = "mcp__investment_data__"
_PLATFORM_QUERY = _PLATFORM_PREFIX + "get_data"
_COMPAT = {_PLATFORM_QUERY, _PLATFORM_PREFIX + "search_interfaces", _PLATFORM_PREFIX + "describe_interface"}
_DISCOVER = "discover_financial_tools"
_CONTINUE = "continue_pending_requirements"


def _limit(name, default, minimum, maximum):
    try:
        n = int(os.getenv(name, str(default)))
    except ValueError:
        n = default
    return max(minimum, min(maximum, n))


async def _query(native_query, interface, /, **params):
    # Native MCP transport with the existing end-to-end governance on the
    # independent tool. No AKShare endpoint is ever called by Agent Service.
    return await native_query.call(name=interface, params=params, max_rows=40)


class RunFinancialTools:
    def __init__(self, ctx, query, governance, definitions, lookup):
        self.ctx = ctx
        self.query = query
        self.governance = governance
        self.definitions = definitions
        self.lookup = lookup
        self.active = {}
        self.events = []
        self.skill_audit = None
        self.selector = None  # compatibility for historical eval consumers; never executed
        self.pending_requirements = []
        self.lock = asyncio.Lock()
        self.total_limit = _limit("INVESTMENT_DATA_TOOL_MAX_ACTIVE", 14, 1, 32)
        self.extension_limit = _limit("INVESTMENT_DATA_TOOL_EXTENSION_LIMIT", 4, 1, self.total_limit)

    async def activate(self, query, initial=False):
        """Only runtime, explicit data needs may register independent tools."""
        if initial:
            raise ValueError("Initial financial tool activation has been removed")
        async with self.lock:
            started = perf_counter()
            cap = min(self.total_limit - len(self.active), self.extension_limit)
            if cap <= 0:
                return [], True
            from agent_service.agents.otel_tracing import discovery_stage, safe_discovery_terms
            from .coverage import recall_by_need, requirements, REQUIREMENT_BATCH_LIMIT

            available = {name: value for name, value in self.definitions.items()
                         if name not in self.ctx.allowed_tools and name not in self.ctx.mcp_policies}
            search_allowed = {**available, **{name: self.definitions[name] for name in self.active}}
            scores, search_terms = {}, []
            skills = sorted(self.skill_audit.activated) if self.skill_audit else []
            requirement_info = {}
            def recorded_lookup(part, **kwargs):
                # Keep only safe catalog vocabulary, never the raw user query.
                search_terms.append(safe_discovery_terms(part, self.definitions))
                rows = self.lookup(part, **kwargs)
                for n, score in zip(rows["接口名"], rows["匹配分"]):
                    if n in search_allowed:
                        scores[n] = max(scores.get(n, 0), float(score))
                return rows

            search_start = perf_counter()
            with discovery_stage(self.ctx, "akshare_search", False) as span:
                continuing = query.strip() == _CONTINUE
                incoming = self.pending_requirements if continuing else requirements(query)
                # Leave at most one registration slot per explicit requirement
                # before deferring another batch. A smaller extension cap must
                # not silently drop requirements 5..8 (or any later clauses).
                batch_limit = min(REQUIREMENT_BATCH_LIMIT, cap)
                batch = incoming[:batch_limit]
                pending = incoming[batch_limit:]
                if not continuing:
                    pending = list(dict.fromkeys([p for p in [*self.pending_requirements, *pending]
                                                  if p not in batch]))
                names, groups, already, lookup_count = await asyncio.to_thread(
                    recall_by_need, query, search_allowed, recorded_lookup, cap,
                    active=self.active, extension=True, records=tuple(self.ctx.collector.records),
                    clauses=batch, diagnostics=requirement_info)
                requirement_info.update(requirement_count=len(incoming),
                    processed_requirement_count=len(batch),
                    deferred_requirement_count=len(incoming)-len(batch),
                    requirements_truncated=len(incoming)>len(batch))
                self.pending_requirements = pending
                self.ctx.financial_pending_requirements = len(pending)
                requirement_info["pending_requirement_count"] = len(pending)
                recall = [{"name": n, "rank": i+1, "score": scores.get(n, 0)} for i,n in enumerate(names)]
                for key in ("requirement_count", "processed_requirement_count",
                            "deferred_requirement_count", "pending_requirement_count"):
                    span("invest.discovery." + key, requirement_info[key])
                span("invest.discovery.candidates", json.dumps(recall, ensure_ascii=False))
                span("invest.discovery.candidate_count", len(scores))
                span("invest.discovery.lookup_count", lookup_count)
                span("invest.discovery.question_chars", len(query))
                span("invest.discovery.search_terms", json.dumps(search_terms, ensure_ascii=False))
                span("invest.skill.names", json.dumps(skills))
            search_ms = round((perf_counter() - search_start) * 1000, 2)
            found = len(scores)
            with discovery_stage(self.ctx, "tool_deduplication", False) as span:
                before = len(names)
                names = list(dict.fromkeys(names))[:cap]
                span("invest.discovery.selected_count", len(names))
                span("invest.discovery.duplicate_count", before-len(names) + len(already))
            with discovery_stage(self.ctx, "official_contract_validation", False) as span:
                # Only immutable definitions accepted by official_registry are
                # eligible; candidate names cannot expand the allowlist.
                valid = [name for name in names if name in available]
                span("invest.discovery.contract_failed", len(names)-len(valid))
                span("invest.discovery.selected_count", len(valid))
            policy = self.ctx.mcp_policies[self.query.name]
            tools = []
            with discovery_stage(self.ctx, "independent_tool_generation", False) as span:
                for name in valid:
                    if name in self.ctx.allowed_tools or name in self.ctx.mcp_policies:
                        continue  # add_tool replaces duplicates; never let discovery replace a tool
                    definition = self.definitions[name]
                    tools.append(FunctionTool(
                        partial(_query, self.query, name),
                        name=name, description=definition.description, input_schema=definition.parameters_schema(),
                        is_read_only=True, is_concurrency_safe=False,
                        permission=PermissionDecision(behavior=PermissionBehavior.ALLOW,
                                                      message="Run-scoped read-only financial data tool"),
                        middlewares=[self.governance],
                    ))
                span("invest.discovery.generated_count", len(tools))
            with discovery_stage(self.ctx, "dynamic_tool_registration", False) as span:
                if tools:
                    await self.toolkit.add_tool(tools)
                span("invest.discovery.registered_count", len(tools))
                span("invest.discovery.duplicate_count", len(valid)-len(tools) + len(already))
                span("invest.discovery.registered", json.dumps([tool.name for tool in tools]))
            if tools:
                for tool in tools:
                    name = tool.name
                    self.ctx.mcp_policies[name] = {**policy, "interface": name}
                    self.ctx.allowed_tools.append(name)
                    if policy["public_research"]:
                        self.ctx.mcp_tool_names = self.ctx.mcp_tool_names | {name}
                    self.active[name] = self.definitions[name].group
            added = [tool.name for tool in tools]
            self.events.append({"phase": "extension", "candidate_count": found, "added": added,
                                "active_count": len(self.active), "search_ms": search_ms, "recall": recall,
                                "need_groups": groups, "already_active_candidates": already, "lookup_count": lookup_count,
                                "search_terms": search_terms, "activated_skills": skills,
                                **requirement_info,
                                "elapsed_ms": round((perf_counter() - started) * 1000, 2)})
            return added, len(self.active) >= self.total_limit

    async def _discover(self, query: str):
        """Discover missing independent financial tools by data need."""
        try:
            from agent_service.agents.otel_tracing import discovery_root
            with discovery_root(self.ctx, initial=False):
                names, capped = await self.activate(query)
        except (ValueError, TypeError, OSError, KeyError) as exc:
            log.warning("Local financial interface search failed (%s)", type(exc).__name__)
            return ToolChunk(content=[TextBlock(text="接口发现失败，可使用兼容工具。")], state=ToolResultState.ERROR)
        suffix = (" 还有 %d 项明确需求待分批检索；调用 discover_financial_tools(query='%s') 继续。"
                  % (len(self.pending_requirements), _CONTINUE)) if self.pending_requirements and not capped else ""
        if self.pending_requirements and capped:
            suffix = " 仍有 %d 项需求未完成发现，已达注册上限；请按缺失项使用兼容取数工具。" % len(self.pending_requirements)
        if not names and not capped and self.events and self.events[-1].get("already_active_candidates"):
            return ToolChunk(content=[TextBlock(text="已注册相关接口：" +
                            ", ".join(self.events[-1]["already_active_candidates"]) +
                            "。请使用已有 Schema；若失败或缺字段，请明确所需数据及替代原因。" + suffix)])
        if not names:
            message = "已达到本轮独立工具上限。" if capped else "未发现更多符合白名单和参数契约的工具。"
            return ToolChunk(content=[TextBlock(text=message + "可按需启用兼容取数；不要猜测参数。" + suffix)])
        return ToolChunk(content=[TextBlock(text="下轮可直接调用：" + "、".join(names) + "。已有工具保留。" + suffix)])

    def tool(self):
        return FunctionTool(
            self._discover, name=_DISCOVER,
            description="当前工具缺少数据项时，优先传入已核对的准确 AKShare 接口名（多个逗号分隔）；未知名称、多个指标或候选不适用时先读相关 Skill 的 interface-index.md，按目标字段、市场和期间确认再发现。"
                        "有适用工具直接调用；失败或字段/口径不匹配时才针对缺口补充发现。"
                        "不要重搜整题或整个 Skill 分类。若有待分批需求，query=continue_pending_requirements 继续。",
            input_schema={"type": "object", "properties": {
                "query": {"type": "string", "minLength": 2, "maxLength": 512,
                          "description": "优先准确接口名（多个逗号分隔）；未知时先用相关 Skill 索引核对，再按具体数据项、市场及报告类型发现。"},
            }, "required": ["query"], "additionalProperties": False},
            is_read_only=True, is_concurrency_safe=False,
            permission=PermissionDecision(behavior=PermissionBehavior.ALLOW, message="Local catalog only"),
        )


async def prepare_discovery(ctx, clients, governance):
    platform = next((client for client in clients if client.name == "investment_data"), None)
    if platform is None or "read" not in ctx.allowed_permissions:
        return None
    discovered = await platform.list_tools()
    query = next((tool for tool in discovered if tool.name == _PLATFORM_QUERY), None)
    if query is None:
        return None
    definitions, rejected = await asyncio.to_thread(official_registry)
    if not definitions:
        raise ValueError("No verified AKShare interfaces")
    import akshare as ak
    run = RunFinancialTools(ctx, query, governance, definitions, ak.search)
    run.rejected_count = len(rejected)
    fallback = ToolGroup(name=FALLBACK_GROUP,
                         description="兼容查询：独立工具缺失，或需要翻页、刷新时才开启。",
                         instructions="首选当前已暴露的独立工具；参数不明时查契约，不要猜测。",
                         tools=[tool for tool in discovered if tool.name in _COMPAT])
    local = [tool for tool in discovered if tool.name not in _COMPAT]
    return run, [client for client in clients if client is not platform], local, fallback


class ToolSchemaAudit(MiddlewareBase):
    """Inspect actual outbound schemas; provider does not report schema-only tokens."""
    def __init__(self, discovery):
        self.discovery = discovery
        self.rounds = []
        self.activation_calls = 0

    async def on_model_call(self, agent, input_kwargs, next_handler):
        tools = input_kwargs.get("tools") or []
        names = [x.get("function", {}).get("name") for x in tools]
        active = [name for name in names if name in self.discovery.active]
        self.rounds.append({
            "active_groups": sorted({self.discovery.active[name] for name in active}),
            "active_interfaces": active,
            "schema_count": len(tools),
            "dynamic_schema_count": len(active),
            "schema_bytes": len(json.dumps(tools, ensure_ascii=False, separators=(",", ":")).encode("utf-8")),
            "schema_token_status": "unavailable",
        })
        return await next_handler(**input_kwargs)
