"""Local, deterministic catalogue navigation. No model or executable search here.

All 392 mappings remain intact; results are navigation hints, never contracts.
Only the existing verified registry may grant permission to execute an endpoint.
"""
from __future__ import annotations

import json
import math
import re
from collections import Counter
from functools import lru_cache
from pathlib import Path

from .catalog import CATALOG_PATH, GROUP_SKILLS

# Financial vocabulary, not endpoint-specific mappings.
_ALIASES = (
    (("五档", "买一", "卖一", "盘口", "买卖盘"), "行情报价 盘口"),
    (("日线", "日k", "日频", "日行情"), "历史行情 日频率"),
    (("收盘价", "收盘"), "收盘"),
    (("开盘价", "开盘点位"), "开盘"),
    (("预约披露", "首次预约"), "预约披露时间 首次预约时间"),
    (("个股东财", "东财", "东方财富网"), "东方财富"),
    (("业绩报表", "业绩快报"), "业绩快报"),
    (("南向", "港股通"), "南向资金 港股通"),
    (("北向", "陆股通"), "北向资金 沪深港通"),
    (("港股通参考汇率", "参考汇率"), "参考汇率"),
    (("深交所", "深圳证券交易所"), "深港通"),
    (("上交所", "上海证券交易所"), "沪港通"),
)
_GENERIC = {"股票","股票数据","数据","数据中心","查询","证券","日期","时间","名称",
            "序号","代码","股票代码","证券代码","股票简称","证券简称","市场"}
_STOP = ("查询", "查找", "获取", "请问", "请", "数据来源", "来源引用", "原值", "单位",
         "附引用", "报告所查值", "精确", "对应", "指定", "实际", "股票数据", "数据中心")
_HAN = re.compile(r"[㐀-鿿]+")
_WORD = re.compile(r"[a-z][a-z_]{1,63}")


def _norm(s):
    return re.sub(r"[W_]+", "", str(s).casefold())


def _expand(query):
    q = str(query).casefold()
    for aliases, expansion in _ALIASES:
        if any(a in q for a in aliases):
            q += " " + expansion
    return q


def _terms(s):
    s = str(s).casefold()
    for word in _STOP:
        s = s.replace(word, " ")
    tokens = set(_WORD.findall(s))
    for part in _HAN.findall(s):
        for n in (2, 3, 4):
            tokens.update(part[i:i+n] for i in range(len(part)-n+1))
    return tokens - _GENERIC


@lru_cache(maxsize=1)
def _index():
    rows = json.loads(CATALOG_PATH.read_text("utf-8"))["interfaces"]
    items = []
    df = Counter()
    for row in rows:
        desc = row["description"]
        sections = row.get("sections", [])[1:]
        field_rows = row.get("response_fields", [])
        fields = list(dict.fromkeys([f["name"] for f in field_rows] +
                    row.get("field_contract", {}).get("fields", []) +
                    [f for v in row.get("field_contract", {}).get("variants", []) for f in v.get("fields", [])]))
        # Descriptions of response columns often give the exact display label
        # (e.g. 收盘 / 收盘价). Never infer undocumented fields from examples.
        field_text = " ".join(f["name"] + " " + str(f.get("description") or f.get("desc") or "") for f in field_rows)
        labels = [x for x in [*fields, *sections, *re.split(r"[-–—；;]", desc)] if x not in _GENERIC]
        body = " ".join([desc, *sections])
        params = " ".join(p["name"] + " " + str(p.get("description") or p.get("desc") or "") for p in row["parameters"])
        doc_terms, field_terms, param_terms = _terms(body), _terms(field_text+" "+" ".join(fields)), _terms(params)
        df.update(doc_terms | field_terms | param_terms)
        items.append((row, Path(row["doc_file"]).stem, doc_terms, field_terms, param_terms, labels, fields))
    return tuple(items), {t: math.log(1+len(items)/(1+count)) for t,count in df.items()}


