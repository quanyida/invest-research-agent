"""Requirement-oriented recall using only the pinned AKShare search and registry.

The parser is lexical, not a claim that all user intents are identified. Keep
scope-bearing terms; exclude standalone output-format sentences; never infer
an executable name from a test fixture, a field label or the LLM.
"""
from __future__ import annotations

import json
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


REQUIREMENT_BATCH_LIMIT = 8


def requirements(question):
    text=str(question or "").strip()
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
        if "（" not in clause and "(" not in clause and (len(explicit)>=2 or ("、" in clause and len(parts)>=2 and all(2<=len(p)<=36 for p in parts))):
            keep.extend(parts if "、" in clause or len(parts)>8 else explicit)
        else:
            keep.append(clause)
    return list(dict.fromkeys(keep or clauses or ([text] if text else [])))


@lru_cache(maxsize=1)
def _contract_rows():
    return {row["name"]:row for row in metadata()}


def _normalized(value):
    return re.sub(r"\s+", "", str(value)).casefold()


# Generic record identifiers are not a requested financial measure.
_GENERIC_FIELDS = {"序号","代码","股票代码","证券代码","名称","股票简称","证券简称",
                   "日期","时间","报告期","公告日期","交易市场","市场","单位"}


def _requested_fields(clause, names):
    text=_normalized(clause)
    fields={_normalized(f) for name in names for f in _contract_rows().get(name,{}).get("return_fields",[])
            if f not in _GENERIC_FIELDS and len(f)>=2 and _normalized(f) in text}
    # Prefer a specifically requested full field to a substring of that field.
    return {f for f in fields if not any(f!=other and f in other for other in fields)}


def _parameters_fit(clause, definition, row):
    props=definition.parameters_schema().get("properties",{})
    for key,value in re.findall(r"\b([A-Za-z_]\w*)\s*=\s*[\"']?([\w.\-]+)",clause):
        if key not in props or ("enum" in props[key] and value not in map(str,props[key]["enum"])):
            return False
    category=row["category"]
    # Only reject explicit incompatibilities; unknown scope is not proof of fit.
    if re.search(r"分钟|分时|\b(?:1m|5m|15m|30m|60m)\b",clause,re.I) and category=="historical_quote":
        return False
    if re.search(r"日线|日K|周线|月线",clause,re.I) and category=="intraday_quote":
        return False
    description=_normalized(row["description"])
    if ("港股" in clause and ("a股" in description or "沪深" in description)
            or re.search(r"A\s*股|沪深",clause,re.I) and "港股" in description and "a股" not in description):
        return False
    return True


def _active_fits(name, clause, fields, focused, exact, allowed, records):
    row=_contract_rows().get(name)
    if not row or not _parameters_fit(clause,allowed[name],row):
        return False
    if _RETRY.search(clause):
        return False
    # A known field miss or different explicitly named dataset is not covered
    # by merely sharing a search ranking or a broad topic.
    if fields and not fields <= {_normalized(f) for f in row["return_fields"]}:
        return False
    if exact and name not in exact:
        return False
    if focused and _normalized(focused) not in _normalized(row["description"]):
        return False
    if not (exact or focused or fields):
        return False
    if row["field_contract_mode"] != "explicit" and fields:
        return False  # a union of variant fields cannot establish applicability
    prior=[r for r in records if r.tool==name]
    if prior:
        latest=prior[-1]
        evidence=latest.evidence or {}
        if latest.status!="ok" or evidence.get("empty_result"):
            return False
        if fields:
            try:
                raw=evidence.get("source_raw_json")
                data=(json.loads(raw) if isinstance(raw,str) else raw)["data"]
                columns={_normalized(c) for c in data.get("columns",[])}
                columns.update(_normalized(c) for r in data.get("rows",[]) if isinstance(r,dict) for c in r)
                rows=data.get("rows") or []
                if not fields <= columns or not rows:
                    return False
                keys=data.get("columns") or []
                values=[{_normalized(k):v for k,v in (r.items() if isinstance(r,dict) else zip(keys,r))}
                        for r in rows if isinstance(r,(dict,list))]
                if any(not any(r.get(f) is not None and r.get(f)!="" for r in values) for f in fields):
                    return False
            except (ValueError,TypeError,KeyError,AttributeError):
                return False
    return True


