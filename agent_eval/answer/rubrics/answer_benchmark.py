"""Original inline rules for the benchmark CLI, which needs no --rubric."""
WEIGHTS = dict(事实准确性=25, 证据支撑=25, 推理质量=15, 回答完整性=15, 时效性=10, 证据可追溯性=10)


def benchmark_checks(reference, evaluators):
    checks = dict(reference=dict(evaluator="benchmark", path="research", expected=reference, required=True))
    if "six" in evaluators:
        checks["quality"] = dict(evaluator="six", path="research", required=True,
                                 expected="six dimensions", dimensions=WEIGHTS, threshold=85)
    return checks
