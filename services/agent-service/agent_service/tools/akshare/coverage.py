"""Requirement-oriented recall using only the pinned AKShare search and registry.

The parser is lexical, not a claim that all user intents are identified. Keep
scope-bearing terms; exclude standalone output-format sentences; never infer
an executable name from a test fixture, a field label or the LLM.
"""
from __future__ import annotations

import re
from functools import lru_cache

from .selector import metadata

_ENDPOINT = re.compile(r"\b(?:stock|index)_[A-Za-z0-9_]{3,58}\b")
_SENTENCE = re.compile(r"[。！？；;\n]+|(?<=[.!?])\s+")
_FORMAT = re.compile(r"^(?:回答(?:只|请|时|中|应)|请(?:仅|只)(?:回答|报告|给出)|(?:各|每)项?事实(?:提供|附)|(?:分别|逐项)(?:提供|给出)(?:原始|原单位|引用)|附(?:来源|引用)|不需要投资建议)")
_OVERVIEW = re.compile(r"(?:不同(?:研究|市场或行业|市场|行业)维度|以下(?:各项|问题)|下面(?:不同|各项))")
_LIST = re.compile(r"[、，,]|以及|同时|和|与")
_RETRY = re.compile(r"失败|不适用|不匹配|缺少|缺字段|替代|备用|交叉核对|重试|错误|无结果|未返回|空结果|不全|另一个|alternative|failed|missing",re.I)


@lru_cache(maxsize=1)
def _phrases():
    # Catalog's final description component often names the specific dataset.
    # Do not use a test-specific list or treat generic field names as an interface.
    phrases=set()
    for row in metadata():
        leaf=re.split(r"[-–—]",row["description"])[-1].strip()
        leaf=re.split(r"[；;。]",leaf)[0].strip()
        if 3<=len(leaf)<=32 and re.search(r"[一-龥]",leaf):
            phrases.add(leaf)
    return tuple(sorted(phrases,key=lambda p:(-len(p),p)))


def requirements(question):
    text=str(question or "").strip()[:6000]
    clauses=[p.strip() for p in _SENTENCE.split(text) if p.strip()]
    keep=[]
    for clause in clauses:
        if _FORMAT.match(clause):
            continue
        if _OVERVIEW.search(clause) and not _ENDPOINT.search(clause) and not any(p in clause for p in _phrases()):
            continue
        # Enumerated requests in one sentence: partition only where multiple
        # distinct catalog descriptors are actually present. Avoid splitting names.
        parts=[p.strip() for p in _LIST.split(clause) if p.strip()]
        explicit=[p for p in parts if _ENDPOINT.search(p) or any(t in p for t in _phrases())]
        if len(parts)<=8 and "（" not in clause and "(" not in clause and (len(explicit)>=2 or ("、" in clause and len(parts)>=2 and all(2<=len(p)<=36 for p in parts))):
            keep.extend(parts if "、" in clause else explicit)
        else:
            keep.append(clause)
    return list(dict.fromkeys(keep or clauses or ([text] if text else [])))[:8]


def recall_by_need(question, allowed, lookup, limit, *, active=(), extension=False):
    """Return candidate IDs, per-need pools and active matches, no raw questions.

    Each pool reserves its strongest full-clause and catalog-label search hit.
    Round-robin allocation prevents one dimension consuming the entire cap.
    Below-threshold or absent pools are not padded from unrelated categories.
    """
    active=set(active)
    need_pools=[]
    already=set()
    lookup_count=0
    for clause in requirements(question):
        exact=[n for n in dict.fromkeys(_ENDPOINT.findall(clause)) if n in allowed]
        # Explicit interface names are requirements, not suggestions to search
        # irrelevant alternatives. If it failed, a targeted label search is allowed.
        phrases=[p for p in _phrases() if p in clause]
        focused=phrases[0] if phrases else None
        queries=exact if exact and not _RETRY.search(clause) else list(dict.fromkeys([p for p in (focused,clause[:512]) if p]))
        pools=[]
        for q in queries:
            frame=lookup(q,limit=16,category="stock",documented_only=True)
            lookup_count+=1
            ranked=[(n,float(score)) for n,score in zip(frame["接口名"],frame["匹配分"]) if n in allowed]
            if q in exact:
                ranked=[(n,s) for n,s in ranked if n==q]
            threshold=max(4,ranked[0][1]*.55) if ranked else 4
            pools.append([n for n,score in ranked if score>=threshold][:6])
        combined=list(dict.fromkeys(n for i in range(max((len(p) for p in pools),default=0)) for p in pools if i<len(p) for n in [p[i]]))
        # Explicit top match is already active; do not install unnecessary
        # substitutes for an already covered request unless a failure is stated.
        if extension and combined and combined[0] in active:
            already.add(combined[0])
            if not _RETRY.search(clause):
                continue
        already.update(n for n in combined if n in active)
        remaining=[n for n in combined if n not in active]
        if remaining:
            need_pools.append(remaining)
    selected=[]
    for i in range(max((len(p) for p in need_pools),default=0)):
        for pool in need_pools:
            if i<len(pool) and pool[i] not in selected and len(selected)<limit:
                selected.append(pool[i])
    groups=[[n for n in p if n in selected] for p in need_pools]
    return selected, groups, sorted(already), lookup_count
