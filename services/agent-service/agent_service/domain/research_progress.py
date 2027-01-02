"""Run-scoped, evidence-backed research milestones. Never uses reasoning blocks."""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
import json
from decimal import Decimal, InvalidOperation
import re
from typing import Any

EVENT = "research_progress"
CATALOG = {"mcp__aktools__search_interfaces", "mcp__aktools__describe_interface"}
DOCUMENT = {"download_file", "read_file", "grep"}
INDEX = {"sh000001": "上证指数", "sz399001": "深证成指", "sz399006": "创业板指",
         "sh000300": "沪深300", "sh000688": "科创50", "sh000852": "中证1000"}
STAGES = {
    "scope": ("明确研究范围", "确认这次研究的方向", "根据问题进入深度研究。"),
    "collect": ("收集研究资料", "查找可用于回答的资料", "核对资料是否与本次问题相关。"),
    "document": ("查阅文件原文", "寻找可核对的原文依据", "定位实际文件中的相关内容。"),
    "verify": ("核对证据与引用", "检查引用与计算", "检查引用是否指向本轮资料，并核对已引用的计算凭证。"),
    "answer": ("整理研究结论", "生成研究回答", "用已取得的资料回答，并保留尚未核实的部分。"),
}
SAFE_ISSUES = {
    "AKTOOLS_MCP_ERROR": "资料服务未返回有效响应。",
    "AKTOOLS_UPSTREAM_ERROR": "数据源未返回可用数据。",
    "TOOL_TIMEOUT": "查询未在可用时间内返回。",
    "INVALID_ARGUMENTS": "没有取得资料。",
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _group(tool: str) -> str | None:
    if tool in DOCUMENT:
        return "document"
    if tool in CATALOG or tool == "list_files" or tool.startswith(("memory_", "conversation_", "search_conversation_")):
        return None
    if tool == "mcp__aktools__get_data" or tool in {"web_search", "sec_filing_read", "read_filing_pdf"}:
        return "collect"
    return None


def _topic(record: Any) -> tuple[str, str]:
    args = record.args or {}
    params = args.get("params")
    params = params if isinstance(params, dict) else {}
    name = str(args.get("name") or "")
    if record.tool in DOCUMENT:
        return "原文内容", ""
    if "index" in name and "spot" not in name and re.search(r"hist|daily", name):
        symbol = str(params.get("symbol") or "")
        label = INDEX.get(symbol) or INDEX.get("sh" + symbol)
        return (f"{label}日线" if label else "指数日线"), _source(name)
    if name == "stock_zh_a_spot_em":
        return "A 股市场行情快照", "东方财富"
    if "sector" in name or re.search(r"_board_|_industry_", name):
        return ("板块资金流向" if "flow" in name else "行业或板块行情"), _source(name)
    if re.search(r"announcement|disclosure|notice", name):
        return "公告目录", _source(name)
    if re.search(r"north|hsgt", name):
        return "沪深港通数据", _source(name)
    if re.search(r"activity|zt_pool", name):
        return ("涨跌停股票明细" if "zt_pool" in name else "市场涨跌统计"), _source(name)
    if record.tool == "web_search":
        return "公开资料", ""
    return "相关数据", _source(name)


def _source(name: str) -> str:
    return ("新浪财经" if name.endswith("_sina") else "腾讯财经" if name.endswith("_tx")
            else "东方财富" if name.endswith("_em") else "")


def _period(record: Any, title: str) -> str:
    # Only describe a period from actual returned rows, never from query dates.
    if not title.endswith("日线") or record.tool != "mcp__aktools__get_data":
        return ""
    raw = (record.evidence or {}).get("raw_text") or ""
    try:
        rows = json.loads(raw).get("rows", [])
    except (ValueError, AttributeError):
        return ""
    if not isinstance(rows, list):
        return ""
    dates = sorted({str(r.get("date") or r.get("日期") or "")[:10] for r in rows if isinstance(r, dict)})
    dates = [v for v in dates if re.fullmatch(r"\d{4}-\d{2}-\d{2}", v)]
    if not dates:
        return ""
    info = f"返回记录日期：{dates[0]} 至 {dates[-1]}。" if len(dates) > 1 else f"返回记录日期：{dates[0]}。"
    for row in reversed(rows):
        if not isinstance(row, dict) or str(row.get("date") or row.get("日期"))[:10] != dates[-1]:
            continue
        raw_close = row.get("close", row.get("收盘"))
        try:
            close = Decimal(str(raw_close))
            if close.is_finite() and 0 < close < 1000000 and close.as_tuple().exponent >= -8:
                info += f"{dates[-1]} 收盘 {close:f} 点。"
        except (InvalidOperation, ValueError):
            pass
        break
    return info


def _dataset(record: Any, title: str) -> str:
    """Do not consider different periods, symbols, or documents interchangeable."""
    args = dict(record.args or {})
    if title not in {"相关数据", "公开资料", "指数日线", "原文内容"}:
        args.pop("name", None)
    else:
        args["_tool"] = record.tool
    return json.dumps([title, args], sort_keys=True, ensure_ascii=False, default=str)


class ResearchProgress:
    def __init__(self, run: Any) -> None:
        self.run = run
        self.stages: dict[str, dict] = {}
        self.active = {}
        self.records = {"collect": {}, "document": {}}
        self.task_status = "running"
        self.data_status = None
        self.answer_status = "not_generated"
        self.last: dict | None = None

    def _stage(self, key: str) -> dict:
        if key not in self.stages:
            title, activity, description = STAGES[key]
            self.stages[key] = {
                "stage_id": key, "stage_title": title, "stage_status": "running",
                "activity": [{"title": activity, "description": description}],
                "findings": [], "evidence_refs": [], "missing_items": [],
                "started_at": _now(), "completed_at": None,
            }
        return self.stages[key]

    def start(self) -> None:
        if getattr(self.run, "run_type", None) == "research":
            self._stage("scope")
            scope = self.stages["scope"]
            question = str(getattr(self.run, "question", "") or "")
            topics = [title for title, pattern in [
                ("市场行情", r"复盘|指数|行情|大盘"), ("成交情况", r"成交额|成交量|量能"),
                ("行业板块", r"板块|行业"), ("财报与公告", r"财报|年报|半年报|公告"),
                ("财务口径", r"同比|环比|归母|母公司|合并口径"),
            ] if re.search(pattern, question)]
            if topics:
                scope["activity"][0]["description"] = "问题涉及：" + "、".join(topics) + "。"
            self._status(scope, "completed")

    @staticmethod
    def _status(stage: dict, status: str) -> None:
        if status != stage["stage_status"]:
            stage["stage_status"] = status
            stage["completed_at"] = None if status == "running" else _now()

    def observe(self, event: str, data: dict, records: list) -> None:
        if event == "tool_start":
            group = _group(data.get("tool", ""))
            if group:
                self.active[data.get("tool_call_id")] = group
                self._status(self._stage(group), "running")
        elif event == "tool_end":
            for record in records:
                group = _group(record.tool)
                # Finding a file/link is not the same as reading the original.
                if not group or record.tool == "download_file" and not record.error_code:
                    continue
                item = self.records[group]
                if record.seq not in item:
                    item[record.seq] = record
            self._collect()

    def tool_finished(self, call_id: str) -> None:
        if self.active.pop(call_id, None):
            self._collect()

    def _collect(self, *, closing: bool = False) -> None:
        for key, records in self.records.items():
            if not records and key not in self.stages:
                continue
            stage = self._stage(key)
            findings, activity, attempts, successful = {}, {}, {}, set()
            for record in records.values():
                title, provider = _topic(record)
                dataset = _dataset(record, title)
                evidence = record.evidence or {}
                ref = evidence.get("citation_id") or evidence.get("id")
                if provider:
                    sources = activity.setdefault(title, set())
                    sources.add(provider)
                if record.status == "ok" and ref and not evidence.get("empty_result"):
                    successful.add(dataset)
                    # Each result's date/value must stay attached to its own evidence.
                    description = _period(record, title)
                    display = (title, description)
                    finding = findings.setdefault(display, {
                        "title": f"已取得{title}", "description": description, "evidence_refs": [],
                    })
                    if ref not in finding["evidence_refs"] and len(finding["evidence_refs"]) < 12:
                        finding["evidence_refs"].append(ref)
                elif record.error_code or evidence.get("empty_result") or record.tool == "grep":
                    # No comparable file/location in the file-tool audit: don't
                    # claim a lookup failure was resolved by an unrelated page.
                    problem = attempts.setdefault(dataset, (title, set(), set()))
                    if provider:
                        problem[1].add(provider)
                    problem[2].add(
                        "查询未命中资料。" if evidence.get("empty_result") or not record.error_code else
                        SAFE_ISSUES.get(record.error_code, "这次查询没有取得可用资料。")
                    )
            missing = {}
            for dataset, (title, providers, reasons) in attempts.items():
                if dataset in successful and title not in {"相关数据", "公开资料", "指数日线", "原文内容"}:
                    continue
                p, r = missing.setdefault(title, (set(), set()))
                p.update(providers)
                r.update(reasons)
            refs = list(dict.fromkeys(ref for f in findings.values() for ref in f["evidence_refs"]))
            stage["findings"] = list(findings.values())[:12]
            stage["evidence_refs"] = refs[:36]
            _, action, desc = STAGES[key]
            stage["activity"] = [{"title": action, "description": desc}] if not activity else [
                {"title": title, "description": "本轮查询来源：" + "、".join(sorted(sources)) + "。"}
                for title, sources in list(activity.items())[:12]
            ]
            stage["missing_items"] = [
                {"title": title, "description": "、".join(sorted(providers))
                 + ("： " if providers else "")
                 + " ".join(sorted(reasons))
                 + " 此部分不能作为结论依据。"}
                for title, (providers, reasons) in list(missing.items())[:12]
            ]
            if closing and key in self.active.values() and not refs and not stage["missing_items"]:
                stage["missing_items"] = [{"title": "尚未返回的资料", "description": "任务结束前未取得结果。"}]
            if not closing and key in self.active.values():
                status = "running"
            elif refs:
                status = "partial" if stage["missing_items"] else "completed"
            elif stage["missing_items"]:
                status = "failed"
            else:
                status = "skipped" if closing else "running"
            self._status(stage, status)

    def checking(self) -> None:
        if not self.stages:
            return
        self._collect(closing=True)
        if any(stage["evidence_refs"] for stage in self.stages.values()):
            self._stage("verify")

    def finish(self, answer: str, verification: dict) -> dict | None:
        if not self.stages:
            return None
        self._collect(closing=True)
        refs = list(dict.fromkeys(ref for s in self.stages.values() for ref in s["evidence_refs"]))
        missing = any(s["missing_items"] for s in self.stages.values())
        self.task_status = "completed"
        if "collect" in self.stages or "document" in self.stages:
            self.data_status = ("partial" if missing else "complete") if refs else "unavailable"
        if "verify" in self.stages:
            stage = self.stages["verify"]
            passed = verification.get("answer_quality") != "unverified" and bool(verification.get("passed"))
            stage["findings"] = [{
                "title": ("引用与计算检查完成" if verification.get("calculation_checks") else "引用检查完成") if passed else "部分内容仍待核实",
                "description": "此项检查不等同于对资料或分析结论的独立复核。",
                "evidence_refs": [],
            }]
            self._status(stage, "completed" if passed else "partial")
        if answer.strip():
            stage = self._stage("answer")
            self.answer_status = "generated"
            self._status(stage, "completed")
        return self.snapshot()

    def snapshot(self) -> dict:
        return deepcopy({
            "version": 1, "run_id": str(getattr(self.run, "run_id", "") or ""),
            "request_id": str(self.run.request_id), "message_id": str(self.run.message_id),
            "task_status": self.task_status, "data_status": self.data_status,
            "answer_status": self.answer_status, "stages": list(self.stages.values()),
        })

    def changed(self) -> dict | None:
        if self.stages:
            current = self.snapshot()
            if current != self.last:
                self.last = current
                return current
        return None


def interrupted(progress: dict, status: str) -> dict:
    """Make the last checkpoint durable without claiming pending work succeeded."""
    result = deepcopy(progress)
    result.update(task_status=status, answer_status="not_generated")
    for stage in result.get("stages", []):
        if stage["stage_status"] in {"pending", "running"}:
            stage["stage_status"] = "partial" if stage["evidence_refs"] else "failed" if status == "failed" else "skipped"
            stage["completed_at"] = _now()
            stage["missing_items"].append({"title": "未完成的核查", "description": "任务结束前未能完成这一阶段。"})
    result["data_status"] = "partial" if any(s["evidence_refs"] for s in result["stages"]) else "unavailable"
    return result
