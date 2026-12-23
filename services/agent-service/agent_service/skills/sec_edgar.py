"""Bounded reads of official US SEC EDGAR data (no user-provided URLs)."""
from __future__ import annotations

import asyncio
from datetime import date
from html.parser import HTMLParser
import json
import re
from threading import Lock
import time
from urllib.parse import quote

import httpx

from packages.local_skills import sec_user_agent

DATA = "https://data.sec.gov"
WWW = "https://www.sec.gov"
MAX_TICKERS = 2_000_000
MAX_SUBMISSIONS = 4_000_000
MAX_FILING = 20_000_000
MAX_ARCHIVE_LOOKUPS = 2
MAX_OUTPUT_BYTES = 4400
_TICKER = re.compile(r"[A-Z][A-Z0-9.-]{0,9}", re.ASCII)
_CIK = re.compile(r"[0-9]{1,10}", re.ASCII)
_ACCESSION = re.compile(r"[0-9]{10}-[0-9]{2}-[0-9]{6}", re.ASCII)
_PRIMARY = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,120}\.html?", re.IGNORECASE | re.ASCII)
_HISTORIC = re.compile(r"CIK[0-9]{10}-submissions-[0-9]{3}\.json", re.ASCII)
_ANCHOR = re.compile(r"[a-zA-Z0-9_.:-]{1,130}", re.ASCII)
_ITEM = re.compile(r"^\s*item\s+([0-9]{1,2}[A-C]?)\b[.\s:—–-]*\S", re.I)
_WORD = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9'-]+", re.ASCII)
_STOP = {"the", "and", "from", "with", "for", "what", "which", "about", "this", "filed", "filing", "fy", "was", "were", "in", "of", "to"}
_gate = Lock()
_next_request = 0.0
_map_lock = Lock()
_tickers_cache = None


class FilingReadError(ValueError):
    """Controlled upstream or parser refusal (do not expose response bodies)."""

    def __init__(self, code):
        self.code = code
        super().__init__(code)


async def _fetch(client, origin, path, limit, media):
    if origin not in {DATA, WWW} or not path.startswith("/") or path.startswith("//"):
        raise FilingReadError("invalid_endpoint")
    async with asyncio.timeout(8):
        # Process-local fair use. Deployers must enforce SEC's aggregate
        # fair-access cap across replicas; the tool is off by default.
        global _next_request
        with _gate:
            now = time.monotonic()
            slot = max(now, _next_request)
            _next_request = slot + 0.5
        await asyncio.sleep(max(0.0, slot - now))
        async with client.stream("GET", origin + path) as response:
            response.raise_for_status()  # Includes disallowed redirects.
            kind = response.headers.get("content-type", "").partition(";")[0].strip().lower()
            if kind not in media:
                raise FilingReadError("unexpected_content_type")
            length = response.headers.get("content-length", "")
            if length.isdigit() and int(length) > limit:
                raise FilingReadError("response_too_large")
            result = bytearray()
            async for chunk in response.aiter_bytes(chunk_size=65536):
                if len(result) + len(chunk) > limit:
                    raise FilingReadError("response_too_large")
                result.extend(chunk)
        return result


async def _json(client, origin, path, limit):
    payload = json.loads(await _fetch(client, origin, path, limit, {"application/json"}))
    if not isinstance(payload, dict):
        raise FilingReadError("invalid_sec_response")
    return payload