def scope_compatible(query, row):
    """Reject only explicit, documented market mismatches; unknown is allowed."""
    def markets(text):
        text = _norm(text).replace("沪深港通","").replace("港股通","")
        out=set()
        if re.search(r"a股|沪深|沪市|深市|上证a|深证a|北交所|科创板|创业板|沪a|深a",text):
            out.add("A")
        if re.search(r"港股|香港股票|港交所",text):
            out.add("H")
        if re.search(r"美股|美国股票|纳斯达克",text):
            out.add("US")
        return out
    doc = " ".join([row["description"], *row.get("sections", [])])
    qmarket, dmarket = markets(query), markets(doc)
    if len(qmarket)==1 and dmarket and not qmarket.intersection(dmarket):
        return False
    q, d = _norm(query), _norm(doc)
    if "沪深" in q and "北交所" in d and "沪深" not in d and "京" not in q and "北交所" not in q:
        return False
    q_direction, d_direction = q.replace("沪深港通", ""), d.replace("沪深港通", "")
    for desired, opposite in (("深港通","沪港通"),("沪港通","深港通")):
        if desired in q_direction and opposite not in q_direction and opposite in d_direction and desired not in d_direction:
            return False
    return True


@lru_cache(maxsize=1)
def _row_map():
    return {r[0]["name"]:r[0] for r in _index()[0]}


def compatible_name(query, name):
    row = _row_map().get(name)
    return row is None or scope_compatible(query, row)


def rank_candidates(query, *, groups=(), allowed=None, restrict=False):
    """Rank all matching rows; use pagination at presentation, not recall."""
    q = _expand(query)
    terms = _terms(q)
    normalized = _norm(q)
    items, weights = _index()
    ranked = []
    for row, group, desc_terms, field_terms, param_terms, labels, fields in items:
        name = row["name"]
        if (allowed is not None and name not in allowed) or (restrict and group not in groups):
            continue
        exact = name in re.findall(r"\b(?:stock|index)_[a-zA-Z0-9_]+\b", str(query))
        if not exact and not scope_compatible(query, row):
            continue
        label_hits = [s for s in labels if len(_norm(s)) >= 2 and _norm(s) in normalized]
        # Prefer long, specific direct matches; avoid rewarding a list of
        # overlapping shorter substrings of the same metric multiple times.
        longest = max((len(_norm(s)) for s in label_hits), default=0)
        doc = sum(weights[t] for t in terms & desc_terms)
        field = sum(weights[t] for t in terms & field_terms)
        param = sum(weights[t] for t in terms & param_terms)
        score = (doc*1.9 + field*2.0 + param*.75 + longest*4
                 + (10000 if exact else 0))
        if score <= 0:
            continue
        for market in ("深港通", "沪港通"):
            if market in q.replace("沪深港通","") and market in (" ".join([row["description"], *row.get("sections", [])])).replace("沪深港通",""):
                score += 10
        if group in groups:
            score *= 1.08  # preference, not a hard boundary
        ranked.append((score, name, group, row, fields, exact))
    return sorted(ranked, key=lambda x: (-x[0], x[1]))


def render_reference(query, group, *, scope="skill", limit=4, offset=0, allowed=None):
    scoped = rank_candidates(query, groups=(group,), allowed=allowed, restrict=scope=="skill")
    if not scoped and scope=="skill":
        # Explicitly label the broadened scope, not a silent whole-index return.
        scoped = rank_candidates(query, groups=(group,), allowed=allowed)
        scope = "all"
    selected = scoped[offset:offset+limit]
    lines = [f"检索范围={scope}；匹配候选={len(scoped)}；当前={len(selected)}（offset={offset}）。候选非执行契约，注册后以真实 Schema 为准。"]
    for score, name, group, row, fields, exact in selected:
        popular = sorted(fields, key=lambda f: (_norm(f) not in _norm(query), fields.index(f)))
        # Include matched fields and a short representative list; unknown
        # fields remain unknown. Exact name lookup can page through alternatives.
        show = popular[:10]
        params = "; ".join(f"{p['name']}:{p['type']}{' 必填' if p['required'] else ''} "
                           + str(p.get("description") or p.get("desc") or "")[:110]
                           for p in row["parameters"])
        lines.append(f"- {name} [{GROUP_SKILLS[group]}]：{row['description'][:180]}。字段："
                     + ("、".join(show) if show else "官方未声明完整字段") +
                     ("（另有字段）" if len(fields)>len(show) else "") +
                     "；参数：" + (params or "无"))
    if offset+limit < len(scoped):
        lines.append(f"若候选不够，可改变 query 或 offset={offset+limit} 查看下一页；scope=all 可跨官方分组。")
    elif not selected:
        lines.append("没有足够匹配项，请补充具体指标、市场、报告类型或扩大 scope=all。")
    return "\n".join(lines), [v[1] for v in selected]
