"""A second domain uses the same CLI and has no dependency on project services."""
from pathlib import Path
import shutil
import subprocess
import sys

from ..__main__ import main, read
from ..examples.shop import PACK, describe

ROOT = Path(__file__).parents[1]
SHOP = ROOT/"examples/shop"


def test_collect_score_compare_report_without_reexecution(tmp_path, capsys):
    requests = []

    async def record(inputs):
        requests.extend(inputs)
        async for row in describe(inputs):
            yield row

    run = tmp_path/"run"
    main(["collect", "--cases", str(SHOP/"cases.jsonl"), "--live", "--out", str(run)],
         pack=PACK, adapter=record)
    assert requests == [c["request"] for c in read(SHOP/"cases.jsonl")]
    original = {p: p.read_bytes() for p in run.iterdir()}
    reports = []
    for version in ("basic", "strict"):
        reports.append(main(["score", "--run", str(run), "--rubric", str(SHOP/f"{version}.json"),
                             "--out", str(tmp_path/version)], pack=PACK, adapter=record))
    basic, strict = reports
    assert basic["passed"] == 2 and basic["expected"] == 4
    assert strict["failed"] == 1 and strict["expected"] == 6
    assert strict["cases"][1]["steps"][0]["checks"][-1]["passed"] is False
    assert len(requests) == 2
    assert original == {p: p.read_bytes() for p in run.iterdir()}
    a, b = [str(tmp_path/v/"report.json") for v in ("basic", "strict")]
    main(["compare", a, b], pack=PACK)
    main(["report", b], pack=PACK)
    captured = capsys.readouterr().out
    assert "新增" in captured and "weight 1 → 2" in captured and "strict" in captured
    assert "2/3 → 2/3" in captured and "threshold 60 → 90" in captured
    assert "answer/all_features" in captured
    main(["compare", b, a], pack=PACK)
    assert "移除" in capsys.readouterr().out


def test_shop_is_standalone_without_project_or_site_packages(tmp_path):
    shutil.copytree(ROOT, tmp_path/"agent_eval", ignore=shutil.ignore_patterns("__pycache__"))
    code = """
import sys
sys.path.insert(0, ".")
from agent_eval.examples.shop import PACK, describe
from agent_eval.__main__ import main
base = 'agent_eval/examples/shop/'
r = main(['run', '--cases', base+'cases.jsonl', '--live', '--out', 'sample',
          '--rubric', base+'basic.json'], pack=PACK, adapter=describe)
assert r['run']['pack'] == 'shop' and r['passed'] == 2
assert not {'agent_eval.domains', 'agent_eval.live', 'agent_eval.api', 'agent_eval.memory_v3',
            'httpx', 'psycopg', 'langgraph', 'agentscope'} & sys.modules.keys()
"""
    subprocess.run([sys.executable, "-I", "-S", "-c", code], cwd=tmp_path, check=True)
