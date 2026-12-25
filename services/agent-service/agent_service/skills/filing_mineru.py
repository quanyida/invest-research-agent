"""Optional local MinerU 4.x parser; never pass a filing URL to the executable."""
from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
from html import unescape
from pathlib import Path
from tempfile import TemporaryDirectory


_SDK = """
from pathlib import Path
import sys
import tempfile
from mineru.parser import parse
tempfile.tempdir = str(Path(sys.argv[1]).parent)
result = parse(sys.argv[1], tier=sys.argv[2], page_range=sys.argv[4] or None,
               ocr_mode="txt" if sys.argv[2] == "flash" else "auto")
Path(sys.argv[3]).write_text(result.to_json(), encoding="utf-8")
"""


class MinerUError(ValueError):
    pass


def _text(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(_text(item) for item in content)
    if not isinstance(content, dict):
        return ""
    if content.get("type") in {"image", "image_body", "header", "footer", "page_number"}:
        return ""
    kind = content.get("type")
    body = content.get("content")
    if kind in {"table", "list", "index"} and isinstance(body, list):
        return "\n".join(_text(block) for block in body)
    html = body if kind == "table_body" else None
    if isinstance(html, str) and re.search(r"<table\b", html, re.I):
        html = re.sub(r"</t[dh]\s*>", "  ", html, flags=re.I)
        html = re.sub(r"</tr\s*>|<br\s*/?>", "\n", html, flags=re.I)
        return unescape(re.sub(r"<[^>]*>", "", html))
    return _text(body)


def _decode_pages(blob, total, requested=None):
    try:
        data = json.loads(blob)
        if data["schema"] != "docvortex.middle" or data["schema_version"] != "2.0":
            raise ValueError
        pages = {}
        for page in data["pages"]:
            index = page["page_idx"]
            if type(index) is not int or not 0 <= index < total or index in pages:
                raise ValueError
            pages[index] = "\n".join(_text(block) for block in page["blocks"])
        expected = {number - 1 for number in requested} if requested is not None else set(range(total))
        if pages.keys() != expected:
            raise ValueError
        return tuple(pages.get(i, "") for i in range(total))
    except (ValueError, KeyError, TypeError, RecursionError) as exc:
        raise MinerUError("FILING_MINERU_INVALID_OUTPUT") from exc


async def parse_pages(executable, tier, data, total, requested=None):
    executable = Path(executable)
    if not executable.is_absolute() or not executable.is_file():
        raise MinerUError("FILING_MINERU_UNAVAILABLE")
    if tier not in {"flash", "basic"}:
        raise MinerUError("FILING_MINERU_INVALID_TIER")
    # Do not give an external parser the worker's model/API/database credentials.
    allowed = {"PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "HOME", "USERPROFILE",
               "APPDATA", "LOCALAPPDATA", "XDG_CACHE_HOME", "XDG_CONFIG_HOME",
               "MINERU_MODEL_SOURCE", "MINERU_FLASH_LAYOUT_CONFIDENCE_THRESHOLD"}
    env = {key: value for key, value in os.environ.items() if key.upper() in allowed}
    env["PYTHONUTF8"] = "1"
    with TemporaryDirectory(prefix="filing-mineru-", ignore_cleanup_errors=True) as directory:
        env.update(TMPDIR=directory, TMP=directory, TEMP=directory)
        source = Path(directory) / "filing.pdf"
        output = Path(directory) / "filing.json"
        source.write_bytes(data)
        try:
            proc = await asyncio.create_subprocess_exec(
                str(executable), "-I", "-c", _SDK, str(source), tier, str(output),
                ",".join(map(str, requested or ())),
                env=env, cwd=directory, stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except OSError as exc:
            raise MinerUError("FILING_MINERU_UNAVAILABLE") from exc
        try:
            code = await proc.wait()
        finally:
            if proc.returncode is None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
                await proc.wait()
        if code:
            raise MinerUError("FILING_MINERU_FAILED")
        try:
            if not 0 < output.stat().st_size <= 32 * 1024 * 1024:
                raise MinerUError("FILING_MINERU_INVALID_OUTPUT")
            return _decode_pages(output.read_bytes(), total, requested)
        except OSError as exc:
            raise MinerUError("FILING_MINERU_INVALID_OUTPUT") from exc
