"""File-based collection, replay and reporting."""
import argparse
from copy import deepcopy
import asyncio
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import platform
import re
import subprocess
from uuid import uuid4

from . import BUILTINS, assess, model_judge, validate
from .rubric import bind
from .domains import benchmark, evaluators, legacy
from .collectors import observation, select


def read(path):
    return [json.loads(s) for s in path.read_text(encoding="utf-8-sig").splitlines() if s.strip()]


def index(items, key):
    rows = {r[key]: r for r in items}
    if len(rows) != len(items):
        raise ValueError("duplicate " + key)
    return rows


def clean(obj):
    if isinstance(obj, dict):
        return {k: clean(v) for k, v in obj.items() if not re.search(
            r"(?i)password|secret|authorization|cookie|api[_-]?key|access_token|user_id|tenant_id", k)}
    if isinstance(obj, list):
        return list(map(clean, obj))
    if isinstance(obj, str):
        return re.sub(r"(?i)bearer\s+[^\s]+|[\w.+-]+@[\w.-]+|postgresql\S+://\S+", "[redacted]", obj)
    return obj


def save(path, *rows):
    with path.open("x", encoding="utf8") as f:
        for row in rows:
            print(json.dumps(clean(row), ensure_ascii=False, default=str, allow_nan=False), file=f)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def scoring_config(args, cases):
    rubric = json.loads(args.rubric.read_text(encoding="utf-8-sig")) if getattr(args, "rubric", None) else None
    profile = json.loads(args.profile.read_text(encoding="utf8")) if args.profile else dict(version="default-v1")
    if not profile.get("version"):
        raise ValueError("profile version required")
    bind(cases, rubric, profile, set(BUILTINS) | {"judge"} | set(evaluators({})))
    return profile, rubric


async def collect(args, driver=None, *, collectors=None):
    source = read(args.cases)
    raw = read(args.frozen) if args.frozen else []
    prepared = {}
    if args.format in ("legacy", "memory-process"):
        records = index(raw, "case_id")
        cases = []
        for item in source:
            case, prepared[item["case_id"]] = legacy(
                item, records.get(item["case_id"], {}), process_only=args.format == "memory-process")
            cases.append(case)
    else:
        cases = list(map(benchmark, source)) if args.format == "benchmark" else source
        records = index(raw, "id")
    validate(cases)
    if getattr(args, "action", None) == "run":
        scoring_config(args, cases)
    if records.keys() - index(cases, "id").keys():
        raise ValueError("unknown frozen case")
    for case in cases:
        for step in case["steps"]:
            select(step["input"], collectors)
    out = args.out
    out.mkdir(parents=True)
    save(out/"cases.jsonl", *cases)
    with (out/"observations.jsonl").open("x", encoding="utf8") as file:
        for case in cases:
            cid = case["id"]
            inputs = [s["input"] for s in case["steps"]]
            def persist(i, obs):
                data = dict(obs, case=cid, step=i, input=inputs[i])
                print(json.dumps(clean(data), ensure_ascii=False, default=str), file=file, flush=True)

            if args.format in ("legacy", "memory-process"):
                observations = prepared[cid]
            else:
                if args.frozen:
                    frozen = records.get(cid, {})
                    rows = frozen.get("rows", [frozen.get("previous", {}), frozen][-len(inputs):])
                    if not frozen:
                        rows = [{} for _ in inputs]
                else:
                    if driver is None:
                        from .live import chat
                        from functools import partial
                        driver = partial(chat, collectors=collectors)
                    rows = []
                    async for raw_row in driver(deepcopy(inputs)):
                        i = len(rows)
                        row = dict(raw_row, id=cid)
                        if i and args.format == "benchmark":
                            row["previous"] = rows[i-1]
                        persist(i, observation(row, inputs[i], collectors))
                        rows.append(raw_row)
                    if len(rows) != len(inputs):
                        raise ValueError("incomplete collection")
                    continue
                observations = []
                for i, (item, raw_row) in enumerate(zip(inputs, rows, strict=True)):
                    if not raw_row:
                        observations.append(dict(status="missing"))
                        continue
                    if "observation" in raw_row:
                        if raw_row["input"] != item:
                            raise ValueError("input mismatch: " + cid)
                    elif raw_row["question"] != item["question"]:
                        raise ValueError("question mismatch: " + cid)
                    row = dict(raw_row, id=cid)
                    if i and args.format == "benchmark":
                        row["previous"] = rows[i-1]
                    observations.append(observation(row, inputs[i], collectors))
            for i, obs in enumerate(observations):
                persist(i, obs)
    def git(*args):
        try:
            proc = subprocess.run(["git", *args], capture_output=True, text=True)
        except FileNotFoundError:
            return None
        return proc.stdout.strip() if proc.returncode == 0 else None

    revision = git("rev-parse", "HEAD")
    status = git("status", "--porcelain", "--", "agent_eval") if revision else None
    save(out/"run.json", dict(id=uuid4().hex, schema=1, created=datetime.now(timezone.utc),
         python=platform.python_version(), revision=revision, dirty=None if status is None else bool(status),
         source="import" if args.frozen else "api",
         files={p.name: digest(p) for p in out.glob("*.jsonl")}))


