"""Agent 读取用户投资画像的内部接口。

Agent Service 不直连 API DB（见 docs/database-ownership.md），
因此在 API 侧开一个只读内部端点，鉴权复用 agent_internal_token。

返回结构化画像 + 已渲染好的文本块：
- 结构化部分给需要按字段处理的调用方
- rendered 给 Agent 直接注入上下文，避免渲染规则散落在两个服务里
"""
from __future__ import annotations

import secrets
import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from sqlalchemy import text

from api_service.core.config import get_settings
from api_service.infrastructure.database.session import api_tenant_scope as tenant_scope

router = APIRouter(prefix="/internal/v1", tags=["internal"])

# 字段值 -> 中文。未收录的值原样输出，不做猜测。
LABELS: dict[str, dict[str, str]] = {
    "markets": {"A": "A股", "HK": "港股", "US": "美股", "JP": "日股"},
    "experience": {"novice": "新手", "intermediate": "有一定经验", "professional": "专业投资者"},
    "investment_horizon": {"short": "短期", "medium": "中期", "long": "长期"},
    "asset_types": {
        "stock": "股票", "etf": "ETF", "bond": "债券",
        "fund": "基金", "option": "期权", "crypto": "加密资产",
    },
    "styles": {
        "value": "价值", "growth": "成长", "trend": "趋势",
        "dividend": "红利", "quant": "量化", "contrarian": "逆向",
    },
    "analysis_approach": {"fundamental": "基本面", "technical": "技术面", "quantitative": "量化"},
    "portfolio_style": {"concentrated": "集中", "balanced": "均衡", "diversified": "分散"},
    "risk_tolerance": {"low": "低", "medium": "中", "high": "高"},
    "volatility_tolerance": {"low": "低", "medium": "中", "high": "高"},
    "leverage_attitude": {"avoid": "回避", "cautious": "谨慎", "acceptable": "可接受"},
    "capital_safety_priority": {"high": "高", "medium": "中", "low": "低"},
    "financial_metrics": {
        "free_cash_flow": "自由现金流", "roic": "ROIC", "capex": "资本开支",
        "gross_margin": "毛利率", "net_margin": "净利率", "revenue_growth": "营收增速",
        "debt_ratio": "资产负债率",
    },
    "valuation_methods": {"dcf": "DCF", "pe": "PE", "ps": "PS", "pb": "PB", "ev_ebitda": "EV/EBITDA"},
    "answer_style": {"concise": "简洁", "detailed": "详细"},
}

# 渲染顺序：(维度, 字段, 行标签)
RENDER_PLAN: list[tuple[str, str, str]] = [
    ("investment_basics", "markets", "关注市场"),
    ("investment_basics", "experience", "投资经验"),
    ("investment_basics", "investment_horizon", "投资期限"),
    ("investment_basics", "asset_types", "主要资产"),
    ("investment_style", "styles", "投资风格"),
    ("investment_style", "analysis_approach", "分析方式"),
    ("investment_style", "portfolio_style", "组合方式"),
    ("risk_preferences", "risk_tolerance", "风险承受能力"),
    ("risk_preferences", "drawdown_tolerance", "可接受回撤"),
    ("risk_preferences", "volatility_tolerance", "波动容忍度"),
    ("risk_preferences", "leverage_attitude", "对杠杆的态度"),
    ("risk_preferences", "capital_safety_priority", "本金安全重视度"),
    ("research_preferences", "industries", "关注行业"),
    ("research_preferences", "markets", "重点关注市场"),
    ("research_preferences", "company_types", "偏好公司类型"),
    ("research_preferences", "financial_metrics", "重点财务指标"),
    ("research_preferences", "valuation_methods", "偏好估值方法"),
]

STALE_DAYS = 180

CONSTRAINT_LINE = (
    "使用约束：以上只用于决定分析的组织方式与侧重点（篇幅、结构、顺序、"
    "是否给多空对比、是否给数据图表），不得用于筛选证据、弱化风险提示或"
    "改变客观结论。即使用户偏好成长风格，也必须如实指出估值过高、现金流"
    "恶化等反面证据。"
)

def _unauthorized() -> HTTPException:
    return HTTPException(
        status_code=401,
        detail={"code": "UNAUTHORIZED", "message": "内部鉴权失败"},
    )

