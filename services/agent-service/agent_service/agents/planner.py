"""执行计划：先决定"要取哪些数据"，再并发去取。

规则路由（``router.classify``）靠关键词白名单判断"要不要取数"，覆盖不到
"分析下某某"这类说法，就会掉进直答档凭空作答。这一步交给模型：它读 skill
给出的数据服务清单，输出"要查哪几类数据"，执行器照单并发取数，再一次成文。

模型不选具体工具、不填工具参数、不负责成文：

- 工具由执行层按 server 映射（``server_type`` 是 skill 里稳定的一层抽象，
  具体工具名会随 MCP 注册版本变，不适合写进模型输出）；
- 参数由执行层按工具 schema 构造，模型只给一句自然语言 query；
- 成文仍走 ``EVIDENCE_SYSTEM_PROMPT``，每个数字必须挂 observation 编号。
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from agent_service.infrastructure.llm.client import get_llm_client

logger = logging.getLogger(__name__)

MAX_CALLS = 3

# skill ``ifind-finance-data`` 里的数据服务清单（server_type）。
# 工商企业（enterprise）刻意不在内：它的两个工具是"先 discover 再 call"的
# 两步协议，第二步的 tool_id 与参数结构要等第一步返回，无法并发下发。
SERVERS: dict[str, str] = {
    "stock": "A股个股：行情走势、财务指标、股东结构、公司资料、风险指标、ESG、重大事件",
    "fund": "公募基金：净值与业绩、基金资料、持仓明细、持有人结构、基金财务",
    "bond": "债券：基本信息、行情、财务与特殊指标",
    "global_stock": "港股与美股：行情、基本资料、财务、公告事件",
    "index": "指数与行业板块：指数行情、成分股、板块数据",
    "edb": "宏观与行业经济指标：GDP、CPI、产量、销量、库存、价格",
    "news": "财经新闻、上市公司公告、热点事件",
    "future": "期货期权：合约资料、行情、持仓",
    "law": "司法案例、法律法规与法条",
}

_JSON_BLOCK = re.compile(r"\{.*\}", re.S)
_FENCE = re.compile(r"^```[a-zA-Z]*\s*|\s*```$")


@dataclass(frozen=True)
class PlanCall:
    """一条数据需求：查哪类数据、要什么。"""

    server: str
    query: str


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
                {"server": call.server, "query": call.query} for call in self.calls
            ],
        }


_SYSTEM_TEMPLATE = """你是投研取数调度器。用户问一个问题，你只判断一件事：为了回答它，需要取哪几类数据。

<rules>
1. 只能从 <data_servers> 里选，最多 {max_calls} 类，宁少勿多；不必覆盖所有方面。
2. 每类给一句 query，写清"主体 + 要看什么"，主体和方面合计不要超过 5 个词。
   例：{{"server": "stock", "query": "艾艾精工 基础信息 财务 估值"}}
3. 概念题、方法题（如"市盈率TTM是什么""DCF 和相对估值的区别"）→ calls 为空，need_text 为 true。
4. 问某个具体公司/标的的数字，或要求分析它 → 选 1-{max_calls} 类，need_text 为 false。
5. 不确定股票代码时 code 留空，只填 entity，绝对不要编造代码。
6. 今天是 {today}。涉及"今天/最新"的，按这个日期理解。
7. 只输出 JSON 对象，不要解释，不要 markdown 代码块。
</rules>

<output_format>
{{"entity": "公司名或空", "code": "股票代码或空", "calls": [{{"server": "stock", "query": "艾艾精工 基础信息 财务 估值"}}], "need_text": false, "reason": "一句话说明依据"}}
</output_format>

<data_servers>
{servers}
</data_servers>"""


def build_catalog() -> str:
    """把数据服务清单拼成一行一个，供 prompt 使用。

    这是 skill 里最稳定的一层：10 个 server_type，不随 MCP 工具增删而变。
    比按工具列目录短一个数量级，也不会因为工具改名而让模型选不中。
    """

    return "\n".join(f"- {key}：{text}" for key, text in SERVERS.items())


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


def parse_plan(text: str, tools: list[Any] | None = None) -> ExecutionPlan | None:
    """解析模型输出。一条 data server 都没命中时返回 None，交给规则兜底。"""

    data = _extract_json(text)
    if data is None:
        return None

    raw_calls = [item for item in (data.get("calls") or []) if isinstance(item, dict)]
    calls: list[PlanCall] = []
    for item in raw_calls[:MAX_CALLS]:
        server = str(item.get("server") or "").strip().lower()
        query = " ".join(str(item.get("query") or "").split())
        if server not in SERVERS or not query:
            continue
        calls.append(PlanCall(server=server, query=query[:200]))

    if raw_calls and not calls:
        # 模型给了清单，但一类数据都对不上：清单没同步，不猜，交回规则。
        logger.warning(
            "planner servers unknown: %s",
            [item.get("server") for item in raw_calls][:5],
        )
        return None

    return ExecutionPlan(
        calls=tuple(calls),
        entity=str(data.get("entity") or "")[:40],
        code=str(data.get("code") or "")[:20],
        need_text=bool(data.get("need_text")),
        reason=str(data.get("reason") or "")[:120],
        source="llm",
    )


async def make_plan(
    question: str,
    tools: list[Any] | None,
    settings: Any,
) -> ExecutionPlan | None:
    """调模型产出一份数据需求清单；任何失败都返回 None，由调用方回退。"""

    if not (question or "").strip():
        return None
    if tools is not None and not tools:
        return None

    messages = [
        {
            "role": "system",
            "content": _SYSTEM_TEMPLATE.format(
                max_calls=MAX_CALLS,
                today=datetime.now().strftime("%Y-%m-%d"),
                servers=build_catalog(),
            ),
        },
        {"role": "user", "content": question[:2000]},
    ]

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
        logger.warning("planner call failed, fallback to rule router", exc_info=True)
        return None

    content = str(getattr(result, "content", "") or "")
    plan = parse_plan(content, tools)
    if plan is None:
        logger.info("planner output unusable: %r", content[:200])
    return plan
