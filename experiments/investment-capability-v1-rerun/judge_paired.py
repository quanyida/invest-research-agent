"""Judge both arms via the unchanged native review_run on a scoped Qwen configuration."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import os
import json
from pathlib import Path
import sys
from urllib.parse import urlsplit

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT),str(ROOT/"services/agent-service")]


def qq_settings(path):
    names={"MEMSVC_LLM_MODEL":"LLM_MODEL","MEMSVC_LLM_BASE_URL":"LLM_BASE_URL",
           "MEMSVC_LLM_API_KEY":"LLM_API_KEY"}
    result={}
    for line in path.read_text("utf-8-sig").splitlines():
        key, sep, value = line.partition("=")
        if sep and key.strip() in names:
            result[names[key.strip()]]=value.strip().strip("\"'")
    if (set(result)!=set(names.values()) or result["LLM_MODEL"]!="qwen3.6-flash"
            or not result["LLM_API_KEY"] or urlsplit(result["LLM_BASE_URL"]).scheme!="https"):
        raise SystemExit("pinned original judge route unavailable")
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live",required=True,type=Path)
    parser.add_argument("--scores",required=True,type=Path)
    parser.add_argument("--memory-env",required=True,type=Path)
    parser.add_argument("--tavily-blocked",action="store_true",
                        help="Keep B/C non-scorable when this run independently confirmed provider-wide 432")
    parser.add_argument("--reuse-a-scores",type=Path,
                        help="previous native A caches; use only unchanged key-matched A verdicts")
    args=parser.parse_args()
    os.environ.update(qq_settings(args.memory_env),LLM_ENABLE_THINKING="false")
    from agent_eval.answer import capability_review as native
    from agent_eval.core import result
    original_invoke=native.invoke
    if args.tavily_blocked:
        def guarded(request, source):
            group=request["reference_outputs"]["group"]
            if group in {"B","C"}:
                return dict(result(None,"本轮外部搜索因 Tavily 套餐额度拒绝，联网评分待复测。",
                                   source=source,status="insufficient_data"),
                            tokens=0,attempts=0,errors=["tavily_plan_limit_432"])
            return original_invoke(request,source)
        native.invoke=guarded
    if args.reuse_a_scores:
        frozen={}
        for arm in ("agent","baseline"):
            for i in range(1,17):
                file=args.reuse_a_scores/arm/f"IC-A{i:02}.json"
                record=json.loads(file.read_text("utf-8-sig"))
                if not isinstance(record,dict) or len(record)!=1:
                    raise ValueError("incomplete original A verdict")
                for key,value in record.items():
                    if value.get("score") is None or (key in frozen and frozen[key]!=value):
                        raise ValueError("invalid or conflicting frozen A verdict")
                    frozen[key]=value
        native_model_judge=native.model_judge
        def reuse(cache,invoke=None):
            fallback=native_model_judge(cache,invoke)
            original=native_model_judge(frozen)
            def evaluate(value,spec):
                if spec["expected"]["group"]=="A":
                    verdict=original(value,spec)
                    key=verdict.get("verdict")
                    if key not in frozen:
                        raise ValueError("A reviewed artifact differs from the frozen inputs")
                    cache[key]=frozen[key]
                    return verdict
                return fallback(value,spec)
            return evaluate
        native.model_judge=reuse
    review_run,RULE=native.review_run,native.RULE
    from agent_service.core.config import get_settings
    if get_settings().llm_model!=RULE["model"]:
        raise SystemExit("native rubric model mismatch")
    # Independent native answer verdict caches; both arms hit same Qwen route.
    with ThreadPoolExecutor(max_workers=2) as pool:
        tasks=[pool.submit(review_run,args.live/arm,args.scores/arm) for arm in ("agent","baseline")]
        for task in tasks:
            task.result()


if __name__=="__main__":
    main()
