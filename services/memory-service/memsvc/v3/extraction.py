from __future__ import annotations

import hashlib
import json
import logging
import re
from typing import Any

import httpx

logger = logging.getLogger(__name__)

EXTRACT_SYSTEM = """你是投研 Agent 的长期记忆抽取器。输入为一轮真实用户与助手原文。只抽取跨会话仍有价值的信息。

类型：
- user_profile：用户明确自述的稳定投资偏好、风险约束、投资期限、行业偏好；只能 source=user_explicit。
- investment_preference：用户明确表达的选股、估值、研究方法偏好。
- user_viewpoint：用户对个股/行业/主题的观点，必须带主语「用户认为」。
- research_conclusion：助手形成且跨会话有价值的研究框架或结论，必须带主语「助手提出」。
- hypothesis：尚未验证的假设，必须明确标记为假设。
- episode：研究过程中的重要待跟踪事项。
- fact：将来仍有参考价值的事实；不要抽即时行情和可由工具重算的数值。用户明确要求记住的财报/事件数据可以抽，必须保留报告期、来源和“历史值”语义。

不要把助手结论归为用户观点；不要把用户偏好从助手话语推断；不保存即时行情、数字、寒暄、纯解释、重复内容。
每条 content 要独立、带清楚主语；subject 使用股票代码/主题/「投资画像」等稳定锚点；dimension 使用 risk/horizon/style/sector/valuation/fundamental/buy_intent 等。
实体代码必须能从原文明确识别，不得猜代码或把公司名映射到不确定代码。无法确认时 subject 保留原始公司/主题名称，不填虚构 ticker。观点方向仅在用户明确表达时标注。
只输出 JSON 数组：[{"memory_type":"user_profile|investment_preference|user_viewpoint|research_conclusion|hypothesis|episode|fact","content":"...","subject":"...","dimension":"...","stance":"bullish|bearish|neutral","source_kind":"user_explicit|user_inferred|agent_generated","confidence":0.0-1.0,"reason":"原文依据简述"}]。没有可记内容返回 []。"""


def _parse(raw: str) -> list[dict[str, Any]]:
    body=(raw or "").strip()
    if body.startswith("```"):
        body=re.sub(r"^```[a-zA-Z]*\s*", "", body)
        body=re.sub(r"\s*```$", "", body)
    body=body.strip()
    if not body.startswith("[") or not body.endswith("]"):
        raise ValueError("Memory extraction 顶层必须是 JSON 数组")
    value=json.loads(body)
    if not isinstance(value,list): raise ValueError("Memory extraction 顶层必须为数组")
    return [x for x in value if isinstance(x,dict)]


async def _complete(llm: dict[str,str], messages: list[dict[str,str]]) -> str:
    async with httpx.AsyncClient(timeout=60,trust_env=False) as client:
        response=await client.post(llm["base_url"].rstrip("/")+"/chat/completions",
            json={"model":llm["model"],"messages":messages,"temperature":0,"max_tokens":1800},
            headers={"Authorization":f"Bearer {llm['api_key']}"})
        response.raise_for_status()
        choices=response.json().get("choices") or []
        if not choices: raise RuntimeError("Memory extraction LLM 返回空 choices")
        return str((choices[0].get("message") or {}).get("content") or "")


def _split_full_text(text: str, max_chars: int = 6000, overlap: int = 300) -> list[str]:
    """Lossless overlapping chunks; long transcripts are never silently truncated."""
    value=str(text or "")
    if len(value)<=max_chars:
        return [value]
    chunks=[]
    start=0
    while start<len(value):
        end=min(len(value),start+max_chars)
        if end<len(value):
            boundary=max(value.rfind("\n",start,end),value.rfind("。",start,end),value.rfind(".",start,end))
            if boundary>start+max_chars//2:
                end=boundary+1
        chunks.append(value[start:end])
        if end>=len(value): break
        start=max(start+1,end-overlap)
    return chunks


def normalize_ticker(value: str) -> str | None:
    """Normalize explicit mainland/HK/US ticker formats without guessing aliases."""
    raw = str(value or "").strip().upper().replace(" ", "")
    if re.fullmatch(r"\d{6}\.(?:SZ|SH|BJ)", raw):
        return raw[:6]
    if re.fullmatch(r"\d{5}\.HK", raw):
        return raw[:5] + ".HK"
    if re.fullmatch(r"\d{6}", raw) or re.fullmatch(r"[A-Z]{1,5}", raw):
        return raw
    return None


