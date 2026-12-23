"""File-based collection, replay and reporting."""
import argparse
import asyncio
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import platform
import re
import subprocess
from uuid import uuid4

from .adapters import AgentScopeAdapter, HTTPCollector, LiveCollector, OfflineCollector, TraceCollector
from .core import assess, collect_steps, normalize_observation, plan, validate
from .core.report import compare, diagnostics, markdown
from .core.extensions import DomainPack


def resource_path(path):
    """Resolve old bundled input names without redirecting caller-owned files."""
    if path.exists():
        return path
    root = Path(__file__).resolve().parent
    try:
        relative = path.resolve().relative_to(root)
    except ValueError:
        return path
    from .memory.paths import legacy_case_path
    candidate = legacy_case_path(relative)
    if candidate is not None:
        return candidate
    if relative.parts and relative.parts[0] in ("cases", "rubrics"):
        for domain in ("answer", "memory"):
            candidate = root / domain / relative
            if candidate.is_file():
                return candidate
    return path


def read(path):
    path = resource_path(path)
    if path.suffix == ".jsonl" and path.resolve().is_relative_to(Path(__file__).resolve().parent / "answer/cases"):
        from .answer.cases.loaders import load_native_cases
        return load_native_cases(path)
    from .memory.paths import LONG_TERM
    if path.suffix == ".jsonl" and path.resolve().is_relative_to(LONG_TERM):
        from .memory.cases import load_cases
        return load_cases(path)
    text = path.read_text(encoding="utf-8-sig")
    if path.suffix.lower() == ".json":
        data = json.loads(text)
        return data if isinstance(data, list) else [data]
    return [json.loads(s) for s in text.splitlines() if s.strip()]


def index(items, key):
    rows = {r[key]: r for r in items}
    if len(rows) != len(items):
        raise ValueError("duplicate " + key)
    return rows


def clean(obj):
    if isinstance(obj, dict):
        data = {}
        for key, value in obj.items():
            if re.search(r"(?i)password|secret|authorization|cookie|api[_-]?key|access_token|user_id|tenant_id", key):
                continue
            # Keep numeric rubric versions such as shop@1 through email redaction.
            if key == "rubric_ref" and isinstance(value, str) and re.fullmatch(r"[\w.-]+@v?\d+(?:\.\d+)*", value):
                data[key] = value
            else:
                data[key] = clean(value)
        return data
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


def default_pack(reviews=None, collectors=None, *, suite=None):
    from .domains import investment_pack
    return investment_pack(reviews, collectors, suite=suite)


def scoring_config(args, cases):
    from .memory.paths import bundled_rubric
    path = getattr(args, "rubric", None) or bundled_rubric(cases)
    rubric = json.loads(resource_path(path).read_text(encoding="utf-8-sig")) if path else None
    profile = json.loads(args.profile.read_text(encoding="utf-8-sig")) if args.profile else dict(version="default-v1")
    if not profile.get("version"):
        raise ValueError("profile version required")
    return profile, rubric


def plan_reviews(args, cases, rubric, profile, pack, suite):
    _, configured = plan(cases, rubric, profile, pack.registry())
    if not suite:
        return [c for c in cases if c.get("domain") == "answer"]
    selected = [c for c in cases if any(spec["evaluator"] == "six"
                for _, _, spec in configured[c["id"], len(c["steps"])-1])]
    if getattr(args, "judge", False) and not selected:
        raise ValueError("--judge requires a final six evaluator")
    return selected


async def collect(args, driver=None, *, collectors=None, pack=None, adapter=None):
    custom_pack = pack is not None
    suite = getattr(args, "suite", None)
    pack = pack or default_pack(collectors=collectors, suite=suite)
    cases = read(args.cases)
    if not custom_pack and suite != "memory" and any(
            isinstance(c, dict) and "case_id" in c and "evaluators" in c for c in cases):
        from .answer.cases.loaders import to_native, validate_cases
        cases = [to_native(c) for c in validate_cases(cases)]
    trace, http = getattr(args, "trace", None), getattr(args, "http", None)
    raw = read(args.frozen) if args.frozen else None
    if args.format != "native":
        if args.format not in pack.formats:
            raise ValueError("unknown format: " + args.format)
        cases, raw = pack.formats[args.format](cases, raw)
    cases = validate(cases)
    if suite:
        from .domains import validate_suite
        validate_suite(suite, cases, args)
    if getattr(args, "action", None) == "run":
        profile, rubric = scoring_config(args, cases)
        plan_reviews(args, cases, rubric, profile, pack, suite)

    if raw is not None:
        collector, source = OfflineCollector(raw, project=pack.project), "import"
    elif trace:
        collector, source = TraceCollector(read(trace)), "trace"
    elif http:
        collector, source = HTTPCollector(http), "http"
    elif adapter is not None:
        collector, source = LiveCollector(adapter, pack.project if custom_pack else None), "live"
    elif not custom_pack:
        collector, source = LiveCollector(driver or AgentScopeAdapter(collectors), pack.project), "api"
    else:
        raise ValueError("a runtime adapter is required for --live")
    if isinstance(collector, OfflineCollector):
        collector.validate(cases)
    if pack.validate_input and (custom_pack or source in ("api", "import")):
        for case in cases:
            for step in case["steps"]:
                pack.validate_input(step["input"])

    out = args.out
    out.mkdir(parents=True)
    save(out/"cases.jsonl", *cases)
    with (out/"observations.jsonl").open("x", encoding="utf8") as file:
        for case in cases:
            inputs = [s["input"] for s in case["steps"]]
            async for data in collect_steps(collector, case["id"], inputs):
                print(json.dumps(clean(data), ensure_ascii=False, default=str, allow_nan=False), file=file, flush=True)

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
         source=source, pack=pack.name, **({"eval": suite} if suite else {}),
         files={p.name: digest(p) for p in out.glob("*.jsonl")}))


