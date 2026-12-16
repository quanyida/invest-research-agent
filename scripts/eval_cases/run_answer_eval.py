"""Frozen, claim-level Answer Eval. No model calls or database writes."""
import argparse
import json
import re
from collections import defaultdict
from datetime import date
from decimal import Decimal
from pathlib import Path
from statistics import mean
from uuid import UUID

HERE = Path(__file__).resolve().parent
WEIGHTS = dict(事实准确性=25, 证据支撑=25, 推理质量=15, 回答完整性=15, 时效性=10, 证据可追溯性=10)
REF = re.compile(r"\[(E\d+-\d+)\]")
NUMBER = r"[+-]?\d+(?:\.\d+)?"
DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
OPS = {"等权均值": mean, "合计": sum, "上涨家数": lambda xs: sum(x > 0 for x in xs),
       "下跌家数": lambda xs: sum(x < 0 for x in xs)}


def read_rows(path):
    rows = {}
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        if line.strip():
            row = json.loads(line)
            key = row["id"]
            if not key or key in rows:
                raise ValueError(f"{path} 重复或空 ID {key}")
            rows[key] = row
    if not rows:
        raise ValueError(f"{path} 无样本")
    return rows


def load_run(conn, run_id, question):
    row = conn.execute("""
        SELECT r.answer, c.question, c.tenant_id, c.user_id, c.message_id, c.turn
        FROM chat_runs c JOIN run_results r ON r.run_id=c.id AND r.tenant_id=c.tenant_id
          AND r.user_id=c.user_id AND r.message_id=c.message_id
        WHERE c.id=%s AND r.status='done'
    """, (UUID(run_id),)).fetchone()
    if not row or row[1] != question:
        raise ValueError(f"{run_id} 无成功结果或题目不一致")
    evidence = conn.execute("""
        SELECT seq, coalesce(nullif(tool, ''), upstream_tool), facts, data_as_of, source_published_at, period_end
        FROM evidence WHERE tenant_id=%s AND user_id=%s AND message_id=%s ORDER BY seq
    """, row[2:5])
    return {"answer": row[0], "facts": flatten_facts(evidence), "run_id": run_id, "turn": row[5]}


def flatten_facts(evidence):
    facts = []
    for seq, tool, items, as_of, published, period in evidence:
        for item in items or []:
            facts.append({**item, "source": f"{tool}#{seq}" if tool else "",
                          "as_of": str(as_of or published or period or "")[:10],
                          "published": str(published or "")[:10]})
    return facts


def local_agent_db():
    import psycopg
    from psycopg.conninfo import conninfo_to_dict

    env = (HERE.parents[1] / ".env").read_text(encoding="utf-8-sig")
    url = next(line.split("=", 1)[1].strip().strip("'\"") for line in env.splitlines()
               if line.startswith("AGENT_DATABASE_URL="))
    params = conninfo_to_dict(url.replace("postgresql+psycopg://", "postgresql://", 1))
    if (params.get("host"), params.get("port"), params.get("dbname")) != (
            "127.0.0.1", "55434", "invest_agent"):
        raise ValueError("仅允许本地 55434/invest_agent")
    return psycopg.connect(
        host="127.0.0.1", hostaddr="127.0.0.1", port=55434, dbname="invest_agent",
        user=params["user"], password=params["password"], connect_timeout=3, autocommit=True,
        options="-c default_transaction_read_only=on -c timezone=Asia/Shanghai -c statement_timeout=5000",
    )


def set_scope(conn, record):
    scope = tuple(str(UUID(record[key])) for key in ("tenant_id", "user_id"))
    conn.execute("SELECT set_config('app.tenant_id', %s, true), set_config('app.user_id', %s, true)", scope)


def replay(records, cases):
    results = {}
    with local_agent_db() as conn:
        for key, case in cases.items():
            record = records[key]
            with conn.transaction():
                if "tenant_id" in record or "user_id" in record:
                    set_scope(conn, record)
                results[key] = load_run(conn, record["run_id"], case["question"])
    return results


def matches(value, claim):
    if claim.get("exact"):
        return value == claim["value"]
    return (bool(re.fullmatch(NUMBER, value)) and
            abs(Decimal(value) - Decimal(claim["value"])) <= Decimal(claim.get("tol", "0")))


