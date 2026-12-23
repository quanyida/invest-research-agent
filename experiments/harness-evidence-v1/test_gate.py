
from pathlib import Path
import json
import subprocess
import sys

DIR = Path(__file__).resolve().parent


def run_fixture(tmp, run, *, diffs=None, missing=False, tool_change=False, same_obs=False):
    ledger = tmp / f"{run}.jsonl"
    protocol = tmp / f"{run}.json"
    rows = [
        {"id": f"IC-{g}{i:02}", "agent": {"score": (None if missing and g=="C" and i==16 else
                                                 90+next(diffs, 2) if diffs is not None else 92)},
         "baseline": {"score": 90}}
        for g in "ABC" for i in range(1,17)
    ]
    m = dict(experiment_run=run, locked=dict(LLM_MODEL="deepseek/deepseek-v4.1-flash-1214"),
             collection_kind="real_live", live_collection_complete=True, tools_observation_sha256="a",
             live_observation_sha256={"agent":run,"baseline":run if not same_obs else "r1"},
             tool_comparison="standard_product_vs_tavily_only", question_count=48,
             external_operations={"agent":{"web_search":"tavily"},"baseline":{"web_search":"tavily"}})
    if tool_change:
        m["external_operations"]["agent"]["sec"]="sec"
    protocol.write_text(json.dumps(m), encoding="utf8")
    ledger.write_text("".join(json.dumps(r)+"\n" for r in rows), encoding="utf8")
    return ["--run", str(ledger), str(protocol)]


def cli(*args):
    return subprocess.run([sys.executable, str(DIR/"gate.py"), *args], capture_output=True,
                          text=True, encoding="utf8", env={"PYTHONUTF8":"1"})


def test_accepts_two_independent_runs(tmp_path):
    a=run_fixture(tmp_path,"r1")
    b=run_fixture(tmp_path,"r2")
    single=cli(*a)
    assert single.returncode==2 and json.loads(single.stdout)["runs"][0]["pass_gate"]
    twice=cli(*a,*b)
    assert twice.returncode==0 and json.loads(twice.stdout)["passed"]


def test_missing_replayed_and_mismatched_tool_cannot_evade(tmp_path):
    a=run_fixture(tmp_path,"r1")
    assert cli(*a,*a).returncode==2
    assert cli(*a,*run_fixture(tmp_path,"reuse",same_obs=True)).returncode==2
    assert cli(*a,*run_fixture(tmp_path,"incomplete",missing=True)).returncode==2
    wrong=cli(*a,*run_fixture(tmp_path,"tools",tool_change=True))
    assert wrong.returncode!=0 and "invalid or non-live comparison" in wrong.stderr


def test_gate_rejects_unstable_point_lift(tmp_path):
    a=run_fixture(tmp_path,"r1")
    b=run_fixture(tmp_path,"unstable",diffs=iter([10]*26+[-9]*22))
    out=cli(*a,*b)
    assert out.returncode==2
    stats=json.loads(out.stdout)["runs"][1]
    assert stats["delta"]>=1 and stats["ci95"][0]<=0



def test_shared_calculator_requires_matched_evidence_and_no_mixed_gate(tmp_path):
    first = run_fixture(tmp_path, "r1")
    second = run_fixture(tmp_path, "r2")
    second_protocol = Path(second[-1])
    s = json.loads(second_protocol.read_text("utf8"))
    s["shared_calc"] = True
    second_protocol.write_text(json.dumps(s), encoding="utf8")
    assert "missing matched calculator" in cli(*first,*second).stderr
    s.update(baseline_tools_observation_sha256="b", shared_operation_sha256={
        "web_search":"c","calculate_financial_metrics":"d"})
    second_protocol.write_text(json.dumps(s), encoding="utf8")
    mixed = cli(*first,*second)
    assert mixed.returncode == 2 and not json.loads(mixed.stdout)["same_protocol"]
    first_protocol = Path(first[-1])
    t = dict(s, experiment_run="r1", live_observation_sha256={"agent":"r1","baseline":"r1"})
    first_protocol.write_text(json.dumps(t), encoding="utf8")
    assert cli(*first,*second).returncode == 0
