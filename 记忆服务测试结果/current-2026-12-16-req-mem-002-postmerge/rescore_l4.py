"""修正 v2 判分器对「仅排除题」误加主体必含检查后，按已保存 traces 重算 L4 门槛。

不重跑 72 轮数据写入，只重新判分。原判分器对 must_absent-only 题也要求
expected_writes 主体出现在注入文本中，导致「正确不注入」被判失败。
"""
import json
import re
from pathlib import Path

OUT = Path(__file__).resolve().parent
ALIASES = {
    "600519": ["600519", "贵州茅台", "茅台"], "300750": ["300750", "宁德时代"],
    "300308": ["300308", "中际旭创"], "300502": ["300502", "新易盛"],
    "002594": ["002594", "比亚迪"], "00700": ["00700", "00700.HK", "腾讯"],
    "NVDA": ["NVDA", "英伟达"], "000001": ["000001"],
    "AI算力": ["AI算力", "算力"], "CPO": ["CPO"], "腾讯概念": ["腾讯概念"],
    "光伏": ["光伏"],
}


def norm(s):
    return re.sub(r"[\s,，。；;：:、（）()\[\]]+", "", str(s or "").lower())


def has_all(text, terms):
    t = norm(text)
    return all(norm(x) in t for x in (terms or []) if norm(x))


def subject_ok(expected, text):
    if not expected:
        return True
    return any(norm(a) in norm(text) for a in ALIASES.get(expected, [expected]))


def judge(case, probe, text):
    reasons = []
    must, absent = probe.get("must_have") or [], probe.get("must_absent") or []
    missing = [m for m in must if norm(m) not in norm(text)]
    if missing:
        reasons.append("缺少必含词:" + "/".join(missing))
    forbidden = [a for a in absent if norm(a) in norm(text)]
    if forbidden:
        reasons.append("出现禁止断言:" + "/".join(forbidden))
    # 仅正向题要求主体/期间命中；排除题本来就不应出现主体。
    if must:
        subjects = sorted({e.get("ticker") or e.get("theme") or ""
                           for e in case["expected_writes"]} - {""})
        if subjects and not any(subject_ok(s, text) for s in subjects):
            reasons.append("主体缺失或错误")
        periods = sorted({e["report_period"] for e in case["expected_writes"]
                          if e.get("report_period")
                          and any(norm(m) in norm(" ".join(e.get("must_have") or [])) for m in must)})
        for p in periods:
            if norm(p) not in norm(text):
                reasons.append("期间缺失:" + p)
    return (not reasons), reasons


frozen = json.loads((OUT / "frozen_expectations.json").read_text(encoding="utf-8"))
cases = {c["case_id"]: c for c in frozen["cases"]}
recs = [json.loads(x) for x in (OUT / "traces_main.jsonl").read_text(encoding="utf-8").splitlines()
        if json.loads(x).get("phase") == "probe"]
rows, changed = [], []
for r in recs:
    cid, idx = r["case_id"], int(r["probe_index"])
    probe = cases[cid]["probes"][idx]
    text = (r.get("context") or {}).get("text") or ""
    ok, reasons = judge(cases[cid], probe, text)
    verdict = "通过" if ok else "不通过"
    if verdict != r.get("verdict"):
        changed.append({"case_id": cid, "probe_index": idx, "query": probe["query"],
                        "old": r.get("verdict"), "new": verdict,
                        "old_reasons": r.get("reasons"), "new_reasons": reasons,
                        "context_text": text[:300]})
    rows.append({"case_id": cid, "probe_index": idx, "query": probe["query"],
                 "must_have": probe["must_have"], "must_absent": probe["must_absent"],
                 "original": r.get("verdict"), "rescored": verdict,
                 "reasons": reasons, "trace_id": r.get("trace_id")})

pos = [x for x in rows if x["must_have"]]
neg = [x for x in rows if x["must_absent"] and not x["must_have"]]
out = {
    "note": "修正 v2 判分器：排除题不再要求 expected_writes 主体出现；其余判据不变",
    "samples": {"positive": len(pos), "absent_only": len(neg), "probes": len(rows)},
    "L4_effective": {"positive": len(pos), "passed": sum(x["rescored"] == "通过" for x in pos),
                     "threshold": 23},
    "L4_exclusion": {"negative": len(neg), "passed": sum(x["rescored"] == "通过" for x in neg),
                     "threshold": 22},
    "changed_verdicts": changed,
    "failures": [x for x in rows if x["rescored"] != "通过"],
}
(OUT / "c_l4_rescore.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
with (OUT / "probes_rescored.csv").open("w", encoding="utf-8-sig", newline="") as f:
    import csv
    w = csv.DictWriter(f, fieldnames=["case_id", "probe_index", "query", "must_have", "must_absent",
                                      "original", "rescored", "reasons", "trace_id"])
    w.writeheader()
    for x in rows:
        w.writerow({k: (json.dumps(v, ensure_ascii=False) if isinstance(v, list) else v)
                    for k, v in x.items()})
print(json.dumps({k: out[k] for k in ("samples", "L4_effective", "L4_exclusion")}, ensure_ascii=False))
print("changed:", [(c["case_id"], c["probe_index"], c["old"], c["new"]) for c in changed])
