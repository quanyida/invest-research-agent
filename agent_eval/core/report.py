"""Render both legacy and normalized reports without consulting the evaluated agent."""


RESULT_METADATA = {"details", "evaluator_id", "max_score", "status"}


def label(report):
    name = report["profile"].get("version", "default")
    if "rubric" in report:
        rule = report["rubric"]
        return f"{name} / {rule['id']}@{rule['version']}"
    return name


def diagnostics(report):
    for key, text in (("collection_errors", "采集失败"), ("recollect", "需重新采集")):
        for row in report.get(key, []):
            yield f"- {text} · {row['case']} / Step {row['step']} · {', '.join(row['fields'])}"


def _measurement(check):
    score = check["score"]
    if score is None:
        return {"not_applicable": "N/A", "insufficient_data": "数据不足",
                "error": "评分器异常"}.get(check.get("status"), "未评分")
    if check.get("max_score", 100) != 100:
        return f"{score}/{check['max_score']}"
    return str(score)


def markdown(report):
    title = report.get("eval", "agent").title()
    lines = [f"# {title} Eval · {report['run']['id']}", "",
             f"方案 {label(report)}，加权分 {report['score']}，通过率 {report['pass_rate']:.2%}，"
             f"覆盖率 {report['coverage']:.2%}（{report['rated']}/{report['expected']}）",
             f"通过 {report['passed']}，失败 {report['failed']}，无法判定 {report['unknown']}"]
    lines.extend(diagnostics(report))
    labels = report.get("components", {})
    for case in report["cases"]:
        lines.extend(["", f"## {case['domain']} / {case['id']} · {case['status']} · {case['score']}"])
        for step in case["steps"]:
            lines.append(f"- Step {step['index']} · {step['status']} · {step['score']}")
            for check in step["checks"]:
                spec = check.get("config", {})
                component = labels.get(spec.get("evaluator")) or labels.get(spec.get("version"))
                prefix = f"{component} · " if component else ""
                lines.append(f"  - {prefix}{check['group']}/{check['id']} · {_measurement(check)} · {check['reason']}")
    return "\n".join(lines)


def _checks(case):
    return {(s["index"], c["group"], c["id"]): c for s in case["steps"] for c in s["checks"]}


def compare(before, after):
    if before["run"] != after["run"]:
        raise ValueError("reports must share the same collection")
    lines = [f"{label(before)} → {label(after)}"]
    by_id = {c["id"]: c for c in after["cases"]}
    if by_id.keys() != {c["id"] for c in before["cases"]}:
        raise ValueError("case mismatch")
    for a in before["cases"]:
        b = by_id[a["id"]]
        lines.append(f"{a['domain']}/{a['id']}  {a['score']} {a['status']} → {b['score']} {b['status']}")
        old, new = _checks(a), _checks(b)
        for key in sorted(old.keys() | new.keys()):
            step, group, name = key
            prefix = f"  {step}/{group}/{name}"
            if key not in old or key not in new:
                action, row = ("新增", new[key]) if key in new else ("移除", old[key])
                lines.append(f"{prefix}  {action} · {_measurement(row)}")
                continue
            left, right = old[key], new[key]
            keys = left.keys() | right.keys()
            if "evaluation_statuses" not in before or "evaluation_statuses" not in after:
                keys -= RESULT_METADATA
            changes = [k for k in keys if left.get(k) != right.get(k)]
            if changes:
                x, y = left["config"], right["config"]
                fields = [f"{k} {x[k]} → {y[k]}" if k in ("threshold", "weight", "required") else k
                          for k in sorted(x.keys() | y.keys()) if x.get(k) != y.get(k)]
                detail = ", ".join(fields or sorted(changes))
                lines.append(f"{prefix}  {_measurement(left)} → {_measurement(right)} · {detail}")
    lines.extend(diagnostics(after))
    return "\n".join(lines)