async def process_extraction_job(*, repo: Any, embedder: Any, llm: dict[str,str] | None,
                                 api_url: str, api_token: str, user_id: str,
                                 tenant_id: str | None, request_id: str, conversation_id: str | None = None) -> dict[str,Any]:
    if not llm: raise RuntimeError("未配置 LLM，无法执行 durable memory extraction")
    if not api_url or not api_token or not tenant_id:
        raise RuntimeError("原文读取配置缺失，拒绝基于截断副本抽取记忆")
    async with httpx.AsyncClient(timeout=30,trust_env=False) as client:
        response=await client.post(f"{api_url.rstrip('/')}/internal/v1/messages/by-ids",
            json={"request_ids":[request_id],"limit":100},headers={
                "x-internal-token":api_token,"x-tenant-id":tenant_id,"x-user-id":user_id})
        response.raise_for_status()
        items=response.json().get("items") or []
    if not items: raise RuntimeError(f"API Service 未返回 request_id={request_id} 的完整原文")
    ordered=sorted(items,key=lambda x:(int(x.get("turn") or 0),str(x.get("created_at") or "")))
    user_text="\n".join(str(x.get("content") or "") for x in ordered if x.get("role")=="user")
    assistant_text="\n".join(str(x.get("content") or "") for x in ordered if x.get("role")=="assistant")
    if not user_text.strip(): raise RuntimeError("原文中缺少已完成的用户消息")
    if not assistant_text.strip(): raise RuntimeError("助手回答尚未写入 API DB；等待下一次持久化重试")
    user_chunks=_split_full_text(user_text)
    assistant_chunks=_split_full_text(assistant_text)
    chunk_count=max(len(user_chunks),len(assistant_chunks))
    candidates=[]
    for index in range(chunk_count):
        user_part=user_chunks[index] if index<len(user_chunks) else (user_chunks[0] if len(user_chunks)==1 else "")
        assistant_part=assistant_chunks[index] if index<len(assistant_chunks) else (assistant_chunks[0] if len(assistant_chunks)==1 else "")
        raw=await _complete(llm,[{"role":"system","content":EXTRACT_SYSTEM},
            {"role":"user","content":f"这是同一轮完整原文的第 {index+1}/{chunk_count} 个无损重叠片段。\n【用户原话片段】\n{user_part}\n\n【助手回答片段】\n{assistant_part}"}])
        candidates.extend(_parse(raw))
    # Deterministic de-duplication across overlapping chunks.
    unique=[]
    seen=set()
    for item in candidates:
        key=hashlib.sha256((str(item.get("memory_type"))+"|"+str(item.get("subject"))+"|"+str(item.get("dimension"))+"|"+str(item.get("content"))).encode()).hexdigest()
        if key not in seen:
            seen.add(key); unique.append(item)
    candidates=unique
    inserted=0
    allowed={"user_profile","investment_preference","user_viewpoint","research_conclusion","hypothesis","episode","fact"}
    prepared=[]
    for item in candidates:
        memory_type=str(item.get("memory_type") or "").strip()
        content=re.sub(r"\s+"," ",str(item.get("content") or "")).strip()
        if memory_type not in allowed or len(content)<4 or len(content)>4000: continue
        source=str(item.get("source_kind") or "user_inferred")
        if source not in {"user_explicit","user_inferred","agent_generated","external_source"}:
            source="user_inferred"
        if memory_type in ("user_profile", "investment_preference") and source!="user_explicit": continue
        if memory_type=="user_viewpoint" and source=="agent_generated":
            memory_type="research_conclusion"
            if not content.startswith(("助手", "Agent", "模型")):
                content="助手提出："+content
        subject=str(item.get("subject") or ("投资画像" if memory_type=="user_profile" else "")).strip()[:300]
        # Only normalize clear code-shaped subjects. A Chinese company/theme name is
        # retained verbatim until an authoritative security master is integrated.
        if re.fullmatch(r"[A-Z]{1,5}", subject) or re.search(r"(?:\d{5,6}|\.[A-Za-z]{2,3}$)", subject):
            normalized=normalize_ticker(subject)
            if normalized:
                source_text = assistant_text if source == "agent_generated" else user_text
                if not re.search(r"(?<![A-Za-z0-9])"+re.escape(normalized)+r"(?![A-Za-z0-9])", source_text, re.I):
                    continue
                subject=normalized
            elif re.fullmatch(r"[A-Za-z0-9.]+", subject):
                continue
        dimension=str(item.get("dimension") or ("other" if memory_type=="user_profile" else "")).strip()[:80]
        reason=str(item.get("reason") or "")[:160]
        digest=hashlib.sha256((memory_type+"|"+subject+"|"+dimension+"|"+content).encode()).hexdigest()[:24]
        try:
            confidence=max(0.0,min(1.0,float(item.get("confidence", 0.8))))
        except (TypeError,ValueError):
            confidence=0.8
        prepared.append({"memory_type":memory_type,"content":content,"source":source,
            "subject":subject,"dimension":dimension,"reason":reason,"digest":digest,
            "confidence":confidence,"stance":str(item.get("stance") or "")})
    vectors=await embedder.embed([item["content"] for item in prepared]) if prepared else []
    for item,vector in zip(prepared,vectors):
        result=await repo.append_memory(event_key=f"extract:{request_id}:{item['digest']}",user_id=user_id,
            tenant_id=tenant_id,conversation_id=conversation_id,memory_type=item["memory_type"],subject=item["subject"],
            dimension=item["dimension"],stance=item["stance"],content=item["content"],
            confidence=item["confidence"],source_kind=item["source"],source_request=request_id,
            evidence=[{"request_id":request_id,"role":"source_turn","excerpt":item["reason"]}],
            embedding=vector)
        if result.get("action") in ("insert","supersede"): inserted+=1
    return {"request_id":request_id,"candidates":len(candidates),"inserted":inserted}
