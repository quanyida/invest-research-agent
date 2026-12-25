"""Format detection and location-preserving bounded extraction."""
from __future__ import annotations

import io
import re
import time
import zipfile
from contextlib import closing
from threading import Lock

import pypdfium2 as pdfium
from pypdf import PdfReader

from .downloader import WorkspaceError

MAX_PAGES = 650
MAX_TEXT = 4_000_000
MAX_SECTIONS = 12_000
PDFIUM_LOCK = Lock()
_OFFICE = {
    "pptx": ("ppt/presentation.xml", "application/vnd.openxmlformats-officedocument.presentationml.presentation"),
    "docx": ("word/document.xml", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
    "xlsx": ("xl/workbook.xml", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
}
_BINARY = {"application/octet-stream", "binary/octet-stream"}


def pdf_text_pages(data, deadline, transform=lambda s: s, *, max_text=MAX_TEXT):
    with PDFIUM_LOCK, pdfium.PdfDocument(bytes(data)) as document:
        if not 1 <= len(document) <= MAX_PAGES:
            raise WorkspaceError("FILING_PAGE_LIMIT")
        pages = []
        total = 0
        for i in range(len(document)):
            if time.monotonic() >= deadline:
                raise TimeoutError
            with closing(document[i]) as p:
                text = p.get_textpage()
                try:
                    raw = text.get_text_bounded()
                    total += len(raw)
                    if max_text is not None and total > max_text:
                        raise WorkspaceError("FILE_TEXT_LIMIT")
                    pages.append(transform(raw))
                finally:
                    text.close()
        return tuple(pages)


def pdf_layout_page(reader, index):
    return reader.pages[index].extract_text(extraction_mode="layout", layout_mode_space_vertically=False) or ""


def _pdf(data, deadline):
    reader = PdfReader(io.BytesIO(data))
    if reader.is_encrypted:
        raise WorkspaceError("FILE_ENCRYPTED")
    return [{"location": {"page": i}, "text": text}
            for i, text in enumerate(pdf_text_pages(data, deadline), 1)]


def _plain(text, fmt, deadline):
    heading = ""
    block = []
    start = 1
    for line_number, line in enumerate(text.splitlines(keepends=True), 1):
        if time.monotonic() >= deadline:
            raise TimeoutError
        is_heading = fmt == "md" and re.match(r"^#{1,6}\s", line)
        if block and (is_heading or len(block) >= 60):
            yield {"location": {"line": start, "end_line": line_number - 1, "heading": heading},
                   "text": "".join(block)}
            start, block = line_number, []
        if is_heading:
            heading = line.strip().lstrip("#").strip()[:200]
        block.append(line)
    if block:
        yield {"location": {"line": start, "end_line": start + len(block) - 1, "heading": heading},
               "text": "".join(block)}


def _office(data, fmt, deadline):
    stream = io.BytesIO(data)
    with zipfile.ZipFile(stream) as archive:
        files = archive.infolist()
        if (len(files) > 2048 or sum(f.file_size for f in files) > 64 * 1024 * 1024
                or any(f.flag_bits & 1 or f.filename.endswith("vbaProject.bin") for f in files)
                or len({f.filename for f in files}) != len(files)):
            raise WorkspaceError("FILE_ARCHIVE_LIMIT")
        for f in files:
            if f.filename.lower().endswith((".xml", ".rels")):
                if time.monotonic() >= deadline:
                    raise TimeoutError
                raw = archive.read(f).upper().replace(b"\x00", b"")
                if b"<!DOCTYPE" in raw or b"<!ENTITY" in raw:
                    raise WorkspaceError("FILE_XML_DENIED")
    stream.seek(0)
    if fmt == "pptx":
        from pptx import Presentation
        for i, slide in enumerate(Presentation(stream).slides, 1):
            if time.monotonic() >= deadline:
                raise TimeoutError
            lines = []
            for shape in slide.shapes:
                if shape.has_text_frame:
                    lines.append(shape.text)
                if shape.has_table:
                    lines.extend("\t".join(c.text for c in row.cells) for row in shape.table.rows)
            yield {"location": {"slide": i}, "text": "\n".join(lines)}
    elif fmt == "docx":
        from docx import Document
        heading = ""
        for i, paragraph in enumerate(Document(stream).paragraphs, 1):
            if time.monotonic() >= deadline:
                raise TimeoutError
            if paragraph.style and paragraph.style.name.startswith("Heading"):
                heading = paragraph.text[:200]
            yield {"location": {"paragraph": i, "heading": heading}, "text": paragraph.text}
    else:
        from openpyxl import load_workbook
        from openpyxl.utils import get_column_letter
        book = load_workbook(stream, read_only=True, data_only=True, keep_links=False)
        try:
            for sheet in book.worksheets:
                if (sheet.max_column or 0) > 128 or (sheet.max_row or 0) > 8000:
                    raise WorkspaceError("FILE_TABLE_LIMIT")
                for row, cells in enumerate(sheet.iter_rows(max_col=sheet.max_column or 128), 1):
                    if time.monotonic() >= deadline:
                        raise TimeoutError
                    if row > 8000:
                        raise WorkspaceError("FILE_TABLE_LIMIT")
                    values = ["" if c.value is None else str(c.value) for c in cells]
                    if any(values):
                        yield {"location": {"sheet": sheet.title, "row": row, "cells": f"A{row}:{get_column_letter(len(values))}{row}"},
                               "text": "\t".join(values).rstrip("\t")}
        finally:
            book.close()


def identify(data: bytes, mime: str, filename: str) -> str:
    if data.startswith(b"%PDF-") and mime in _BINARY | {"application/pdf"}:
        return "pdf"
    if data.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                names = set(archive.namelist())
                for fmt, (member, media) in _OFFICE.items():
                    if member in names and "[Content_Types].xml" in names and mime in _BINARY | {media, "application/zip"}:
                        return fmt
        except zipfile.BadZipFile:
            raise WorkspaceError("FILE_PARSE_FAILED") from None
        raise WorkspaceError("FILE_FORMAT_UNSUPPORTED")
    if mime in {"text/plain", "text/markdown", "text/x-markdown"} or (
        mime in _BINARY and filename.lower().endswith((".txt", ".md", ".markdown"))
    ):
        return "md" if "markdown" in mime or filename.lower().endswith((".md", ".markdown")) else "txt"
    raise WorkspaceError("FILE_FORMAT_UNSUPPORTED")


def extract(data, fmt, deadline):
    try:
        if fmt == "pdf":
            sections = _pdf(data, deadline)
        elif fmt in _OFFICE:
            sections = _office(data, fmt, deadline)
        else:
            text = data.decode("utf-8-sig", errors="strict")
            if any(ord(c) < 32 and c not in "\r\n\t" for c in text) or re.match(
                r"\s*(?:<!doctype\s+html|<html\b)", text[:1024], re.I
            ):
                raise WorkspaceError("FILE_FORMAT_UNSUPPORTED")
            sections = _plain(text, fmt, deadline)
        out = []
        chars = 0
        for block in sections:
            chars += len(block["text"])
            if chars > MAX_TEXT or len(out) >= MAX_SECTIONS:
                raise WorkspaceError("FILE_TEXT_LIMIT")
            out.append(block)
        if not any(block["text"].strip() for block in out):
            raise WorkspaceError("FILE_NO_TEXT")
        return out
    except WorkspaceError:
        raise
    except TimeoutError:
        raise WorkspaceError("FILE_TIMEOUT") from None
    except Exception:
        raise WorkspaceError("FILE_PARSE_FAILED") from None
