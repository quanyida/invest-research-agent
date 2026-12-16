"""冻结题集判据，并在 API 库写入隔离的测试租户/用户/消息原文。"""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

from lib_eval import (
    OUT, ROOT, config, execute, fetchall, git_head, http_json, internal_headers,
    now_iso, rid_for, sha256_file, uid_for, norm,
)

BATCH = "qa-req-mem-002-postmerge-20261216"
CFG = config()
TENANT = uid_for(BATCH + "/tenant")
CASES = [json.loads(l) for l in (ROOT / "scripts/eval_cases/memory_eval_cases_v1.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]


def frozen() -> dict:
    items = []
    for i, case in enumerate(CASES, 1):
        ews = [dict(e) for e in case["gold"].get("expected_writes", [])]
        changes = []
        # 标准已注明：第 44 案例 26.1% 的来源为 turn 1，原标注写成 turn 2。
        if case["case_id"] == "s8-multisession-03":
            for e in ews:
                if "26.1" in " ".join(e.get("must_have", [])):
                    e["turn"] = 1
                    changes.append("case44_source_turn_2_to_1")
        # 第 28 案例只有更正句，L2 生命周期改由 T04 覆盖。
        if case["case_id"] == "s5-period-correct-01":
            changes.append("case28_lifecycle_covered_by_T04")
        probes = []
        for j, p in enumerate(case["probes"]):
            must = p.get("must_have") or []
            absent = p.get("must_absent") or []
            targets = sorted({e["turn"] for e in ews if any(norm(m) in norm(" ".join(e.get("must_have", []))) or norm(m) in norm(e.get("report_period", "")) for m in must)})
            if not targets and must:
                for t in case["turns"]:
                    if t["role"] == "user" and all(norm(m) in norm(t["content"]) for m in must):
                        targets.append(t["turn"])
            if case["case_id"] == "s8-multisession-03" and must:
                targets = [1]
            probes.append({
                "probe_index": j,
                "query": p["query"],
                "top_k": int(p.get("top_k") or 5),
                "must_have": must,
                "must_absent": absent,
                "target_turns": targets,
                "scenario": case["scenario"],
            })
        l3_expected = case["scenario"] == "S8" or case["case_id"] in {"s1-dimension-split-01", "s1-same-dim-reverse-01"}
        items.append({
            "index": i,
            "case_id": case["case_id"],
            "scenario": case["scenario"],
            "expected_writes": ews,
            "expected_actions": case["gold"].get("expected_actions", []),
            "expected_drops": case["gold"].get("expected_drops", []),
            "l3_expected_page": l3_expected,
            "annotation_changes": changes,
            "probes": probes,
        })
    return {
        "batch": BATCH,
        "frozen_at": now_iso(),
        "case_count": len(items),
        "probe_count": sum(len(x["probes"]) for x in items),
        "positive_probes": sum(1 for x in items for p in x["probes"] if p["must_have"]),
        "absent_only_probes": sum(1 for x in items for p in x["probes"] if p["must_absent"] and not p["must_have"]),
        "expected_writes": sum(len(x["expected_writes"]) for x in items),
        "l3_expected_samples": [x["case_id"] for x in items if x["l3_expected_page"]],
        "cases": items,
    }


def write_api_messages(frozen_data: dict) -> dict:
    api_dsn = CFG["api_dsn"]
    execute(api_dsn, [(
        "INSERT INTO tenants (id,name,plan,status) VALUES (%s,%s,'free','active') ON CONFLICT (id) DO NOTHING",
        (TENANT, BATCH),
    )], scope=(TENANT, TENANT))
    out = {}
    for case in CASES:
        user = uid_for(BATCH + "/user/" + case["case_id"])
        email = f"{user}@eval.invalid"
        execute(api_dsn, [(
            "INSERT INTO users (id,tenant_id,email,password_hash,role) VALUES (%s,%s,%s,'probe-hash','owner') ON CONFLICT (id) DO NOTHING",
            (user, TENANT, email),
        )], scope=(TENANT, user))
        turns = sorted(case["turns"], key=lambda t: int(t["turn"]))
        conv_ids: dict[str, str] = {}
        rid_of: dict[int, str] = {}
        messages: list[tuple[dict, str, bool]] = []
        last_rid = None
        for t in turns:
            day = (t.get("at") or "2026-01-01")[:10]
            cid = conv_ids.setdefault(day, rid_for(day + "/" + user, BATCH + "/conv"))
            if t["role"] == "user":
                rid = rid_for(case["case_id"] + "/" + str(t["turn"]), BATCH + "/req")
                rid_of[int(t["turn"])] = rid
                last_rid = rid
                messages.append((t, rid, False))
            else:
                rid = last_rid or rid_for(case["case_id"] + "/assistant/" + str(t["turn"]), BATCH + "/req")
                messages.append((t, rid, False))
        # 原轮次无助手原文时补齐，避免抽取/索引因缺助手回答而失败。
        user_rids = {r for _, r, _ in messages}
        for rid in sorted(user_rids):
            if not any(role == "assistant" and r == rid for role, r, _ in [(t["role"], r, s) for t, r, s in messages]):
                base = next(t for t, r, _ in messages if r == rid and t["role"] == "user")
                at = datetime.fromisoformat(base["at"]) + timedelta(seconds=1)
                synth = {"turn": int(base["turn"]) + 1, "at": at.isoformat(), "role": "assistant", "content": "收到。"}
                messages.append((synth, rid, True))
        execute(api_dsn, [(
            "INSERT INTO conversations (id,tenant_id,user_id,title,message_count) VALUES (%s,%s,%s,%s,%s) "
            "ON CONFLICT (tenant_id,id) DO NOTHING",
            (cid, TENANT, user, f"current-eval {case['case_id']} {day}", 0),
        ) for day, cid in conv_ids.items()], scope=(TENANT, user))
        stmts = []
        for t, rid, synthetic in messages:
            mid = rid_for(rid + "/" + t["role"] + "/" + str(t["turn"]), BATCH + "/msg")
            meta = {"turn": int(t["turn"]), "batch": BATCH, "case_id": case["case_id"], "synthetic_assistant": synthetic}
            stmts.append((
                "INSERT INTO messages (id,tenant_id,user_id,conversation_id,request_id,role,content,status,meta,created_at) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,'done',%s::jsonb,%s) ON CONFLICT (id) DO NOTHING",
                (mid, TENANT, user, conv_ids[(t.get("at") or "2026-01-01")[:10]], rid, t["role"], t["content"], json.dumps(meta), t["at"]),
            ))
        execute(api_dsn, stmts, scope=(TENANT, user))
        out[case["case_id"]] = {
            "user_id": user,
            "tenant_id": TENANT,
            "conversations": sorted(set(conv_ids.values())),
            "request_ids": [{"turn": k, "request_id": v} for k, v in sorted(rid_of.items())],
            "synthetic_assistant_count": sum(1 for _, _, s in messages if s),
        }
    return out


def verify_readback(prepared: dict) -> list[dict]:
    results = []
    headers = internal_headers(CFG, TENANT, uid_for(BATCH + "/user/" + CASES[0]["case_id"]))
    for case_id, info in prepared.items():
        h = dict(headers)
        h["x-user-id"] = info["user_id"]
        rid = info["request_ids"][0]["request_id"]
        status, body = http_json("POST", CFG["api_base"] + "/internal/v1/messages/by-ids",
                                 payload={"request_ids": [rid], "limit": 10}, headers=h)
        items = body.get("items", []) if status == 200 else []
        results.append({
            "case_id": case_id,
            "status": status,
            "count": len(items),
            "roles": sorted({x.get("role") for x in items}),
            "rid_ok": all(x.get("request_id") == rid for x in items),
        })
    return results


def main() -> None:
    f = frozen()
    (OUT / "frozen_expectations.json").write_text(json.dumps(f, ensure_ascii=False, indent=2), encoding="utf-8")
    prepared = write_api_messages(f)
    readback = verify_readback(prepared)
    (OUT / "prepared.json").write_text(json.dumps({"tenant": TENANT, "cases": prepared, "readback": readback}, ensure_ascii=False, indent=2), encoding="utf-8")
    manifest = {
        "batch": BATCH,
        "generated_at": now_iso(),
        "repo_head": git_head(),
        "api_version": CFG["api_version"],
        "memory_base": CFG["memory_base"],
        "mcp_url": CFG["mcp_url"],
        "models": {
            "embedding": CFG["embedding_model"],
            "embedding_dim": CFG["embedding_dim"],
            "llm": CFG["llm_model"],
            "api_llm": CFG["root_model"],
        },
        "switches": {
            "dream_enabled": CFG["dream_enabled"],
            "dream_idle_hours": CFG["dream_idle_seconds"],
            "dream_min_notes": CFG["dream_min_notes"],
            "task_type": "research",
            "budget": 1800,
            "mcp_scope": "all",
            "mcp_top_k": 5,
        },
        "timezone": "Asia/Shanghai (GMT+8)",
        "sample_file": "scripts/eval_cases/memory_eval_cases_v1.jsonl",
        "sample_sha256": sha256_file(ROOT / "scripts/eval_cases/memory_eval_cases_v1.jsonl"),
        "sample_counts": {
            "cases": f["case_count"],
            "probes": f["probe_count"],
            "positive_probes": f["positive_probes"],
            "absent_only_probes": f["absent_only_probes"],
            "expected_writes": f["expected_writes"],
        },
        "frozen_overrides": [c for c in f["cases"] if c["annotation_changes"]],
        "commands": [
            f"{ROOT}/.venv/Scripts/python.exe {OUT}/scripts/prepare_frozen.py",
            f"{ROOT}/.venv/Scripts/python.exe {OUT}/scripts/run_main_eval.py",
            f"{ROOT}/.venv/Scripts/python.exe {OUT}/scripts/run_special_current.py",
            f"{ROOT}/.venv/Scripts/python.exe {OUT}/scripts/run_t07_quiet_window.py",
            f"{ROOT}/.venv/Scripts/python.exe {OUT}/scripts/run_t08_fault_injection.py",
            f"{ROOT}/.venv/Scripts/python.exe {OUT}/scripts/cleanup.py",
        ],
        "redaction": "不记录密钥、口令、真实用户数据；所有 case user 均为确定性合成 UUID。",
    }
    (OUT / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"frozen": f["case_count"], "probes": f["probe_count"], "readback_ok": sum(1 for r in readback if r["status"] == 200 and r["count"] >= 2), "readback_total": len(readback)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
