"""用户投资画像读写接口。

职责收敛在两点：读画像（页面展示、Agent 注入）、改画像（用户手动修正）。
自动提取偏好属于后续阶段，不在这里做——本模块不接 LLM。

设计要点
- 只允许写白名单字段，防止脏字段流进 prompt
- 所有文本做长度与字符清洗，画像内容会进入上下文，必须当半可信输入处理
- 用户手改过的字段记入 user_edited_fields，后续自动提取不得覆盖
- 行级 FOR UPDATE + 可选 expected_version，避免并发覆盖
"""
from __future__ import annotations

import re
import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import text

from api_service.api.dependencies import check_origin, require_principal
from api_service.core.security import Principal
from api_service.infrastructure.database.session import api_tenant_scope as tenant_scope

router = APIRouter(prefix="/api/v1/profile", tags=["profile"])

# ---------------------------------------------------------------- 字段白名单

# 五维度骨架。类型只用于校验，不是业务枚举——枚举值交给前端约束，
# 后端留出余地，避免用户表达"半个成长半个价值"这类组合时被硬卡住。
SKELETON: dict[str, dict[str, type]] = {
    "investment_basics": {
        "markets": list,
        "experience": str,
        "investment_horizon": str,
        "asset_types": list,
    },
    "investment_style": {
        "styles": list,
        "analysis_approach": list,
        "portfolio_style": str,
        "style_by_market": dict,
    },
    "risk_preferences": {
        "risk_tolerance": str,
        "drawdown_tolerance": str,
        "volatility_tolerance": str,
        "leverage_attitude": str,
        "capital_safety_priority": str,
    },
    "research_preferences": {
        "industries": list,
        "markets": list,
        "company_types": list,
        "financial_metrics": list,
        "valuation_methods": list,
    },
    "interaction_preferences": {
        "answer_style": str,
        "prefer_conclusion_first": bool,
        "prefer_data_charts": bool,
        "require_bull_bear_analysis": bool,
        "require_risk_disclosure": bool,
    },
}

DIMENSION_LABELS = {
    "investment_basics": "投资基本属性",
    "investment_style": "投资风格与策略",
    "risk_preferences": "风险偏好",
    "research_preferences": "投资关注偏好",
    "interaction_preferences": "投研交互偏好",
}

MAX_ITEMS = 12
MAX_ITEM_CHARS = 48
MAX_TEXT_CHARS = 48
MAX_MARKETS_IN_MAP = 8

_CTRL = re.compile(r"[\x00-\x1f\x7f]+")


def _clean_text(value: str) -> str:
    return _CTRL.sub(" ", value or "").strip()[:MAX_TEXT_CHARS]


def _clean_scalar(value: Any) -> Any:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return _clean_text(value)
    return None


def _clean_list(value: list) -> list[str]:
    out: list[str] = []
    for item in value[: MAX_ITEMS * 2]:
        if not isinstance(item, str):
            continue
        cleaned = _clean_text(item)
        if cleaned and cleaned not in out:
            out.append(cleaned)
        if len(out) >= MAX_ITEMS:
            break
    return out


def _clean_map(value: dict) -> dict[str, str]:
    out: dict[str, str] = {}
    for key, val in list(value.items())[:MAX_MARKETS_IN_MAP]:
        if not isinstance(key, str) or not isinstance(val, str):
            continue
        ckey, cval = _clean_text(key), _clean_text(val)
        if ckey and cval:
            out[ckey] = cval
    return out


