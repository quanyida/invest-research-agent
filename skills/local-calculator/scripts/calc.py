"""本地财务计算脚本（Skill+Script 模式的底层 SDK 函数）。

纯 Python、无外部依赖，便于离线验证受控脚本执行链路。
"""


def annual_return(start_value: float, end_value: float, days: int) -> dict:
    """按起始值、结束值和持有天数计算年化收益率。

    Args:
        start_value: 起始净值，必须大于 0。
        end_value: 结束净值，必须大于 0。
        days: 持有天数，必须大于 0。
    """
    if start_value <= 0 or end_value <= 0 or days <= 0:
        raise ValueError("start_value/end_value must be > 0 and days must be > 0")
    total = (end_value / start_value) - 1.0
    annual = (end_value / start_value) ** (365.0 / days) - 1.0
    return {
        "total_return_pct": round(total * 100, 4),
        "annual_return_pct": round(annual * 100, 4),
        "days": days,
    }
