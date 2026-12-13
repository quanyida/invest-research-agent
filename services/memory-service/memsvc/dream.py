# -*- coding: utf-8 -*-
"""记忆整理（dreaming）。

在线写入只能看见当轮，记错的 notes 会被下一个会话当真读取。dreaming 的作用
是把 notes 拿回原文前核对：原文否证的改写或退休，原文支持的合并成页。

一次运行只做三件事，按文章的顺序：
  1. 核对 notes —— 拿 source_request 对应的轮次原文对质
  2. 重写页 —— 把同一主题的结论压成"当前状态"，供注入层引用
  3. 交回水位 —— 断点按时间记，不按 id 列表
不做 wiki、不建页间链接：页数一多，链接就变成死指针，维护成本大于收益。
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import Any

import httpx

logger = logging.getLogger(__name__)

_MAX_NOTE_CHARS = 300
_MAX_PAGE_CHARS = 600
_MAX_TRANSCRIPT_CHARS = 900

SYSTEM_PROMPT = """你是投研记忆整理器。给你一批"在线时写下的记忆"和它们来源的对话原文，
你的任务是对照原文，把记错、过期、或原文根本不支持的记忆改正或删掉，再把同一主题的
结论压成当前状态。

判断规则：
1. 只有原文明确否证时才改。原文没提到不等于错，保持不变。
2. 「改」要写清正确内容，且必须能在原文里找到依据；依据只写半句，不要引用长段。
3. 「删」用于原文与记忆矛盾且无法修正，或这条已被同一主题的其他记忆完全覆盖。
4. 页（page）只整理出现两次以上、或用户明确在跟踪的主题。只聊过一次的标的不建页。
5. 页正文是"现在怎么看"，不写过程、不写数据、不超过 600 字。写不出的宁可不建。
6. 新笔记只在原文里有结论、但现有记忆没覆盖时补，最多 3 条。
7. kind=profile 的用户自述只核对不改写：那是用户对自己的描述，不是可推翻的推断。
8. 改正之后如果与已存在的同主题记忆等价（同一件事、同一结论），直接 retire 旧条，
   不要留两条内容几乎一样的记忆——重复比缺失更占注入预算。

