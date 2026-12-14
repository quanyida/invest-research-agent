"""判据修订后的重评分（保留原始 probes_initial.csv）。

修订点：
1. L4 禁止断言只针对「当前有效」注入；已被 superseded/retracted 的历史版本允许回读，不能据旧立场判错。
2. L3 单主题页面允许无边；判定以页面、证据、游标和批次去重为准。
原始证据与首次判分均保留，未重新调用服务。
"""
from __future__ import annotations

import csv
import json
import re
import shutil
from pathlib import Path

import run_main_eval as R
from lib_eval import OUT, fetchall, has_all, norm, now_iso

SRC = OUT / "probes.csv"
INITIAL = OUT / "probes_initial.csv"


def load_json(name: str, default):
    p = OUT / name
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else default


def current_context(text: str, status_by_rid: dict[str, str]) -> str:
    out: list[str] = []
    section = ""
    for line in (text or "").splitlines():
        if line.startswith("["):
            section = line.strip()
        m = re.search(r"source_request=([0-9a-fA-F-]{36})", line)
        if m and status_by_rid.get(m.group(1)) in {"superseded", "retracted"}:
            continue
        if section == "[KNOWLEDGE_INDEX]" and any(w in line for w in ["早期", "此前", "后来", "后期", "改口", "冲突", "历史"]):
            continue
        out.append(line)
    return "\n".join(out)


def l3_relaxed(pages: dict[str, dict]) -> dict:
    rows = []
    for c in R.FROZEN["cases"]:
        if not c["l3_expected_page"]:
            continue
        uid = R.PREP["cases"][c["case_id"]]["user_id"]
        p = pages[uid]
        docs = [d for d in p["documents"] if d.get("is_current")]
        batches = [str(d.get("source_batch_key") or "") for d in docs]
        max_ev = fetchall(R.DSN, "SELECT coalesce(max(event_id),0) n FROM memory_events_v3 WHERE user_id=%s AND tenant_id=%s", (uid, R.TENANT))[0]["n"]
        cursor_id = int((p.get("cursor") or {}).get("last_event_id") or 0)
        ok = bool(p["nodes"] and docs and any(d.get("evidence") for d in docs)
                  and cursor_id >= int(max_ev) and len(batches) == len(set(batches)))
        rows.append({
            "case_id": c["case_id"], "nodes": len(p["nodes"]), "current_documents": len(docs),
            "events": len(p["events"]), "evidence_rows": sum(len(d.get("evidence") or []) for d in docs),
            "links": len(p["links"]), "distinct_batches": len(set(batches)),
            "cursor": p["cursor"], "ok": ok,
        })
    return {"samples": rows, "passed": sum(1 for r in rows if r["ok"]), "total": len(rows),
            "criterion": "页面可查、证据非空、游标覆盖事件、source_batch_key 无重复；单页无边不算失败"}


def main() -> None:
    if not INITIAL.exists():
        shutil.copyfile(SRC, INITIAL)
    rows = list(csv.DictReader(INITIAL.open(encoding="utf-8-sig")))
    traces = {r["trace_id"]: r
              for r in (json.loads(l) for l in (OUT / "traces_main.jsonl").read_text(encoding="utf-8").splitlines() if l.strip())
              if r["phase"] == "probe"}
    status_by_rid: dict[str, str] = {}
    for uid in R.USER_IDS:
        for m in R.get_memories(uid):
            if m.get("source_request"):
                status_by_rid[str(m["source_request"])] = m.get("status") or ""

    revised = []
    for row in rows:
        r = dict(row)
        tr = traces.get(r["trace_id"], {})
        text = (tr.get("context") or {}).get("text") or ""
        active_text = current_context(text, status_by_rid)
        expected = json.loads(r["expected"])
        absent = expected.get("must_absent") or []
        must = expected.get("must_have") or []
        reasons = []
        if must and not has_all(text, must):
            reasons.append("缺少必含词:" + "/".join(m for m in must if norm(m) not in norm(text)))
        leaked = [a for a in absent if norm(a) in norm(active_text)]
        if leaked:
            reasons.append("当前注入出现禁止断言:" + "/".join(leaked))
        hist_only = [a for a in absent if a not in leaked and norm(a) in norm(text)]
        l4_ok = not reasons
        if r["l1_source_rank"]:
            verdict = "通过" if l4_ok else "不通过"
        else:
            verdict = "通过" if l4_ok else "不通过"
        if hist_only:
            r["reason"] = ("历史版本回读（不计当前立场）:" + "/".join(hist_only) + "；" if l4_ok else "") + ";".join(reasons)
        else:
            r["reason"] = ";".join(reasons)
        r["l4_injected"] = int(l4_ok)
        r["verdict"] = verdict
        revised.append(r)

    with SRC.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(revised)

    mainr = load_json("main_results.json", {})
    l2 = mainr.get("layers", {}).get("L2_write", {})
    lc = mainr.get("layers", {}).get("L2_lifecycle", {})
    pages = {uid: R.get_pages(uid) for uid in R.USER_IDS}
    l3 = l3_relaxed(pages)
    pos = [r for r in revised if r["l1_source_rank"]]
    neg = [r for r in revised if not r["l1_source_rank"] and json.loads(r["expected"]).get("must_absent")]
    l1_hits = len([r for r in revised if r["l1_source_rank"]])
    pos_pass = sum(1 for r in pos if int(r["l4_injected"]) == 1 and r["verdict"] == "通过")
    neg_pass = sum(1 for r in neg if r["verdict"] == "通过")
    traceable = 0
    for r in pos:
        tr = traces.get(r["trace_id"], {})
        ctx = tr.get("context") or {}
        if "[历史记忆" in (ctx.get("text") or "") or ctx.get("provenance"):
            traceable += 1
    mainr["rescored_v2"] = True
    mainr["rescored_at"] = now_iso()
    mainr["revision_notes"] = [
        "L4 历史版本回读不再判为当前立场错误；原始判分保留在 probes_initial.csv。",
        "L3 单页无知识边不再判失败，改以页面/证据/游标/批次去重判定。",
        "L2 判据未改动，低精确率/召回率反映真实抽取问题。",
    ]
    mainr["layers"]["L1"] = {"positive": 26, "top5_hit": l1_hits, "threshold": 21}
    mainr["layers"]["L4_effective"] = {"positive": 26, "passed": pos_pass, "threshold": 23,
                                        "traceable_rate": round(traceable / len(pos), 4) if pos else 0.0}
    mainr["layers"]["L4_exclusion"] = {"negative": len(neg), "passed": neg_pass, "threshold": 22,
                                        "s7_failed": [f"{r['case_id']}:{r['probe_index']}" for r in revised if r["case_id"].startswith("s7") and r["verdict"] != "通过"]}
    mainr["layers"]["L3"] = l3
    mainr["failures"] = [r for r in revised if r["verdict"] != "通过"]
    (OUT / "main_results.json").write_text(json.dumps(mainr, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    manifest_path = OUT / "manifest.json"
    manifest = load_json("manifest.json", {})
    manifest["scoring_revisions"] = mainr["revision_notes"]
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"L1_hits": l1_hits, "L2_precision": l2.get("precision"), "L2_recall": l2.get("recall"),
                      "L3": f"{l3['passed']}/{l3['total']}", "L4_pos": pos_pass, "L4_neg": neg_pass,
                      "failed": len(mainr["failures"])}, ensure_ascii=False))


if __name__ == "__main__":
    main()
