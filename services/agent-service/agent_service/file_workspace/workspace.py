"""Session-scoped workspace on a shared filesystem; metadata is not model input."""
from __future__ import annotations

import hashlib
import asyncio
import io
import json
import os
import re
import tempfile
import time
from pathlib import Path
from urllib.parse import unquote, urlsplit, urlunsplit
from uuid import uuid4

from filelock import FileLock
from pypdf import PdfReader

from . import native_grep
from .downloader import WorkspaceError, download, validate_url
from .parsers import extract, identify, pdf_layout_page

_ID = re.compile(r"[0-9a-f]{32}")
_DIGEST = re.compile(r"[0-9a-f]{64}")
MAX_FILES = 32
MAX_SCOPE_BYTES = 128 * 1024 * 1024
MAX_READ = 3500
_SCHEMA_VERSION = 1


def _atomic(path, data):
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def _json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _put_json(path, value):
    _atomic(path, json.dumps(value, ensure_ascii=False).encode("utf-8"))


def _public_url(url):
    u = urlsplit(url)
    return urlunsplit((u.scheme, u.netloc, u.path, "", ""))


def _name(filename, url):
    name = filename or unquote(urlsplit(url).path.rsplit("/", 1)[-1]) or "document"
    name = re.sub(r"[/\\:\x00-\x1f\x7f]", "_", name).strip(" .")
    return name[:150] or "document"


def public(meta):
    return {k: meta[k] for k in ("file_id", "filename", "format", "size", "sha256", "version", "status", "expires_at", "source_url")}


