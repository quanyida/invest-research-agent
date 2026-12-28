"""Compact reports; raw answers, model thoughts and tool parameters stay in inputs."""
from __future__ import annotations


def _cell(value):
    return str(value if value is not None else "—").replace("|", r"\|").replace("\n", " ").replace("\r", "")


def _row(values):
    return "| " + " | ".join(_cell(value) for value in values) + " |"


def _refs(keys):
    return "、".join(keys) or "—"


def _reference_lines(result, used=None):
    yield "## 原始观测定位"
    for key, loc in sorted(result["references"].items()):
        if used is not None and key not in used:
            continue
        line = f" · 行 {loc['line']}" if loc["line"] else ""
        yield f"- {key} · {loc['source']}{line} · {loc['pointer'] or '/（整行）'}"


def render_cases(result):
    lines = ["# Failure Analyzer · Case", "",
             "原始 Eval 状态和分数仅显示，不重评。归因可信度针对近因；根因仍标为假设。",
             "", "| Case / Step | 原判 | 原分 | 执行分组 | 主因 / 可信度 | 机制 | 次因 |",
             "|---|---|---:|---|---|---|---|"]
    for item in result["cases"]:
        main = item["primary"] or {}
        lines.append(_row((f"{item['case_id']} / {item['step']}", item["eval_case_status"], item["eval_score"],
                           item["lane"], "/".join((main.get("failure_category") or "unknown",
                                                   main.get("confidence") or "")) if main else "—",
                           main.get("mechanism"), "、".join(c["mechanism"] for c in item["secondary"]) or "—")))
    for item in result["cases"]:
        if not item["primary"]:
            continue
        lines.extend(["", f"## {_cell(item['case_id'])} / {item['step']}"])
        for name, c in [("主因", item["primary"]), *(("次因", c) for c in item["secondary"])]:
            lines.extend([
                f"- {name}（{c['confidence']}）· {c['symptom']}",
                f"  - 近因：{c['proximate_cause']}",
                f"  - 根因假设：{c['root_cause_hypothesis']}",
                f"  - 观测：{_refs(c['supporting_evidence'])}",
            ])
        lines.append(f"- 改进：{_refs(item['improvements'])}")
    if result["model_hypotheses"]:
        lines.extend(["", "## 经定位校验的模型假设（不参与归因或评分）"])
        for draft in result["model_hypotheses"]:
            lines.append(f"- {_cell(draft['case_id'])}：{_cell(draft['hypothesis'])}；"
                         f"{_refs(draft['supporting_evidence'])}")
    return "\n".join([*lines, "", *_reference_lines(result), ""])


def render_clusters(result):
    lines = ["# Failure Analyzer · Cluster", "",
             "只按具体机制聚类；两个不同用例以上为重复模式。故障注入与常规题不混算。置信度不是因果证明。",
             "", "| 类型 | 主因数 |", "|---|---:|"]
    for k, n in result["distribution"].items():
        lines.append(_row((result["taxonomy"].get(k, k), n)))
    for c in result["clusters"]:
        lines.extend(["", f"## {c['cluster_id']} · {c['mechanism']}",
                      f"- {c['pattern']} / {c['priority']} / {c['confidence']}",
                      f"- 案例：{_refs(c['affected_cases'])}；组件：{_refs(c['affected_components'])}",
                      f"- 共因假设：{c['common_root_cause']}",
                      f"- 观测：{_refs(c['supporting_evidence'])}"])
    lines.extend(["", "## 改进顺序（建议，不自动执行）"])
    for item in result["improvements"]:
        lines.extend([f"- {item['improvement_id']} · {item['target_component']}：{item['proposed_change']}",
                      f"  - 预期：{item['expected_effect']}；风险：{_refs(item['regression_risks'])}",
                      f"  - 验证：{_refs(item['validation_cases'])}"])
    used = {ref for c in result["clusters"] for ref in c["supporting_evidence"]}
    return "\n".join([*lines, "", *_reference_lines(result, used), ""])
