"""Bounded, reference-only document storage for the single-host data platform."""

from __future__ import annotations

import hashlib
import http.client
import json
import logging
import re
import sqlite3
import threading
import time
import zipfile
from contextlib import contextmanager
from datetime import datetime, timezone
from importlib.util import find_spec
from pathlib import Path
from uuid import uuid4
from urllib.parse import urlsplit, urlunsplit

from .download import UnsafeAddress, open_pinned_https

from .document_storage import publish_staged, regular_stat, stored_file_matches

log = logging.getLogger(__name__)

DOCUMENT_HOSTS = frozenset({
    "reportapi.eastmoney.com", "pdf.dfcfw.com", "data.eastmoney.com",
    "static.cninfo.com.cn", "www.cninfo.com.cn", "disc.static.szse.cn",
    "www.sse.com.cn", "static.sse.com.cn", "www.hkexnews.hk",
})
PDFIUM_AVAILABLE = find_spec("pypdfium2") is not None
PARSER_VERSION = "pdfium-xlsx-v2" if PDFIUM_AVAILABLE else "pypdf-xlsx-v2"
PDFIUM_LOCK = threading.Lock()
_ID = re.compile(r"^(?:ref|doc)_[0-9a-f]{64}$")
MAX_TEXT = 2_000_000
MAX_SECTION = 40_000
MAX_PAGES = 800
MAX_ROWS = 20_000
MAX_OUTPUT = 40_000


class DocumentError(Exception):
    def __init__(self, code: str, detail: str) -> None:
        self.code, self.detail = code, detail
        super().__init__(detail)


