import re
from decimal import Decimal

from ..core import result

WEIGHTS = dict(事实准确性=25, 证据支撑=25, 推理质量=15, 回答完整性=15, 时效性=10, 证据可追溯性=10)
REF = re.compile(r"\[(E\d+-\d+)\]")


def citation_ids(answer):
    # Eval can be installed independently of the service packages.
    return REF.findall(re.sub(r"`+[^`]*`+|~~~.*?~~~", "", answer, flags=re.S))


def screen(case, row):
    if not row:
        return "missing"
    if row["question"] != case["question"]:
        return "question_mismatch"
    if row.get("error_code") == "context_failed":
        return "context_failed"
    if row["status"] != "done" or not (row.get("answer") or "").strip():
        return "unavailable"
    if case.get("context"):
        first = row.get("previous", {})
        if (first.get("question") != case["context"] or first.get("status") != "done"
                or not row.get("conversation_id") or first.get("conversation_id") != row["conversation_id"]
                or row.get("turn") != first.get("turn", -1) + 1):
            return "context_mismatch"
    answer = row["answer"].replace("％", "%").replace("−", "-").replace("**", "")
    if not case["targets"]:
        if not re.search("无法|不能|不足|未披露|未单独|没有披露|缺少", answer):
            return "missing_abstention"
        if re.search(r"\d\s*(?:%|美元|万台|元)", answer):
            return "check_assertion"
        return "review_abstention"
    for target in case["targets"]:
        pattern = (r"(?<![\d.,+-])([+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)\s*"
                   + re.escape(target["unit"]) + r"(?!/)")
        numbers = [Decimal(n.replace(",", "")) for n in re.findall(pattern, answer)]
        if not numbers:
            return "missing_value_or_unit"
        value = Decimal(str(target["value"]))
        if min(abs(n - value) for n in numbers) > Decimal(str(target["tolerance"])):
            return "value_mismatch"
    return "review_semantics"


def benchmark(case):
    steps = []
    if case.get("context"):
        steps.append(dict(input=dict(question=case["context"])))
    checks = dict(reference=dict(evaluator="benchmark", path="research", expected=case,
                                 required=True),
                  quality=dict(evaluator="six", path="research", required=True,
                               expected="six dimensions", dimensions=WEIGHTS, threshold=85))
    question = dict(question=case["question"])
    if steps:
        question["requires_context"] = True
    steps.append(dict(input=question, answer=checks))
    return dict(id=case["id"], domain="answer", version="benchmark-v1", steps=steps)


def reference(row, spec):
    if row.get("status") in ("missing", "error", "timeout") or row.get("answer") is None:
        return result(None, "no answer")
    flag = screen(spec["expected"], row)
    return result(100 if flag.startswith("review_") else 0, flag, row["answer"])
