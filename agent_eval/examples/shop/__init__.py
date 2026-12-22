"""Minimal product copy example. No external model or project services."""
from ...core import result
from ...core.extensions import DomainPack


async def describe(inputs):
    for product in inputs:
        yield {"final_answer": f"{product['name']}，{product['material']}，容量 {product['ml']} mL。"}


def feature_coverage(case, observation, spec):
    features = spec["expected"]
    hits = [x for x in features if x in observation["answer"]]
    return result(len(hits), f"覆盖 {len(hits)}/{len(features)} 项商品特征", hits,
                  max_score=len(features))


PACK = DomainPack("shop", {"feature_coverage": feature_coverage})
