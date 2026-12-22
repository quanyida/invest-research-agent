import re
from decimal import Decimal

from ..core import result
from .cases.loaders import benchmark
from .rubrics.answer_benchmark import WEIGHTS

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
    answer = re.sub(r"\\(?:text|mathrm|mathbf)\{([^{}]*)\}", r"\1", answer)
    answer = re.sub(r"(?<!\\)(\${1,2})([^$\n]*=[^$\n]*\d)\1", r"\2", answer)
    answer = re.sub(r"(?<=\d)\s*million\s*(?:美元|USD\b)", "百万美元", answer, flags=re.I)
    answer = re.sub(r"(?<=\d)\s*USD\s*/\s*share\b", "美元/股", answer, flags=re.I)
    answer = re.sub(r"US\$\s*([+-]?[\d,]+(?:\.\d+)?)\s*/股", r"\1美元/股", answer)
    conclusion = re.split(r"(?:^|[\n。，])\s*(?:#+\s*)?结论[：:\n]", answer)[-1]
    for target in case["targets"]:
        pattern = (r"(?<![\d.,+-])([+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)\s*"
                   + re.escape(target["unit"]) + r"(?!/)")
        matches = list(re.finditer(pattern, conclusion)) or list(re.finditer(pattern, answer))
        numbers = [Decimal(m[1].replace(",", "")) for m in matches
                   if not re.search(r"(?:不是|并非|而非)\s*$", m.string[:m.start()])]
        if not numbers:
            return "missing_value_or_unit"
        value = Decimal(str(target["value"]))
        if min(abs(n - value) for n in numbers) > Decimal(str(target["tolerance"])):
            return "value_mismatch"
    return "review_semantics"


def reference(row, spec):
    if row.get("status") in ("missing", "error", "timeout") or row.get("answer") is None:
        return result(None, "no answer")
    flag = screen(spec["expected"], row)
    return result(100 if flag.startswith("review_") else 0, flag, row["answer"])
