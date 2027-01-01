"""Run every pinned stock case through the real data service without retaining upstream payloads."""
from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from contextlib import redirect_stdout
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from queue import Empty, Queue
from threading import Thread, local

SERVICE = Path(__file__).resolve().parents[1]
CATALOG_PATH = SERVICE / "app/providers/catalog.json"
PREFIX = "STOCK_LIVE_CASE:"
STATUSES = {"nonempty", "empty", "timeout", "error", "blocked"}


def now():
    return datetime.now(timezone.utc).isoformat()


def read_catalog():
    return json.loads(CATALOG_PATH.read_text(encoding="utf-8"))


def result_base(name, case):
    return {"interface": name, "case_origin": case.get("example_origin"), "started_at": now()}


def pinned_import(vendor, catalog):
    root = vendor.resolve()
    if root.name != f"akshare-{catalog['commit']}":
        raise ValueError("Vendor path is not the expected pinned source archive name")
    sys.path.insert(0, str(root))
    import akshare
    if not Path(akshare.__file__).resolve().is_relative_to(root) or akshare.__version__ != catalog["akshare_version"]:
        raise ValueError("Loaded AKShare module does not match pinned source")
    return akshare


def child(vendor, name):
    sys.path.insert(0, str(SERVICE))
    from app.data import AKShareProvider, Cache, Catalog, DataError, DataService
    cfg = read_catalog()
    mapping = {r["name"]: r for r in cfg["interfaces"]}
    case = mapping[name]
    provider = AKShareProvider(module=pinned_import(vendor, cfg))
    logging.disable(logging.CRITICAL)
    with open(os.devnull, "w", encoding="utf-8") as sink, TemporaryDirectory(
        prefix="live-akshare-", ignore_cleanup_errors=True
    ) as cachedir:
        with redirect_stdout(sink):
            service = DataService(Catalog(CATALOG_PATH), provider, Cache(Path(cachedir)))
            record = execute_case(service, name, case)
    print(PREFIX + json.dumps(record, ensure_ascii=True, separators=(",", ":")), flush=True)


def execute_case(service, name, case):
    from app.data import DataError
    start = time.monotonic()
    out = result_base(name, case)
    try:
        envelope = service.read_adapter_page(name, case["example_params"], max_rows=1, cache_mode="bypass")
        if not isinstance(envelope, dict) or not all(k in envelope for k in ("meta", "data", "quality", "source")):
            raise ValueError("Invalid normalized envelope")
        if envelope["meta"]["cache"]["hit"] is not False or envelope["meta"]["interface"] != name:
            raise ValueError("Cached or wrong interface in live run")
        data = envelope["data"]
        quality = envelope["quality"]["status"]
        if quality not in {"valid", "empty"} or data.get("type") is None:
            raise ValueError("Unknown envelope type or quality")
        page = data.get("page", {})
        rows = page.get("total_rows") if "rows" in data else None
        if "rows" in data and (not isinstance(rows, int) or (quality == "empty") != (rows == 0)):
            raise ValueError("Inconsistent row count")
        contract = envelope["quality"]["contract"]
        if contract["expected_type"] != case["response_type"]:
            raise ValueError("Runtime and pinned catalog return types disagree")
        out.update(
            status="empty" if quality == "empty" else "nonempty",
            output_type=data["type"],
            total_rows=rows,
            column_count=len(data.get("columns", [])),
            envelope_status="pass",
            expected_response_type=contract["expected_type"],
            observed_response_type=contract["actual_type"],
            type_contract_status=contract["type_status"],
            field_contract_mode=contract["field_mode"],
            field_contract_status=contract["field_status"],
            common_field_status=contract.get("common_field_status"),
        )
        for key in (
            "documented_field_count", "documented_field_overlap", "missing_documented_field_count",
            "common_documented_field_count", "common_documented_field_overlap", "common_missing_documented_field_count",
        ):
            if key in contract:
                out[key] = contract[key]
    except DataError as exc:
        error_code = exc.code if re.fullmatch(r"[A-Z_]{1,50}", exc.code) else "DATA_ERROR"
        error_type = re.fullmatch(r"AKShare query failed \(([a-zA-Z_]\w{0,50})\)", exc.detail)
        out.update(status="error", error_code=error_code, upstream_type=error_type.group(1) if error_type else None)
    except (ImportError, OSError) as exc:
        out.update(status="blocked", error_code="PINNED_IMPORT_OR_OS_FAILURE", error_type=type(exc).__name__)
    except Exception as exc:
        out.update(status="error", error_code="LIVE_VALIDATION_ERROR", error_type=type(exc).__name__)
    out["duration_ms"] = round((time.monotonic() - start) * 1000)
    return out


