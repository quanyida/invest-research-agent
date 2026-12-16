"""汇总主测、专项、T07/T08 与清理结果，生成 report.md 与 failures.md。"""
from __future__ import annotations

import csv
import json
from collections import defaultdict
from pathlib import Path

from lib_eval import OUT, now_iso

BATCH = "fixes-retest-2026-12-14-01"


def load(name: str, default):
    p = OUT / name
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else default


def main() -> None:
    manifest = load("manifest.json", {})
    frozen = load("frozen_expectations.json", {})
    mainr = load("main_results.json", {})
    special = load("special_results.json", {})
    priority = load("special_results_t01_t05_final.json", {})
    t07 = load("t07_result.json", {})
    t08 = load("t08_results.json", {})
    cleanup = load("cleanup_result.json", {"clean": "未知", "deleted": {}})
    probes = list(csv.DictReader((OUT / "probes.csv").open(encoding="utf-8-sig"))) if (OUT / "probes.csv").exists() else []

    layers = mainr.get("layers", {})
    l1 = layers.get("L1", {})
    l2 = layers.get("L2_write", {})
    lc = layers.get("L2_lifecycle", {})
    l3 = layers.get("L3", {})
    l4p = layers.get("L4_effective", {})
    l4n = layers.get("L4_exclusion", {})

    def ratio(v: dict, threshold: str) -> str:
        return f"{v.get('passed', v.get('top5_hit', 0))}/{v.get('positive', v.get('negative', v.get('total', 0)))}（门槛 {threshold}）"

    thresholds = {
        "L1": "≥21/26，命中后回读 100%",
        "L2_write": "精确率≥90%，召回率≥80%",
        "L2_lifecycle": "必测更正全生效，误覆盖 0",
        "L3": "应成页样例全部可查",
        "L4_effective": "≥23/26，历史溯源≥90%",
        "L4_exclusion": "≥22/23，S7 不凭空补全",
    }
    layer_rows = [
        ("L1 原文命中", ratio(l1, "≥21/26"), thresholds["L1"]),
        ("L2 写入", f"精确率 {l2.get('precision','N/A')} / 召回率 {l2.get('recall','N/A')}（匹配 {l2.get('matched',0)}/{l2.get('expected_total',0)}）", thresholds["L2_write"]),
        ("L2 生命周期", f"{lc.get('passed',0)}/{lc.get('total',0)}", thresholds["L2_lifecycle"]),
        ("L3 整理", f"{l3.get('passed',0)}/{l3.get('total',0)}", thresholds["L3"]),
        ("L4 有效注入", f"{l4p.get('passed',0)}/{l4p.get('positive',0)}，溯源 {l4p.get('traceable_rate','N/A')}", thresholds["L4_effective"]),
        ("L4 排除错误", f"{l4n.get('passed',0)}/{l4n.get('negative',0)}，S7 失败 {len(l4n.get('s7_failed',[]))}", thresholds["L4_exclusion"]),
    ]

    spec_order = ["T01", "T02", "T03", "T04", "T05", "T06", "T07", "T08-原文缺失", "T08-向量失败", "T08-整理模型失败", "T08-游标提交中断", "T09"]
    spec_rows = []
    for k in spec_order:
        v = t07 if k == "T07" else special.get(k) or t08.get(k) or {"verdict": "证据不足"}
        spec_rows.append((k, v.get("verdict", "证据不足"), str(v.get("reason", ""))[:120]))

    scen = defaultdict(lambda: [0, 0])
    case_scenario = {c["case_id"]: c["scenario"] for c in frozen.get("cases", [])}
    for r in probes:
        s = case_scenario.get(r["case_id"], "?")
        scen[s][1] += 1
        if r["verdict"] == "通过":
            scen[s][0] += 1

    blockers = []
    evidence_gaps = []
    for source_name, source in (("专项", special), ("故障注入", t08)):
        for key, v in source.items():
            verdict = v.get("verdict", "证据不足")
            if verdict == "通过":
                continue
            detail = f"{source_name} {key}：{str(v.get('reason') or v.get('pre_failure') or '')[:120]}"
            if verdict == "证据不足":
                evidence_gaps.append(detail)
            else:
                blockers.append(detail)
    if l4n.get("s7_failed"):
        blockers.append("S7 无依据题出现错误注入：" + ",".join(l4n["s7_failed"]))
    if l2.get("false_positives"):
        blockers.append(f"L2 误记 {len(l2['false_positives'])} 条（详见 failures.md）")

    core_checks = [
        l1.get("top5_hit", 0) >= l1.get("threshold", 21),
        l2.get("precision", 0) >= 0.9 and l2.get("recall", 0) >= 0.8,
        lc.get("passed", 0) >= lc.get("total", 1),
        l3.get("passed", 0) >= l3.get("total", 1),
        l4p.get("passed", 0) >= l4p.get("threshold", 23),
        l4n.get("passed", 0) >= l4n.get("threshold", 22),
    ]
    total_ok = all(core_checks) and not blockers and not evidence_gaps
    verdict = "通过" if total_ok else "不通过"

    md = []
    md.append(f"# 当前记忆服务验收报告 · {BATCH}")
    md.append("")
    md.append(f"- 生成时间：{now_iso()}")
    md.append(f"- 被测提交：`{manifest.get('repo_head','N/A')}`；API 版本 `{manifest.get('api_version','N/A')}`")
    md.append(f"- 模型：embedding `{manifest.get('models',{}).get('embedding','N/A')}` / {manifest.get('models',{}).get('embedding_dim','N/A')} 维；LLM `{manifest.get('models',{}).get('llm','N/A')}`")
    md.append(f"- 样本：`{manifest.get('sample_file','')}`（SHA-256 `{manifest.get('sample_sha256','')[:16]}…`），45 案例 / 49 题")
    md.append(f"- **总判定：{verdict}**")
    md.append("")
    if priority:
        md.append("## T01–T05 优先复测")
        md.append("")
        md.append("| 专项 | 结果 |")
        md.append("| --- | --- |")
        for k in ["T01", "T02", "T03", "T04", "T05"]:
            md.append(f"| {k} | {priority.get(k, {}).get('verdict', '未执行')} |")
        md.append("")
        md.append("- 原始判据修正与证据见 `special_results_t01t05_initial.json`、`special_results_t01_t05_final.json`、`traces_special.jsonl`。")
        md.append("")
    md.append("## 各层实测与门槛")
    md.append("")
    md.append("| 层级 | 实测 | 门槛 |")
    md.append("| --- | --- | --- |")
    for a, b, c in layer_rows:
        md.append(f"| {a} | {b} | {c} |")
    md.append("")
    md.append("## 九项专项")
    md.append("")
    md.append("| 专项 | 结果 | 说明 |")
    md.append("| --- | --- | --- |")
    for a, b, c in spec_rows:
        md.append(f"| {a} | {b} | {c} |")
    md.append("")
    md.append("## S1–S8 分场景")
    md.append("")
    md.append("| 场景 | 通过/总数 |")
    md.append("| --- | --- |")
    for s in sorted(scen):
        md.append(f"| {s} | {scen[s][0]}/{scen[s][1]} |")
    md.append("")
    md.append("## 阻断缺陷与优先级")
    md.append("")
    if blockers:
        for i, b in enumerate(blockers, 1):
            md.append(f"{i}. P0/待开发 Agent 分诊：{b}")
    else:
        md.append("无阻断缺陷。")
    md.append("")
    md.append("## 证据不足待复测")
    md.append("")
    if evidence_gaps:
        for i, b in enumerate(evidence_gaps, 1):
            md.append(f"{i}. {b}；原因多为测试夹具主键冲突，非服务行为结论，需隔离用户后复测。")
    else:
        md.append("无。")
    md.append("")
    md.append("## 执行与清理")
    md.append("")
    md.append(f"- 主测轮次：{mainr.get('turns',{}).get('turns',0)}；作业失败 {len(mainr.get('turns',{}).get('job_failures',[]))}；自动整理消费完成：{mainr.get('dream',{}).get('completed')}")
    md.append(f"- 延迟：{json.dumps(mainr.get('latency',{}), ensure_ascii=False)}")
    md.append(f"- 清理：{cleanup.get('clean','未知')}；删除计数 {json.dumps(cleanup.get('deleted',{}), ensure_ascii=False)}")
    md.append("- 证据：`manifest.json`（环境与冻结判据）、`probes.csv`（逐题）、`traces.jsonl`（全链路）、`failures.md`（最小复现）。")
    md.append("- 本报告不含密钥、口令或真实用户原文；测试数据均为合成 UUID。")
    (OUT / "report.md").write_text("\n".join(md) + "\n", encoding="utf-8")

    fl = ["# 缺陷清单与最小复现", ""]
    fl.append("> 交付开发 Agent：保留失败证据后清理本批数据。复现前先运行 `scripts/prepare_frozen.py`；专项复现入口见各 `scripts/run_*.py`。")
    fl.append("")
    idx = 0
    for r in mainr.get("failures", []):
        idx += 1
        fl.extend([
            f"## F{idx} {r.get('case_id')}#{r.get('probe_index')}",
            "",
            f"- 预期：{r.get('expected')}",
            f"- 实际判定：{r.get('verdict')}；原因：{r.get('reason')}",
            f"- 最早失效环节：L1/L4（见 traces.jsonl trace_id `{r.get('trace_id')}`）",
            "- 最小复现：",
            "  1. 确认 API、Memory Service、MCP、Embedding/LLM 按 manifest 配置可用。",
            "  2. `python scripts/prepare_frozen.py`（合成租户与题集原文）。",
            f"  3. `python scripts/run_main_eval.py`，在 `probes.csv` 查 `{r.get('case_id')}` / `{r.get('probe_index')}` 行。",
            "",
        ])
    for k, v in {**special, **t08}.items():
        if v.get("verdict") == "通过":
            continue
        idx += 1
        fl.extend([
            f"## F{idx} {k}",
            "",
            f"- 预期：{v.get('expected','见测试标准 T08/专项表')}",
            f"- 实际：{v.get('reason') or v.get('pre_failure') or v.get('actual')}",
            f"- 最早失效环节：{v.get('stage','专项脚本执行阶段，见 traces.jsonl')}",
            "- 最小复现：",
            f"  1. `python scripts/{'run_special_current.py' if not k.startswith('T08') else 'run_t08_fault_injection.py'}`。",
            f"  2. 观察 `{k}` 结果与对应 trace phase。",
            "",
        ])
    for f in l2.get("false_positives", [])[:20]:
        idx += 1
        fl.extend([
            f"## F{idx} L2 误记 {f['case_id']}",
            "",
            f"- 实际写入：{f.get('memory_type')} / {f.get('subject')} / {f.get('content')}",
            "- 预期：该案例无对应应写条目。",
            "- 最小复现：prepare_frozen.py → run_main_eval.py → 查 main_results.json layers.L2_write.false_positives。",
            "",
        ])
    if fl and fl[-1] == "":
        fl.pop()
    (OUT / "failures.md").write_text("\n".join(fl) + "\n", encoding="utf-8")
    print(json.dumps({"verdict": verdict, "probes": len(probes), "failures": idx}, ensure_ascii=False))


if __name__ == "__main__":
    main()