class Workspace:
    def __init__(self, root, tenant_id, user_id, conversation_id, ttl=86400):
        keys = (tenant_id, user_id, conversation_id)
        if any(k is None or not str(k).strip() for k in keys):
            raise WorkspaceError("FILE_SCOPE_REQUIRED")
        scope = hashlib.sha256(json.dumps([str(k) for k in keys]).encode()).hexdigest()
        self.path = Path(root).resolve() / scope
        self.path.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.ttl = ttl

    @classmethod
    def cleanup_directory(cls, path):
        # Caller selects an existing hashed child under an operator-configured root.
        scope = cls.__new__(cls)
        scope.path = path
        scope.cleanup()

    def _lock(self, deadline=None):
        wait = 4 if deadline is None else max(0, min(4, deadline - time.monotonic()))
        return FileLock(str(self.path / "scope.lock"), timeout=wait, mode=0o600)

    def _refs(self):
        now = time.time()
        remaining = []
        for path in self.path.glob("*.ref.json"):
            item = _json(path)
            if item["expires_at"] <= now:
                path.unlink(missing_ok=True)
            else:
                remaining.append(item)
        live = {(item["sha256"], item["format"]) for item in remaining}
        for pattern in ("*.parsed.json", "*.grep-v1.txt", "*.grep-v1.map"):
            for path in self.path.glob(pattern):
                parts = path.name.split(".")
                if len(parts) == 5 and (parts[0], parts[1]) not in live and _DIGEST.fullmatch(parts[0]):
                    path.unlink(missing_ok=True)
        raw = {sha for sha, _ in live}
        for path in self.path.glob("*.blob"):
            if _DIGEST.fullmatch(path.stem) and path.stem not in raw:
                path.unlink(missing_ok=True)
        for path in self.path.glob(".tmp-*"):
            if path.stat().st_mtime < now - 3600:
                path.unlink(missing_ok=True)
        return remaining

    def cleanup(self):
        with self._lock():
            self._refs()

    def _meta(self, file_id):
        if not _ID.fullmatch(file_id):
            raise WorkspaceError("FILE_NOT_FOUND")
        ref = self.path / (file_id + ".ref.json")
        if not ref.is_file():
            raise WorkspaceError("FILE_NOT_FOUND")
        item = _json(ref)
        if item["expires_at"] <= time.time():
            raise WorkspaceError("FILE_NOT_FOUND")
        return item

    def _search_path(self, meta, suffix):
        digest, fmt = meta["sha256"], meta["format"]
        if not _DIGEST.fullmatch(digest) or fmt not in {"pdf", "md", "txt", "pptx", "docx", "xlsx"}:
            raise WorkspaceError("FILE_NOT_FOUND")
        path = self.path / f"{digest}.{fmt}.v{_SCHEMA_VERSION}.{suffix}"
        if path.resolve() != path:
            raise WorkspaceError("FILE_NOT_FOUND")
        return path

    def _parsed(self, meta):
        return _json(self._search_path(meta, "parsed.json"))

    def _grep_blocks(self, meta, query, case, context, deadline):
        if os.getenv("FILE_WORKSPACE_GREP_BACKEND", "python").strip().lower() == "system":
            parsed = self._search_path(meta, "parsed.json")
            index = self._search_path(meta, "grep-v1.txt")
            map_file = self._search_path(meta, "grep-v1.map")
            try:
                return native_grep.candidates(parsed, index, map_file, query, case, context, deadline, _atomic)
            except (native_grep.NativeUnavailable, OSError, KeyError, IndexError, ValueError, TypeError):
                if time.monotonic() >= deadline:
                    raise WorkspaceError("FILE_TIMEOUT") from None
                # Optional search index; never make the only copy of a document depend on it.
        return enumerate(self._parsed(meta), 1)

    def ingest(self, url, filename, deadline, *, fetch=download, reuse=False, official=False, ocr=None):
        url = validate_url(url)
        source_key = hashlib.sha256(url.encode("ascii")).hexdigest()
        with self._lock(deadline):
            refs = self._refs()
            prior = max((m for m in refs if m["source_key"] == source_key and m.get("official") == official),
                        key=lambda x: x["version"], default=None)
            if reuse and prior:
                return public(prior) | {"cached": True}
            data, mime, final_url = fetch(url, deadline)
            name = _name(filename, final_url)
            fmt = identify(data, mime, name)
            if official and fmt != "pdf":
                raise WorkspaceError("NOT_A_PDF")
            digest = hashlib.sha256(data).hexdigest()
            if prior and prior["sha256"] == digest and prior["format"] == fmt:
                return public(prior) | {"cached": True}
            if len(refs) >= MAX_FILES:
                raise WorkspaceError("FILE_WORKSPACE_LIMIT")
            blob = self.path / (digest + ".blob")
            parsed = self.path / f"{digest}.{fmt}.v{_SCHEMA_VERSION}.parsed.json"
            if not blob.exists() and sum(p.stat().st_size for p in self.path.glob("*.blob")) + len(data) > MAX_SCOPE_BYTES:
                raise WorkspaceError("FILE_WORKSPACE_LIMIT")
            if not parsed.exists():
                try:
                    sections = extract(data, fmt, deadline)
                except WorkspaceError as exc:
                    if fmt != "pdf" or str(exc) != "FILE_NO_TEXT" or ocr is None:
                        raise
                    total = len(PdfReader(io.BytesIO(data)).pages)
                    if total > 24:
                        raise WorkspaceError("FILE_OCR_PAGE_LIMIT") from None
                    executable, tier = ocr
                    from agent_service.skills.filing_mineru import MinerUError, parse_pages
                    async def parse():
                        async with asyncio.timeout(max(0, deadline - time.monotonic())):
                            return await parse_pages(executable, tier, data, total)
                    try:
                        pages = asyncio.run(parse())
                    except (TimeoutError, MinerUError):
                        raise WorkspaceError("FILE_OCR_FAILED") from None
                    if not any(page.strip() for page in pages):
                        raise WorkspaceError("FILE_NO_TEXT")
                    if sum(map(len, pages)) > 4_000_000:
                        raise WorkspaceError("FILE_TEXT_LIMIT")
                    sections = [{"location": {"page": i}, "text": page}
                                for i, page in enumerate(pages, 1)]
                _put_json(parsed, sections)
            if not blob.exists():
                _atomic(blob, data)
            file_id = uuid4().hex
            item = {"file_id": file_id, "filename": name, "format": fmt, "size": len(data),
                    "sha256": digest, "version": prior["version"] + 1 if prior else 1,
                    "status": "parsed", "expires_at": int(time.time()) + self.ttl,
                    "source_url": _public_url(final_url), "source_key": source_key, "official": official}
            _put_json(self.path / (file_id + ".ref.json"), item)
            return public(item) | {"cached": False}

    def list(self, offset, limit):
        with self._lock():
            rows = sorted(self._refs(), key=lambda m: (m["expires_at"], m["file_id"]), reverse=True)
            return {"files": [public(m) for m in rows[offset:offset + limit]], "total": len(rows)}

    def official_bytes(self, url):
        key = hashlib.sha256(url.encode("ascii")).hexdigest()
        with self._lock():
            candidates = [r for r in self._refs() if r.get("official") and r["source_key"] == key]
            if candidates:
                latest = max(candidates, key=lambda r: r["version"])
                return (self.path / (latest["sha256"] + ".blob")).read_bytes()
        return None

    def bytes(self, file_id):
        with self._lock():
            item = self._meta(file_id)
            return (self.path / (item["sha256"] + ".blob")).read_bytes()

    def grep(self, query, file_id, case, context, offset, max_results, deadline):
        direct = re.compile(re.escape(query), 0 if case else re.IGNORECASE)
        compact = "".join(query.split())
        loose = (re.compile(r"\s*+".join(map(re.escape, compact)), direct.flags)
                 if len(compact) > 1 and any("\u3400" <= c <= "\u9fff" for c in compact) else None)
        with self._lock(deadline):
            refs = [self._meta(file_id)] if file_id else sorted(self._refs(), key=lambda m: m["file_id"])
            found, seen = [], 0
            for ref in refs:
                if time.monotonic() >= deadline:
                    raise WorkspaceError("FILE_TIMEOUT")
                for i, block in self._grep_blocks(ref, query, case, context, deadline):
                    if time.monotonic() >= deadline:
                        raise WorkspaceError("FILE_TIMEOUT")
                    value = block["text"]
                    match = direct.search(value) or (loose.search(value) if loose else None)
                    if match:
                        if seen >= offset:
                            if len(found) == max_results:
                                return {"hits": found, "next_offset": seen}
                            found.append(public(ref) | {"location": block["location"] | {"section": i},
                                                        "excerpt": value[max(0, match.start() - context):match.end() + context]})
                        seen += 1
            return {"hits": found, "next_offset": None}

    def read(self, file_id, location, offset, limit):
        with self._lock():
            ref = self._meta(file_id)
            blocks = self._parsed(ref)
            def matches(i, block):
                loc = block["location"] | {"section": i}
                for k, v in location.items():
                    if k == "line":
                        if not loc.get("line", 0) <= v <= loc.get("end_line", 0):
                            return False
                    elif loc.get(k) != v:
                        return False
                return True
            if ref["format"] == "xlsx" and "cells" in location and "section" not in location:
                return self._cells(ref, blocks, location, offset, limit)
            for i, block in enumerate(blocks, 1):
                if matches(i, block):
                    value = block["text"]
                    loc = block["location"]
                    if ref["format"] == "pdf":
                        data = (self.path / (ref["sha256"] + ".blob")).read_bytes()
                        value = pdf_layout_page(PdfReader(io.BytesIO(data)), loc["page"] - 1) or value
                    return public(ref) | {"location": loc | {"section": i},
                                          "excerpt": value[offset:offset + limit],
                                          "next_offset": offset + limit if len(value) > offset + limit else None,
                                          "next_section": i + 1 if i < len(blocks) else None}
            raise WorkspaceError("FILE_LOCATION_NOT_FOUND")

    @staticmethod
    def _cells(ref, blocks, location, offset, limit):
        from openpyxl.utils.cell import range_boundaries
        cells = location["cells"]
        if not location.get("sheet") or not re.fullmatch(r"[A-Za-z]{1,3}[1-9][0-9]{0,3}(?::[A-Za-z]{1,3}[1-9][0-9]{0,3})?", cells):
            raise WorkspaceError("FILE_LOCATION_NOT_FOUND")
        lo, first, hi, last = range_boundaries(cells.upper())
        if not 1 <= lo <= hi <= 128 or not 1 <= first <= last <= 8000 or last-first >= 40:
            raise WorkspaceError("FILE_LOCATION_NOT_FOUND")
        lines = []
        for b in blocks:
            if b["location"].get("sheet") == location["sheet"] and first <= b["location"]["row"] <= last:
                lines.append(str(b["location"]["row"]) + "\t" + "\t".join(b["text"].split("\t")[lo-1:hi]))
        if not lines:
            raise WorkspaceError("FILE_LOCATION_NOT_FOUND")
        value = "\n".join(lines)
        return public(ref) | {"location": {"sheet": location["sheet"], "cells": cells.upper()},
                              "excerpt": value[offset:offset + limit],
                              "next_offset": offset + limit if len(value) > offset + limit else None}
