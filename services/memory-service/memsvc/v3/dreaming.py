from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
from typing import Any

import httpx

logger = logging.getLogger(__name__)

SYSTEM = """你是长期投研 Agent 的离线记忆整理器。输入包含不可变的 L2 原子记忆，以及 API Service 按 request_id 回读的原始对话。
必须先核验来源，再整理知识。不得把助手观点写成用户偏好，不得把历史观点伪装成当前事实。

任务：
0) 先阅读 existing_knowledge_pages。已有主题页优先复用 node_key 并输出更新后的完整页面；只有确实是新主题时才新建 node_key。页面应整合旧知识与本批新证据，保留时间范围、观点冲突和不确定性，不要只把本批记忆简单拼接。若有 stale_items，必须移除 retracted 条目；对 superseded 条目使用 replacement_item_id 对应的新版本，不能继续引用旧版本。没有剩余有效证据的页面不要输出，由调用方归档。
1) fixes：只有原文明确否证或纠正时才 fix；原文明确证明不成立且无法修正时才 retract；原文没有提到不等于否证，保持不变。user_profile / investment_preference 只能由用户明确自述，不得用助手内容修正。
2) nodes：将跨轮次仍有价值的内容组织成 Wiki 式主题页。优先 stock、industry、theme、strategy、profile。一次性查询不建页。正文描述当前状态、时间范围、冲突与不确定性，不能编造数据。
3) edges：只建立有证据支持的关系；关系需简洁明确，例如 follows、belongs_to、competes_with、exposed_to、uses_strategy。
4) 所有 node 的 evidence 必须引用输入中的 memory_item_id / request_id；没有证据就不输出。
5) 不输出新记忆；不生成没有证据的知识。
只返回 JSON：{"fixes":[{"memory_item_id":"...","verdict":"keep|fix|retract","content":"...","reason":"..."}],"nodes":[{"node_key":"stock:NVDA","node_type":"stock","title":"...","aliases":["ticker","中文名"],"summary":"...","body":"...","evidence":[{"memory_item_id":"...","request_id":"...","role":"supports","excerpt":"..."}]}],"edges":[{"from_node_key":"stock:NVDA","to_node_key":"theme:AI算力","relation":"belongs_to","confidence":0.8,"evidence":["memory_item_id"]}]}."""


