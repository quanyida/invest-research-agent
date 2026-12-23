
from __future__ import annotations
import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path
import random
from statistics import mean
from unittest.mock import patch
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from agent_eval.__main__ import read, validate
from agent_eval.answer import capability_report as original


def historical_digest_diff():
    def blob(ref):
        return subprocess.check_output(["git", "show", ref], cwd=ROOT)
    pairs = {
        "cases": ("agent_eval/cases/investment_capability_v1.jsonl",
                  "agent_eval/answer/cases/investment_capability_v1.jsonl"),
        "rubric": ("agent_eval/rubrics/investment_capability_v1.json",
                   "agent_eval/answer/rubrics/investment_capability_v1.json")}
    out = {}
    for key, (old, new) in pairs.items():
        before = blob("de9d101:" + old)
        after = (ROOT / new).read_bytes()
        # Worktree may use checkout CRLF. Canonicalize it, not record contents.
        clean = lambda b: b.replace(b"\r\n", b"\n")
        sha = lambda b: hashlib.sha256(clean(b)).hexdigest()
        row = dict(historical_sha256=sha(before), current_sha256=sha(after))
        if key == "cases":
            historic = [json.loads(s) for s in before.decode("utf8").splitlines() if s]
            now = validate(read(ROOT / new))
            spec = lambda seq: [(c["id"], c["version"], c["metadata"],
                                  c["steps"][0]["input"], c["steps"][0]["expectations"])
                                 for c in seq]
            old_specs, new_specs = spec(historic), spec(now)
            row.update(case_count=len(now), case_ids_unchanged=[t[0] for t in old_specs] ==
                       [t[0] for t in new_specs], question_and_expectation_equivalent=old_specs == new_specs,
                       changes=[a[0] for a, b in zip(old_specs, new_specs) if a != b])
        else:
            row["unchanged"] = sha(before) == sha(after)
        out[key] = row
    return out


def paired(rows, metric=None):
    result = original.paired(rows, metric)
    if result["n"]:
        result["losses"] = result["n"] - result["wins"] - result["ties"]
    return result


def bootstrap(rows):
    ds = [r["agent"]["score"] - r["baseline"]["score"] for r in rows
          if all(r[a]["score"] is not None for a in original.ARMS)]
    if not ds:
        return None
    rng = random.Random(21)
    scores = sorted(mean(rng.choices(ds, k=len(ds))) for _ in range(10_000))
    return [scores[249], scores[9749]]


def values(values_):
    usable = sorted(x for x in values_ if type(x) in (int, float))
    n = len(usable)
    if not n:
        return dict(n=0, sum=None, mean=None, p50=None, p95=None)
    import math
    return dict(n=n, sum=sum(usable), mean=mean(usable), p50=usable[math.ceil(.5*n)-1],
                p95=usable[math.ceil(.95*n)-1])


def stats(rows, group):
    parts = {}
    for arm in original.ARMS:
        items = [r[arm] for r in rows]
        pending_states={"not_run_source_unavailable","unobserved_at_quota_stop"}
        observed=[i for i in items if i.get("status") not in pending_states]
        parts[arm] = dict(
            planned=len(items), attempted=len(observed),
            not_run=sum(i.get("status")=="not_run_source_unavailable" for i in items),
            possibly_in_flight=sum(i.get("status")=="unobserved_at_quota_stop" for i in items), scored=sum(i["score"] is not None for i in items),
            passed_85=sum(i["score"] is not None and i["score"] >= 85 for i in items),
            retrieval=dict(Counter(str(i.get("source")) for i in items)),
            support=dict(Counter(str(i.get("support")) for i in items)),
            wall_ms=values(i.get("wall_ms") for i in items),
            answer_tokens=values(i.get("answer_tokens") for i in items),
            prompt_tokens=values(i.get("prompt_tokens") for i in items),
            completion_tokens=values(i.get("completion_tokens") for i in items),
            reasoning_tokens=values(i.get("reasoning_tokens") for i in items),
            judge_tokens=values(i.get("tokens") for i in items),
            llm_calls=values(i.get("llm_calls") for i in observed),
            tool_calls=values(len(i.get("tools") or []) for i in observed),
            search_calls=values(sum(c["tool"] == "web_search" for c in (i.get("tools") or [])) for i in observed),
            fixed_judge_correct=sum(i.get("fixed") is True for i in items),
            billing_usd=None)
    return dict(pair=paired(rows), directions={k: paired(rows, k) for k in original.RULE["dimensions"]},
                historical_bootstrap_definition_interval=bootstrap(rows) if group == "all" else None,
                arm=parts)