def _scope(request: Request) -> tuple[uuid.UUID, uuid.UUID]:
    token = request.headers.get("x-internal-token") or ""
    expected = get_settings().agent_internal_token
    if not token or not secrets.compare_digest(token, expected):
        raise _unauthorized()
    try:
        tenant_id = uuid.UUID(str(request.headers.get("x-tenant-id")))
        user_id = uuid.UUID(str(request.headers.get("x-user-id")))
    except (TypeError, ValueError):
        raise HTTPException(
            status_code=400,
            detail={"code": "BAD_SCOPE", "message": "缺少或非法的租户/用户标识"},
        ) from None
    return tenant_id, user_id


def _label(field: str, value: Any) -> Any:
    mapping = LABELS.get(field)
    if isinstance(value, list):
        return [mapping.get(str(v), str(v)) if mapping else str(v) for v in value]
    if mapping and isinstance(value, str):
        return mapping.get(value, value)
    return value


def _render_value(field: str, value: Any) -> str | None:
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, list):
        return "、".join(str(v) for v in _label(field, value)) if value else None
    if isinstance(value, dict):
        if not value:
            return None
        parts = [f"{k}: {_label(field, v)}" for k, v in value.items()]
        return "、".join(str(p) for p in parts)
    if value is None:
        return None
    text_value = str(_label(field, value))
    return text_value or None


def _stale_note(updated_at: str | None) -> str:
    if not updated_at:
        return ""
    try:
        stamp = datetime.fromisoformat(updated_at)
    except ValueError:
        return ""
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    days = (datetime.now(timezone.utc) - stamp).days
    if days <= STALE_DAYS:
        return ""
    return f"（{stamp.strftime('%Y-%m')} 确认，可能已变化）"


def _render(profile: dict, meta: dict[str, dict[str, Any]]) -> str:
    lines: list[str] = []
    for dim, field, label in RENDER_PLAN:
        value = (profile.get(dim) or {}).get(field)
        rendered = _render_value(field, value)
        if not rendered:
            continue
        note = _stale_note((meta.get(f"{dim}.{field}") or {}).get("updated_at"))
        lines.append(f"- {label}：{rendered}{note}")

    interaction = profile.get("interaction_preferences") or {}
    flags: list[str] = []
    style = interaction.get("answer_style")
    if style:
        flags.append(str(_label("answer_style", style)))
    for key, text_value in (
        ("prefer_conclusion_first", "先给结论"),
        ("prefer_data_charts", "需要数据与图表"),
        ("require_bull_bear_analysis", "需要多空对比"),
        ("require_risk_disclosure", "需要风险提示"),
    ):
        if interaction.get(key) is True:
            flags.append(text_value)
    if flags:
        lines.append(f"- 回答偏好：{'；'.join(flags)}")

    if not lines:
        return ""

    body = "\n".join(lines)
    return (
        "【用户投资画像（用户自述，可能不完整）】\n"
        f"{body}\n\n"
        f"{CONSTRAINT_LINE}"
    )


@router.get("/users/{user_id}/profile")
def internal_profile(user_id: uuid.UUID, request: Request) -> dict[str, Any]:
    tenant_id, scoped_user_id = _scope(request)
    if user_id != scoped_user_id:
        raise HTTPException(
            status_code=403,
            detail={"code": "SCOPE_MISMATCH", "message": "用户标识与内部鉴权范围不一致"},
        )

    with tenant_scope(tenant_id, scoped_user_id) as db:
        row = db.execute(
            text(
                """
                select profile, version, user_edited_fields, updated_at
                from user_investment_profiles
                where user_id = :uid
                """
            ),
            {"uid": scoped_user_id},
        ).mappings().first()

        if row is None:
            return {
                "user_id": str(scoped_user_id),
                "has_profile": False,
                "version": 0,
                "profile": {},
                "rendered": "",
            }

        meta_rows = db.execute(
            text(
                """
                select distinct on (field_path)
                       field_path, source, confidence, created_at
                from user_memory_events
                where user_id = :uid
                order by field_path, created_at desc
                """
            ),
            {"uid": scoped_user_id},
        ).mappings().all()

    meta = {
        r["field_path"]: {
            "source": r["source"],
            "confidence": r["confidence"],
            "updated_at": r["created_at"].isoformat(),
        }
        for r in meta_rows
    }
    profile = row["profile"] if isinstance(row["profile"], dict) else {}
    rendered = _render(profile, meta)

    return {
        "user_id": str(scoped_user_id),
        "has_profile": bool(rendered),
        "version": int(row["version"]),
        "profile": profile,
        "field_meta": meta,
        "rendered": rendered,
        "updated_at": row["updated_at"].isoformat(),
    }
