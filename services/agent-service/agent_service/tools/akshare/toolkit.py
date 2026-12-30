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

from .official import discover, official_registry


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
        self.selector = None
        self.pending_requirements = []
        self.lock = asyncio.Lock()
        self.total_limit = _limit("INVESTMENT_DATA_TOOL_MAX_ACTIVE", 14, 1, 32)
        self.initial_limit = _limit("INVESTMENT_DATA_TOOL_INITIAL_LIMIT", 6, 1, self.total_limit)
        self.extension_limit = _limit("INVESTMENT_DATA_TOOL_EXTENSION_LIMIT", 4, 1, self.total_limit)

    async def activate(self, query, initial=False):
        async with self.lock:
            started = perf_counter()
            cap = min(self.total_limit - len(self.active), self.initial_limit if initial else self.extension_limit)
            if cap <= 0:
                return [], True
            from agent_service.agents.otel_tracing import discovery_stage
            names = []
            found = 0
            selected_mode = initial and getattr(self.ctx.settings, "investment_tool_selector_enabled", False)
            available = {name: value for name, value in self.definitions.items()
                         if name not in self.ctx.allowed_tools and name not in self.ctx.mcp_policies}
            search_limit = min(20, self.ctx.settings.investment_tool_selector_candidates) if selected_mode else cap
            scores = {}
            groups, already, lookup_count = [], [], 0
            requirement_info = {}
            improved_mode = getattr(self.ctx.settings, "investment_tool_selector_enabled", False)
            def recorded_lookup(part, **kwargs):
                rows = self.lookup(part, **kwargs)
                for n, score in zip(rows["接口名"], rows["匹配分"]):
                    if n in self.definitions:
                        scores[n] = max(scores.get(n, 0), float(score))
                return rows
            search_start = perf_counter()
            coarse = None
            if selected_mode:
                from . import catalog_recall
                if catalog_recall.enabled(self.ctx.settings, query, getattr(self.ctx, "selector_history", ())):
                    with discovery_stage(self.ctx, "jev_catalog_recall", initial) as span:
                        names, groups, scores, coarse = await catalog_recall.recall(
                            self.ctx, query, available, search_limit, tuple(self.active))
                        span("invest.discovery.candidate_count", len(names))
                        span("invest.discovery.question_chars", len(query))
                        span("gen_ai.request.model", self.ctx.settings.investment_tool_selector_model)
                        span("invest.selector.input_tool_count", coarse["catalog_count"])
                        span("invest.selector.question_count", coarse["question_count"])
                        span("invest.selector.attempts", coarse["attempts"])
                        span("invest.selector.selected_tool_count", len(names))
                        span("invest.selector.selection_success", coarse["outcome"] != "technical_failure")
                        span("invest.selector.selection_outcome", coarse["outcome"])
                        span("invest.selector.fallback_used", coarse["outcome"] == "technical_failure")
                        for key in ("input_tokens", "output_tokens", "total_tokens"):
                            if type(coarse[key]) is int:
                                span("gen_ai.usage." + key, coarse[key])
                        span("invest.discovery.candidates", json.dumps([
                            {"name": n, "rank": i+1, "score": scores[n]} for i,n in enumerate(names)
                        ], ensure_ascii=False))
                    found = len(names)
            use_catalog = coarse is not None and coarse["outcome"] != "technical_failure"
            if use_catalog:
                recall = [{"name": n, "rank": i+1, "score": scores[n]} for i,n in enumerate(names)]
                requirement_info = {"retrieval_mode": "jev_catalog"}
            else:
                with discovery_stage(self.ctx, "akshare_search", initial) as span:
                    if improved_mode:
                        from .coverage import recall_by_need, requirements, REQUIREMENT_BATCH_LIMIT
                        search_allowed={**available, **{name:self.definitions[name] for name in self.active}}
                        continuing = not initial and query.strip() == _CONTINUE
                        incoming = self.pending_requirements if continuing else requirements(query)
                        pending = incoming[REQUIREMENT_BATCH_LIMIT:]
                        if not continuing:
                            pending = list(dict.fromkeys([p for p in [*self.pending_requirements, *pending] if p not in incoming[:REQUIREMENT_BATCH_LIMIT]]))
                        names,groups,already,lookup_count=await asyncio.to_thread(
                            recall_by_need,query,search_allowed,recorded_lookup,search_limit,
                            active=self.active,extension=not initial,
                            records=tuple(self.ctx.collector.records),clauses=incoming,diagnostics=requirement_info)
                        self.pending_requirements = pending
                        self.ctx.financial_pending_requirements = len(pending)
                        requirement_info["pending_requirement_count"] = len(pending)
                        for key in ("requirement_count", "processed_requirement_count", "deferred_requirement_count", "pending_requirement_count"):
                            span("invest.discovery."+key, requirement_info[key])
                        found=len(names)
                    else:
                        names, found = await asyncio.to_thread(discover, query, available, recorded_lookup, search_limit,
                                                               exclude=self.active)
                    recall = [{"name": n, "rank": i+1, "score": scores.get(n, 0)} for i,n in enumerate(names)]
                    span("invest.discovery.candidates", json.dumps(recall, ensure_ascii=False))
                    span("invest.discovery.candidate_count", len(names))
                    span("invest.discovery.question_chars", len(query))
            search_ms = round((perf_counter() - search_start) * 1000, 2)
            if selected_mode:
                from .selector import select
                from agent_service.agents.otel_tracing import selector_trace
                selector_cap = min(5, cap, self.total_limit - len(self.active), self.ctx.settings.investment_tool_selector_top_k)
                candidates = names
                with selector_trace(self.ctx, self):
                    names, self.selector = await select(self.ctx, available, selector_cap, candidates, tuple(self.active), groups,
                        **({"timeout_override": catalog_recall.fine_timeout(self.ctx.settings)} if use_catalog else {}))
                    if coarse is not None:
                        self.selector["retrieval_mode"] = "jev_catalog" if use_catalog else "akshare_fallback"
                    self.selector.update(recall=recall, search_ms=search_ms, need_groups=groups, lookup_count=lookup_count)
                if coarse is not None:
                    catalog_recall.merge_usage(self.selector, coarse)
                if not names and self.selector.get("fallback_used"):
                    if use_catalog:
                        original_candidates = candidates
                        with discovery_stage(self.ctx, "akshare_search", initial) as span:
                            from .coverage import recall_by_need
                            candidates, groups, _, lookup_count = await asyncio.to_thread(
                                recall_by_need, query, available, recorded_lookup, search_limit,
                                active=self.active, extension=False, records=tuple(self.ctx.collector.records))
                            recall = [{"name": n, "rank": i+1, "score": scores.get(n, 0)}
                                      for i,n in enumerate(candidates)]
                            span("invest.discovery.candidate_count",len(candidates))
                            span("invest.discovery.candidates",json.dumps(recall,ensure_ascii=False))
                        self.selector.update(retrieval_mode="akshare_fallback", coarse_candidates=original_candidates,
                                             recall=recall, need_groups=groups, lookup_count=lookup_count)
                        found = len(candidates)
                    names = candidates[:selector_cap]
                # The immutable definitions were already verified by official_registry.
                with discovery_stage(self.ctx, "tool_deduplication", initial) as span:
                    names = list(dict.fromkeys(names))[:selector_cap]
                    span("invest.discovery.selected_count", len(names))
                with discovery_stage(self.ctx, "official_contract_validation", initial) as span:
                    valid = [name for name in names if name in available and name in candidates]
                    span("invest.discovery.contract_failed", len(names)-len(valid))
                    if len(valid) != len(names):
                        self.selector.update(selection_success=False, fallback_used=True, fallback_reason="registration_empty", selection_outcome="technical_failure")
                        valid = [name for name in candidates if name in available][:selector_cap]
                    names = valid
            policy = self.ctx.mcp_policies[self.query.name]
            tools = []
            for name in names:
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
            with discovery_stage(self.ctx, "dynamic_tool_registration", initial) as span:
                if tools:
                    await self.toolkit.add_tool(tools)
                span("invest.discovery.registered_count", len(tools))
                span("invest.discovery.duplicate_count", len(names)-len(tools))
            if tools:
                for tool in tools:
                    name = tool.name
                    self.ctx.mcp_policies[name] = {**policy, "interface": name}
                    self.ctx.allowed_tools.append(name)
                    if policy["public_research"]:
                        self.ctx.mcp_tool_names = self.ctx.mcp_tool_names | {name}
                    self.active[name] = self.definitions[name].group
            added = [tool.name for tool in tools]
            if initial and self.selector is not None:
                self.selector["registered"] = added
                self.selector["selected_tool_count"] = len(self.selector["selected"])
                self.selector["registered_tool_count"] = len(added)
                if self.selector["selection_success"] and self.selector["selected"] and not added:
                    self.selector.update(selection_success=False, fallback_used=True,
                                         fallback_reason="registration_empty", selection_outcome="technical_failure")
            self.events.append({"phase": "initial" if initial else "extension", "candidate_count": found,
                                "added": added, "active_count": len(self.active), "search_ms": search_ms, "recall": recall,
                                "need_groups": groups, "already_active_candidates": already, "lookup_count": lookup_count,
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
            description="当前工具缺少数据项时，按需求关键词发现更多独立金融工具。已有合适工具时直接调用，不必先搜索。" + (
                "\u9700\u8981\u8865\u53d6\u65f6\u53ea\u641c\u7d22\u7f3a\u5931\u6307\u6807\u3001\u5e02\u573a\u3001\u671f\u95f4\u4e0e\u6240\u9700\u8fd4\u56de\u5b57\u6bb5\u3002\u82e5\u539f\u5de5\u5177\u5931\u8d25\u6216\u5b57\u6bb5\u4e0d\u5339\u914d\uff0c\u660e\u786e\u6307\u51fa\u7f3a\u53e3\uff0c\u52ff\u628a\u6574\u9898\u91cd\u53d1\u3002"
                + " 若有待分批需求，query=continue_pending_requirements 继续。"
                if getattr(self.ctx.settings, "investment_tool_selector_enabled", False) else ""),
            input_schema={"type": "object", "properties": {
                "query": {"type": "string", "minLength": 2, "maxLength": 512,
                          "description": "数据项、市场及报告类型；可用逗号分隔多个需求。"},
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
