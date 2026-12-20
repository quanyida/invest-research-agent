"""画像与长期记忆的取数原语。

画像由 API Service 提供；L4 记忆上下文由 Memory Service V3 提供。AgentScope 与快路共用本模块，避免不同路由拿到不同厚度的上下文。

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
MEMORY_HEADER = (
    "【长期记忆】以下是与当前问题相关的历史记忆，仅供了解偏好与背景，不是当前客观事实；"
    "不得用它替代需要核实的行情、进展或状态。与当前数据不一致时以当前数据为准并说明变化："
)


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
    budget: int | None = None,
    recent_questions: tuple[str, ...] = (),
    tenant_id: str,
    query: str = "",
    task_type: str = "chat",
) -> str:
    """L4 context: compact profile + query-relevant L2/L3, assembled per task."""
    if not base_url or not tenant_id:
        return ""
    try:
        resp = await client.post(
            f"{base_url.rstrip('/')}/v3/context",
            json={"user_id": user_id, "tenant_id": tenant_id, "query": query if len(query) <= 2000 else query[:1000] + " " + query[-999:],
                  "task_type": task_type, "recent_questions": [q[:240] for q in recent_questions[-3:]],
                  **({"budget": budget} if budget is not None else {})},
        )
        resp.raise_for_status()
        payload: dict[str, Any] = resp.json()
    except Exception as exc:  # noqa: BLE001 - 注入失败不该影响回答
        logger.warning("Memory V3 context 拉取失败 (%s)", type(exc).__name__)
        return ""
    return str(payload.get("text") or "").strip()