def _validate_patch(patch: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """校验并清洗增量补丁：只接受白名单内的维度与字段。"""
    if not isinstance(patch, dict) or not patch:
        raise HTTPException(
            status_code=422, detail={"code": "INVALID_PATCH", "message": "patch 不能为空"}
        )
    cleaned: dict[str, dict[str, Any]] = {}
    for dim, fields in patch.items():
        if dim not in SKELETON:
            raise HTTPException(
                status_code=422,
                detail={"code": "UNKNOWN_DIMENSION", "message": f"未知维度：{dim}"},
            )
        if not isinstance(fields, dict) or not fields:
            raise HTTPException(
                status_code=422,
                detail={"code": "INVALID_PATCH", "message": f"{dim} 需要是对象"},
            )
        bucket: dict[str, Any] = {}
        for field, value in fields.items():
            expected = SKELETON[dim].get(field)
            if expected is None:
                raise HTTPException(
                    status_code=422,
                    detail={"code": "UNKNOWN_FIELD", "message": f"未知字段：{dim}.{field}"},
                )
            if expected is list:
                if not isinstance(value, list):
                    raise HTTPException(
                        status_code=422,
                        detail={"code": "INVALID_TYPE", "message": f"{dim}.{field} 需要是数组"},
                    )
                bucket[field] = _clean_list(value)
            elif expected is dict:
                if not isinstance(value, dict):
                    raise HTTPException(
                        status_code=422,
                        detail={"code": "INVALID_TYPE", "message": f"{dim}.{field} 需要是对象"},
                    )
                bucket[field] = _clean_map(value)
            elif expected is bool:
                if not isinstance(value, bool):
                    raise HTTPException(
                        status_code=422,
                        detail={"code": "INVALID_TYPE", "message": f"{dim}.{field} 需要是布尔值"},
                    )
                bucket[field] = value
            else:  # str
                if not isinstance(value, str):
                    raise HTTPException(
                        status_code=422,
                        detail={"code": "INVALID_TYPE", "message": f"{dim}.{field} 需要是字符串"},
                    )
                cleaned_value = _clean_text(value)
                # 空字符串表示清空该字段
                bucket[field] = cleaned_value or None
        cleaned[dim] = bucket
    return cleaned


# ---------------------------------------------------------------- 结构工具


def _skeleton_profile() -> dict[str, dict[str, Any]]:
    """返回各维度齐全的空骨架，未表达的字段为 None / []。"""
    out: dict[str, dict[str, Any]] = {}
    for dim, fields in SKELETON.items():
        out[dim] = {}
        for field, kind in fields.items():
            out[dim][field] = {} if kind is dict else ([] if kind is list else None)
    return out


def _merge_profile(base: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    """把已存画像合并到空骨架上，保证前端永远拿到完整结构。"""
    merged = _skeleton_profile()
    if not isinstance(base, dict):
        return merged
    for dim, fields in base.items():
        if dim not in merged or not isinstance(fields, dict):
            continue
        for field, value in fields.items():
            if field in merged[dim] and value not in (None, [], {}):
                merged[dim][field] = value
    return merged


def _deep_merge(base: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    out = dict(base or {})
    for dim, fields in patch.items():
        current = out.get(dim)
        current = dict(current) if isinstance(current, dict) else {}
        current.update(fields)
        out[dim] = current
    return out


def _flatten(value: Any, prefix: str = "") -> dict[str, Any]:
    """把嵌套画像拍平成 path -> 叶子值，用于生成字段级变更事件。"""
    flat: dict[str, Any] = {}
    if isinstance(value, dict):
        for key, item in value.items():
            path = f"{prefix}.{key}" if prefix else str(key)
            if isinstance(item, dict) and item:
                flat.update(_flatten(item, path))
            else:
                flat[path] = item
    else:
        flat[prefix] = value
    return flat


def _is_empty(value: Any) -> bool:
    return value in (None, [], {})


# ---------------------------------------------------------------- 数据访问


def _load_row(db, user_id: uuid.UUID):
    return db.execute(
        text(
            """
            select profile, version, user_edited_fields, updated_at
            from user_investment_profiles
            where user_id = :uid
            for update
            """
        ),
        {"uid": user_id},
    ).mappings().first()


def _field_meta(db, user_id: uuid.UUID) -> dict[str, dict[str, Any]]:
    """每个字段最近一次变更的来源与置信度，供前端标注"这条是谁说的"。"""
    rows = db.execute(
        text(
            """
            select distinct on (field_path)
                   field_path, source, confidence, created_at
            from user_memory_events
            where user_id = :uid
            order by field_path, created_at desc
            """
        ),
        {"uid": user_id},
    ).mappings().all()
    return {
        row["field_path"]: {
            "source": row["source"],
            "confidence": row["confidence"],
            "updated_at": row["created_at"].isoformat(),
        }
        for row in rows
    }


def _payload(row, edited: list[str], meta: dict[str, dict[str, Any]]) -> dict[str, Any]:
    return {
        "profile": _merge_profile(row["profile"] if row else None),
        "version": int(row["version"]) if row else 0,
        "user_edited_fields": list(edited),
        "field_meta": meta,
        "dimension_labels": DIMENSION_LABELS,
        "updated_at": row["updated_at"].isoformat() if row else None,
    }


# ---------------------------------------------------------------- 接口


class ProfilePatchBody(BaseModel):
    patch: dict[str, dict[str, Any]] = Field(description="增量补丁，形如 {维度: {字段: 值}}")
    expected_version: int | None = Field(default=None, description="乐观锁版本，不匹配返回 409")
    reason: str | None = Field(default=None, max_length=200, description="变更原因，写入事件表")


@router.get("")
def read_profile(principal: Principal = Depends(require_principal)) -> dict[str, Any]:
    with tenant_scope(principal.tenant_id, principal.user_id) as db:
        row = db.execute(
            text(
                """
                select profile, version, user_edited_fields, updated_at
                from user_investment_profiles
                where user_id = :uid
                """
            ),
            {"uid": principal.user_id},
        ).mappings().first()
        edited = list(row["user_edited_fields"] or []) if row else []
        meta = _field_meta(db, principal.user_id)
        return _payload(row, edited, meta)


@router.patch("")
def patch_profile(
    body: ProfilePatchBody,
    principal: Principal = Depends(require_principal),
    _: None = Depends(check_origin),
) -> dict[str, Any]:
    patch = _validate_patch(body.patch)

    with tenant_scope(principal.tenant_id, principal.user_id) as db:
        row = _load_row(db, principal.user_id)

        if row is not None and body.expected_version is not None:
            if int(row["version"]) != body.expected_version:
                raise HTTPException(
                    status_code=409,
                    detail={
                        "code": "VERSION_CONFLICT",
                        "message": "画像已被其他窗口修改，请刷新后重试",
                        "current_version": int(row["version"]),
                    },
                )

        current = dict(row["profile"]) if row and isinstance(row["profile"], dict) else {}
        version = int(row["version"]) if row else 0
        edited = list(row["user_edited_fields"] or []) if row else []

        merged = _deep_merge(current, patch)
        old_flat, new_flat = _flatten(current), _flatten(merged)

        changed = [
            (path, old_flat.get(path), value)
            for path, value in new_flat.items()
            if old_flat.get(path) != value
        ]

        if not changed:
            meta = _field_meta(db, principal.user_id)
            return _payload(row, edited, meta)

        reason = _clean_text(body.reason or "") or None
        for path, old_value, new_value in changed:
            db.execute(
                text(
                    """
                    insert into user_memory_events
                        (user_id, tenant_id, field_path, old_value, new_value,
                         source, change_reason, confidence)
                    values
                        (:uid, :tid, :path, cast(:old as jsonb), cast(:new as jsonb),
                         'user_edit', :reason, 'explicit')
                    """
                ),
                {
                    "uid": principal.user_id,
                    "tid": principal.tenant_id,
                    "path": path,
                    "old": None if _is_empty(old_value) else _json(old_value),
                    "new": None if _is_empty(new_value) else _json(new_value),
                    "reason": reason,
                },
            )

        edited = sorted(set(edited) | {path for path, _, _ in changed})
        new_version = version + 1

        if row is None:
            db.execute(
                text(
                    """
                    insert into user_investment_profiles
                        (user_id, tenant_id, profile, version, user_edited_fields)
                    values (:uid, :tid, cast(:profile as jsonb), :version, :edited)
                    """
                ),
                {
                    "uid": principal.user_id,
                    "tid": principal.tenant_id,
                    "profile": _json(merged),
                    "version": new_version,
                    "edited": edited,
                },
            )
        else:
            db.execute(
                text(
                    """
                    update user_investment_profiles
                       set profile = cast(:profile as jsonb),
                           version = :version,
                           user_edited_fields = :edited,
                           updated_at = now()
                     where user_id = :uid
                    """
                ),
                {
                    "profile": _json(merged),
                    "version": new_version,
                    "edited": edited,
                    "uid": principal.user_id,
                },
            )

        fresh = db.execute(
            text(
                """
                select profile, version, user_edited_fields, updated_at
                from user_investment_profiles
                where user_id = :uid
                """
            ),
            {"uid": principal.user_id},
        ).mappings().first()
        meta = _field_meta(db, principal.user_id)
        payload = _payload(fresh, edited, meta)
        payload["changed_fields"] = [
            {"field_path": path, "old_value": old, "new_value": new}
            for path, old, new in changed
        ]
        return payload


@router.get("/events")
def list_events(
    limit: int = Query(default=30, ge=1, le=200),
    principal: Principal = Depends(require_principal),
) -> dict[str, Any]:
    with tenant_scope(principal.tenant_id, principal.user_id) as db:
        rows = db.execute(
            text(
                """
                select field_path, old_value, new_value, source, confidence,
                       change_reason, created_at
                from user_memory_events
                where user_id = :uid
                order by created_at desc, id desc
                limit :limit
                """
            ),
            {"uid": principal.user_id, "limit": limit},
        ).mappings().all()
    return {
        "items": [
            {
                "field_path": row["field_path"],
                "old_value": row["old_value"],
                "new_value": row["new_value"],
                "source": row["source"],
                "confidence": row["confidence"],
                "change_reason": row["change_reason"],
                "created_at": row["created_at"].isoformat(),
            }
            for row in rows
        ]
    }


def _json(value: Any) -> str:
    import json

    return json.dumps(value, ensure_ascii=False)
