"""Read-only issuer filing excerpts. URLs and PDF content are untrusted."""
from __future__ import annotations

import asyncio
import io
import json
import re
import time
import unicodedata
from datetime import date
from functools import partial
from urllib.parse import parse_qs, urlsplit, urlunsplit

import httpx
from agentscope.message import TextBlock, ToolResultState
from agentscope.permission import PermissionBehavior, PermissionDecision
from agentscope.tool import FunctionTool, ToolChunk
from jsonschema import Draft202012Validator
from pypdf import PdfReader

from agent_service.agents.budget import BudgetExceeded
from agent_service.agents.evidence_collector import ToolOutcome

TOOL_NAME = "read_filing_pdf"
HOSTS = {
    "static.cninfo.com.cn": ("/finalpage/",),
    "static.sse.com.cn": ("/disclosure/",),
    "disc.static.szse.cn": ("/disc/",),
}
MAX_BYTES = 32 * 1024 * 1024
MAX_PAGES = 650
MAX_HITS = 3
MAX_EXCERPT = 2600

SCHEMA = {
    "type": "object",
    "properties": {
        "url": {"type": "string", "maxLength": 1024,
                "description": "Official PDF link or CNINFO announcement detail link returned by AKTools."},
        "keyword": {"type": "string", "minLength": 1, "maxLength": 80,
                    "description": "Literal text in the report, e.g. a table heading, metric or project. Not a web query."},
        "page": {"type": "integer", "minimum": 1, "maximum": MAX_PAGES,
                 "description": "1-based PDF viewer page; read it directly, including adjacent title pages when needed."},
    },
    "required": ["url"],
    "anyOf": [{"required": ["keyword"]}, {"required": ["page"]}],
    "additionalProperties": False,
}
_VALIDATOR = Draft202012Validator(SCHEMA)


class FilingError(ValueError):
    pass