def split(rows, specs):
    return {group: stats([r for r in rows if group == "all" or specs[r["id"]]["metadata"]["group"] == group], group)
            for group in ("all", "A", "B", "C")}


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf8")


def render(data):
    def f(x):
        return "N/A" if x is None else f"{x:.2f}"
    def score(p):
        if not p["n"]:
            return "无可评分配对"
        return (f'{p["n"]} 对；{f(p["agent"])} / {f(p["baseline"])}；差 {f(p["delta"])}；'
                f'{p["wins"]}/{p["ties"]}/{p["losses"]}')
    lines = ["# 投研专业能力 48 题复跑", "", "投研组在前，普通组在后。胜/平/负按未舍入题分、相等即平。缺分不计入配对。",
             "", "| 范围 | 历史 | 本次 |", "|---|---|---|"]
    for g in ("all", "A", "B", "C"):
        current = score(data["current"][g]["pair"]) if data["current"] else "未运行"
        lines.append(f'| {g} | {score(data["historical"][g]["pair"])} | {current} |')
    if data.get("collection_protocol"):
        m = data["collection_protocol"]
        lines.extend(["", f'本次答题模型配置：{m["locked"].get("LLM_MODEL", "N/A")}；'
                      f'采集分片：{m.get("shards", "N/A")}；裁判请求模型仍由原 Rubric 固定。'
                      "不同版本、答题模型、外部资料与环境不可归因为单一改动。"])
    if data["current"]:
        lines.extend(["","## 八个业务场景","","| 场景 | 历史 | 本次 |","|---|---|---|"])
        for name, ranks in data["scenes"].items():
            lines.append(f'| {name} | {score(ranks["historical"])} | {score(ranks["current"])} |')
    lines.extend(["", "## 七维评分", "", "| 维度 | 历史 | 本次 |", "|---|---|---|"])
    for dim, p in data["historical"]["all"]["directions"].items():
        cp = score(data["current"]["all"]["directions"][dim]) if data["current"] else "未运行"
        lines.append(f"| {dim} | {score(p)} | {cp} |")
    if data["current"]:
        lines.extend(["", "## 成本与耗时", "",
                      "| 组别 | 可评分/尝试 | 总回答 Token | 平均输入/输出 Token | P50/P95 毫秒 | 搜索调用合计 |",
                      "|---|---:|---:|---:|---:|---:|"])
        for era, block in (("历史", data["historical"]), ("本次", data["current"])):
            for arm in original.ARMS:
                a = block["all"]["arm"][arm]
                lines.append(f'| {era} {arm} | {a["scored"]}/{a["attempted"]} | {f(a["answer_tokens"]["sum"])} | '
                             f'{f(a["prompt_tokens"]["mean"])}/{f(a["completion_tokens"]["mean"])} | '
                             f'{f(a["wall_ms"]["p50"])}/{f(a["wall_ms"]["p95"])} | {f(a["search_calls"]["sum"])} |')
    lines.extend(["", "## 逐题", "", "| ID | 历史 投研/普通 | 本次 投研/普通 | 本次检索 投研/普通 |",
                  "|---|---|---|---|"])
    for r in data["cases"]:
        h, c = r["historical"], r["current"]
        hs = "/".join(f(h[a]["score"]) for a in original.ARMS)
        cs = "/".join(f(c[a]["score"]) for a in original.ARMS) if c else "未运行"
        src = "/".join(str(c[a]["source"]) for a in original.ARMS) if c else "未运行"
        lines.append(f'| {r["id"]} | {hs} | {cs} | {src} |')
    lines.extend(["", "评分、检索、延迟与 Token 明细见同目录 summary.json。未提供实际账单。"
                  "完整最终答案保留于本地 observations.jsonl；公开逐题记录仅含回答指纹和定位信息。"])
    return "\n".join(lines) + "\n"


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--live", type=Path)
    ap.add_argument("--scores", type=Path)
    ap.add_argument("--protocol", type=Path, help="sanitized collection protocol manifest")
    ap.add_argument("--history", type=Path, default=ROOT / "docs/Answer-Eval/investment_capability_v1.jsonl")
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    if bool(a.live) != bool(a.scores):
        ap.error("--live and --scores must be passed together")
    a.out.mkdir(parents=True, exist_ok=False)
    cases = validate(read(original.CASES))
    specs = {c["id"]: c for c in cases}
    # The legacy exporter historically consumed the normalized shape. Use the exact
    # normalized contents, not a replacement benchmark, without modifying repo state.
    normalized = a.out / "normalized-cases.jsonl"
    normalized.write_text("".join(json.dumps(c, ensure_ascii=False) + "\n" for c in cases), encoding="utf8")
    original.CASES = normalized
    historic = read(a.history)
    collection_protocol = None
    if a.protocol:
        raw = json.loads(a.protocol.read_text(encoding="utf-8-sig"))
        # Only explicit public non-credential fields; do not copy an env dump.
        collection_protocol = {k: raw[k] for k in ("revision", "provider_host",
            "model_timeouts", "memory", "web_service", "question_count", "gold_sha256", "rubric_sha256",
            "shards", "difference_from_history", "shared_calc", "shared_operation_sha256",
            "baseline_tools_observation_sha256", "tools_observation_sha256") if k in raw}
        collection_protocol["locked"] = {k: v for k, v in raw.get("locked", {}).items()
            if k in {"LLM_MODEL", "LLM_TEMPERATURE", "LLM_MAX_TOKENS", "LLM_ENABLE_THINKING",
                     "CHAT_TIMEOUT_SECONDS", "MAX_STEPS", "CHAT_MAX_TOOLS",
                     "TOOL_MAX_CALLS_PER_TURN", "TOOL_MAX_CALLS_PER_RUN"}}
    original.verify(historic)
    current = None
    if a.live:
        ledger = a.out / "pairs.jsonl"
        def projection(path):
            rows=read(path)
            if path.name!="observations.jsonl":
                return rows
            for row in rows:
                # Preserve the native exporter, without rewriting immutable
                # captures or inventing an answer for a non-delivered run.
                if row.get("status")!="done":
                    row.setdefault("research",{"started_at":None,"evidence":[]})
                    row["research"].setdefault("started_at",None)
                    row.setdefault("wall_ms",None)
            return rows
        with patch.object(original,"read",projection):
            original.export(a.live, a.scores, ledger)
        current = read(ledger)
        original.verify(current)
        by_id = {r["id"]: r for r in current}
        for arm in original.ARMS:
            for row in read(a.live / arm / "observations.jsonl"):
                item = by_id[row["case"]][arm]
                usage = row.get("usage") or {}
                for key in ("prompt_tokens", "completion_tokens", "reasoning_tokens"):
                    item[key] = usage.get(key)
                item["answer_models_reported"] = sorted({c["model"] for c in row.get("llm_calls") or []
                                                        if isinstance(c.get("model"), str) and c["model"]})
                if item["reasoning_tokens"] is None:
                    rs = [c.get("reasoning_tokens") for c in row.get("llm_calls") or []]
                    if rs and all(type(v) is int for v in rs):
                        item["reasoning_tokens"] = sum(rs)
    history = {r["id"]: r for r in historic}
    now = {r["id"]: r for r in current or []}
    data = dict(protocol=historical_digest_diff(), collection_protocol=collection_protocol,
                historical_ledger_sha256=hashlib.sha256(a.history.read_bytes()).hexdigest(),
                historical=split(historic, specs),
                current=split(current, specs) if current else None, cases=[])
    if current:
        data["scenes"]={}
        for name in sorted({c["metadata"]["scene"] for c in cases}):
            scope={c["id"] for c in cases if c["metadata"]["scene"]==name}
            data["scenes"][name]={"historical":paired([r for r in historic if r["id"] in scope]),
                                  "current":paired([r for r in current if r["id"] in scope])}
        common = {r["id"] for r in current for old in [history[r["id"]]]
                  if all(k[a]["score"] is not None for k in (r, old) for a in original.ARMS)}
        data["common_pair_comparison"] = {
            "n": len(common), "excluded": sorted(specs.keys() - common),
            "historical": split([r for r in historic if r["id"] in common], specs),
            "current": split([r for r in current if r["id"] in common], specs),
        }
    for cid, c in specs.items():
        data["cases"].append(dict(id=cid, **c["metadata"], historical=history[cid],
                                  current=now.get(cid), current_answer_location={
                                      arm: dict(file=f"live/{arm}/observations.jsonl", field="answer",
                                                case=cid) for arm in original.ARMS} if current else None))
    write_json(a.out / "summary.json", data)
    (a.out / "report.md").write_text(render(data), encoding="utf8")


if __name__ == "__main__":
    main()