只输出 JSON，不要解释：
{
  "fixes": [{"id": "记忆id", "verdict": "keep|fix|retire",
             "content": "改后的内容（带主语）", "reason": "依据与判断"}],
  "pages": [{"page_key": "stock:NVDA", "page_type": "stock|theme|strategy|profile",
             "title": "标题", "body": "当前状态", "from_memory_ids": ["id"], "delta": "本次改了什么"}],
  "notes": [{"kind": "profile|viewpoint|fact|episode", "content": "一句话",
             "topic": "标的或主题", "dimension": "fundamental|valuation|buy_intent|horizon|risk",
             "stance": "bullish|bearish|neutral", "reason": "依据"}]
}
没有任何要改的就返回空数组，不要为了交差编造。"""


def _build_user_block(notes: list[dict[str, Any]], turns: dict[str, dict[str, Any]]) -> str:
    lines: list[str] = ["【待核对的记忆】"]
    for note in notes:
        lines.append(
            f"- id={note['id']} kind={note['kind']} topic={note.get('topic') or '-'} "
            f"dimension={note.get('dimension') or '-'}\n"
            f"  内容：{note['content']}\n"
            f"  记录理由：{note.get('reason') or '（未写）'}"
        )
        request_id = note.get("source_request")
        turn = turns.get(str(request_id)) if request_id else None
        if turn:
            user_text = str(turn.get("user_text") or "")[:_MAX_TRANSCRIPT_CHARS]
            assistant_text = str(turn.get("assistant_text") or "")[:200]
            lines.append(f"  原文（用户）：{user_text}")
            if assistant_text:
                lines.append(f"  原文（助手前段）：{assistant_text}")
        else:
            lines.append("  原文：取不到（指针悬空），这条只能保持不动")
    return "\n".join(lines)


def _parse(raw: str) -> dict[str, Any]:
    body = (raw or "").strip()
    if body.startswith("```"):
        body = re.sub(r"^```[a-zA-Z]*\s*", "", body)
        body = re.sub(r"\s*```$", "", body).strip()
    start, end = body.find("{"), body.rfind("}")
    if start < 0 or end <= start:
        return {}
    try:
        data = json.loads(body[start : end + 1])
    except json.JSONDecodeError:
        logger.warning("dream: JSON 解析失败 %r", body[:120])
        return {}
    return data if isinstance(data, dict) else {}


async def _complete(
    llm: dict[str, str], messages: list[dict[str, str]], *, timeout: float, max_tokens: int,
) -> str:
    """直接打 OpenAI 兼容的 chat/completions；不引入 SDK。

    ``trust_env=False``：不让系统代理环境变量插手。这条链路跑在离线批里，
    代理抖动一次就会让整批整理作废，直连更快也更稳。
    网络故障重试两次，仍是失败就抛出去——水位不动，下批重跑。
    """
    payload = {
        "model": llm["model"],
        "messages": messages,
        "temperature": 0.0,
        "max_tokens": max_tokens,
    }
    headers = {"Authorization": f"Bearer {llm['api_key']}"}
    url = f"{llm['base_url'].rstrip('/')}/chat/completions"
    last_error: Exception | None = None
    async with httpx.AsyncClient(timeout=timeout, trust_env=False) as client:
        for attempt in range(3):
            try:
                resp = await client.post(url, json=payload, headers=headers)
                resp.raise_for_status()
                data = resp.json()
                choices = data.get("choices") or []
                if not choices:
                    return ""
                return str((choices[0].get("message") or {}).get("content") or "")
            except Exception as exc:  # noqa: BLE001 - 退避后重试
                last_error = exc
                logger.warning("dream LLM 第 %d 次失败: %s", attempt + 1, exc)
                await asyncio.sleep(1.5 * (attempt + 1))
    if last_error is not None:
        raise last_error
    return ""


async def run_user_dream(
    *,
    store: Any,
    embedder: Any,
    llm: dict[str, str] | None,
    user_id: str,
    max_notes: int = 60,
    timeout: float = 90.0,
) -> dict[str, Any]:
    """一个用户的整理。没有 LLM 就只更新水位，不假装整理过。"""
    state = await store.get_dream_state(user_id=user_id)
    since = state.get("last_dream_at")

    notes = await store.memories_since(user_id=user_id, since=since, limit=max_notes)
    if not notes:
        await store.set_dream_state(user_id=user_id, notes="无新增记忆")
        return {"user_id": user_id, "notes": 0, "fixed": 0, "retired": 0, "pages": 0}

    request_ids = [str(n["source_request"]) for n in notes if n.get("source_request")]
    turns = await store.turns_for_requests(user_id=user_id, request_ids=request_ids)

    result: dict[str, Any] = {
        "user_id": user_id, "notes": len(notes),
        "fixed": 0, "kept": 0, "retired": 0, "pages": 0, "added": 0,
    }
    if llm is None:
        logger.warning("dream 跳过（未配置 LLM）user_id=%s notes=%d", user_id, len(notes))
        await store.set_dream_state(user_id=user_id, notes="未配置 LLM，只推进水位")
        return result

    raw = await _complete(
        llm,
        [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": _build_user_block(notes, turns)},
        ],
        timeout=timeout,
        max_tokens=1600,
    )
    data = _parse(raw)

    for fix in data.get("fixes") or []:
        if not isinstance(fix, dict):
            continue
        note_id = str(fix.get("id") or "").strip()
        if not note_id:
            continue
        verdict = str(fix.get("verdict") or "keep").strip().lower()
        if verdict == "fix":
            content = str(fix.get("content") or "").strip()[:_MAX_NOTE_CHARS]
            if content and await store.rewrite_memory(
                memory_id=note_id, user_id=user_id, content=content,
                reason=str(fix.get("reason") or "")[:200],
            ):
                result["fixed"] += 1
        elif verdict == "retire":
            if await store.retire(memory_id=note_id, user_id=user_id):
                result["retired"] += 1
        else:
            result["kept"] += 1

    for page in data.get("pages") or []:
        if not isinstance(page, dict):
            continue
        key = str(page.get("page_key") or "").strip()
        title = str(page.get("title") or "").strip()
        body = str(page.get("body") or "").strip()
        if not key or not title or not body:
            continue
        await store.upsert_page(
            user_id=user_id,
            page_key=key,
            page_type=str(page.get("page_type") or "topic"),
            title=title[:120],
            body=body[:_MAX_PAGE_CHARS],
            meta={"from_memory_ids": page.get("from_memory_ids") or []},
            memory_count=len(page.get("from_memory_ids") or []),
            delta=str(page.get("delta") or "dream 重写"),
        )
        result["pages"] += 1

    for extra in data.get("notes") or []:
        if not isinstance(extra, dict):
            continue
        content = str(extra.get("content") or "").strip()[:_MAX_NOTE_CHARS]
        if not content:
            continue
        try:
            vector = await embedder.embed_one(content)
        except Exception as exc:  # noqa: BLE001 - 向量失败就放弃这条，不落空向量
            logger.warning("dream 补记向量化失败: %s", exc)
            continue
        await store.add_memory(
            user_id=user_id,
            content=content,
            embedding=vector,
            kind=str(extra.get("kind") or "episode"),
            topic=str(extra.get("topic") or ""),
            dimension=str(extra.get("dimension") or ""),
            stance=str(extra.get("stance") or ""),
            reason=str(extra.get("reason") or ""),
            source="agent_generated",
        )
        result["added"] += 1
        # 逐条嵌入，别把 embedding 配额打满
        await asyncio.sleep(0.2)

    last_turn_at = max((t.get("created_at") for t in turns.values()), default=None)
    last_memory_at = notes[-1].get("created_at")
    await store.set_dream_state(
        user_id=user_id,
        last_turn_at=last_turn_at,
        last_memory_at=last_memory_at,
        notes=(
            f"核对 {result['notes']} 条：改 {result['fixed']}，删 {result['retired']}，"
            f"页 {result['pages']}，补记 {result['added']}"
        ),
    )
    logger.info("dream 完成 %s", result)
    return result


async def sweep(
    *,
    store: Any,
    embedder: Any,
    llm: dict[str, str] | None,
    min_new_notes: int = 5,
    idle_hours: int = 3,
) -> list[dict[str, Any]]:
    """跑一批到期的用户。embedding 并发固定为 1，两条之间歇 200ms。"""
    users = await store.due_users(min_new_notes=min_new_notes, idle_hours=idle_hours)
    out: list[dict[str, Any]] = []
    for user in users:
        try:
            out.append(
                await run_user_dream(
                    store=store, embedder=embedder, llm=llm,
                    user_id=str(user["user_id"]),
                )
            )
        except Exception as exc:  # noqa: BLE001 - 一个用户失败不影响其他用户
            logger.warning("dream 失败 user_id=%s: %s", user["user_id"], exc)
        await asyncio.sleep(0.2)
    return out
