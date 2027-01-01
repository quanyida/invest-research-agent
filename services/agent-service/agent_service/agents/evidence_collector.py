from __future__ import annotations

import copy
import hashlib
import json
import re
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any
from urllib.parse import urlparse

from packages.source_meta.source_registry import apply_source_naming
from packages.source_meta.presentation import evidence_presentation
from packages.source_meta.source_identity import canonical_url, document_display_fields, evidence_key, identify_source, public_platform_source_links

@dataclass
class ToolOutcome:
    """执行器返回的统一结果；与任何具体数据源无关。"""

    status: str
    evidence: dict[str, Any] | None
    error_code: str | None
    latency_ms: int
    cached: bool
    query_text: str
    upstream_calls: list[dict[str, Any] | str]
    raw_text: str | None = None


@dataclass
class ToolRecord:
    seq: int
    tool: str
    args: dict[str, Any]
    args_hash: str
    status: str
    error_code: str | None
    latency_ms: int
    cached: bool
    query_text: str
    evidence: dict[str, Any] | None
    observation: str
    emitted: bool = False
    upstreams: list[str] = field(default_factory=list)
    channel: str = "unknown"
    source_type: str = "skill"
    tool_id: str = ""
    source_kind: str = "unknown"
    source_kind_label: str = "未知来源"
    split_group: str = ""
    is_primary: bool = True
    evidence_reused: bool = False

def args_hash(args: dict[str, Any]) -> str:
    raw = json.dumps(args, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]

def _host(url: str) -> str:
    try:
        host = urlparse(str(url or "")).netloc.lower()
    except Exception:
        return ""
    return host[4:] if host.startswith("www.") else host


_DATE_RE = re.compile(
    r"(\d{4})\s*[年/-]\s*(\d{1,2})\s*[月/-]\s*(\d{1,2})\s*日?"
    r"(?:[ T](\d{1,2}):(\d{2})(?::(\d{2}))?)?"
)


def _iso_datetime(value: Any) -> str | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).isoformat()
    except ValueError:
        pass
    match = _DATE_RE.search(text)
    if not match:
        return text
    year, month, day, hour, minute, second = match.groups()
    try:
        return datetime(
            int(year),
            int(month),
            int(day),
            int(hour or 0),
            int(minute or 0),
            int(second or 0),
        ).isoformat()
    except ValueError:
        return text


def _web_source_items(
    raw_text: str, *, limit: int = 12
) -> tuple[list[dict[str, str]], int, bool]:
    """把 web 搜索返回的 JSON 拆成可点击条目：标题、链接、站点、时间、摘要。

    台账与引用胶囊都依赖这份结构。第三个返回值是“明确 0 条命中”——
    只有载荷真的带了空 ``results``（或 ``count: 0``）才算，避免把
    别的形状的载荷误判成空结果。
    """

    try:
        payload = json.loads(raw_text) if raw_text else None
    except (TypeError, ValueError):
        return [], 0, False
    if not isinstance(payload, dict):
        return [], 0, False
    results = payload.get("results")
    if not isinstance(results, list):
        explicit_empty = isinstance(payload.get("count"), int) and payload["count"] == 0
        return [], 0, explicit_empty
    total = len(results)
    items: list[dict[str, str]] = []
    for row in results[:limit]:
        if not isinstance(row, dict):
            continue
        url = str(row.get("url") or "").strip()
        title = " ".join(str(row.get("title") or "").split())
        if not url and not title:
            continue
        items.append(
            {
                "title": title[:300],
                "url": url[:1000],
                "site": (str(row.get("source") or "")[:120].strip() or _host(url)),
                "published_at": str(row.get("published_at") or row.get("published_date") or "").strip()[:64],
                "snippet": str(row.get("snippet") or row.get("content") or "").strip()[:1500],
            }
        )
    return items, total, total == 0


def _payload_error(raw_text: str) -> str:
    """识别“HTTP 成功但业务失败”的载荷，避免把失败结果当成证据引用。

    只在载荷自带 ``status_code`` 且取值不是 0/200 时判定失败，
    不对 ``code``/``msg`` 做猜测，避免把正常返回误判成错误。
    """

    try:
        payload = json.loads(raw_text) if raw_text else None
    except (TypeError, ValueError):
        return ""
    if not isinstance(payload, dict):
        return ""
    raw_code = payload.get("status_code")
    if raw_code is None:
        return ""
    try:
        code = int(raw_code)
    except (TypeError, ValueError):
        return ""
    if code in (0, 200):
        return ""
    detail = str(payload.get("status_msg") or payload.get("message") or "").strip()
    return detail[:160] or f"status_code={code}"


