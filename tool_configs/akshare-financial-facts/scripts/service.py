"""Opt-in localhost sidecar; fixed AKShare operations, no generic dispatcher."""
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal, InvalidOperation
import json
import logging
from functools import lru_cache
from pathlib import Path
from threading import BoundedSemaphore

from fastapi import FastAPI, HTTPException, Request
from jsonschema import Draft202012Validator
from starlette.concurrency import run_in_threadpool

LOG = logging.getLogger(__name__)
SKILL = Path(__file__).resolve().parents[1]
VALIDATE = Draft202012Validator(json.loads((SKILL / "http.json").read_text("utf8"))["operations"][0]["parameters"])
FIELDS = {
    "revenue": ("profit", "OPERATE_INCOME", "营业收入"),
    "parent_net_income": ("profit", "PARENT_NETPROFIT", "归母净利润"),
    "operating_cash_flow": ("cash", "NETCASH_OPERATE", "经营活动产生的现金流量净额"),
}
APIS = {
    ("profit", False): "stock_profit_sheet_by_report_em",
    ("cash", False): "stock_cash_flow_sheet_by_report_em",
    ("profit", True): "stock_profit_sheet_by_quarterly_em",
    ("cash", True): "stock_cash_flow_sheet_by_quarterly_em",
}
POOL = ThreadPoolExecutor(max_workers=4)
SLOTS = BoundedSemaphore(3)
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


@lru_cache(maxsize=32)
def snapshot(endpoint, prefix_code):
    import akshare as ak
    frame = getattr(ak, endpoint)(symbol=prefix_code)
    if not {"SECUCODE", "REPORT_DATE", "CURRENCY", "NOTICE_DATE"}.issubset(frame.columns):
        raise ValueError("upstream schema changed")
    return frame.to_dict("records")


def facts(query, fetch=snapshot):
    VALIDATE.validate(query)
    symbol, date, basis = (query[k] for k in ("symbol", "period_end", "basis"))
    if basis == "fy" and not date.endswith("12-31") or basis == "ytd" and date.endswith("12-31"):
        raise ValueError("period and basis disagree")
    code, market = symbol.split(".")
    needs = {FIELDS[k][0] for k in query["metrics"]}
    jobs = {}
    endpoints = {}
    for table in needs:
        endpoints[table] = APIS[table, basis == "single_quarter"]
        jobs[table] = POOL.submit(fetch, endpoints[table], market + code)
    raw, errors = {}, {}
    for table, job in jobs.items():
        try:
            raw[table] = job.result(timeout=14)
        except Exception as exc:
            LOG.warning("AKShare upstream %s %s: %s", symbol, endpoints[table], type(exc).__name__)
            errors[table] = "upstream_unavailable"
    accepted, missing = [], {}
    for metric in query["metrics"]:
        table, field, label = FIELDS[metric]
        pool = [r for r in raw.get(table, []) if str(r.get("SECUCODE")).upper() == symbol
                and str(r.get("REPORT_DATE"))[:10] == date and r.get("CURRENCY") == "CNY"]
        if len(pool) != 1:
            missing[metric] = errors.get(table, "ambiguous_rows" if pool else "no_exact_report")
            continue
        row = pool[0]
        try:
            value = Decimal(str(row[field]))
            if not value.is_finite():
                raise ValueError
        except (InvalidOperation, ValueError, KeyError):
            missing[metric] = "field_missing"
            continue
        accepted.append({
            "title": f"{symbol} {date} {label}（东方财富）",
            "url": f"https://emweb.securities.eastmoney.com/PC_HSF10/FinancialAnalysis/Index?type=web&code={market.lower()}{code}",
            "source": "东方财富（经 AKShare）",
            "published_at": str(row.get("NOTICE_DATE"))[:10],
            "content": f"{symbol} {date} {basis} {label}: {value:f} CNY 元",
            "symbol": symbol, "period_end": date, "basis": basis, "currency": "CNY",
            "unit": "元", "metric": metric, "value": format(value, "f"),
            "upstream_field": field, "endpoint": endpoints[table],
            "snapshot_kind": "current_vendor_snapshot_not_point_in_time",
        })
    status = "ok" if not missing else ("partial" if accepted else
            "upstream_unavailable" if errors else "no_verified_data")
    return {"status": status, "data": accepted, "unavailable": missing}


@app.get("/health")
def health():
    import akshare as ak
    return {"akshare": ak.__version__}


@app.post("/v1/facts")
async def query_facts(request: Request):
    if len(await request.body()) > 4096:
        raise HTTPException(413, "request too large")
    try:
        query = await request.json()
    except ValueError:
        raise HTTPException(422, "invalid JSON") from None
    if not VALIDATE.is_valid(query):
        raise HTTPException(422, "invalid facts query")
    if not SLOTS.acquire(blocking=False):
        raise HTTPException(503, "provider queue full")
    try:
        return await run_in_threadpool(facts, query)
    except ValueError:
        raise HTTPException(422, "invalid report period or basis") from None
    finally:
        SLOTS.release()
