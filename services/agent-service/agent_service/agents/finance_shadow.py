"""Shadow-only recomputation of narrowly recognized displayed rate equalities."""
from __future__ import annotations

import re
from decimal import Decimal, localcontext
from typing import Any

from packages.citations import mask_code

RATE = r"([+-]?\d{1,8}(?:\.\d{1,10})?)%"
GROWTH_RATE = r"\(1([+-])(\d{1,8}(?:\.\d{1,10})?)%\)"
_COMPOUND = re.compile(GROWTH_RATE + r"[×x*]" + GROWTH_RATE + r"-1(?:=|≈)" + RATE)
_INVERSE = re.compile(GROWTH_RATE + r"[÷/]" + GROWTH_RATE + r"-1(?:=|≈)" + RATE)


def finance_shadow(answer: str) -> list[dict[str, Any]]:
    """Do not change answer/quality. Inspect explicit bounded equalities, not prose."""
    bits = re.split(r"[\n：:。；;，,！？|]", mask_code(answer[:24_000]))
    findings: list[dict[str, Any]] = []
    with localcontext() as ctx:
        ctx.prec = 40
        for index, bit in enumerate(bits):
            expression = re.sub(r"\s+|\*\*", "", bit).strip("。")
            expression = expression.translate(str.maketrans("−－％（）＝", "--%()="))
            match = _COMPOUND.fullmatch(expression) or _INVERSE.fullmatch(expression)
            if not match:
                continue
            left_op, left, right_op, right, actual_text = match.groups()
            a = 1 + Decimal(left_op + left) / 100
            b = 1 + Decimal(right_op + right) / 100
            if match.re is _INVERSE and b == 0:
                continue
            expected = ((a * b if match.re is _COMPOUND else a / b) - 1) * 100
            actual = Decimal(actual_text)
            tolerance = Decimal("0.5").scaleb(actual.as_tuple().exponent)
            if abs(actual - expected) > tolerance:
                findings.append({"code": "displayed_rate_conflict", "segment": index,
                                 "operation": "compound" if match.re is _COMPOUND else "solve_target",
                                 "expected_percent": f"{expected:.8f}", "observed_percent": str(actual)})
                if len(findings) == 10:
                    break
    return findings
