# -*- coding: utf-8 -*-
"""记忆服务的 MCP 工具面（只读）。

六个工具，对应四层的读入口：
  memory_search        L2 记忆：用户说过的条件、判断、偏好
  conversation_search  L1 轮次检索：走 Memory DB 的 turn 索引，命中拿 request_id
  conversation_read    L1 原文回读：按 request_id 取完整一问一答
  session_overview     会话集合事实：轮次数、讨论过的标的、上次结论
  knowledge_search     L3 知识节点与关系检索
  memory_page          L3 单页正文

身份不进模型视野：user_id / tenant_id / conversation_id 全部从请求头取，
工具签名里没有这些参数。写入不在这一侧，模型没有写记忆的权限。
"""
from __future__ import annotations

import logging
import os
from typing import Any

from mcp.server.mcpserver import Context, MCPServer
from mcp.types import ToolAnnotations

logger = logging.getLogger(__name__)

# 只读注解不能省：AgentScope 的 MCPTool.check_permissions 拿不到 readOnlyHint
# 会返回 ASK，Agent 停在"等待用户确认"，整轮回答作废。
_READ_ONLY = ToolAnnotations(read_only_hint=True)

_MAX_TOP_K = 20
_deps: dict[str, Any] = {}


def bind(*, store: Any, embedder: Any, v3: Any | None = None,
         api_url: str = "", api_token: str = "") -> None:
    """在 FastAPI 的 lifespan 里注入依赖。

    ``api_url`` / ``api_token`` 用于把"找原话"交回 API Service：
    原文只存在 api_db.messages，记忆库只留引用。
    """
    _deps["store"] = store
    _deps["embedder"] = embedder
    _deps["v3"] = v3
    _deps["api_url"] = str(api_url or "").rstrip("/")
    _deps["api_token"] = str(api_token or "")


async def _api_post(path: str, payload: dict[str, Any], user_id: str,
                    tenant_id: str) -> dict[str, Any]:
    """调 API Service 的内部只读接口。失败一律返回空结构，不抛给模型。"""
    import httpx

    base = str(_deps.get("api_url") or "")
    token = str(_deps.get("api_token") or "")
    if not base or not token:
        return {"count": 0, "items": [], "error": "原文回读未配置（MEMSVC_API_SERVICE_URL / MEMSVC_API_INTERNAL_TOKEN）"}
    try:
        async with httpx.AsyncClient(base_url=base, timeout=20.0) as client:
            resp = await client.post(
                path, json=payload,
                headers={
                    "x-internal-token": token,
                    "x-user-id": user_id,
                    "x-tenant-id": tenant_id,
                },
            )
            resp.raise_for_status()
            return resp.json()
    except Exception as exc:  # noqa: BLE001 - 上游故障不该让模型报异常
        logger.warning("mcp 调 API %s 失败: %s", path, exc)
        return {"count": 0, "items": [], "error": f"原文回读失败: {exc}"}


async def _api_get(path: str, params: dict[str, Any], user_id: str,
                   tenant_id: str) -> dict[str, Any]:
    """GET 版本，用于取会话统计这类轻量数字。"""
    import httpx

    base = str(_deps.get("api_url") or "")
    token = str(_deps.get("api_token") or "")
    if not base or not token:
        return {"error": "原文回读未配置"}
    try:
        async with httpx.AsyncClient(base_url=base, timeout=20.0) as client:
            resp = await client.get(
                path, params=params,
                headers={
                    "x-internal-token": token,
                    "x-user-id": user_id,
                    "x-tenant-id": tenant_id,
                },
            )
            resp.raise_for_status()
            return resp.json()
    except Exception as exc:  # noqa: BLE001
        logger.warning("mcp 调 API %s 失败: %s", path, exc)
        return {"error": f"取会话统计失败: {exc}"}


def _headers(ctx: Context) -> dict[str, str]:
    return {str(k).lower(): str(v) for k, v in dict(ctx.headers or {}).items()}