def run_case(case, vendor, timeout, pause):
    name = case["name"]
    out = result_base(name, case)
    if case.get("example_params") is None or not case.get("callable"):
        return dict(out, status="blocked", error_code="NO_VERIFIED_CASE_OR_SOURCE", duration_ms=0)
    started = time.monotonic()
    time.sleep(pause)
    env = os.environ.copy()
    # Avoid accidentally providing unrelated platform/API credentials to the upstream libraries.
    for key in list(env):
        if re.search(r"api.?key|password|credential|secret|(?:_token)$", key, re.I):
            env.pop(key, None)
    env.update(PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1")
    try:
        with TemporaryDirectory(prefix="live-stock-case-", ignore_cleanup_errors=True) as scratch:
            path = Path(scratch) / "provider.stdout"
            with path.open("wb") as fp:
                p = subprocess.run(
                    [sys.executable, "-X", "utf8", str(Path(__file__).resolve()), "--source", str(vendor), "--child", name],
                    cwd=SERVICE, stdin=subprocess.DEVNULL, stdout=fp, stderr=subprocess.DEVNULL,
                    env=env, timeout=timeout, check=False,
                )
            with path.open("rb") as fp:
                fp.seek(max(0, path.stat().st_size - 8192))
                ending = fp.read(8192).decode("utf-8", "replace").splitlines()
        record = next((json.loads(line[len(PREFIX):]) for line in reversed(ending) if line.startswith(PREFIX)), None)
        if p.returncode or not isinstance(record, dict) or record.get("interface") != name or record.get("status") not in STATUSES:
            return dict(out, status="error", error_code="CHILD_PROCESS_FAILED",
                        duration_ms=round((time.monotonic() - started) * 1000))
        return record
    except subprocess.TimeoutExpired:
        return dict(out, status="timeout", error_code="PROCESS_TIMEOUT",
                    duration_ms=round((time.monotonic() - started) * 1000))
    except (OSError, ValueError) as exc:
        return dict(out, status="blocked", error_code="HARNESS_FAILURE", error_type=type(exc).__name__,
                    duration_ms=round((time.monotonic() - started) * 1000))



def restricted_env():
    env = os.environ.copy()
    for key in list(env):
        if re.search(r"api.?key|password|credential|secret|(?:_token)$", key, re.I):
            env.pop(key, None)
    env.update(PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1")
    return env


class WarmWorker:
    """A bounded provider process. A timed-out case kills it before the next case."""

    def __init__(self, vendor, scratch):
        self.vendor = vendor
        self.scratch = scratch
        self.process = None
        self.events = None

    def start(self):
        proc = subprocess.Popen(
            [sys.executable, "-X", "utf8", str(Path(__file__).resolve()),
             "--source", str(self.vendor), "--worker", "--scratch", str(self.scratch)],
            cwd=SERVICE, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            env=restricted_env(), encoding="utf-8", errors="replace", text=True, bufsize=1,
        )
        events = Queue()
        self.process, self.events = proc, events

        def read():
            try:
                for line in proc.stdout:
                    if line.startswith(PREFIX):
                        events.put(json.loads(line[len(PREFIX):]))
            except (OSError, ValueError):
                pass
            finally:
                events.put(None)

        Thread(target=read, daemon=True).start()

    def close(self, *, force=False):
        proc, self.process = self.process, None
        if proc is None:
            return
        if proc.poll() is None:
            if force:
                proc.kill()
            else:
                proc.stdin.close()
        try:
            proc.wait(timeout=4)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=6)
        if not proc.stdin.closed:
            proc.stdin.close()

    def run(self, case, timeout, pause):
        name = case["name"]
        out = result_base(name, case)
        if case.get("example_params") is None or not case.get("callable"):
            return dict(out, status="blocked", error_code="NO_VERIFIED_CASE_OR_SOURCE", duration_ms=0)
        time.sleep(pause)
        started = time.monotonic()
        try:
            if self.process is None:
                self.start()
            self.process.stdin.write(name + "\n")
            self.process.stdin.flush()
            event = self.events.get(timeout=max(.1, timeout - (time.monotonic() - started)))
            if not event or event.get("interface") != name or event.get("status") not in STATUSES:
                self.close(force=True)
                return dict(out, status="blocked", error_code="WORKER_PROTOCOL_FAILURE",
                            duration_ms=round((time.monotonic() - started) * 1000))
            return event
        except Empty:
            self.close(force=True)
            return dict(out, status="timeout", error_code="PROCESS_TIMEOUT",
                        duration_ms=round((time.monotonic() - started) * 1000))
        except OSError as exc:
            self.close(force=True)
            return dict(out, status="blocked", error_code="HARNESS_FAILURE", error_type=type(exc).__name__,
                        duration_ms=round((time.monotonic() - started) * 1000))


def worker(vendor, scratch):
    sys.path.insert(0, str(SERVICE))
    from app.data import AKShareProvider, Cache, Catalog, DataService
    cfg = read_catalog()
    rows = {r["name"]: r for r in cfg["interfaces"]}
    logging.disable(logging.CRITICAL)
    with open(os.devnull, "w", encoding="utf-8") as sink:
        with redirect_stdout(sink):
            module = pinned_import(vendor, cfg)
            service = DataService(Catalog(CATALOG_PATH), AKShareProvider(module=module), Cache(scratch))
        for line in sys.stdin:
            name = line.strip()
            if name not in rows:
                break
            with redirect_stdout(sink):
                record = execute_case(service, name, rows[name])
            print(PREFIX + json.dumps(record, ensure_ascii=True, separators=(",", ":")), flush=True)


def load_previous(report, cfg):
    if not report.is_file():
        return {}
    previous = {}
    for line in report.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        if row.get("commit") != cfg["commit"]:
            raise ValueError("Existing report was generated against a different commit")
        previous[row["interface"]] = row
    return previous


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True, help="Unpacked pinned official AKShare source ZIP")
    parser.add_argument("--report", type=Path, default=Path("stock-live-results.jsonl"))
    parser.add_argument("--interface", action="append", default=[])
    parser.add_argument("--workers", type=int, default=3)
    parser.add_argument("--timeout", type=float, default=25)
    parser.add_argument("--pause", type=float, default=0.4)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--child", help=argparse.SUPPRESS)
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--scratch", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--isolated-case", action="store_true", help="Restart Python for every case")
    parser.add_argument("--retry-blocked-from", type=Path, help="Select only local harness-blocked cases from this prior report")
    args = parser.parse_args()
    if args.worker:
        worker(args.source, args.scratch)
        return
    if args.child:
        child(args.source, args.child)
        return
    if not 1 <= args.workers <= 4 or not 5 <= args.timeout <= 180 or not .25 <= args.pause <= 30:
        parser.error("Use 1-4 workers, 5-180 seconds/case and a 0.25-30 second pause")
    cfg = read_catalog()
    pinned_import(args.source, cfg)  # Fail fast before scheduling any calls.
    manifest_sha = hashlib.sha256(CATALOG_PATH.read_bytes()).hexdigest()
    cases = {e["name"]: e for e in cfg["interfaces"]}
    selected = list(dict.fromkeys(args.interface)) if args.interface else list(cases)
    if args.retry_blocked_from:
        retry_rows = load_previous(args.retry_blocked_from.resolve(), cfg)
        selected = [name for name in selected if retry_rows.get(name, {}).get("status") == "blocked"]
        if not selected:
            parser.error("No matching blocked cases in prior report")
    if unknown := sorted(set(selected) - cases.keys()):
        parser.error(f"Unknown interface: {unknown}")
    report = args.report.resolve()
    report.parent.mkdir(parents=True, exist_ok=True)
    if report.exists() and not args.resume:
        parser.error("Report already exists; choose a new report or pass --resume")
    results = load_previous(report, cfg)
    if any(row.get("catalog_sha256") != manifest_sha for row in results.values()):
        parser.error("Existing report was generated against a different catalog")
    need = [cases[name] for name in selected if name not in results]
    tls = local()
    warm_workers = []
    scratch = report.parent / ("." + report.stem + "-scratch")
    scratch.mkdir(parents=True, exist_ok=True)

    def run(row):
        if args.isolated_case:
            return run_case(row, args.source.resolve(), args.timeout, args.pause)
        if not hasattr(tls, "worker"):
            tls.worker = WarmWorker(args.source.resolve(), scratch)
            warm_workers.append(tls.worker)
        return tls.worker.run(row, args.timeout, args.pause)

    try:
        with report.open("a", encoding="utf-8", newline="\n") as fp, ThreadPoolExecutor(max_workers=args.workers) as pool:
            futures = [pool.submit(run, row) for row in need]
            for fut in as_completed(futures):
                record = fut.result()
                record.update(commit=cfg["commit"], catalog_sha256=manifest_sha)
                fp.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
                fp.flush()
                results[record["interface"]] = record
                print(f"{len(results)}/{len(cases)} {record['status']} {record['interface']}", flush=True)
    finally:
        for warmer in warm_workers:
            warmer.close()
    summary = Counter(results[name]["status"] for name in selected)
    print(json.dumps({"selected": len(selected), "total": len(cases), "counts": summary,
                      "report": str(report)}, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