def label(report):
    name = report["profile"]["version"]
    if "rubric" in report:
        rule = report["rubric"]
        return f"{name} / {rule['id']}@{rule['version']}"
    return name


def markdown(report):
    lines = [f"# Agent Eval · {report['run']['id']}", "",
             f"方案 {label(report)}，加权分 {report['score']}，通过率 {report['pass_rate']:.2%}，"
             f"覆盖率 {report['coverage']:.2%}（{report['rated']}/{report['expected']}）",
             f"通过 {report['passed']}，失败 {report['failed']}，无法判定 {report['unknown']}"]
    for case in report["cases"]:
        lines.extend(["", f"## {case['domain']} / {case['id']} · {case['status']} · {case['score']}"])
        for step in case["steps"]:
            lines.append(f"- Step {step['index']} · {step['status']} · {step['score']}")
            for check in step["checks"]:
                lines.append(f"  - {check['group']}/{check['id']} · {check['score']} · {check['reason']}")
    return "\n".join(lines)


def score(args):
    root = args.run
    run, = read(root/"run.json")
    if any(digest(root/name) != sha for name, sha in run["files"].items()):
        raise ValueError("modified run")
    cases = read(root/"cases.jsonl")
    rows = read(root/"observations.jsonl")
    observations = {(r["case"], r["step"]): r for r in rows}
    profile, rubric = scoring_config(args, cases)
    out = args.out
    out.mkdir(parents=True)
    if args.judge:
        from .judge import review_batch
        path = out/"reviews.jsonl"
        review_batch([observations[c["id"], len(c["steps"])-1].get("research", {"status": "missing"})
                      for c in cases if c.get("domain") == "answer"], path)
    else:
        path = args.reviews
    reviews = index(read(path), "id") if path else {}
    plugins = evaluators(reviews)
    if args.verdicts:
        plugins["judge"] = model_judge(json.loads(args.verdicts.read_text(encoding="utf8")))
    report = assess(cases, observations, profile, plugins, rubric=rubric)
    report.update(run=run, id=uuid4().hex, created=datetime.now(timezone.utc),
                  reviews_sha256=digest(path) if path else None, pending=[c["id"] for c in cases if c.get("pending")])
    save(out/"results.jsonl", *report["cases"])
    save(out/"report.json", report)
    (out/"report.md").write_text(markdown(clean(report)), encoding="utf8")
    print("\n".join(markdown(report).splitlines()[2:4]))
    return report


def compare(before, after):
    if before["run"] != after["run"]:
        raise ValueError("reports must share the same collection")
    lines = [f"{label(before)} → {label(after)}"]
    for a, b in zip(before["cases"], after["cases"], strict=True):
        lines.append(f"{a['domain']}/{a['id']}  {a['score']} {a['status']} → {b['score']} {b['status']}")
        for x, y in zip(a["steps"], b["steps"], strict=True):
            for left, right in zip(x["checks"], y["checks"], strict=True):
                changes = [k for k in left.keys() | right.keys() if left.get(k) != right.get(k)]
                if changes:
                    fields = sorted(k for k in left["config"].keys() | right["config"].keys()
                                    if left["config"].get(k) != right["config"].get(k))
                    lines.append(f"  {x['index']}/{left['id']}  {left['score']} → {right['score']} "
                                 f"{fields or sorted(changes)}")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    diff = commands.add_parser("compare")
    diff.add_argument("before", type=Path)
    diff.add_argument("after", type=Path)
    for name in ("collect", "run", "score", "report"):
        cmd = commands.add_parser(name)
        if name == "report":
            cmd.add_argument("file", type=Path)
            continue
        cmd.add_argument("--out", type=Path, required=True)
        if name != "score":
            cmd.add_argument("--cases", type=Path, required=True)
            cmd.add_argument("--format", choices=["native", "benchmark", "legacy", "memory-process"], default="native")
            mode = cmd.add_mutually_exclusive_group(required=True)
            mode.add_argument("--frozen", type=Path)
            mode.add_argument("--live", action="store_true")
        else:
            cmd.add_argument("--run", type=Path, required=True)
        if name != "collect":
            cmd.add_argument("--rubric", type=Path)
            cmd.add_argument("--profile", type=Path)
            cmd.add_argument("--verdicts", type=Path)
            mode = cmd.add_mutually_exclusive_group()
            mode.add_argument("--reviews", type=Path)
            mode.add_argument("--judge", action="store_true")
    args = parser.parse_args()
    if args.action == "compare":
        print(compare(read(args.before)[0], read(args.after)[0]))
        return
    if args.action == "report":
        print(markdown(read(args.file)[0]))
        return
    if args.action != "score":
        if args.format in ("legacy", "memory-process") and not args.frozen:
            parser.error(args.format + " requires --frozen")
        asyncio.run(collect(args))
        if args.action == "collect":
            return
        args.run, args.out = args.out, args.out/"score"
    score(args)


if __name__ == "__main__":
    main()