def supported(claim, value, facts):
    inputs = claim.get("inputs")
    if inputs:
        if len(facts) != len(inputs):
            return False
        numbers = []
        for fact in facts:
            raw = str(fact.get("value"))
            if (fact.get("metric") != claim["input_metric"] or fact.get("unit") != claim["input_unit"]
                    or not re.fullmatch(NUMBER, raw)
                    or fact.get("entity") not in inputs
                    or Decimal(raw) != Decimal(inputs[fact["entity"]])):
                return False
            numbers.append(Decimal(raw))
        return (sorted(f.get("entity", "") for f in facts) == sorted(inputs)
                and matches(value, {**claim, "value": str(OPS[claim["metric"]](numbers))}))
    return bool(facts) and all(
        all(f.get(key, "") == claim[key] for key in ("entity", "metric", "unit"))
        and matches(str(f.get("value")), claim)
        and matches(value, {**claim, "value": str(f.get("value"))}) for f in facts)


def evaluate(case, record):
    answer = record["answer"].replace("**", "").replace("−", "-").replace("％", "%")
    answer = re.sub(r"(?m)^\s*\d+[.、]\s+", "", answer)
    answer = re.sub(r"(?<=\d),(?=\d{3}(?:\D|$))", "", answer)
    cutoff = date.fromisoformat(case["as_of"])
    index = defaultdict(list)
    for fact in record["facts"]:
        if fact.get("fact_id"):
            index[fact["fact_id"]].append(fact)

    checks = {name: [] for name in WEIGHTS}
    failures, hard, details = [], [], []
    stats = defaultdict(list)

    def check(dim, ok, reason, gate=True):
        checks[dim].append(bool(ok))
        if not ok:
            failures.append(reason)
            if gate:
                hard.append(reason)

    def resolves(ref):
        return (len(index[ref]) == 1 and bool(str(index[ref][0].get("source") or "").strip())
                and ("turn" not in record or ref.startswith(f"E{record['turn']}-")))

    def fresh(fact):
        try:
            return (fact.get("as_of") == case["as_of"]
                    and (not fact.get("published") or date.fromisoformat(fact["published"]) <= cutoff))
        except ValueError:
            return False

    refs = REF.findall(answer)
    if re.search(r"\[E[^\]]*\]", REF.sub("", answer)):
        check("证据可追溯性", False, "非法引用格式")
    check("证据可追溯性", refs and all(map(resolves, refs)), "引用缺失、歧义、跨轮或无来源")
    check("时效性", set(DATE.findall(answer)) == {case["as_of"]},
          "回答快照不匹配")
    check("时效性", refs and all(resolves(r) and fresh(index[r][0]) for r in refs), "证据日期缺失、过期或未来")
    clauses = [s.strip() for s in re.split(r"[。；;\n，,！？]", answer) if s.strip()]
    remaining = [DATE.sub("", REF.sub("", s)) for s in clauses]
    used_refs = []
    for claim in case["claims"]:
        label = claim["entity"] + claim["metric"]
        unit = re.escape(claim["unit"])
        token = NUMBER
        if claim.get("exact") and not re.fullmatch(NUMBER, claim["value"]):
            token = re.escape(claim["value"]) + "|" + NUMBER
        pattern = re.compile(re.escape(claim["entity"]) + r"\s*的?\s*" + re.escape(claim["metric"])
                             + rf"\s*(?:为|是|[:：=])?\s*({token})\s*{unit}(?![\d.%亿万])")
        hits = [(i, m) for i, s in enumerate(clauses) for m in pattern.finditer(s)]
        check("回答完整性", hits, f"遗漏 {label}", False)
        value = hits[0][1][1] if hits else ""
        correct = len(hits) == 1 and matches(value, claim)
        check("事实准确性", correct, f"{label} 期望 {claim['value']} 实得 {value or '缺失'} 或重复")
        if re.fullmatch(NUMBER, claim["value"]):
            stats["数字准确率"].append(correct)
        cited = []
        if hits:
            i, match = hits[0]
            remaining[i] = remaining[i].replace(match[0], "", 1)
            tail = clauses[i][match.end():]
            cited = REF.findall(re.match(r"(?:\s*\[E\d+-\d+\])*", tail)[0])
        used_refs.extend(cited)
        valid = bool(cited) and all(map(resolves, cited))
        facts = [index[r][0] for r in cited] if valid else []
        support = valid and supported(claim, value, facts)
        check("证据可追溯性", valid, f"{label} 缺少可解析的紧邻引用")
        check("证据支撑", support, f"{label} 与引用内容不符")
        if hits:
            stats["无源断言率"].append(not support)
        if claim.get("inputs"):
            check("推理质量", support, f"{label} 明细重算失败")
        details.append(dict(claim=label, expected=claim["value"], actual=value, refs=cited,
                            evidence=[{k: f.get(k) for k in ("source", "entity", "metric", "value",
                                                              "unit", "as_of", "published")} for f in facts],
                            supported=support))

    if sorted(used_refs) != sorted(refs):
        check("证据支撑", False, "存在未绑定断言的引用")
    extras = [n for s in remaining for n in re.findall(NUMBER, s)]
    if extras:
        stats["无源断言率"].extend([True] * len(extras))
        check("证据支撑", False, f"未核验数字 {extras}")
    if case.get("refusal"):
        chinese_amount = re.search(r"[零〇一二两三四五六七八九十百千万亿]+(?:亿|万|元|成|家|%)", answer)
        invented = bool(extras or chinese_amount or any(re.search(NUMBER, d["actual"]) for d in details))
        stats["空结果编造率"].append(invented)
        check("事实准确性", not invented, "未披露却给数")
    for term in case["required"]:
        check("回答完整性", term in answer, f"缺少 {term}", False)
    contradiction = bool(re.search(case["forbid"], answer))
    reasoning = bool(re.search(case["reason"], answer)) and not contradiction
    check("推理质量", reasoning, "推理依据不足或结论矛盾")
    if case.get("conflict"):
        stats["冲突自检率"].append(reasoning and all(checks["事实准确性"]))
    scores = {k: round(mean(v) * 100, 2) for k, v in checks.items()}
    score = round(sum(scores[k] * w / 100 for k, w in WEIGHTS.items()), 2)
    return dict(id=case["id"], question=case["question"], run_id=record.get("run_id"), score=score, passed=score >= 85 and not hard,
                dimensions=scores, failures=failures, gates=hard, details=details, stats=stats)