def _parse(raw: str) -> dict[str, Any]:
    text = (raw or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    left, right = text.find("{"), text.rfind("}")
    if left < 0 or right <= left:
        raise ValueError("Dreaming LLM 返回不是 JSON")
    value = json.loads(text[left:right + 1])
    if not isinstance(value, dict):
        raise ValueError("Dreaming LLM JSON 顶层必须是对象")
    return value


async def _llm_complete(llm: dict[str, Any], prompt: str, timeout: float = 90) -> str:
    payload = {"model": llm["model"], "messages": [
        {"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt}],
        "temperature": 0, "max_tokens": 5000}
    async with httpx.AsyncClient(timeout=timeout, trust_env=bool(llm.get("trust_env"))) as client:
        response = await client.post(llm["base_url"].rstrip("/") + "/chat/completions",
            json=payload, headers={"Authorization": f"Bearer {llm['api_key']}"})
        response.raise_for_status()
        choices = response.json().get("choices") or []
        if not choices:
            raise RuntimeError("Dreaming LLM 返回空 choices")
        return str((choices[0].get("message") or {}).get("content") or "")


async def _read_transcripts(*, api_url: str, token: str, tenant_id: str,
                            user_id: str, request_ids: list[str]) -> dict[str, list[dict[str, Any]]]:
    if not request_ids:
        return {}
    if not api_url or not token:
        raise RuntimeError("L1 原文回读未配置 MEMSVC_API_SERVICE_URL / MEMSVC_API_INTERNAL_TOKEN；Dreaming 不得跳过原文核验")
    grouped: dict[str, list[dict[str, Any]]] = {}
    async with httpx.AsyncClient(timeout=30.0, trust_env=False) as client:
        # The internal endpoint is scoped by tenant/user and returns the full original messages.
        for start in range(0, len(request_ids), 50):
            batch = request_ids[start:start + 50]
            response = await client.post(f"{api_url.rstrip('/')}/internal/v1/messages/by-ids",
                json={"request_ids": batch, "limit": 500}, headers={
                    "x-internal-token": token, "x-tenant-id": tenant_id, "x-user-id": user_id})
            response.raise_for_status()
            for item in (response.json().get("items") or []):
                rid = str(item.get("request_id") or "")
                if rid:
                    grouped.setdefault(rid, []).append(item)
    return grouped


async def run_dreaming_v3(*, repo: Any, embedder: Any, llm: dict[str, Any] | None, api_url: str,
                          api_token: str, user_id: str, tenant_id: str | None = None,
                          batch_size: int = 2) -> dict[str, Any]:
    """Event-cursor Dreaming: reread L1, validate L2, publish versioned L3; cursor advances last."""
    if not llm:
        raise RuntimeError("Dreaming V3 需要配置 LLM")
    if not tenant_id:
        raise RuntimeError("Dreaming 游标操作缺少 tenant_id")
    after = await repo.get_cursor(user_id=user_id, tenant_id=tenant_id)
    batch_size=max(1,min(int(batch_size),20))
    events = await repo.events_since(user_id=user_id, tenant_id=tenant_id, after_event_id=after, limit=batch_size)
    if not events:
        return {"user_id": user_id, "events": 0, "nodes": 0, "fixed": 0, "retracted": 0}
    # Only created/verified item events are source candidates. Superseded events are audit records.
    candidates = [e for e in events if e.get("event_type") == "created" and e.get("item_id") and e.get("status") == "active"]
    stale_events = [e for e in events if e.get("event_type") in ("retracted", "superseded") and e.get("item_id")]
    if not candidates and not stale_events:
        last_id=max(int(e["event_id"]) for e in events)
        await repo.advance_cursor(user_id=user_id,tenant_id=tenant_id,event_id=last_id)
        return {"user_id":user_id,"events":len(events),"nodes":0,"fixed":0,"retracted":0,"cursor":last_id}
    batch_key=f"dream:{user_id}:{int(events[0]['event_id'])}:{int(events[-1]['event_id'])}"
    request_ids = sorted({str(e["source_request"]) for e in candidates if e.get("source_request")})
    if request_ids and not tenant_id:
        raise RuntimeError("Dreaming L1 原文回读缺少 tenant_id")
    transcripts = await _read_transcripts(api_url=api_url, token=api_token,
        tenant_id=tenant_id or "", user_id=user_id, request_ids=request_ids)
    missing_sources=set(request_ids)-set(transcripts)
    if missing_sources:
        raise RuntimeError(f"API Service 未返回 {len(missing_sources)} 个来源轮次；Dreaming 游标保持不动")
    prompt_items=[]
    for event in candidates:
        rid=str(event.get("source_request") or "")
        source=transcripts.get(rid, [])
        prompt_items.append({
            "event_id": event["event_id"], "memory_item_id": event["item_id"],
            "memory_type": event.get("memory_type"), "subject": event.get("subject"),
            "dimension": event.get("dimension"), "stance": event.get("stance"),
            "content": event.get("content"), "confidence": event.get("confidence"),
            "source_kind": event.get("source_kind"), "source_request": rid or None,
            "original_messages": [{"role":x.get("role"),"content":str(x.get("content") or "")} for x in source],
        })
    subjects=sorted({str(e.get("subject") or "").strip() for e in candidates + stale_events if str(e.get("subject") or "").strip()})
    existing_pages=await repo.relevant_knowledge_pages(user_id=user_id,tenant_id=tenant_id,subjects=subjects,limit=12)
    stale_items=[{"memory_item_id":e.get("item_id"),"event_type":e.get("event_type"),
        "memory_type":e.get("memory_type"),"subject":e.get("subject"),
        "content":e.get("content"),"source_request":e.get("source_request"),
        "replacement_item_id":(e.get("payload") or {}).get("by"),
        "instruction":"不得继续将该旧版本作为当前记忆证据；若已 superseded，优先使用 replacement_item_id 对应的新版本"}
        for e in stale_events]
    raw=await _llm_complete(llm,json.dumps({"existing_knowledge_pages":existing_pages,
        "active_items":prompt_items,"stale_items":stale_items},ensure_ascii=False,default=str))
    result=_parse(raw)
    fixed=retracted=0
    changed_ids=set()
    by_id={str(e.get("item_id")):e for e in candidates}
    for fix in result.get("fixes") or []:
        if not isinstance(fix,dict): continue
        item_id=str(fix.get("memory_item_id") or "")
        event=by_id.get(item_id)
        if not event or not event.get("source_request") or item_id in changed_ids: continue
        if event.get("memory_type") in ("user_profile","investment_preference") and event.get("source_kind") != "user_explicit":
            continue
        verdict=str(fix.get("verdict") or "keep").lower()
        if verdict == "retract":
            if await repo.retract_item(item_id=item_id,user_id=user_id,tenant_id=tenant_id,event_key=f"dream-retract:{event['event_id']}"):
                changed_ids.add(item_id)
                retracted+=1
        elif verdict == "fix":
            if str(event.get("dimension") or "").startswith("report:"):
                continue  # Never rewrite a source-bound numeric value with generated text.
            content=str(fix.get("content") or "").strip()
            if not content: continue
            digest=hashlib.sha256(content.encode()).hexdigest()[:16]
            try:
                fixed_confidence=max(0.0,min(1.0,float(event.get("confidence") or 0.8)))
            except (TypeError,ValueError):
                fixed_confidence=0.8
            correction=await repo.append_memory(event_key=f"dream-fix:{event['event_id']}:{digest}",
                user_id=user_id,tenant_id=tenant_id,conversation_id=event.get("conversation_id"),
                memory_type=event["memory_type"],subject=str(event.get("subject") or ""),
                dimension=str(event.get("dimension") or ""),stance=str(event.get("stance") or ""),
                content=content,confidence=fixed_confidence,
                source_kind=str(event.get("source_kind") or "user_explicit"),
                source_request=event.get("source_request"),
                evidence=[{"request_id":event.get("source_request"),"role":"dream_correction",
                           "created_at":((event.get("evidence") or [{}])[0] or {}).get("created_at"),"excerpt":str(fix.get("reason") or "")[:160]}],
                embedding=await embedder.embed_one(content),expected_id=item_id,logical_key=str(event.get("logical_key") or ""))
            if correction["action"] in ("insert","supersede"):
                changed_ids.add(item_id)
                fixed+=1
    # Publish nodes first, then edges so target node keys can be resolved.
    nodes=[n for n in (result.get("nodes") or []) if isinstance(n,dict) and n.get("node_key") and n.get("title") and n.get("body")]
    published={}
    stale_ids=changed_ids | {str(e.get("item_id")) for e in stale_events}
    stale_request_ids={str(e["source_request"]) for e in stale_events if e.get("source_request")}
    stale_request_ids.update(str(by_id[mid]["source_request"]) for mid in changed_ids)
    existing_memory_ids=set()
    existing_request_ids=set()
    for page in existing_pages:
        for ev in (page.get("evidence") or []):
            if not isinstance(ev,dict): continue
            if ev.get("memory_item_id") and str(ev["memory_item_id"]) not in stale_ids:
                existing_memory_ids.add(str(ev["memory_item_id"]))
            if ev.get("request_id") and str(ev["request_id"]) not in stale_request_ids:
                existing_request_ids.add(str(ev["request_id"]))
    allowed_node_types={"stock","industry","theme","strategy","profile","concept","portfolio"}
    published_items: set[str] = set()
    for node in nodes:
        evidence=node.get("evidence") or []
        valid=[]
        for ev in evidence:
            if not isinstance(ev,dict): continue
            mid=str(ev.get("memory_item_id") or "")
            rid=str(ev.get("request_id") or "")
            if mid in stale_ids or (mid and mid not in by_id and mid not in existing_memory_ids): continue
            if mid in by_id and rid and rid != str(by_id[mid].get("source_request")): continue
            if not mid and rid in stale_request_ids: continue
            if rid not in request_ids and rid not in existing_request_ids: ev.pop("request_id",None)
            if ev.get("memory_item_id") or ev.get("request_id"):
                valid.append(ev)
        if not valid: continue
        node_type=str(node.get("node_type") or "concept")
        if node_type not in allowed_node_types: node_type="concept"
        node_text=str(node["title"])+"\n"+str(node.get("summary") or "")+"\n"+str(node["body"])
        node_vector=await embedder.embed_one(node_text)
        published[str(node["node_key"])]=await repo.upsert_knowledge(
            user_id=user_id,tenant_id=tenant_id,node_key=str(node["node_key"]),
            node_type=node_type,title=str(node["title"])[:300],
            body=str(node["body"])[:12000],summary=str(node.get("summary") or "")[:2000],
            embedding=node_vector,evidence=valid,edges=[],
            aliases=[str(x)[:100] for x in (node.get("aliases") if isinstance(node.get("aliases"),list) else []) if str(x).strip()][:50],
            source_batch_key=batch_key)
        published_items.update(str(ev["memory_item_id"]) for ev in valid if ev.get("memory_item_id"))
    # An explicit reversal must remain discoverable even when the model declines
    # to write a replacement summary. Cite the verified current item verbatim.
    replaced_subjects = {str(e.get("subject") or "") for e in stale_events if e.get("event_type") == "superseded"}
    for subject in sorted(replaced_subjects - {""}):
        current = [e for e in candidates if str(e.get("subject") or "") == subject
                   and e.get("memory_type") == "user_viewpoint" and str(e["item_id"]) not in stale_ids
                   and str(e.get("source_request")) in transcripts]
        if not current or any(str(e["item_id"]) in published_items for e in current):
            continue
        from .semantics import aliases, entities

        names = aliases([subject])
        if entities(subject) != {subject} or len(names) < 2:
            continue
        node_key = f"stock:{subject}"
        if node_key in published:
            continue
        body = "\n".join(str(e["content"]) for e in current)
        evidence = [{"memory_item_id":str(e["item_id"]),"request_id":str(e["source_request"])} for e in current]
        published[node_key] = await repo.upsert_knowledge(
            user_id=user_id,tenant_id=tenant_id,node_key=node_key,node_type="stock",title=subject,
            body=body,summary=body[:300],embedding=await embedder.embed_one(body),
            evidence=evidence,aliases=names,source_batch_key=batch_key,
        )
    available_node_keys=set(published) | {str(p.get("node_key") or "") for p in existing_pages}
    valid_evidence_ids=(set(by_id) | set(request_ids) | existing_memory_ids | existing_request_ids) - stale_ids - stale_request_ids
    for node in nodes:
        key=str(node.get("node_key") or "")
        if key not in published: continue
        edges=[]
        for edge in result.get("edges") or []:
            if isinstance(edge,dict) and str(edge.get("from_node_key") or "")==key and str(edge.get("to_node_key") or "") in available_node_keys:
                evidence_ids=[str(x) for x in (edge.get("evidence") or []) if str(x) in valid_evidence_ids]
                if not evidence_ids: continue
                try:
                    edge_confidence=max(0.0,min(1.0,float(edge.get("confidence") or 0.8)))
                except (TypeError,ValueError):
                    edge_confidence=0.8
                edges.append({"to_node_key":edge["to_node_key"],"relation":str(edge.get("relation") or "related_to")[:80],
                              "confidence":edge_confidence,"evidence":evidence_ids})
        if edges:
            await repo.add_knowledge_edges(user_id=user_id,tenant_id=tenant_id,
                                           from_node_key=key,edges=edges)
    if stale_ids or stale_request_ids:
        await repo.archive_knowledge_with_stale_evidence(
            user_id=user_id,tenant_id=tenant_id,item_ids=sorted(stale_ids),
            request_ids=sorted(stale_request_ids),batch_key=batch_key,
        )
    last_id=max(int(e["event_id"]) for e in events)
    await repo.advance_cursor(user_id=user_id,tenant_id=tenant_id,event_id=last_id)
    return {"user_id":user_id,"events":len(events),"transcripts":len(request_ids),
            "nodes":len(published),"fixed":fixed,"retracted":retracted,"cursor":last_id}