def recall_by_need(question, allowed, lookup, limit, *, active=(), extension=False,
                   records=(), clauses=None, diagnostics=None):
    """Return candidate IDs, per-need pools and active matches, no raw questions.

    Each pool reserves its strongest full-clause and catalog-label search hit.
    Round-robin allocation prevents one dimension consuming the entire cap.
    Below-threshold or absent pools are not padded from unrelated categories.
    """
    active=set(active)
    need_pools=[]
    already=set()
    lookup_count=0
    all_clauses=requirements(question) if clauses is None else list(clauses)
    batch=all_clauses[:REQUIREMENT_BATCH_LIMIT]
    if diagnostics is not None:
        diagnostics.update(requirement_count=len(all_clauses),processed_requirement_count=len(batch),
                           deferred_requirement_count=len(all_clauses)-len(batch),
                           requirements_truncated=len(all_clauses)>len(batch))
    for clause in batch:
        exact=[n for n in dict.fromkeys(_ENDPOINT.findall(clause)) if n in allowed]
        # Explicit interface names are requirements, not suggestions to search
        # irrelevant alternatives. If it failed, a targeted label search is allowed.
        phrases=[p for p in _phrases() if p in clause]
        focused=phrases[0] if phrases else None
        # For an active explicitly named interface, check the requested fields
        # and prior result before constraining recall to that interface.
        explicit_fields=_requested_fields(clause,_contract_rows()) if extension and any(n in active for n in exact) else set()
        exact_only=bool(exact) and not _RETRY.search(clause)
        if extension and any(n in active and not _active_fits(n,clause,explicit_fields,focused,exact,allowed,records) for n in exact):
            exact_only=False
        labels=[re.split(r"[-–—]",_contract_rows()[n]["description"])[-1].split("；")[0].strip()
                for n in exact if n in _contract_rows()] if extension and not exact_only else []
        queries=exact if exact_only else list(dict.fromkeys([p for p in (focused,*(labels[:1]),clause[:512]) if p]))
        pools=[]
        for q in queries:
            frame=lookup(q,limit=16,category="stock",documented_only=True)
            lookup_count+=1
            ranked=[(n,float(score)) for n,score in zip(frame["接口名"],frame["匹配分"]) if n in allowed]
            if q in exact and exact_only:
                ranked=[(n,s) for n,s in ranked if n==q]
            threshold=max(4,ranked[0][1]*.55) if ranked else 4
            pools.append([n for n,score in ranked if score>=threshold][:6])
        combined=list(dict.fromkeys(n for i in range(max((len(p) for p in pools),default=0)) for p in pools if i<len(p) for n in [p[i]]))
        # Only block expansion on positive catalog/parameter fit and no
        # recorded failure or field mismatch. Unknown suitability allows recall.
        fields=_requested_fields(clause,_contract_rows()) if extension and any(n in active for n in combined) else _requested_fields(clause,combined)
        fits=[n for n in combined if n in active and
              _active_fits(n,clause,fields,focused,exact,allowed,records)]
        already.update(fits)
        if extension and fits:
            continue
        remaining=[n for n in combined if n not in active]
        if extension and fields:
            # Explicit target fields outrank superficially similar alternatives.
            remaining.sort(key=lambda n:not fields <= {_normalized(f) for f in _contract_rows().get(n,{}).get("return_fields",[])})
        if remaining:
            need_pools.append(remaining)
    selected=[]
    for i in range(max((len(p) for p in need_pools),default=0)):
        for pool in need_pools:
            if i<len(pool) and pool[i] not in selected and len(selected)<limit:
                selected.append(pool[i])
    groups=[[n for n in p if n in selected] for p in need_pools]
    return selected, groups, sorted(already), lookup_count
