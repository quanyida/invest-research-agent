"""Compare end-to-end Workspace.grep on four already-downloaded public documents."""
import argparse
import hashlib
import json
import os
import statistics
import sys
import tempfile
import time
import tracemalloc
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services/agent-service"))
from agent_service.file_workspace import native_grep
from agent_service.file_workspace.workspace import Workspace

SAMPLES = [
    ("688155.full.pdf", "application/pdf", "https://static.cninfo.com.cn/finalpage/2023-04-28/1216670440.PDF",
     ["1 年内到期的租赁负债", "租赁负债", "18,216,907.71"]),
    ("deck.pptx", "application/octet-stream", "https://raw.githubusercontent.com/apache/poi/trunk/test-data/slideshow/ececapstonespring2012.pptx",
     ["Music Sound Interpreter", "November 29, 2011", "Team #6"]),
    ("census.xlsx", "application/octet-stream", "https://www2.census.gov/programs-surveys/popest/tables/2020-2024/state/totals/NST-EST2024-POP.xlsx",
     ["Alabama", "California", "Puerto Rico"]),
    ("openai-python.md", "text/markdown", "https://raw.githubusercontent.com/openai/openai-python/main/README.md",
     ["OpenAI Python API library", "install from PyPI", "REST API documentation"]),
]


def p95(values):
    return round(statistics.quantiles(values, n=20, method="inclusive")[18], 3)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("corpus", type=Path)
    parser.add_argument("--repeat", type=int, default=40)
    args = parser.parse_args()
    assert native_grep.executable(), "GNU grep required for the comparison"
    records = []
    with tempfile.TemporaryDirectory(prefix="ira-grep-") as dest:
        ws = Workspace(dest, "benchmark", "benchmark", "benchmark")
        for name, mime, url, queries in SAMPLES:
            data = (args.corpus / name).read_bytes()
            source = ws.ingest(url, name, time.monotonic()+60, fetch=lambda u,d:(data,mime,u))
            fid = source["file_id"]
            def run(backend, query):
                os.environ["FILE_WORKSPACE_GREP_BACKEND"] = backend
                start = time.perf_counter_ns()
                result = ws.grep(query, fid, False, 100, 0, 6, time.monotonic()+15)
                return (time.perf_counter_ns()-start)/1e6, result
            cold, first = run("system", queries[0])
            def all_pages(mode, filter_fid=fid):
                os.environ["FILE_WORKSPACE_GREP_BACKEND"] = mode
                offset = 0
                matches = []
                while offset is not None:
                    result = ws.grep(queries[0], filter_fid, False, 100, offset, 6, time.monotonic()+15)
                    matches += result["hits"]; offset = result["next_offset"]
                return matches
            assert first["hits"]
            assert all_pages("system") == all_pages("python")
            timings = {"python":[], "system":[]}
            for rep in range(args.repeat):
                for q in queries + ["NO_SUCH_TEXT_QA_MARKER_7E63"]:
                    order = ("python","system") if rep % 2 == 0 else ("system","python")
                    sample = {}
                    for mode in order:
                        ms,data_out = run(mode,q)
                        timings[mode].append(ms)
                        sample[mode] = data_out
                    assert sample["python"] == sample["system"], (name,q)
            m = {}
            for mode,t in timings.items():
                tracemalloc.start()
                run(mode,queries[0])
                _,peak = tracemalloc.get_traced_memory()
                tracemalloc.stop()
                m[mode] = {"p50_ms": round(statistics.median(t),3), "p95_ms": p95(t),
                           "python_alloc_peak_kib": round(peak/1024,1)}
            locations = [h["location"] for h in first["hits"]]
            expected = {"688155.full.pdf":{"page":231},"deck.pptx":{"slide":1},
                        "census.xlsx":{"cells":"A10:AJ10"},"openai-python.md":{"line":1}}
            target = expected[name]
            assert any(target.items() <= loc.items() for loc in locations), (name,locations)
            sizes = [f.stat().st_size for f in ws.path.glob(source["sha256"] + ".*.grep-v1.*")]
            records.append({"file":name, "url":url, "size":len(data), "sha256":hashlib.sha256(data).hexdigest(),
                "cold_system_ms":round(cold,3),"query":queries[0],"locations":locations,
                "all_pages_hits":len(all_pages("system")), "index_bytes":sum(sizes), "metrics":m,
                "exact_checks": args.repeat * 4})
    print(json.dumps(records, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