def _official_url(value):
    if any(ord(char) <= 32 or ord(char) == 127 or char == chr(92) for char in value):
        raise FilingError("INVALID_FILING_URL")
    try:
        uri = urlsplit(value)
        if uri.scheme not in {"http", "https"}:
            raise ValueError
        host = uri.netloc.lower()
        if host in {"cninfo.com.cn", "www.cninfo.com.cn"} and uri.path == "/new/disclosure/detail":
            params = parse_qs(uri.query, strict_parsing=True, max_num_fields=8)
            ids = params.get("announcementId", [])
            days = params.get("announcementTime", [])
            if (len(ids) != 1 or len(days) != 1 or not re.fullmatch(r"[0-9]{1,20}", ids[0])
                    or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", days[0])):
                raise ValueError
            day = date.fromisoformat(days[0])
            return f"https://static.cninfo.com.cn/finalpage/{day.isoformat()}/{ids[0]}.PDF"
        prefixes = HOSTS.get(host)
        if (not prefixes or uri.query
                or not uri.path.startswith(prefixes)
                or not re.fullmatch(r"/[a-zA-Z0-9._/-]+[.]pdf", uri.path, re.IGNORECASE)
                or any(part in {"", ".", ".."} for part in uri.path[1:].split("/"))):
            raise ValueError
    except ValueError:
        raise FilingError("INVALID_FILING_URL") from None
    # Upgrade historical HTTP disclosure URLs locally, never follow redirects.
    return urlunsplit(("https", uri.netloc.lower(), uri.path, "", ""))


async def _fetch(url, timeout):
    async with httpx.AsyncClient(follow_redirects=False, trust_env=False, timeout=timeout) as client:
        async with client.stream("GET", url, headers={"Accept-Encoding": "identity"}) as response:
            response.raise_for_status()
            content_type = response.headers.get("content-type", "").split(";")[0].strip().lower()
            if content_type not in {"application/pdf", "application/octet-stream", "binary/octet-stream"}:
                raise FilingError("NOT_A_PDF")
            if response.headers.get("content-encoding", "identity").lower() != "identity":
                raise FilingError("UNSUPPORTED_FILING_ENCODING")
            length = response.headers.get("content-length")
            if length is not None and int(length) > MAX_BYTES:
                raise FilingError("FILING_TOO_LARGE")
            data = bytearray()
            async for chunk in response.aiter_raw(chunk_size=65536):
                if len(data) + len(chunk) > MAX_BYTES:
                    raise FilingError("FILING_TOO_LARGE")
                data.extend(chunk)
    if not data.startswith(b"%PDF-"):
        raise FilingError("NOT_A_PDF")
    return data


def _normalize(value):
    return "".join(unicodedata.normalize("NFKC", value).split()).casefold()


def _read(data, keyword, page, deadline):
    reader = PdfReader(io.BytesIO(data))
    if reader.is_encrypted:
        raise FilingError("ENCRYPTED_FILING")
    total = len(reader.pages)
    if not 1 <= total <= MAX_PAGES:
        raise FilingError("FILING_PAGE_LIMIT")
    if page is not None and page > total:
        raise FilingError("FILING_PAGE_OUT_OF_RANGE")
    indices = [page - 1] if page is not None else range(total)
    hits = []
    has_text = False
    has_blank = False
    scan_complete = True
    for index in indices:
        if time.monotonic() >= deadline:
            if not hits:
                raise TimeoutError
            scan_complete = False
            break
        pdf_page = reader.pages[index]
        if page is None:
            plain = pdf_page.extract_text()
            has_text |= bool(plain.strip())
            has_blank |= not bool(plain.strip())
            if keyword not in _normalize(plain):
                continue
        lines = [line.strip() for line in pdf_page.extract_text(
            extraction_mode="layout", layout_mode_space_vertically=False,
        ).splitlines() if line.strip()]
        has_blank |= not bool(lines)
        has_text |= bool(lines)
        if not lines:
            continue
        matches = [n for n, line in enumerate(lines) if keyword in _normalize(line)] if keyword else []
        # Wrapped financial row: strip numeric columns before joining the row label.
        if keyword and not matches:
            labels = [_normalize(re.split(r" {2,}", line, maxsplit=1)[0]) for line in lines]
            matches = [n for n in range(len(labels) - 1) if keyword in labels[n] + labels[n + 1]]
        if matches:
            center = matches[0]
            # Keep top lines as well as the matched section, for table units and year columns.
            preview = lines[max(0, center - 5):center + 10]
            if center > 5:
                preview = lines[:6] + ["[…]"] + preview
            excerpt = "\n".join(preview)
        else:
            excerpt = "\n".join(lines)
        hits.append((index + 1, excerpt[:MAX_EXCERPT]))
        if len(hits) == MAX_HITS:
            scan_complete = index == indices[-1]
            break
    if not has_text:
        raise FilingError("FILING_NO_TEXT_LAYER")
    return total, has_blank, scan_complete, hits


def functions(ctx):
    if "read" not in ctx.allowed_permissions:
        return []
    return [FunctionTool(
        partial(_call, ctx, {}), name=TOOL_NAME,
        description=(
            "Read the original filing PDF from an official CNINFO, SSE or SZSE disclosure link "
            "or the CNINFO announcement detail URL returned by AKTools. For exact filing-specific figures "
            "or quotations, once the correct report is listed, pass that link directly to this tool instead "
            "of repeating the catalogue query or guessing a PDF URL. Supply a literal term (table, row or project), "
            "or a 1-based PDF page. Results are page-linked excerpts, not a guarantee of the entity, "
            "period, units or scope. Check adjacent pages if a table heading appears separately. "
            "Scanned pages without a text layer are not OCRed. Do not use if external lookup is forbidden."
        ),
        input_schema=SCHEMA, is_read_only=True,
        permission=PermissionDecision(behavior=PermissionBehavior.ALLOW, message="Read-only official filing PDF"),
    )]


async def _call(ctx, cache, /, **args):
    start = time.monotonic()
    fields = dict(channel="web", source_type="tool", tool_id=TOOL_NAME,
                  source_kind="web", source_kind_label="官方财报 PDF")
    audit = {}
    try:
        ctx.budget.take_tool()
        if not _VALIDATOR.is_valid(args):
            raise FilingError("INVALID_ARGUMENTS")
        url = _official_url(args["url"])
        page = args.get("page")
        keyword = _normalize(args.get("keyword", ""))
        if not keyword and page is None:
            raise FilingError("INVALID_ARGUMENTS")
        audit = {"url": url, "page": page, "keyword": args.get("keyword")}
        timeout = min(ctx.budget.remaining(), getattr(ctx.settings, "tool_timeout_seconds", 30))
        deadline = time.monotonic() + timeout
        async with asyncio.timeout_at(deadline):
            data = cache.get(url)
            cached = data is not None
            if not cached:
                data = await _fetch(url, timeout)
                cache.clear()
                cache[url] = data
            # Reserve a short margin to publish partial page hits before the call deadline.
            total, blanks, complete, hits = await asyncio.to_thread(
                _read, data, keyword, page, deadline - 0.75,
            )
        limit = getattr(ctx.settings, "tool_result_limit", 32000)
        observations = []
        for number, excerpt in hits or [(None, "")]:
            evidence = {"empty_result": number is None}
            payload = {"pdf_page": number, "total_pdf_pages": total, "scan_complete": complete}
            if number is not None:
                link = f"{url}#page={number}"
                evidence.update(source_url=link, source_title=f"官方财报 PDF · 第 {number} 页")
                payload.update(url=link, excerpt=excerpt)
            else:
                payload["note"] = ("文本层未找到该关键词；不能据此断言没有披露。"
                                   "可缩短关键词，或指定 PDF 页码。")
            if blanks:
                payload["text_layer_warning"] = "部分检查页没有可读取的文本；未进行 OCR。"
            record = ctx.collector.add_outcome(
                TOOL_NAME, audit, ToolOutcome(
                    "ok", evidence, None, int((time.monotonic() - start) * 1000), cached,
                    str(audit.get("keyword") or page or ""), ["official_filing_pdf"],
                    json.dumps(payload, ensure_ascii=False),
                ), **fields,
            )
            observations.append(record.observation)
        return ToolChunk(content=[TextBlock(text="\n\n".join(observations)[:limit])],
                         state=ToolResultState.SUCCESS)
    except (FilingError, BudgetExceeded) as exc:
        code = str(exc)
    except (TimeoutError, httpx.TimeoutException):
        code = "TOOL_TIMEOUT"
    except httpx.HTTPError:
        code = "FILING_DOWNLOAD_FAILED"
    except Exception:
        code = "FILING_PARSE_FAILED"
    record = ctx.collector.add_error(
        TOOL_NAME, audit, code, code, latency_ms=int((time.monotonic() - start) * 1000), **fields,
    )
    return ToolChunk(content=[TextBlock(text=record.observation)], state=ToolResultState.ERROR)