def score(args, *, pack=None):
    root = args.run
    run, = read(root/"run.json")
    if set(run["files"]) != {"cases.jsonl", "observations.jsonl"} or any(
            digest(root/name) != sha for name, sha in run["files"].items()):
        raise ValueError("modified run")
    cases = validate(read(root/"cases.jsonl"))
    suite = (getattr(args, "suite", None) or run.get("eval")) if pack is None else None
    if suite:
        from .domains import validate_suite
        if run.get("eval", suite) != suite:
            raise ValueError("incompatible run eval")
        validate_suite(suite, cases, args)
    rows = [normalize_observation(row) for row in read(root/"observations.jsonl")]
    if suite == "answer":
        # Normalized traces and old runs may only have the raw call list.
        from .answer.collectors import tool_usage
        for row in rows:
            if "tool_decisions" not in row and row.get("tool_calls") is not None:
                row.update(tool_usage(row))
    observations = {(r["case"], r["step"]): r for r in rows}
    expected = {(c["id"], i) for c in cases for i in range(len(c["steps"]))}
    if len(observations) != len(rows) or observations.keys() != expected:
        raise ValueError("incomplete or duplicate observation")
    profile, rubric = scoring_config(args, cases)
    if pack is not None and (args.judge or args.reviews):
        raise ValueError("--judge and --reviews are for the default investment pack")
    path = args.reviews
    out = args.out / (suite + "_eval") if suite else args.out
    if args.judge:
        from .answer.domain import review_answers
        cases_to_review = plan_reviews(args, cases, rubric, profile, default_pack(suite=suite), suite)
        out.mkdir(parents=True)
        path = out/"reviews.jsonl"
        review_answers(cases_to_review, observations, path)
    if pack is None:
        pack = default_pack(index(read(path), "id") if path else {}, suite=suite)
    verdicts = json.loads(args.verdicts.read_text(encoding="utf-8-sig")) if args.verdicts else None
    report = assess(cases, observations, profile, registry=pack.registry(verdicts), rubric=rubric)
    if not args.judge:
        out.mkdir(parents=True)
    report.update(run=run, id=uuid4().hex, created=datetime.now(timezone.utc),
                  reviews_sha256=digest(path) if path else None, pending=[c["id"] for c in cases if c.get("pending")])
    if suite:
        report["eval"] = suite
    if suite == "answer":
        from .answer.domain import answer_components
        report["components"] = answer_components(report)
    save(out/"results.jsonl", *report["cases"])
    save(out/"report.json", report)
    safe_report = clean(report)
    document = markdown(safe_report)
    (out/"report.md").write_text(document, encoding="utf8")
    print("\n".join(document.splitlines()[2:4]))
    for message in diagnostics(safe_report):
        print(message)
    return report


def main(argv=None, *, pack: DomainPack | None = None, adapter=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    diff = commands.add_parser("compare")
    diff.add_argument("before", type=Path)
    diff.add_argument("after", type=Path)
    formats = ["native", *(pack or default_pack()).formats]
    for name in ("collect", "run", "score", "report"):
        cmd = commands.add_parser(name)
        if name == "report":
            cmd.add_argument("file", type=Path)
            continue
        if pack is None:
            cmd.add_argument("--eval", dest="suite", choices=("memory", "answer"),
                             help="project Eval, reports go under memory_eval/ or answer_eval/")
        cmd.add_argument("--out", type=Path, required=True)
        if name != "score":
            cmd.add_argument("--cases", type=Path, required=True)
            cmd.add_argument("--format", choices=formats, default="native")
            mode = cmd.add_mutually_exclusive_group(required=True)
            mode.add_argument("--frozen", type=Path)
            mode.add_argument("--live", action="store_true")
            mode.add_argument("--http", metavar="URL")
            mode.add_argument("--trace", type=Path)
        else:
            cmd.add_argument("--run", type=Path, required=True)
        if name != "collect":
            cmd.add_argument("--rubric", type=Path)
            cmd.add_argument("--profile", type=Path)
            cmd.add_argument("--verdicts", type=Path)
            mode = cmd.add_mutually_exclusive_group()
            mode.add_argument("--reviews", type=Path)
            mode.add_argument("--judge", action="store_true")
    args = parser.parse_args(argv)
    if args.action == "compare":
        print(compare(read(args.before)[0], read(args.after)[0]))
        return
    if args.action == "report":
        print(markdown(read(args.file)[0]))
        return
    if args.action != "score":
        asyncio.run(collect(args, pack=pack, adapter=adapter))
        if args.action == "collect":
            return
        args.run = args.out
        if not getattr(args, "suite", None):
            args.out = args.out/"score"
    return score(args, pack=pack)


if __name__ == "__main__":
    main()