async def _resolve_cik(client, symbol):
    if _CIK.fullmatch(symbol):
        return f"{int(symbol):010d}" if int(symbol) else None
    if not _TICKER.fullmatch(symbol):
        raise FilingReadError("invalid_identifier")
    global _tickers_cache
    with _map_lock:
        saved = _tickers_cache
    if not saved or saved[0] <= time.monotonic():
        data = await _json(client, WWW, "/files/company_tickers.json", MAX_TICKERS)
        tickers = {}
        for row in data.values():
            if isinstance(row, dict) and isinstance(row.get("ticker"), str):
                number = str(row.get("cik_str"))
                if _CIK.fullmatch(number) and int(number):
                    tickers.setdefault(row["ticker"].upper(), set()).add(f"{int(number):010d}")
        with _map_lock:
            _tickers_cache = (time.monotonic() + 21600, tickers)
    else:
        tickers = saved[1]
    # SEC uses hyphens for some share classes.
    matches = tickers.get(symbol) or tickers.get(symbol.replace(".", "-")) or set()
    if len(matches) > 1:
        raise FilingReadError("ambiguous_identifier")
    return next(iter(matches), None)


def _iso(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value, re.ASCII):
        return ""
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:
        return ""


def _candidate(rows, form, period, year):
    keys = ("form", "reportDate", "filingDate", "accessionNumber", "primaryDocument")
    if not isinstance(rows, dict) or any(not isinstance(rows.get(k), list) for k in keys):
        raise FilingReadError("invalid_sec_response")
    if len({len(rows[k]) for k in keys}) != 1:
        raise FilingReadError("invalid_sec_response")
    matches = []
    for f, reported, filed, accession, document in zip(*(rows[k] for k in keys), strict=True):
        if f != form or not _iso(reported) or not _iso(filed):
            continue
        if (period and reported != period) or (year and int(reported[:4]) != year):
            continue
        if not (isinstance(accession, str) and _ACCESSION.fullmatch(accession)
                and isinstance(document, str) and _PRIMARY.fullmatch(document)):
            continue
        matches.append((reported, filed, accession, document))
    if len({m[0] for m in matches}) > 1:
        raise FilingReadError("ambiguous_period_use_exact_date")
    if len({m[2] for m in matches}) > 1:
        raise FilingReadError("ambiguous_filing")
    return matches[0] if matches else None


def _filing_path(cik, accession, document):
    if not (_CIK.fullmatch(cik) and int(cik) and _ACCESSION.fullmatch(accession) and _PRIMARY.fullmatch(document)):
        raise FilingReadError("invalid_filing_locator")
    return f"/Archives/edgar/data/{int(cik)}/{accession.replace('-', '')}/{document}"


def _clean(text):
    return " ".join(text.split())