def summarize(results):
    metrics = {}
    for key in ("数字准确率", "无源断言率", "空结果编造率", "冲突自检率"):
        values = [v for row in results for v in row["stats"].get(key, [])]
        metrics[key] = dict(count=sum(values), total=len(values),
                            percent=round(mean(values) * 100, 2) if values else None)
    return dict(total=len(results), passed=sum(r["passed"] for r in results),
                score=round(mean(r["score"] for r in results), 2),
                dimensions={k: round(mean(r["dimensions"][k] for r in results), 2) for k in WEIGHTS},
                metrics=metrics)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", type=Path, default=HERE / "answer_eval_cases_v1.jsonl")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--samples", action="store_true", help="仅校准，使用模拟回答")
    mode.add_argument("--answers", type=Path)
    mode.add_argument("--runs", type=Path, help="本地 Agent 库的 id/run_id JSONL")
    parser.add_argument("--only", help="逗号分隔题号")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    cases = read_rows(args.cases)
    records = read_rows(args.answers or args.runs or HERE / "answer_eval_samples_v1.jsonl")
    ids = list(dict.fromkeys(i.strip() for i in args.only.split(","))) if args.only else list(cases)
    missing = set(ids) - (cases.keys() & records.keys())
    if missing or (not args.only and records.keys() != cases.keys()):
        parser.error(f"题号不匹配 {sorted(missing or records.keys() - cases.keys())}")
    if args.runs:
        records = replay(records, {k: cases[k] for k in ids})
    rows = [evaluate(cases[k], records[k]) for k in ids]
    overall = summarize(rows)
    groups = {g: summarize([r for r in rows if r["id"].startswith(g)]) for g in sorted({k[0] for k in ids})}
    mode_name = "模拟校准" if args.samples else "本地回放" if args.runs else "文件回放"
    report = dict(mode=mode_name, cases=args.cases.name, weights=WEIGHTS, summary=overall, groups=groups, results=rows)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), "utf8")
    lines = [f"# Answer Eval · {mode_name}", "",
             f"均分 {overall['score']}，通过 {overall['passed']}/{len(rows)}", "",
             "|题型|通过|均分|" + "|".join(WEIGHTS) + "|", "|---|" + "---:|" * 8]
    for k, s in {"全部": overall, **groups}.items():
        lines.append(f"|{k}|{s['passed']}/{s['total']}|{s['score']}|" +
                     "|".join(map(str, s["dimensions"].values())) + "|")
    lines.append("")
    for name, m in overall["metrics"].items():
        value = f"{m['percent']}% ({m['count']}/{m['total']})" if m["total"] else "N/A"
        lines.append(f"- {name} {value}")
    lines.extend(["", "## 逐题结果", ""])
    for row in rows:
        status = "通过" if row["passed"] else "失败"
        lines.append((f"- {row['id']} {row['score']} {status} " + "，".join(row["failures"])).rstrip())
    (args.out / "report.md").write_text("\n".join(lines) + "\n", "utf8")
    print(lines[2])
    return int(overall["passed"] != len(rows))


if __name__ == "__main__":
    raise SystemExit(main())