def _split_web_evidence(evidence: dict[str, Any]) -> list[dict[str, Any]]:
    items = evidence.get("source_items")
    if not isinstance(items, list) or len(items) <= 1:
        return []
    raw_text = str(evidence.get("raw_text") or "")
    try:
        raw_obj = json.loads(raw_text) if raw_text else {}
    except (TypeError, ValueError):
        raw_obj = {}
    if not isinstance(raw_obj, dict):
        raw_obj = {}
    if not raw_obj:
        raw_obj = {"query": evidence.get("query_text"), "results": []}
    splits: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        clone = copy.deepcopy(evidence)
        item_obj = copy.deepcopy(raw_obj)
        item_obj["results"] = [item]
        item_obj.pop("truncated", None)
        item_text = json.dumps(item_obj, ensure_ascii=False, indent=2)
        clone["raw_text"] = item_text
        clone["raw_excerpt"] = item_text[:2000]
        clone["source_items"] = [item]
        clone["source_title"] = item.get("title")
        clone["source_url"] = item.get("url")
        clone["source_publisher"] = item.get("site")
        clone["source_published_at"] = item.get("published_at")
        clone["results_count"] = 1
        splits.append(clone)
    return splits if len(splits) > 1 else []


def _structured_rows(envelope: Any) -> list[dict[str, Any]]:
    """从历史工具结果里取出条目数组。

    历史工具的外层不统一：``data`` 可能直接是数组、是 JSON 字符串，
    也可能是再包一层的对象（资讯是 ``data.data`` 字符串）。这里只做逐层解包，
    取不到数组就返回空，不对内容做猜测。
    """

    if isinstance(envelope, list):
        return [row for row in envelope if isinstance(row, dict)]
    if not isinstance(envelope, dict):
        return []
    data: Any = envelope.get("data")
    if data is None:
        data = envelope.get("result")
    for _ in range(4):
        if isinstance(data, str):
            try:
                data = json.loads(data)
            except (TypeError, ValueError):
                return []
            continue
        if isinstance(data, dict):
            nxt = data.get("data")
            if nxt is None:
                nxt = data.get("tables") or data.get("rows") or data.get("items")
            if nxt is None:
                return []
            data = nxt
            continue
        break
    if isinstance(data, list):
        return [row for row in data if isinstance(row, dict)]
    return []


def _row_source_fields(item: dict[str, Any]) -> dict[str, Any]:
    title = (
        item.get("资讯标题")
        or item.get("公告标题")
        or item.get("标题")
        or item.get("title")
        or ""
    )
    content = (
        item.get("资讯内容")
        or item.get("公告片段内容")
        or item.get("内容")
        or item.get("content")
        or ""
    )
    url = item.get("URL") or item.get("url") or item.get("链接") or ""
    publisher = (
        item.get("来源")
        or item.get("媒体")
        or item.get("机构")
        or item.get("source")
        or _host(str(url))
    )
    published_at = (
        item.get("日期")
        or item.get("发布时间")
        or item.get("时间")
        or item.get("published_at")
        or ""
    )
    return {
        "title": str(title).strip()[:300] or None,
        "url": str(url).strip()[:1000] or None,
        "site": str(publisher).strip()[:120] or None,
        "published_at": _iso_datetime(published_at),
        "snippet": str(content)[:1200],
    }