def _identity(ctx: Context) -> tuple[str, str | None, str | None]:
    headers = _headers(ctx)
    return (
        str(headers.get("x-user-id") or "").strip(),
        str(headers.get("x-tenant-id") or "").strip() or None,
        str(headers.get("x-conversation-id") or "").strip() or None,
    )


def _clip(value: Any, default: int = 5) -> int:
    try:
        return max(1, min(_MAX_TOP_K, int(value)))
    except (TypeError, ValueError):
        return default


def _hit(row: dict[str, Any]) -> dict[str, Any]:
    """notes 收成模型看得懂的窄结构：不带向量、不带内部字段。"""
    kind = str(row.get("kind") or row.get("memory_type") or "")
    return {
        "id": str(row.get("id")),
        "content": str(row.get("content") or ""),
        "kind": kind,
        "topic": row.get("topic") or row.get("subject") or None,
        "dimension": row.get("dimension") or None,
        "stance": row.get("stance") or None,
        "source": row.get("source") or row.get("source_kind"),
        "score": row.get("score") or row.get("rrf_score"),
        "matched_keyword": bool(row.get("matched_keyword")),
        "created_at": row.get("created_at"),
        # 指向产生它的那一轮，可直接交给 conversation_read 取原话
        "request_id": str(row["source_request"]) if row.get("source_request") else None,
        "is_background": kind in ("profile", "user_profile", "investment_preference"),
    }


def _empty(hint: str, tried: list[str] | None = None) -> dict[str, Any]:
    """空结果也要交代"试过什么、下一步该怎么做"，否则模型只会说"没找到"。"""
    return {"count": 0, "hits": [], "tried": tried or [], "hint": hint}


INSTRUCTIONS = """投研记忆服务的只读检索面。

- memory_search：长期记忆。用户自述的条件、偏好、约束，以及既往的判断与结论。
- conversation_search：会话历史全文检索。找原话、还原当时的上下文；命中项带 request_id。
- conversation_read：按 request_id 取完整一问一答。引用原话前用。
- session_overview：本会话的集合事实，讨论过哪些标的、上次结论是什么。
- knowledge_search：L3 知识页与关系；需要主题综合理解时调用。
- memory_page：读单个知识页正文；只在注入内容已给出 page_key 时用。

约定：
1. 返回的都是背景，不是本轮结论。与本次查到的数据冲突时以本次为准，并说明变化。
2. 不要拿对话上下文里的印象当记忆。拿不准就调工具。
3. 查不到就说没查到，不要编"我们之前聊过"。
4. 本轮只谈当前行情、没有历史指代时，不需要调用。"""


