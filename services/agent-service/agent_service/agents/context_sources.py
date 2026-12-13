"""画像与长期记忆的取数原语。

这两类上下文原先只存在于 AgentScope 的两个中间件里（``UserProfileMiddleware``
``MemoryServiceMiddleware``），快路用不到。中间件是框架钩子，快路没有钩子，
于是同一个人走不同路由会拿到不同厚度的上下文。

把**取数**从**注入**里拆出来：本模块只管发请求、清洗、截断，返回纯文本；
注入方式由调用方决定——AgentScope 塞进 ``state.context``，快路拼进 system
prompt。这样两边读的是同一份数据，只有摆放位置不同。

失败一律 fail-soft：拿不到就当没有，不阻断回答。
"""
from __future__ import annotations

import logging
from typing import Any

import httpx

logger = logging.getLogger(__name__)

# 画像注入头与空画像轻提示，与 AgentScope 侧保持同一份文案。
PROFILE_HEADER = "【用户投资画像】以下内容来自该用户的自述，用于决定回答的组织方式："
PROFILE_EMPTY_HINT = (
    "【用户画像未填写】这位用户还没有填写投资偏好。"
    "只有在本次任务确实需要个性化判断时（例如拿不准该给多深的分析、要不要给多空对比），"
    "才在回答末尾顺带问 1 个最关键的偏好问题；一次只问一个，不要连续追问，"
    "也不要在每次回答里重复询问。"
)
MEMORY_HEADER = "【长期记忆】以下是与当前问题相关的历史记忆，仅供参考，与本次回答冲突时以本次分析为准："


async def fetch_profile_text(
    client: httpx.AsyncClient,
    *,
    base_url: str,
    internal_token: str,
    user_id: str,
    tenant_id: str,
    max_chars: int = 2400,
) -> str:
    """读一条结构化画像，返回可直接注入的文本；空串表示不注入。

    API 侧把画像渲染成 ``rendered`` 一段文本，这里原样用，不做二次拼装——
    渲染规则属于画像定义，不该在 Agent 侧复制一份。
    """

    resp = await client.get(
        f"{base_url.rstrip('/')}/internal/v1/users/{user_id}/profile",
        headers={
            "x-internal-token": internal_token,
            "x-tenant-id": tenant_id,
            "x-user-id": user_id,
        },
    )
    resp.raise_for_status()
    payload: dict[str, Any] = resp.json()
    text = str(payload.get("rendered") or "").strip()
    if not text:
        return ""
    if len(text) > int(max_chars):
        text = text[: int(max_chars)] + "…"
    return text


async def fetch_memory_context(
    client: httpx.AsyncClient,
    *,
    base_url: str,
    user_id: str,
    budget: int = 840,
) -> str:
    """取注入层的记忆索引文本。

    服务端已经按预算拼好（画像摘要 + 主题页索引 + 最近结论），这里不再裁剪，
    也不再做"要不要注入"的判断：注入层就该是每轮都有的、很小的一段。
    失败返回空串，调用方照常只用画像。
    """
    if not base_url:
        return ""
    try:
        resp = await client.get(
            f"{base_url.rstrip('/')}/context",
            params={"user_id": user_id, "budget": int(budget)},
        )
        resp.raise_for_status()
        payload: dict[str, Any] = resp.json()
    except Exception as exc:  # noqa: BLE001 - 注入失败不该影响回答
        logger.warning("memory context 拉取失败 user_id=%s: %s", user_id, exc)
        return ""
    return str(payload.get("text") or "").strip()


async def search_memories(
    client: httpx.AsyncClient,
    *,
    base_url: str,
    user_id: str,
    query: str,
    top_k: int = 5,
    min_score: float | None = 0.45,
    max_item_chars: int = 200,
    kinds: list[str] | None = None,
    ticker: str | None = None,
    tenant_id: str | None = None,
) -> list[str]:
    """按当前问题检索相关长期记忆，返回已截断的条目文本。

    检索而不是全量注入：记忆是跨轮次累积的，全量塞进去既贵又稀释当前问题。
    ``kinds`` / ``ticker`` 是结构化过滤，服务端不支持时会忽略（同一份契约）。
    """

    body: dict[str, Any] = {
        "user_id": user_id,
        "query": (query or "")[:2000],
        "top_k": int(top_k),
    }
    if kinds:
        body["kinds"] = list(kinds)
    if ticker:
        body["topic"] = str(ticker)
    if tenant_id:
        body["tenant_id"] = str(tenant_id)
    if min_score is not None:
        body["min_score"] = float(min_score)
    resp = await client.post(f"{base_url.rstrip('/')}/search", json=body)
    resp.raise_for_status()
    payload: dict[str, Any] = resp.json()

    out: list[str] = []
    for hit in payload.get("hits") or []:
        text = str(hit.get("content") or "").strip()
        if not text:
            continue
        if len(text) > int(max_item_chars):
            text = text[: int(max_item_chars)] + "…"
        out.append(text)
    return out


def render_memory(text: str) -> str:
    return f"{MEMORY_HEADER}\n" + "\n".join(f"- {item}" for item in text.split("\n"))


def render_profile(text: str) -> str:
    if not text:
        return PROFILE_EMPTY_HINT
    return f"{PROFILE_HEADER}\n{text}"
