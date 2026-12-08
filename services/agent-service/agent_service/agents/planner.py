"""执行计划：先按注册的 skill 目录决定取哪类数据，再并发去取。

路由的输入不是手写的工具清单，而是 Nacos 物化下来的 skill 目录：skill 的
``name`` / ``description`` 直接取自 ``SKILL.md`` front matter，结构与 AgentScope
``Toolkit(skills_or_loaders=...)`` 渲染出的 ``<agent-skills>`` 提示块一致；每个
skill 下面挂的 ``<servers>`` 来自工具注册表里 ``definition.server`` 的实际取值
和该 server 下的工具名。skill 或 MCP server 增删，提示词跟着变，代码不用动。

模型只输出 ``{skill, server, query}``：选哪个入口、要什么。具体工具和参数由执行
层按注册信息决定（server 精确匹配、JSON Schema 决定必填项），所以工具改名也不
会让路由失效。
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Iterable

from agent_service.infrastructure.llm.client import get_llm_client

logger = logging.getLogger(__name__)

MAX_CALLS = 3
# 执行层会按 schema 自动补的参数。规划与执行共用这一份：
# 规划用它判断"这个入口能不能直连"，执行用它决定"参数补不补得齐"。
FILLABLE_ARGS = frozenset({"query", "size", "time_start", "time_end", "count", "freshness"})
_JSON_BLOCK = re.compile(r"\{.*\}", re.S)
_FENCE = re.compile(r"^```[a-zA-Z]*\s*|\s*```$")


@dataclass(frozen=True)
class PlanCall:
    """一条数据需求：走哪个 skill 的哪个入口、要什么。"""

    server: str
    query: str
    skill: str = ""


@dataclass(frozen=True)
class ExecutionPlan:
    """这一轮打算查什么。``calls`` 为空表示不需要结构化数据。"""

    calls: tuple[PlanCall, ...] = ()
    entity: str = ""
    code: str = ""
    need_text: bool = False
    reason: str = ""
    source: str = "llm"

    def to_route(self, allowed_tools: list[str] | None = None):
        """转成执行器认识的 ``Route``，让下游分支不用改。"""

        from agent_service.agents.router import ANSWER_ONLY, SINGLE_HOP, Route
        from agent_service.agents.tool_hint import fallback_candidates

        if self.calls:
            return Route(SINGLE_HOP, f"plan:{len(self.calls)}call", (), ())
        if self.need_text:
            return Route(
                SINGLE_HOP,
                "plan:text",
                (),
                tuple(fallback_candidates(list(allowed_tools or []))),
            )
        return Route(ANSWER_ONLY, "plan:knowledge", (), ())

    def payload(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "entity": self.entity,
            "code": self.code,
            "need_text": self.need_text,
            "reason": self.reason,
            "calls": [
                {"skill": call.skill, "server": call.server, "query": call.query}
                for call in self.calls
            ],
        }


_SYSTEM_TEMPLATE = """你是取数调度器。读 <agent-skills>，判断回答用户问题要调用哪些取数入口。

<rules>
1. 只能选 <agent-skills> 里出现过的 server，最多 {max_calls} 个，宁少勿多。
2. 每个给一句 query：主体 + 要看什么，主体和指标合计不超过 5 个。
3. 新闻、公告、网页检索的 query 只写「主体 + 1 个关键词」：检索侧是精确匹配，
   堆同义词会 0 命中（「艾艾精工 收购」有结果，「艾艾精工 并购重组传闻 市场消息」为空）。
4. 带 * 的工具需要额外业务参数，执行层补不出来，不要选。
5. 概念题、方法题、不需要外部数据 → calls 为空，need_text 为 true。
6. 不要输出股票/基金代码。你无法核实代码，写错会让下游查错标的；
   需要代码时由执行层按工具接口自己解析。
7. 今天是 {today}。只输出 JSON 对象，不要解释，不要 markdown 代码块。
</rules>

<output_format>
{{"calls": [{{"skill": "ifind-finance-data", "server": "ifind-stock", "query": "艾艾精工 行情 财务 估值"}}], "entity": "", "need_text": false, "reason": ""}}
</output_format>