def build_server() -> MCPServer:
    server = MCPServer(
        name="memory-service",
        title="投研记忆服务",
        description="长期记忆、会话轮次与主题页的只读检索",
        instructions=INSTRUCTIONS,
    )

    @server.tool(
        description=(
            "检索长期记忆：用户自述的条件、偏好、约束，以及既往的判断与研究结论。\n"
            "只要问题指向当前对话上下文里看不到的早前内容，先调这个。\n"
            "典型问法：「前面我说过的筛选条件」「我之前提到的偏好」「上次的判断」。\n"
            "返回条目的 content 自带主语（「用户认为…」或「助手提出…」），据此区分是谁的观点；"
            "is_background=true 表示这是用户背景而不是本轮结论。\n"
            "topic 可选，写标的代码或主题做精确锚定（如 300866 / 光模块）；"
            "time_from / time_to 用 ISO 日期限定范围。"
        ),
        annotations=_READ_ONLY,
    )
    async def memory_search(
        ctx: Context,
        query: str,
        kinds: list[str] | None = None,
        topic: str | None = None,
        sources: list[str] | None = None,
        time_from: str | None = None,
        time_to: str | None = None,
        top_k: int = 5,
    ) -> dict[str, Any]:
        user_id, tenant_id, _ = _identity(ctx)
        logger.info("mcp memory_search user=%s query_chars=%s", user_id, len(query or ""))
        if not user_id or not tenant_id:
            return {"count": 0, "hits": [], "error": "缺少用户或租户身份，无法检索"}
        store, embedder, v3 = _deps.get("store"), _deps.get("embedder"), _deps.get("v3")
        if store is None or embedder is None:
            return {"count": 0, "hits": [], "error": "记忆服务未就绪"}

        vector = None
        tried = ["keyword"]
        try:
            vector = await embedder.embed_one(query)
            tried.insert(0, "vector")
        except Exception as exc:  # noqa: BLE001 - 向量失败仍可走关键词
            logger.warning("mcp memory_search 向量化失败，退化为关键词: %s", exc)

        try:
            if v3 is not None:
                kind_map={"profile":"user_profile","viewpoint":"user_viewpoint","episode":"episode","fact":"fact"}
                mapped_kinds=[kind_map.get(str(k),str(k)) for k in (kinds or [])]
                hits = await v3.hybrid_search(
                    user_id=user_id, tenant_id=tenant_id, embedding=vector,
                    query=query, top_k=_clip(top_k), kinds=mapped_kinds or None,
                    topic=topic, sources=sources or None, time_from=time_from, time_to=time_to,
                )
            else:
                hits = await store.search(
                    user_id=user_id, tenant_id=tenant_id, embedding=vector, query=query,
                    top_k=_clip(top_k), kinds=kinds or None, topic=topic,
                    sources=sources or None, time_from=time_from, time_to=time_to,
                )
        except Exception as exc:  # noqa: BLE001
            logger.warning("mcp memory_search 查询失败: %s", exc)
            return {"count": 0, "hits": [], "error": f"检索失败: {exc}"}
        if not hits:
            return _empty(
                "这个用户还没有相关记忆。可能是新用户，也可能是这件事从未被记下来——"
                "不要替用户编之前说过什么。",
                tried,
            )
        return {"count": len(hits), "hits": [_hit(h) for h in hits]}

    @server.tool(
        description=(
            "检索 L3 知识表示层：主题 Wiki、个股/行业/策略页面及其关系。\n"
            "当需要跨多个记忆条目理解某个标的、行业或投资策略的当前状态时使用。"
            "返回内容带 evidence 与邻接主题；引用具体历史原话前仍需调用 conversation_read。"
        ),
        annotations=_READ_ONLY,
    )
    async def knowledge_search(ctx: Context, query: str, top_k: int = 5) -> dict[str, Any]:
        user_id, tenant_id, _ = _identity(ctx)
        if not user_id or not tenant_id:
            return {"count": 0, "pages": [], "error": "缺少用户或租户身份"}
        v3, embedder = _deps.get("v3"), _deps.get("embedder")
        if v3 is None or embedder is None:
            return {"count": 0, "pages": [], "error": "Memory V3 未就绪"}
        vector = None
        try:
            vector = await embedder.embed_one(query)
        except Exception as exc:  # noqa: BLE001
            logger.warning("knowledge_search embedding 失败，退化为关键词: %s", exc)
        try:
            pages = await v3.search_knowledge(user_id=user_id,tenant_id=tenant_id,
                query=query,embedding=vector,limit=_clip(top_k))
        except Exception as exc:  # noqa: BLE001
            logger.warning("knowledge_search 失败: %s", exc)
            return {"count": 0, "pages": [], "error": "知识页检索失败"}
        return {"count":len(pages),"pages":[{
            "node_key":p.get("node_key"),"node_type":p.get("node_type"),
            "title":p.get("title"),"summary":p.get("summary"),"body":p.get("body"),
            "evidence":p.get("evidence") or [],"related":p.get("neighbors") or []
        } for p in pages]}

    @server.tool(
        description=(
            "在会话历史里检索轮次，召回用户原话与当时的回答前段。\n"
            "用途是「找原话」「还原当时怎么说的」；命中项带 request_id，"
            "需要完整原文时交给 conversation_read。\n"
            "找条件、标准、偏好、结论时改用 memory_search，那里已经整理成一句话。\n"
            "scope='current'（默认）只看本会话，scope='all' 看该用户所有会话。"
        ),
        annotations=_READ_ONLY,
    )
    async def conversation_search(
        ctx: Context,
        query: str,
        scope: str = "current",
        top_k: int = 5,
    ) -> dict[str, Any]:
        user_id, tenant_id, header_conv = _identity(ctx)
        logger.info(
            "mcp conversation_search user=%s conv=%s scope=%s query_chars=%s",
            user_id, header_conv, scope, len(query or ""),
        )
        if not user_id or not tenant_id:
            return {"count": 0, "hits": [], "error": "缺少用户或租户身份"}
        wide = str(scope or "").strip().lower() == "all"
        if not wide and not header_conv:
            return {"count": 0, "hits": [], "error": "本会话范围下缺少 conversation_id"}
        if not query.strip():
            return {"count": 0, "hits": []}
        v3, embedder = _deps.get("v3"), _deps.get("embedder")
        conversation_id = None if wide else header_conv
        limit = _clip(top_k)
        hits = []
        tried = []
        if v3 is not None and os.getenv("MEMSVC_L1_SEARCH_ENABLED", "1") != "0":
            tried.append("turn_index")
            vector = None
            try:
                vector = await embedder.embed_one(query)
            except Exception:
                logger.warning("L1 向量不可用，使用关键词")
            try:
                rows = await v3.search_transcript_turns(
                    user_id=user_id, tenant_id=tenant_id, query=query, embedding=vector,
                    conversation_id=conversation_id, limit=limit)
                hits = [{**row, "snippet": row["index_text"][:320]} for row in rows]
                for hit in hits:
                    del hit["index_text"]
            except Exception:
                logger.warning("L1 索引查询失败，回退到 API 历史检索")
        # Include old turns during the transition, even when dense recall fills top_k.
        tried.append("history_search")
        data = await _api_post("/internal/v1/messages/search",
            {"query": query, "conversation_id": conversation_id, "limit": limit}, user_id, tenant_id)
        if data.get("error") and not hits:
            return {"count": 0, "hits": [], "error": data["error"]}
        merged = {}
        history = data.get("items") or []
        for i in range(max(len(history), len(hits))):
            for pool in (history, hits):
                if i < len(pool) and pool[i].get("request_id"):
                    merged.setdefault(pool[i]["request_id"], pool[i])
        hits = list(merged.values())[:limit]
        if not hits:
            return {
                "count": 0,
                "hits": [],
                "hint": (
                    "本会话里没有匹配的轮次。若这是新会话或那轮没被索引，"
                    "让用户重述，不要声称记得。"
                    if not wide else
                    "该用户所有会话里都没有匹配轮次，直接说明没找到。"
                ),
            }
        return {"count": len(hits), "hits": hits, "tried": tried}

    @server.tool(
        description=(
            "按 request_id 回读一轮对话的完整原文（用户提问 + 助手回答）。\n"
            "conversation_search 或 memory_search 返回的 request_id 直接传进来；"
            "引用具体原话、核对当时说法时用。不要用它做检索。"
        ),
        annotations=_READ_ONLY,
    )
    async def conversation_read(
        ctx: Context,
        request_id: str = "",
        limit: int = 4,
    ) -> dict[str, Any]:
        user_id, tenant_id, _ = _identity(ctx)
        key = str(request_id or "").strip()
        if not user_id or not tenant_id:
            return {"count": 0, "items": [], "error": "缺少用户或租户身份"}
        if not key:
            return {"count": 0, "items": [], "error": "request_id 必填"}
        data = await _api_post(
            "/internal/v1/messages/by-ids",
            {"request_ids": [key], "limit": max(1, min(20, int(limit or 4)))},
            user_id, tenant_id,
        )
        items = data.get("items") or []
        return {
            "count": len(items),
            "items": [
                {
                    "role": item.get("role"),
                    "content": item.get("content"),
                    "turn": item.get("turn"),
                    "created_at": item.get("created_at"),
                }
                for item in items
            ],
            **({"error": data["error"]} if data.get("error") else {}),
        }

    @server.tool(
        description=(
            "取本会话的事实概览：轮次数、讨论过的标的与主题、上一次的结论、"
            "以及该用户的主题页清单。\n"
            "用于「前面讨论的个股还有哪些」这类集合问题——这里直接给集合，"
            "不需要检索，也不要靠回忆汇总。"
        ),
        annotations=_READ_ONLY,
    )
    async def session_overview(ctx: Context) -> dict[str, Any]:
        user_id, tenant_id, conversation_id = _identity(ctx)
        logger.info("mcp session_overview user=%s conv=%s", user_id, conversation_id)
        if not user_id or not tenant_id or not conversation_id:
            return {"error": "缺少用户、租户身份或会话标识"}
        v3 = _deps.get("v3")
        if v3 is None:
            return {"error": "记忆服务未就绪"}
        try:
            overview = await v3.conversation_overview(
                user_id=user_id, tenant_id=tenant_id, conversation_id=conversation_id,
            )
            overview["knowledge_pages"] = await v3.list_knowledge_pages(
                user_id=user_id, tenant_id=tenant_id, limit=20,
            )
            # 轮次数不在记忆库：会话索引随 transcript_refs 一起删掉了，回 AGI 侧真源取。
            stats = await _api_get(
                f"/internal/v1/conversations/{conversation_id}/stats", {}, user_id, tenant_id,
            )
            if not stats.get("error"):
                overview["turn_count"] = stats.get("turn_count")
                overview["last_turn_at"] = stats.get("last_message_at")
            from .v3.semantics import user_stock_mentions

            history = await _api_get(
                f"/internal/v1/conversations/{conversation_id}/history", {"limit": 100}, user_id, tenant_id,
            )
            overview["discussed_stocks"] = user_stock_mentions(history.get("items") or [])
            overview["stock_mention_scan_complete"] = (
                not history.get("error") and "items" in history and not history.get("has_more")
            )
            return overview
        except Exception as exc:  # noqa: BLE001
            logger.warning("mcp session_overview 失败: %s", exc)
            return {"error": f"取概览失败: {exc}"}

    @server.tool(
        description=(
            "读主题页：给 page_key（如 stock:NVDA、strategy:筛选条件）返回该主题的"
            "当前完整结论与最近变更。\n"
            "只在注入内容里已经出现这个 page_key、需要细节时调用；"
            "不要凭猜的 key 调。给空 key 则列出该用户现有页。"
        ),
        annotations=_READ_ONLY,
    )
    async def memory_page(ctx: Context, page_key: str = "") -> dict[str, Any]:
        user_id, tenant_id, _ = _identity(ctx)
        if not user_id or not tenant_id:
            return {"error": "缺少用户或租户身份"}
        v3 = _deps.get("v3")
        if v3 is None:
            return {"error": "记忆服务未就绪"}
        key = str(page_key or "").strip()
        try:
            if not key:
                pages = await v3.list_knowledge_pages(user_id=user_id, tenant_id=tenant_id, limit=20)
                return {
                    "count": len(pages),
                    "pages": [
                        {"page_key": p.get("node_key"), "title": p["title"],
                         "updated_at": p.get("created_at"), "summary": p.get("summary") or ""}
                        for p in pages
                    ],
                }
            page = await v3.get_knowledge_page(user_id=user_id, tenant_id=tenant_id, node_key=key)
        except Exception as exc:  # noqa: BLE001
            logger.warning("mcp memory_page 失败: %s", exc)
            return {"error": f"读页失败: {exc}"}
        if page is None:
            return {"error": f"没有 {key} 这个页", "hint": "先调 memory_page 不带 key 列出已有页"}
        return page

    return server