class _FilingHTML(HTMLParser):
    """Collect visible blocks and whole table rows, never execute content."""

    BLOCKS = {"p", "div", "h1", "h2", "h3", "h4", "h5", "h6", "li"}
    IGNORED = {"head", "script", "style", "ix:hidden", "noscript", "template", "svg"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.blocks = []
        self.text = []
        self.cells = []
        self.row = None
        self.row_anchor = ""
        self.table_context = ""
        self.table_anchor = ""
        self.table_depth = 0
        self.section = ""
        self.section_anchor = ""
        self.anchor = ""
        self.hidden = []
        self.contents_ref = False

    def _finish_block(self):
        line = _clean("".join(self.text))
        self.text.clear()
        if not line:
            self.contents_ref = False
            return
        if _ITEM.match(line) and len(line) <= 180 and not self.contents_ref:
            self.section, self.section_anchor = line, self.anchor
        self.contents_ref = False
        if len(line) >= 12 and len(self.blocks) < 100_000:
            self.blocks.append(("section", self.section, self.anchor or self.section_anchor, line, ""))
        self.anchor = ""

    def handle_data(self, data):
        if self.hidden:
            return
        if self.row is not None:
            if len(self.cells) < 256:
                self.cells.append(data[:6000])
        elif not self.table_depth and len(self.text) < 256:
            self.text.append(data[:6000])

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if self.hidden:
            if tag == self.hidden[-1]:
                self.hidden.append(tag)
            return
        invisible = tag in self.IGNORED or "hidden" in attrs or re.search(
            r"display\s*:\s*none\b|visibility\s*:\s*hidden\b", attrs.get("style") or "", re.I)
        if invisible:
            self.hidden.append(tag)
            return
        anchor = (attrs.get("id") or attrs.get("name") or "")
        anchor = anchor if _ANCHOR.fullmatch(anchor) else ""
        if tag in self.BLOCKS and not self.table_depth:
            self._finish_block()
        if anchor and not self.table_depth:
            self.anchor = anchor
        if tag == "a" and (attrs.get("href") or "").startswith("#"):
            self.contents_ref = True
        if tag == "table":
            if not self.table_depth:
                self.table_anchor = self.anchor
                self._finish_block()
                self.table_context = ""
            self.table_depth += 1
        if self.table_depth != 1:
            return
        if tag == "tr":
            self.row, self.cells, self.row_anchor = [], [], anchor

    def handle_endtag(self, tag):
        if self.hidden:
            if tag == self.hidden[-1]:
                self.hidden.pop()
            return
        if self.table_depth == 1 and self.row is not None:
            if tag in {"td", "th"}:
                text = _clean("".join(self.cells))
                self.cells.clear()
                if len(self.row) < 60:
                    self.row.append(text)
            elif tag == "tr":
                if self.row and any(self.row):
                    joined = " | ".join(self.row).strip()
                    if (not self.table_context and len(joined) <= 180
                            and re.search(r"\b(?:20\d{2}|years? ended|months? ended)\b", joined, re.I)
                            and not re.search(r"\d{1,3},\d{3}", joined)):
                        self.table_context = joined
                    if len(joined) >= 12 and len(self.blocks) < 100_000 and not self.contents_ref:
                        self.blocks.append(("table_row", self.section,
                                            self.row_anchor or self.table_anchor or self.section_anchor, joined, self.table_context))
                self.row = None
                self.row_anchor = ""
                self.contents_ref = False
        if tag == "table" and self.table_depth:
            self.table_depth -= 1
        if tag in self.BLOCKS and not self.table_depth:
            self._finish_block()


def _anchors(html, query, url):
    parser = _FilingHTML()
    parser.feed(html)
    parser.close()
    parser._finish_block()
    terms = list(dict.fromkeys(t.lower() for t in _WORD.findall(query) if t.lower() not in _STOP))
    if not terms:
        return []
    terms = terms[:12]
    phrase = " ".join(terms)
    patterns = [re.compile(r"(?<!\w)" + re.escape(t) + r"(?!\w)", re.I) for t in terms]
    candidates = []
    for index, (kind, section, anchor, line, table_header) in enumerate(parser.blocks):
        hit = [m for p in patterns if (m := p.search(line))]
        if not hit:
            continue
        first = min(m.start() for m in hit)
        lower = line.lower()
        score = len(hit) * 4 + 6 * (phrase in lower) + 2 * (kind == "table_row") + bool(section)
        start = max(0, first - 120) if len(line) > 480 and kind != "table_row" else 0
        if kind == "table_row" and len(line) > 480:
            # Do not split table rows, which can silently misalign year/value columns.
            continue
        excerpt = line[start:start+480]
        row = {"kind": kind, "quote": excerpt, "quote_truncated": start > 0 or start+480 < len(line),
               "url": url + ("#" + quote(anchor, safe="-_.:") if anchor else "")}
        if section:
            row["section"] = section
        if kind == "table_row":
            row["row_label"] = next((cell.strip() for cell in line.split("|") if cell.strip()), "")[:160]
            if table_header and table_header != line:
                row["table_header"] = table_header
        candidates.append((-score, index, row))
    dedup = set()
    result = []
    for _, _, row in sorted(candidates):
        if row["quote"] in dedup:
            continue
        dedup.add(row["quote"])
        result.append(row)
        if len(result) == 4:
            break
    return result


def _result(status, **fields):
    result = {"status": status, "results": [], **fields}
    if status != "ok":
        return result
    row = result["results"][0]
    while len(json.dumps(result, ensure_ascii=False).encode("utf8")) > MAX_OUTPUT_BYTES:
        if not row["anchors"]:
            return _result("no_matching_excerpt", filing=result["filing"], truncated=True)
        row["anchors"].pop()
        result["truncated"] = True
    return result


async def inspect_filing(client, *, ticker_or_cik, form, query, report_period=None, fiscal_year=None):
    """Return source identity only after exact period resolution; never infer absent disclosure."""
    if ((report_period is None) == (fiscal_year is None) or (report_period and not _iso(report_period))
            or (fiscal_year is not None and form != "10-K") or form not in {"10-K", "10-Q"}
            or not query.strip()):
        raise FilingReadError("invalid_period_or_query")
    symbol = ticker_or_cik.strip().upper()
    cik = await _resolve_cik(client, symbol)
    if not cik:
        return _result("entity_not_found")
    data = await _json(client, DATA, f"/submissions/CIK{cik}.json", MAX_SUBMISSIONS)
    name = _clean(str(data.get("name") or ""))[:180]
    if not name or str(data.get("cik") or "").lstrip("0") != str(int(cik)):
        raise FilingReadError("entity_mismatch")
    filings = data.get("filings")
    if not isinstance(filings, dict):
        raise FilingReadError("invalid_sec_response")
    selected = _candidate(filings.get("recent"), form, report_period, fiscal_year)
    if not selected:
        target = report_period or f"{fiscal_year:04d}-01-01"
        candidates = []
        for row in (filings.get("files") or []):
            if not isinstance(row, dict):
                continue
            # SEC archival indexes are bounded by FILED dates, not report dates.
            # Consider the following 18 months so annuals filed next year can match.
            filename = row.get("name") or ""
            if (not isinstance(filename, str) or not _HISTORIC.fullmatch(filename)
               or not filename.startswith(f"CIK{cik}-")):
                continue
            to = _iso(row.get("filingTo"))
            since = _iso(row.get("filingFrom"))
            if to and since and to >= target and since <= f"{int(target[:4])+1:04d}-12-31":
                candidates.append((since, filename))
        if len(candidates) > MAX_ARCHIVE_LOOKUPS:
            return _result("archive_lookup_bound", truncated=True)
        archival = []
        for _, filename in sorted(candidates):
            older = await _json(client, DATA, f"/submissions/{filename}", MAX_SUBMISSIONS)
            match = _candidate(older, form, report_period, fiscal_year)
            if match and match not in archival:
                archival.append(match)
        if len(archival) > 1:
            raise FilingReadError("ambiguous_filing")
        selected = archival[0] if archival else None
    if not selected:
        return _result("filing_not_found")
    reported, filed, accession, document = selected
    path = _filing_path(cik, accession, document)
    url = WWW + path
    filing = {"entity": name, "ticker_or_cik": symbol, "cik": cik, "form": form,
              "accession": accession, "report_period": reported, "filed_date": filed, "url": url}
    payload = await _fetch(client, WWW, path, MAX_FILING, {"text/html", "application/xhtml+xml"})
    anchors = await asyncio.to_thread(_anchors, payload.decode("utf-8", errors="replace"), query, url)
    if not anchors:
        return _result("no_matching_excerpt", filing=filing)
    title = f"{name} — {form} for {reported} (SEC EDGAR)"
    return _result("ok", filing=filing, results=[{"title": title, "url": url, "source": "SEC EDGAR",
                                                "published_at": filed, "anchors": anchors}])


async def read(**args):
    user_agent = sec_user_agent()
    if not user_agent:
        raise FilingReadError("disabled")
    async with httpx.AsyncClient(
        headers={"User-Agent": user_agent, "Accept-Encoding": "gzip, deflate"},
        trust_env=False, follow_redirects=False, timeout=httpx.Timeout(5.0),
        limits=httpx.Limits(max_connections=1, max_keepalive_connections=1),
    ) as client:
        return await inspect_filing(client, **args)