def _split_structured_evidence(evidence: dict[str, Any]) -> list[dict[str, Any]]:
    raw_text = str(evidence.get("source_raw_json") or evidence.get("raw_text") or "").strip()
    if not raw_text:
        return []
    try:
        envelope = json.loads(raw_text)
    except (TypeError, ValueError):
        return []
    projected = envelope.get("data") if isinstance(envelope, dict) else None
    if isinstance(projected, dict) and isinstance(projected.get("source_row_indices"), list):
        rows, indices = projected.get("rows"), projected["source_row_indices"]
        if (not isinstance(rows, list) or len(rows) != len(indices) or not rows
                or any(not isinstance(row, dict) or not (_row_source_fields(row)["title"] or _row_source_fields(row)["url"])
                       for row in rows)):
            return []
        result = []
        for idx, row in zip(indices, rows):
            clone = copy.deepcopy(evidence)
            fields = _row_source_fields(row)
            part = copy.deepcopy(envelope)
            part["data"].update(rows=[row], columns=list(row), source_row_indices=[idx],
                                page={"total_rows": 1, "offset": 0, "returned_rows": 1, "truncated": False})
            part["meta"]["source_projection_sha256"] = part["meta"].get("projection_sha256")
            part["meta"]["projection_sha256"] = hashlib.sha256(
                json.dumps([[idx], [row]], ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf8")).hexdigest()
            part_raw = json.dumps(part, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            article_url = canonical_url(fields["url"])
            clone.update(raw_text=part_raw, raw_excerpt=part_raw[:2000], source_raw_json=part_raw,
                         source_snapshot_sha256=hashlib.sha256(part_raw.encode("utf8")).hexdigest(),
                         source_row_index=idx, source_title=fields["title"], source_url=article_url,
                         source_type="web" if article_url else "api",
                         source_link_kind="source_article" if article_url else None,
                         source_publisher=fields["site"], source_published_at=fields["published_at"],
                         source_items=[{"title": fields["title"], "url": fields["url"], "site": fields["site"],
                                        "published_at": fields["published_at"], "snippet": fields["snippet"]}],
                         results_count=1)
            clone.pop("presentation", None)
            # Group identical articles by verified URL, not by the source table.
            clone["source_id"] = "src_" + hashlib.sha256(
                json.dumps([evidence.get("source_id"), article_url or idx], ensure_ascii=False).encode("utf8")).hexdigest()
            result.append(clone)
        return result
    rows = _structured_rows(envelope)
    # 只保留能标识来源的条目（部分来源会在数组末尾塞一条“备注”说明）
    rows = [
        row
        for row in rows
        if _row_source_fields(row)["title"] or _row_source_fields(row)["url"]
    ]
    if not rows:
        return []

    def enriched(row: dict[str, Any], raw: str) -> dict[str, Any]:
        clone = copy.deepcopy(evidence)
        fields = _row_source_fields(row)
        clone["raw_text"] = raw
        clone["raw_excerpt"] = raw[:2000]
        clone["source_title"] = fields["title"]
        clone["source_url"] = fields["url"]
        clone["source_publisher"] = fields["site"]
        clone["source_published_at"] = fields["published_at"]
        clone["source_items"] = [
            {
                "title": fields["title"],
                "url": fields["url"],
                "site": fields["site"],
                "published_at": fields["published_at"],
                "snippet": fields["snippet"],
            }
        ]
        clone["results_count"] = len(rows)
        return clone

    if len(rows) == 1:
        return [enriched(rows[0], raw_text)]

    splits: list[dict[str, Any]] = []
    for item in rows:
        if isinstance(envelope, dict):
            item_envelope = copy.deepcopy(envelope)
            item_envelope["data"] = json.dumps([item], ensure_ascii=False)
            item_text = json.dumps(item_envelope, ensure_ascii=False)
        else:
            item_text = json.dumps([item], ensure_ascii=False)
        splits.append(enriched(item, item_text))
    return splits


def _split_evidence(evidence: dict[str, Any]) -> list[dict[str, Any]]:
    if not evidence.get("raw_text"):
        return []
    return _split_web_evidence(evidence) or _split_structured_evidence(evidence)


def public_evidence_payload(evidence: dict[str, Any]) -> dict[str, Any]:
    """Evidence shape for SSE/history. Full raw_text stays out of the event log."""
    payload = apply_source_naming(dict(evidence or {}))
    payload.update(document_display_fields(evidence))
    payload.setdefault("source_kind", payload["channel_kind"])
    payload.setdefault("source_kind_label", payload["channel_kind_label"])

    if preview := evidence_presentation(evidence):
        payload["presentation"] = preview
    raw_text = str(payload.get("raw_text") or "")
    raw_excerpt = str(payload.get("raw_excerpt") or "")
    payload["raw_excerpt"] = (raw_excerpt or raw_text)[:1200]
    payload.pop("raw_text", None)
    payload.pop("source_raw_json", None)
    payload.pop("facts", None)
    payload.pop("facts_total", None)
    payload.pop("facts_omitted", None)

    source_items = payload.get("source_items")
    if not isinstance(source_items, list):
        source_items = []
    if source_items:
        first = source_items[0] if isinstance(source_items[0], dict) else {}
        payload.setdefault("source_title", first.get("title"))
        payload.setdefault("source_url", first.get("url"))
        payload.setdefault("source_publisher", first.get("site"))
        payload.setdefault("source_published_at", first.get("published_at"))
    return public_platform_source_links(payload)

def _safe(value: Any, limit: int = 260) -> str:
    text = str(value if value is not None else "").replace("\r", " ").replace("\n", " ").strip()
    return text[:limit]

class EvidenceCollector:
    """Turn-scoped evidence, observation and audit collector."""

    def __init__(self, turn: int, run_id: Any = None, *, source_scope: tuple = ()) -> None:
        self.turn = max(1, int(turn))
        self.run_id = str(run_id) if run_id is not None else None
        self.records: list[ToolRecord] = []
        self._by_key: dict[tuple[str, str], ToolRecord] = {}
        self.errors: list[str] = []
        self._source_scope = tuple(map(str, source_scope)) if len(source_scope) == 3 and all(source_scope) else None
        self._exact_evidences: dict[tuple, dict[str, Any]] = {}

    def lookup(self, tool: str, key: str) -> ToolRecord | None:
        record = self._by_key.get((tool, key))
        if record is not None and record.status == "ok":
            return record
        return None

    def add_outcome(
        self,
        tool: str,
        args: dict[str, Any],
        outcome: ToolOutcome,
        *,
        channel: str = "",
        source_type: str = "skill",
        tool_id: str = "",
        source_kind: str = "",
        source_kind_label: str = "",
        source_name: str = "",
    ) -> ToolRecord:
        key = args_hash(args)
        channel = channel or "unknown"
        source_kind = source_kind or "unknown"
        source_kind_label = source_kind_label or "未知来源"
        # web 渠道的展示名由 apply_source_naming 从网址反查站点，这里不覆盖。
        display_name = "" if channel == "web" else source_name
        base = copy.deepcopy(outcome.evidence) if outcome.evidence else None
        if outcome.status != "ok":
            base = None
        outcome_raw = str(getattr(outcome, "raw_text", "") or "").strip()
        if not outcome_raw and isinstance(base, dict):
            outcome_raw = str(base.get("raw_text") or "").strip()

        # 业务层失败（HTTP 成功但载荷里 status_code 是负数）不能落成可引用证据。
        if outcome_raw and outcome.status == "ok" and tool not in {"grep", "read_file"}:
            failure = _payload_error(outcome_raw)
            if failure:
                return self.add_error(
                    tool,
                    args,
                    "TOOL_PAYLOAD_ERROR",
                    failure,
                    latency_ms=int(outcome.latency_ms or 0),
                    channel=channel,
                    source_type=source_type,
                    tool_id=tool_id,
                    source_kind=source_kind,
                    source_kind_label=source_kind_label,
                    source_name=source_name,
                )

        web_items: list[dict[str, str]] = []
        web_total = 0
        web_empty = False
        if channel == "web" and outcome_raw and tool not in {"grep", "read_file"}:
            web_items, web_total, web_empty = _web_source_items(outcome_raw)

        if outcome_raw and outcome.status == "ok":
            if base is None:
                base = {}
            base.setdefault("raw_text", outcome_raw)
            base.setdefault("raw_excerpt", outcome_raw[:2000])
        if base is not None:
            if web_items and not base.get("source_items"):
                base["source_items"] = web_items
                base["results_count"] = web_total
            elif (
                channel == "web"
                and web_empty
                and not (
                    base.get("source_url")
                    or base.get("source_title")
                    or base.get("source_publisher")
                )
            ):
                # 检索成功但没命中：保留 observation 让模型知道“未取到”，
                # 但不给引用编号，也不进证据台账。
                base["empty_result"] = True
        evidence_list: list[dict[str, Any] | None] = [None]
        if base is not None:
            base.pop("facts", None)
            if not (base.get("raw_text") or base.get("raw_excerpt") or base.get("source_raw_json")
                    or base.get("sections") or base.get("source_items")
                    or base.get("evidence_type") == "calculation_receipt"):
                base["empty_result"] = True
            base["channel"] = channel
            base["source_kind"] = source_kind
            base["source_kind_label"] = source_kind_label
            if display_name:
                base.setdefault("source_name", display_name)
            split = [] if tool in {"grep", "read_file"} else _split_evidence(base)
            evidence_list = list(split or [base])

        group = f"{tool}:{key}:{len(self.records) + 1}"
        records: list[ToolRecord] = []
        for index, evidence in enumerate(evidence_list):
            seq = len(self.records) + 1
            reused = False
            exact_key = None
            if evidence is not None and not evidence.get("empty_result") and outcome.status == "ok":
                locator = identify_source(evidence, tool, channel, args, self._source_scope)
                exact_key = evidence_key(evidence, locator)
                if exact_key is not None and exact_key in self._exact_evidences:
                    evidence = self._exact_evidences[exact_key]
                    reused = True
            if evidence is not None and not reused and not evidence.get("empty_result"):
                evidence["seq"] = seq
                evidence["id"] = f"E{self.turn}-{seq}"
                evidence["citation_id"] = evidence["id"]
                evidence["channel"] = channel
                evidence["source_kind"] = source_kind
                evidence["source_kind_label"] = source_kind_label
                if display_name:
                    evidence.setdefault("source_name", display_name)
                evidence["source_tool"] = tool
                evidence.setdefault("tool", tool)
                if self.run_id:
                    evidence["run_id"] = self.run_id
                if exact_key is not None:
                    self._exact_evidences[exact_key] = evidence
            record = ToolRecord(
                seq=seq,
                tool=tool,
                args=args,
                args_hash=key,
                status=outcome.status,
                error_code=outcome.error_code,
                latency_ms=int(outcome.latency_ms or 0),
                cached=bool(outcome.cached),
                query_text=str(outcome.query_text or ""),
                evidence=evidence,
                observation="",
                upstreams=[
                    str(item.get("tool") or "")
                    if isinstance(item, dict)
                    else str(item or "")
                    for item in outcome.upstream_calls
                ],
                channel=channel,
                source_type=source_type,
                tool_id=tool_id,
                source_kind=source_kind,
                source_kind_label=source_kind_label,
                split_group=group if len(evidence_list) > 1 else "",
                is_primary=index == 0,
                evidence_reused=reused,
            )
            record.observation = self._observation(record)
            self.records.append(record)
            records.append(record)

        primary = records[0]
        if len(records) > 1:
            primary.observation = "\n\n".join(item.observation for item in records)
        self._by_key[(tool, key)] = primary
        if outcome.status != "ok":
            self.errors.append(outcome.error_code or outcome.status)
        return primary

    def reuse_run_evidence(self, tool: str, args: dict[str, Any], evidence_id: str, latency_ms: int = 0) -> ToolRecord:
        """Audit an exact Run-local cache hit without minting another Evidence.
        The caller selects an existing authorized evidence ID from this
        collector, never a model-supplied or other-Run evidence snapshot.
        """
        original=next((r for r in self.records if r.tool==tool and r.status=="ok"
                       and r.evidence and r.evidence.get("id")==evidence_id
                       and not r.evidence.get("empty_result")),None)
        if original is None:
            raise ValueError("Cached source is not in this Run")
        key=args_hash(args)
        record=replace(original,seq=len(self.records)+1,args=copy.deepcopy(args),args_hash=key,
                       latency_ms=int(latency_ms),cached=True,emitted=False,observation="",
                       upstreams=[],split_group="",is_primary=True,evidence_reused=True)
        record.observation=self._observation(record)
        self.records.append(record)
        self._by_key[(tool,key)]=record
        return record

    def add_error(
        self,
        tool: str,
        args: dict[str, Any],
        code: str,
        message: str,
        latency_ms: int = 0,
        *,
        channel: str = "",
        source_type: str = "skill",
        tool_id: str = "",
        source_kind: str = "",
        source_kind_label: str = "",
        source_name: str = "",
    ) -> ToolRecord:
        seq = len(self.records) + 1
        key = args_hash(args)
        del source_name  # 失败记录没有 evidence，展示名用不到
        channel = channel or "unknown"
        source_kind = source_kind or "unknown"
        source_kind_label = source_kind_label or "未知来源"
        record = ToolRecord(
            seq=seq,
            tool=tool,
            args=args,
            args_hash=key,
            status="bad_request",
            error_code=code,
            latency_ms=latency_ms,
            cached=False,
            query_text="",
            evidence=None,
            observation="",
            channel=channel,
            source_type=source_type,
            tool_id=tool_id,
            source_kind=source_kind,
            source_kind_label=source_kind_label,
        )
        record.observation = self._observation(record, message=message)
        self.records.append(record)
        self.errors.append(code)
        return record

    def _observation(self, record: ToolRecord, message: str = "") -> str:
        if record.status != "ok" or record.evidence is None:
            detail = message or record.error_code or record.status
            lines = [
                f'<tool_observation tool="{record.tool}" status="{record.status}" error="{_safe(detail, 160)}">',
                f'query: {_safe(record.query_text, 300)}',
                f"TOOL_ERROR: {_safe(detail, 300)}；本次调用失败，无法核实，不能声称检索无结果。",
                "</tool_observation>",
            ]
            return "\n".join(lines)

        evidence = record.evidence
        raw_text = str(evidence.get("raw_text") or "").strip()
        if evidence.get("empty_result"):
            lines = [
                f'<tool_observation tool="{record.tool}" status="empty" cached="{str(record.cached).lower()}">',
                raw_text,
                "本次检索没有命中任何结果，没有可引用的编号；不要为这个话题编造来源或数字。",
                "</tool_observation>",
            ]
            return "\n".join(lines)
        if raw_text:
            eid = _safe(evidence.get("id"), 30)
            lines = [
                f'<tool_observation tool="{record.tool}" status="ok" cached="{str(record.cached).lower()}">',
                f"[{eid}]",
                raw_text,
                "</tool_observation>",
            ]
            return "\n".join(lines)
        lines = [
            f'<tool_observation tool="{record.tool}" status="ok" cached="{str(record.cached).lower()}">',
            f"[{_safe(evidence.get('id'), 30)}]",
        ]
        if evidence.get("raw_excerpt"):
            lines.append(f"raw_excerpt: {_safe(evidence['raw_excerpt'], 1200)}")
        elif evidence.get("evidence_type") != "calculation_receipt":
            lines.append("EMPTY_OBSERVATION: 工具返回成功但正文为空；不要猜测数据。")
        lines.append("</tool_observation>")
        return "\n".join(lines)

    def drain(self) -> list[ToolRecord]:
        pending = [record for record in self.records if not record.emitted]
        for record in pending:
            record.emitted = True
        return pending

    def public_evidences(self, records: list[Any] | None = None) -> list[dict[str, Any]]:
        """可展示、可引用的证据。

        ``records`` 传子集时只规范化这批（快路用它把本轮真正取到的内容交给成文，
        避免"查不到"的返回体混进 prompt 让模型照着写"未取到"）。
        """

        result: list[dict[str, Any]] = []
        seen = set()
        for record in (self.records if records is None else records):
            if record.evidence is None or record.status != "ok":
                continue
            # 空结果只用于告诉模型“未取到”，不构成可展示、可引用的证据。
            if record.evidence.get("empty_result"):
                continue
            eid = record.evidence.get("id")
            if eid and eid in seen:
                continue
            if eid:
                seen.add(eid)
            evidence = copy.deepcopy(record.evidence)
            evidence["channel"] = str(evidence.get("channel") or record.channel or "unknown")
            evidence = apply_source_naming(evidence)
            raw_text = str(evidence.get("raw_text") or "")
            if raw_text:
                evidence["raw_text"] = raw_text
                evidence["raw_excerpt"] = raw_text[:2000]
            else:
                evidence["raw_excerpt"] = str(evidence.get("raw_excerpt") or "")[:1200]
            result.append(evidence)
        return result

    def audits(self) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        for record in self.records:
            if not record.is_primary:
                continue
            evidence = record.evidence or {}
            members = ([r for r in self.records if r.split_group == record.split_group]
                       if record.split_group else [record])
            authorized = [r.evidence for r in members if r.status == "ok" and r.evidence
                          and not r.evidence.get("empty_result") and r.evidence.get("id")]
            result.append(
                {
                    "kind": "tool",
                    "run_id": self.run_id,
                    "evidence_ids": list(dict.fromkeys(e["id"] for e in authorized)),
                    "evidence_sha256": {e["id"]: hashlib.sha256(e["source_raw_json"].encode("utf8")).hexdigest()
                                        for e in authorized if isinstance(e.get("source_raw_json"), str)},
                    "step": record.seq,
                    "tool": record.tool,
                    "server": str(evidence.get("server") or ""),
                    "upstream_tool": str(evidence.get("upstream_tool") or ""),
                    "args": record.args,
                    "args_hash": record.args_hash,
                    "query_text": record.query_text,
                    "status": record.status,
                    "cached": record.cached,
                    "latency_ms": record.latency_ms,
                    "error_code": record.error_code,
                    "upstreams": record.upstreams,
                }
            )
        return result

    def error_messages(self) -> list[str]:
        return list(dict.fromkeys(item for item in self.errors if item))
