# -*- coding: utf-8 -*-
"""记忆服务的 MCP 工具面（只读）。

五个工具，对应四层的读入口：
  memory_search        L2 notes：用户说过的条件、判断、偏好
  conversation_search  L1 轮次索引：找原话，命中后拿 request_id 去 conversation_read
  session_overview     会话集合事实：讨论过哪些标的、上次结论
  memory_page          V2 兼容主题页
  knowledge_search     L3 V3 Wiki 页面与关系检索

身份不进模型视野：user_id / tenant_id / conversation_id 全部从请求头取，
工具签名里没有这些参数。写入不在这一侧，模型没有写记忆的权限。
"""
from __future__ import annotations

import logging
from typing import Any

from mcp.server.mcpserver import Context, MCPServer
from mcp.types import ToolAnnotations

logger = logging.getLogger(__name__)

# 只读注解不能省：AgentScope 的 MCPTool.check_permissions 拿不到 readOnlyHint
# 会返回 ASK，Agent 停在"等待用户确认"，整轮回答作废。
_READ_ONLY = ToolAnnotations(read_only_hint=True)

_MAX_TOP_K = 20
_deps: dict[str, Any] = {}


def bind(*, store: Any, embedder: Any, v3: Any | None = None) -> None:
    """在 FastAPI 的 lifespan 里注入依赖。"""
    _deps["store"] = store
    _deps["embedder"] = embedder
    _deps["v3"] = v3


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


def _turn(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "request_id": str(row.get("request_id") or ""),
        "conversation_id": str(row.get("conversation_id") or ""),
        "turn": row.get("turn"),
        "user_text": str(row.get("user_text") or ""),
        "assistant_excerpt": str(row.get("assistant_text") or ""),
        "created_at": row.get("created_at"),
        "score": row.get("score"),
        "matched_keyword": bool(row.get("matched_keyword")),
    }


def _empty(hint: str, tried: list[str] | None = None) -> dict[str, Any]:
    """空结果也要交代"试过什么、下一步该怎么做"，否则模型只会说"没找到"。"""
    return {"count": 0, "hits": [], "tried": tried or [], "hint": hint}


INSTRUCTIONS = """投研记忆服务的只读检索面。

- memory_search：长期记忆。用户自述的条件、偏好、约束，以及既往的判断与结论。
- conversation_search：会话轮次索引。找原话、还原当时的上下文；命中的 request_id
  可以交给 conversation_read 取全文。
- session_overview：本会话的集合事实，讨论过哪些标的、上次结论是什么。
- knowledge_search：L3 Wiki 页面与关系；需要主题综合理解时调用。
- memory_page：V2 兼容读取，V3 新页面优先使用 knowledge_search。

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
        logger.info("mcp memory_search user=%s query=%r", user_id, (query or "")[:60])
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
            "mcp conversation_search user=%s conv=%s scope=%s query=%r",
            user_id, header_conv, scope, (query or "")[:60],
        )
        if not user_id or not tenant_id:
            return {"count": 0, "hits": [], "error": "缺少用户或租户身份"}
        store, embedder = _deps.get("store"), _deps.get("embedder")
        if store is None or embedder is None:
            return {"count": 0, "hits": [], "error": "记忆服务未就绪"}

        wide = str(scope or "").strip().lower() == "all"
        conversation_id = None if wide else header_conv
        if not wide and not conversation_id:
            return {"count": 0, "hits": [], "error": "本会话范围下缺少 conversation_id"}

        vector = None
        tried = ["keyword"]
        try:
            vector = await embedder.embed_one(query)
            tried.insert(0, "vector")
        except Exception as exc:  # noqa: BLE001
            logger.warning("mcp conversation_search 向量化失败，退化为关键词: %s", exc)

        try:
            turns = await store.search_turns(
                user_id=user_id,
                tenant_id=tenant_id,
                embedding=vector,
                query=query,
                conversation_id=conversation_id,
                top_k=_clip(top_k),
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("mcp conversation_search 查询失败: %s", exc)
            return {"count": 0, "hits": [], "error": f"检索失败: {exc}"}

        data: dict[str, Any] = {
            "count": len(turns),
            "hits": [_turn(t) for t in turns],
            "tried": tried,
        }
        if not turns:
            data["hint"] = (
                "本会话索引里没有匹配的轮次。若这是首个会话或历史未索引，"
                "让用户重述，不要声称记得。"
                if not wide else
                "该用户的所有会话里都没有匹配轮次，直接说明没找到。"
            )
        return data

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
        store = _deps.get("store")
        if store is None:
            return {"error": "记忆服务未就绪"}
        try:
            overview = await store.conversation_overview(
                user_id=user_id, conversation_id=conversation_id, tenant_id=tenant_id,
            )
            v3 = _deps.get("v3")
            if v3 is not None:
                overview["knowledge_pages"] = await v3.list_knowledge_pages(
                    user_id=user_id, tenant_id=tenant_id, limit=20,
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
        store = _deps.get("store")
        if store is None:
            return {"error": "记忆服务未就绪"}
        v3 = _deps.get("v3")
        key = str(page_key or "").strip()
        try:
            if not key:
                pages = await v3.list_knowledge_pages(user_id=user_id,tenant_id=tenant_id,limit=20) if v3 is not None else []
                if not pages:
                    pages = await store.list_pages(user_id=user_id, limit=20)
                return {
                    "count": len(pages),
                    "pages": [
                        {"page_key": p.get("node_key") or p.get("page_key"), "title": p["title"],
                         "updated_at": p.get("created_at") or p.get("updated_at"),
                         "summary": p.get("summary") or ""}
                        for p in pages
                    ],
                }
            page = await v3.get_knowledge_page(user_id=user_id,tenant_id=tenant_id,node_key=key) if v3 is not None else None
            if page is None:
                page = await store.get_page(user_id=user_id, page_key=key)
        except Exception as exc:  # noqa: BLE001
            logger.warning("mcp memory_page 失败: %s", exc)
            return {"error": f"读页失败: {exc}"}
        if page is None:
            return {"error": f"没有 {key} 这个页", "hint": "先调 memory_page 不带 key 列出已有页"}
        return page

    return server