{skills}"""


def _short_name(name: str) -> str:
    """``mcp__ifind-stock__get_stock_summary`` → ``get_stock_summary``。"""

    text = str(name or "")
    _, sep, tail = text.rpartition("__")
    return tail if sep else text


def _head(name: str) -> str:
    """取名字的第一段，用来判断 server 归哪个 skill：``ifind-stock`` → ``ifind``。"""

    return re.split(r"[-_]", str(name or "").strip().lower())[0]


def server_index(tools: Iterable[Any] | None) -> dict[str, list[str]]:
    """注册表里每个 MCP server 提供了哪些工具。只读注册信息，不写死清单。

    执行层只会补这几类参数；必填项超出这个范围的工具（典型是
    ``discover → call`` 两步协议）在目录里标 ``*``，避免模型选了一个必然跑不通的入口。
    """

    index: dict[str, list[str]] = {}
    for tool in tools or []:
        definition = getattr(tool, "definition", None)
        server = str(getattr(definition, "server", "") or "").strip()
        name = str(getattr(definition, "name", "") or "").strip()
        if not server or not name:
            continue
        schema = getattr(definition, "schema", None) or {}
        required = set(schema.get("required") or ())
        short = _short_name(name)
        if required - FILLABLE_ARGS:
            short += "*"
        index.setdefault(server, []).append(short)
    return {key: sorted(set(value)) for key, value in sorted(index.items())}


def _server_line(server: str, names: list[str]) -> str:
    return f'<server name="{server}">{", ".join(names)}</server>'

def build_skill_catalog(
    tools: Iterable[Any] | None,
    skill_paths: Iterable[str] | None = None,
) -> str:
    """拼出 ``<agent-skills>`` 提示块。

    skill 描述取自注册表（与 AgentScope 的 skill 目录同源），server 与工具名取自
    工具注册表。挂不到任何 skill 的 server 单独列在末尾，避免新增 MCP 之后模型
    看不见它。
    """

    from agent_service.skills.registry import get_skill_registry

    servers = server_index(tools)
    wanted = {str(item) for item in (skill_paths or []) if str(item).strip()}
    try:
        skills = [
            skill
            for skill in get_skill_registry().list()
            if not wanted or skill.directory in wanted
        ]
    except Exception:  # noqa: BLE001 - 目录坏了退化成"只有 server"
        logger.warning("skill catalog unavailable", exc_info=True)
        skills = []

    claimed: set[str] = set()
    blocks: list[str] = ["<agent-skills>"]
    for skill in skills:
        head = _head(skill.name)
        owned = [
            (server, names)
            for server, names in servers.items()
            if head and _head(server) == head
        ]
        claimed.update(server for server, _ in owned)
        lines = [
            "<skill>",
            f"<name>{skill.name}</name>",
            f"<description>{' '.join(skill.description.split())}</description>",
            f"<dir>{skill.directory}</dir>",
        ]
        if owned:
            lines.append("<servers>")
            lines.extend(_server_line(server, names) for server, names in owned)
            lines.append("</servers>")
        lines.append("</skill>")
        blocks.append("\n".join(lines))

    rest = [(server, names) for server, names in servers.items() if server not in claimed]
    if rest:
        blocks.append("<unassigned_servers>")
        blocks.extend(_server_line(server, names) for server, names in rest)
        blocks.append("</unassigned_servers>")

    blocks.append("</agent-skills>")
    return "\n".join(blocks)


def _extract_json(text: str) -> dict[str, Any] | None:
    raw = _FENCE.sub("", (text or "").strip())
    match = _JSON_BLOCK.search(raw)
    if match is None:
        return None
    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def _resolve_server(value: str, known: dict[str, list[str]]) -> str:
    """把模型给的 server 对到注册名上；允许省略前缀（``stock`` → ``ifind-stock``）。"""

    key = str(value or "").strip().lower()
    if not key:
        return ""
    if not known:
        return key
    if key in known:
        return key
    suffix = [item for item in known if item.endswith("-" + key) or item == key]
    if len(suffix) == 1:
        return suffix[0]
    return ""


def parse_plan(
    text: str,
    tools: Iterable[Any] | None = None,
) -> ExecutionPlan | None:
    """解析模型输出。一条取数入口都没命中时返回 None，交给调用方处理。"""

    data = _extract_json(text)
    if data is None:
        return None

    known = server_index(tools)
    raw_calls = [item for item in (data.get("calls") or []) if isinstance(item, dict)]
    calls: list[PlanCall] = []
    for item in raw_calls[:MAX_CALLS]:
        server = _resolve_server(item.get("server") or "", known)
        query = " ".join(str(item.get("query") or "").split())
        if not server or not query:
            continue
        calls.append(
            PlanCall(
                server=server,
                query=query[:200],
                skill=str(item.get("skill") or "")[:60],
            )
        )

    if raw_calls and not calls:
        # 模型给了清单，但一个入口都对不上：目录没同步，不猜。
        logger.warning(
            "planner servers unknown: %s",
            [item.get("server") for item in raw_calls][:5],
        )
        return None

    return ExecutionPlan(
        calls=tuple(calls),
        entity=str(data.get("entity") or "")[:40],
        # 模型给的代码一律不收：实测同一只票它会编成 300596（实际 603580）。
        # 代码由执行层按工具接口解析，规划阶段只负责"查哪类数据"。
        code="",
        need_text=bool(data.get("need_text")),
        reason=str(data.get("reason") or "")[:120],
        source="llm",
    )


async def make_plan(
    question: str,
    tools: Iterable[Any] | None,
    settings: Any,
    *,
    skill_paths: Iterable[str] | None = None,
) -> ExecutionPlan | None:
    """调模型产出一份取数计划；任何失败都返回 None，由调用方回退。"""

    if not (question or "").strip():
        return None
    tools = list(tools or [])
    if not tools:
        return None

    messages = [
        {
            "role": "system",
            "content": _SYSTEM_TEMPLATE.format(
                max_calls=MAX_CALLS,
                today=datetime.now().strftime("%Y-%m-%d"),
                skills=build_skill_catalog(tools, skill_paths),
            ),
        },
        {"role": "user", "content": question[:2000]},
    ]
    logger.debug("plan prompt:\n%s", messages[0]["content"])

    try:
        result = await asyncio.to_thread(
            get_llm_client().complete,
            messages,
            purpose="fast_path_plan",
            temperature=0.0,
            max_tokens=int(getattr(settings, "fast_path_plan_max_tokens", 1024) or 1024),
            timeout=float(
                getattr(settings, "fast_path_plan_timeout_seconds", 45) or 45
            ),
            max_attempts=1,
        )
    except Exception:  # noqa: BLE001 - 规划失败不能影响主流程
        logger.warning("planner call failed", exc_info=True)
        return None

    content = str(getattr(result, "content", "") or "")
    plan = parse_plan(content, tools)
    if plan is None:
        logger.info("planner output unusable: %r", content[:200])
    return plan