def _sha(*values: str) -> str:
    return hashlib.sha256(json.dumps(values, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _format(path: Path) -> str:
    with path.open("rb") as file:
        header = file.read(1024)
        if header.startswith(b"%PDF-"):
            file.seek(max(0, path.stat().st_size - 4096))
            if b"%%EOF" not in file.read():
                raise DocumentError("DOCUMENT_CORRUPT", "PDF 缺少结束标记。")
            return "pdf"
    if header.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(path) as archive:
                items = archive.infolist()
                if len(items) > 4_000 or sum(i.file_size for i in items) > 96_000_000:
                    raise DocumentError("DOCUMENT_TOO_LARGE", "Excel 解压大小超过限制。")
                names = {i.filename for i in items}
                if len(names) == len(items) and {"[Content_Types].xml", "xl/workbook.xml"} <= names:
                    return "xlsx"
        except zipfile.BadZipFile as exc:
            raise DocumentError("DOCUMENT_CORRUPT", "Excel 文件压缩结构无效。") from exc
    raise DocumentError("DOCUMENT_TYPE_UNSUPPORTED", "实际文件格式不是 PDF 或 XLSX。")


def _parse_pdf(path: Path):
    if not PDFIUM_AVAILABLE:
        from pypdf import PdfReader
        with path.open("rb") as file:
            doc = PdfReader(file)
            if len(doc.pages) > MAX_PAGES:
                raise DocumentError("DOCUMENT_PARSE_LIMIT", "PDF 页数超过解析上限。")
            for i, page in enumerate(doc.pages, 1):
                yield {"page": i, "locator": f"page:{i}", "body": page.extract_text() or ""}
        return

    import pypdfium2 as pdfium

    with PDFIUM_LOCK, pdfium.PdfDocument(path) as doc:
        if len(doc) > MAX_PAGES:
            raise DocumentError("DOCUMENT_PARSE_LIMIT", "PDF 页数超过解析上限。")
        for i in range(len(doc)):
            page = doc[i]
            try:
                text = page.get_textpage()
                try:
                    body = text.get_text_bounded()
                finally:
                    text.close()
            finally:
                page.close()
            yield {"page": i + 1, "locator": f"page:{i + 1}", "body": body}


def _parse_xlsx(path: Path):
    from openpyxl import load_workbook

    workbook = load_workbook(path, read_only=True, data_only=True, keep_links=False)
    try:
        total_rows = 0
        for sheet in workbook:
            # Do not trust vendor dimensions blindly; cap dimensions and parsed rows.
            if (sheet.max_column or 0) > 256 or (sheet.max_row or 0) > MAX_ROWS:
                raise DocumentError("DOCUMENT_PARSE_LIMIT", "Excel 行列超出解析上限。")
            for row, values in enumerate(sheet.iter_rows(values_only=True), 1):
                total_rows += 1
                if total_rows > MAX_ROWS or len(values) > 256:
                    raise DocumentError("DOCUMENT_PARSE_LIMIT", "Excel 行列超出解析上限。")
                if not any(value is not None for value in values):
                    continue
                yield {"sheet": sheet.title, "row": row, "line": row,
                       "locator": f"sheet:{sheet.title}:row:{row}",
                       "cells": [None if value is None else str(value)[:1000] for value in values],
                       "body": "\t".join("" if value is None else str(value)[:1000] for value in values)}
    finally:
        workbook.close()


class DocumentService:
    def __init__(self, root: Path, allowed_hosts=None, *, max_bytes: int = 25_000_000,
                 ttl_seconds: int = 86400) -> None:
        if max_bytes <= 0 or ttl_seconds < 0:
            raise ValueError("invalid document storage limits")
        self.root = Path(root).resolve()
        self.files = self.root / "documents"
        self.sections = self.root / "parsed"
        for folder in (self.files, self.sections):
            folder.mkdir(parents=True, exist_ok=True)
        self.db = self.root / "documents.sqlite3"
        self.allowed_hosts = DOCUMENT_HOSTS if allowed_hosts is None else frozenset(allowed_hosts)
        self.max_bytes, self.ttl_seconds = max_bytes, ttl_seconds
        self._locks = tuple(threading.Lock() for _ in range(64))
        with self._db() as db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS refs (
                    reference_id TEXT PRIMARY KEY, metadata TEXT NOT NULL,
                    latest TEXT, checked_at TEXT
                );
                CREATE TABLE IF NOT EXISTS blobs (
                    sha TEXT PRIMARY KEY, format TEXT NOT NULL, size INTEGER NOT NULL,
                    parser_version TEXT NOT NULL, parse_status TEXT NOT NULL, parse_error TEXT
                );
                CREATE TABLE IF NOT EXISTS docs (
                    document_id TEXT PRIMARY KEY, reference_id TEXT NOT NULL,
                    sha TEXT NOT NULL, file_version INTEGER NOT NULL, downloaded_at TEXT NOT NULL,
                    FOREIGN KEY(reference_id) REFERENCES refs(reference_id),
                    FOREIGN KEY(sha) REFERENCES blobs(sha)
                );
            """)

    @contextmanager
    def _db(self):
        db = sqlite3.connect(self.db, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            with db:
                yield db
        finally:
            db.close()

    def _url(self, value):
        if not isinstance(value, str) or not value or len(value) > 3000 or re.search(r"[\x00-\x20\x7f\\]", value):
            raise DocumentError("DOCUMENT_HOST_DENIED", "无效的文件来源。")
        try:
            url = urlsplit(value)
            if (url.scheme not in {"http", "https"} or url.hostname not in self.allowed_hosts
                    or url.username is not None or url.password is not None
                    or url.port not in {None, 443} or not url.path or url.path == "/"):
                raise DocumentError("DOCUMENT_HOST_DENIED", "文件来源不在允许范围内。")
            return urlunsplit(("https", url.hostname, url.path, url.query, ""))
        except ValueError as exc:
            raise DocumentError("DOCUMENT_HOST_DENIED", "无效的文件来源。") from exc

    def register(self, ref: dict) -> dict:
        """Only discover adapters call this method; never expose it to tool callers."""
        if not isinstance(ref, dict):
            raise DocumentError("DOCUMENT_INVALID_REFERENCE", "文件元信息无效。")
        raw_url = ref.get("url") or ref.get("source_url")
        url = self._url(raw_url)
        allowed = {"title", "source", "interface", "provider", "symbol", "company_name",
                   "report_date", "period", "file_type"}
        metadata = {key: str(value)[:500] for key, value in ref.items()
                    if key in allowed and value is not None}
        interface = metadata.get("interface", "")
        if not interface:
            raise DocumentError("DOCUMENT_INVALID_REFERENCE", "文件缺少发现接口。")
        metadata.setdefault("title", urlsplit(url).path.rsplit("/", 1)[-1])
        metadata.setdefault("source", metadata.get("provider", "akshare"))
        reference_id = "ref_" + _sha(metadata["source"], interface, url)
        metadata.update(reference_id=reference_id, url=url, source_url=raw_url)
        with self._db() as db:
            db.execute("""
                INSERT INTO refs(reference_id, metadata) VALUES(?, ?)
                ON CONFLICT(reference_id) DO NOTHING
            """, (reference_id, json.dumps(metadata, ensure_ascii=False)))
        return metadata

    @staticmethod
    def _validate_id(value, prefix):
        if not isinstance(value, str) or not value.startswith(prefix) or not _ID.fullmatch(value):
            raise DocumentError("DOCUMENT_INVALID_ID", "文件标识无效。")

    def _fetch(self, url: str, target: Path):
        # Treat metadata as input too: always reapply the allowlist at the trust boundary.
        url = self._url(url)
        digest = hashlib.sha256()
        size = 0
        deadline = time.monotonic() + 45
        try:
            with open_pinned_https(url, deadline) as response:
                if not 200 <= response.status < 300:
                    raise DocumentError("DOCUMENT_DOWNLOAD_FAILED", "文件来源返回了非成功状态。")
                if response.headers.get("Content-Encoding", "identity").lower() != "identity":
                    raise DocumentError("DOCUMENT_DOWNLOAD_FAILED", "文件来源使用了不支持的编码。")
                length = response.headers.get("Content-Length")
                if length and length.isdecimal() and int(length) > self.max_bytes:
                    raise DocumentError("DOCUMENT_TOO_LARGE", "文件大小超过限制。")
                with target.open("xb") as file:
                    while True:
                        if time.monotonic() > deadline:
                            raise DocumentError("DOCUMENT_DOWNLOAD_FAILED", "文件下载超时。")
                        chunk = response.read1(64 * 1024)
                        if time.monotonic() > deadline:
                            raise DocumentError("DOCUMENT_DOWNLOAD_FAILED", "文件下载超时。")
                        if not chunk:
                            break
                        size += len(chunk)
                        if size > self.max_bytes:
                            raise DocumentError("DOCUMENT_TOO_LARGE", "文件大小超过限制。")
                        file.write(chunk)
                        digest.update(chunk)
                if length and length.isdecimal() and int(length) != size:
                    raise DocumentError("DOCUMENT_CORRUPT", "文件实际大小与响应不一致。")
            if not size:
                raise DocumentError("DOCUMENT_EMPTY", "来源返回了空文件。")
        except UnsafeAddress as exc:
            raise DocumentError("DOCUMENT_HOST_DENIED", "文件来源没有通过公网地址校验。") from exc
        except (http.client.HTTPException, OSError) as exc:
            raise DocumentError("DOCUMENT_DOWNLOAD_FAILED", "文件来源请求失败。") from exc
        return digest.hexdigest(), size

    def _parse(self, path: Path, sha: str, kind: str):
        rows, chars = [], 0
        try:
            for item in (_parse_pdf(path) if kind == "pdf" else _parse_xlsx(path)):
                raw = item["body"]
                if len(raw) > MAX_SECTION:
                    raise DocumentError("DOCUMENT_PARSE_LIMIT", "单页或单行文本超出解析上限。")
                chars += len(raw)
                if chars > MAX_TEXT:
                    raise DocumentError("DOCUMENT_PARSE_LIMIT", "文档文本超出解析上限。")
                item["position"] = len(rows) + 1
                rows.append(item)
            if not any(row["body"].strip() for row in rows):
                log.warning("document parse yielded no text (%s)", kind)
                return "no_text", "DOCUMENT_NO_TEXT"
            output = self.sections / f"{sha}-{PARSER_VERSION}.json"
            temporary = output.with_name(f"parse-stage-{uuid4().hex}.tmp")
            try:
                temporary.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
                publish_staged(temporary, output)
            finally:
                temporary.unlink(missing_ok=True)
            return "parsed", None
        except DocumentError as exc:
            log.warning("document parse rejected (%s): %s", kind, exc.code)
            return "failed", exc.code
        except Exception as exc:
            log.warning("document parse failed (%s): %s", kind, type(exc).__name__)
            return "failed", "DOCUMENT_PARSE_FAILED"

    def _parsed_path(self, sha: str, version: str) -> Path:
        return self.sections / f"{sha}-{version}.json"

    def _persist_parse(self, db, path, sha, kind, size) -> None:
        status, error = self._parse(path, sha, kind)
        db.execute("""
            INSERT INTO blobs VALUES(?,?,?,?,?,?)
            ON CONFLICT(sha) DO UPDATE SET parser_version=excluded.parser_version,
            parse_status=excluded.parse_status, parse_error=excluded.parse_error
        """, (sha, kind, size, PARSER_VERSION, status, error))

    def _repair_missing_parse(self, document: dict, *, force=False) -> None:
        sha, kind = document["file_sha256"], document["format"]
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            blob = db.execute("SELECT * FROM blobs WHERE sha=?", (sha,)).fetchone()
            if blob is None or blob["parse_status"] != "parsed":
                return
            output = self._parsed_path(sha, blob["parser_version"])
            if not force and regular_stat(output) is not None:
                return
            original = self.files / f"{sha}.{kind}"
            if not stored_file_matches(original, blob["size"], sha):
                raise DocumentError("DOCUMENT_STORAGE_INCONSISTENT", "原文件缺失或内容校验失败。")
            self._persist_parse(db, original, sha, kind, blob["size"])

    def download(self, reference_id: str, *, refresh: bool = False) -> dict:
        self._validate_id(reference_id, "ref_")
        with self._locks[int(reference_id[-4:], 16) % len(self._locks)]:
            with self._db() as db:
                ref = db.execute("SELECT * FROM refs WHERE reference_id=?", (reference_id,)).fetchone()
            if ref is None:
                raise DocumentError("DOCUMENT_NOT_FOUND", "文件引用不存在。")
            metadata = json.loads(ref["metadata"])
            if ref["latest"] and ref["checked_at"] and not refresh:
                age = datetime.now(timezone.utc) - datetime.fromisoformat(ref["checked_at"])
                if 0 <= age.total_seconds() < self.ttl_seconds:
                    cached = self._get(ref["latest"])
                    cached_path = self.files / f"{cached['file_sha256']}.{cached['format']}"
                    if stored_file_matches(cached_path, cached["size_bytes"], cached["file_sha256"]):
                        if (cached["parse_status"] == "parsed" and regular_stat(
                                self._parsed_path(cached["file_sha256"], cached["parser_version"])) is None):
                            self._repair_missing_parse(cached)
                            cached = self._get(ref["latest"])
                        log.info("document cache hit for %s", reference_id)
                        return cached | {"cache_hit": True}
            started = time.monotonic()
            target = self.files / f"download-stage-{uuid4().hex}.tmp"
            try:
                sha, size = self._fetch(self._url(metadata["url"]), target)
                if not stored_file_matches(target, size, sha):
                    raise DocumentError("DOCUMENT_CORRUPT", "下载内容与校验值不一致。")
                kind = _format(target)
                document_id = "doc_" + _sha(reference_id, sha)
                path = self.files / f"{sha}.{kind}"
                with self._db() as db:
                    db.execute("BEGIN IMMEDIATE")
                    blob = db.execute("SELECT * FROM blobs WHERE sha=?", (sha,)).fetchone()
                    if not stored_file_matches(path, size, sha):
                        publish_staged(target, path)
                    if (blob is None or blob["parser_version"] != PARSER_VERSION
                            or (blob["parse_status"] == "parsed" and regular_stat(
                                self._parsed_path(sha, blob["parser_version"])) is None)):
                        self._persist_parse(db, path, sha, kind, size)
                    version = db.execute("SELECT coalesce(max(file_version),0)+1 FROM docs WHERE reference_id=?",
                                         (reference_id,)).fetchone()[0]
                    timestamp = _now()
                    db.execute("INSERT OR IGNORE INTO docs VALUES(?,?,?,?,?)",
                               (document_id, reference_id, sha, version, timestamp))
                    db.execute("UPDATE refs SET latest=?, checked_at=? WHERE reference_id=?",
                               (document_id, timestamp, reference_id))
            except DocumentError as exc:
                log.warning("document download rejected for %s after %.2fs: %s",
                            reference_id, time.monotonic() - started, exc.code)
                raise
            finally:
                target.unlink(missing_ok=True)
            log.info("document stored for %s after %.2fs", reference_id, time.monotonic() - started)
            return self._get(document_id) | {"cache_hit": False}

    def _get(self, document_id: str) -> dict:
        self._validate_id(document_id, "doc_")
        with self._db() as db:
            row = db.execute("""
                SELECT d.*, b.format, b.size, b.parser_version, b.parse_status, b.parse_error, r.metadata
                FROM docs d JOIN blobs b ON b.sha=d.sha JOIN refs r ON r.reference_id=d.reference_id
                WHERE d.document_id=?
            """, (document_id,)).fetchone()
        if row is None:
            raise DocumentError("DOCUMENT_NOT_FOUND", "文档不存在。")
        metadata = json.loads(row["metadata"])
        return metadata | {
            "document_id": document_id,
            "source_id": _sha(metadata["source"], metadata["url"], row["sha"]),
            "file_sha256": row["sha"], "format": row["format"], "size_bytes": row["size"],
            "file_version": row["file_version"], "downloaded_at": row["downloaded_at"],
            "parser_version": row["parser_version"], "parse_status": row["parse_status"],
            "parse_error": row["parse_error"],
        }

    def _contents(self, document_id):
        meta = self._get(document_id)
        if meta["parse_status"] != "parsed":
            raise DocumentError(meta["parse_error"], "原文件已保存，但没有可读取的解析文本。")
        def read_rows(info):
            path = self._parsed_path(info["file_sha256"], info["parser_version"])
            if regular_stat(path) is None:
                raise FileNotFoundError(path)
            values = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(values, list) or not all(isinstance(row, dict) and
                    type(row.get("position")) is int and isinstance(row.get("body"), str) for row in values):
                raise ValueError("invalid parsed data")
            return values

        try:
            return meta, read_rows(meta)
        except (OSError, ValueError):
            self._repair_missing_parse(meta, force=True)
            meta = self._get(document_id)
            if meta["parse_status"] != "parsed":
                raise DocumentError(meta["parse_error"], "原文件已保存，但无法重新解析。")
            try:
                return meta, read_rows(meta)
            except (OSError, ValueError) as exc:
                raise DocumentError("DOCUMENT_PARSE_UNAVAILABLE", "本地解析内容不可读取。") from exc

    def grep(self, document_id: str, query: str, limit: int = 20) -> dict:
        if not isinstance(query, str) or not query.strip() or len(query) > 250:
            raise DocumentError("DOCUMENT_INVALID_QUERY", "搜索关键词需为 1 到 250 字。")
        if type(limit) is not int or not 1 <= limit <= 50:
            raise DocumentError("DOCUMENT_INVALID_QUERY", "搜索条数需为 1 到 50。")
        meta, rows = self._contents(document_id)
        matches, found = [], 0
        key = query.casefold()
        for row in rows:
            for line_no, line in enumerate(row["body"].splitlines(), 1):
                index = line.casefold().find(key)
                if index < 0:
                    continue
                found += 1
                if len(matches) < limit:
                    matches.append({k: v for k, v in row.items() if k not in {"body", "cells"}} |
                                   {"line": row.get("line", line_no), "snippet": line[max(0, index-150):index+len(query)+150]})
        # Search hits are locators, not original text evidence. Supply read
        # arguments for the distinct returned positions, not sheet row numbers.
        # Hints are advisory; the caller chooses which positions to read.
        next_actions = [
            {"tool": "read_document",
             "arguments": {"document_id": document_id, "start": position, "end": position}}
            for position in dict.fromkeys(match["position"] for match in matches)
        ]
        return {
            "result_type": "search_matches", "citation_eligible": False,
            "next_actions": next_actions,
            **{key: value for key, value in meta.items()
               if key not in {"result_type", "citation_eligible", "next_actions"}},
            "matches": matches, "total_matches": found,
            "truncated": found > len(matches),
        }

    def read(self, document_id: str, start: int = 1, end: int | None = None,
             *, char_offset: int = 0) -> dict:
        end = start if end is None else end
        if (type(start) is not int or type(end) is not int or not 1 <= start <= end <= start + 19
                or type(char_offset) is not int or char_offset < 0):
            raise DocumentError("DOCUMENT_INVALID_RANGE", "读取位置或字符偏移无效，单次最多 20 个位置。")
        meta, rows = self._contents(document_id)
        selected, spent, next_position, next_char_offset = [], 0, None, 0
        for row in rows[start-1:end]:
            offset = char_offset if not selected else 0
            body = row["body"][offset:]
            record = {k: v for k, v in row.items() if k not in {"body", "cells"}}
            visible = body[:MAX_OUTPUT-spent]
            if not visible and body:
                next_position = row["position"]
                break
            selected.append(record | {"text": visible, "char_offset": offset})
            spent += len(visible)
            if len(visible) < len(body):
                next_position, next_char_offset = row["position"], offset + len(visible)
                break
        return meta | {"sections": selected, "total_positions": len(rows),
                       "truncated": next_position is not None or end < len(rows),
                       "next_position": next_position or (end + 1 if end < len(rows) else None),
                       "next_char_offset": next_char_offset}
