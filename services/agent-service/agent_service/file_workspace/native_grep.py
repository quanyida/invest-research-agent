"""Bounded GNU grep candidate lookup; the caller verifies original text and excerpts."""
from __future__ import annotations

import functools
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

log = logging.getLogger(__name__)
_WIDTH = 4096
_OVERLAP = 384  # 100 query characters, at most 3 after case-folding.
_MAX_MATCHES = 96
_STDOUT_LIMIT = 512 * 1024
_SPECIAL = str.maketrans({"İ": "i", "ı": "i"})


class NativeUnavailable(RuntimeError):
    """The same request should be executed by the Python search."""


def _env():
    return {k: v for k, v in os.environ.items()
            if os.name == "nt" and k.upper() in {"SYSTEMROOT", "WINDIR", "PATH"}} | {"LC_ALL": "C"}


@functools.lru_cache(maxsize=1)
def executable():
    candidates = [shutil.which("grep")]
    if os.name == "nt" and (git := shutil.which("git")):
        for parent in Path(git).resolve().parents[:3]:
            candidates.append(str(parent / "usr" / "bin" / "grep.exe"))
    for candidate in filter(None, candidates):
        if not Path(candidate).is_file():
            continue
        binary = str(Path(candidate).resolve())
        try:
            version = subprocess.run([binary, "--version"], stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, timeout=2, check=False, shell=False,
                                     env=_env(), creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.TimeoutExpired):
            continue
        if version.returncode == 0 and b"GNU grep" in version.stdout[:1024]:
            return binary
    log.warning("GNU grep unavailable; File Workspace will use Python search")
    return None


def compact(text):
    return "".join(text.split()).translate(_SPECIAL).casefold().replace("\0", "\ufffd")


def eligible(query):
    # Python re's Unicode case equivalence is not guaranteed to match GNU grep.
    # For other scripts keep the original matching engine rather than lose matches.
    return bool(query.strip()) and "\0" not in query and len(query) <= 100 and all(
        c.isascii() or not c.isalpha() or "\u3400" <= c <= "\u9fff" or c in "İıſK"
        for c in query
    )


def make_index(raw, deadline):
    blocks = json.loads(raw)
    index, rows, spans = [], [], []
    pos = 1  # Original JSON array begins with '['.
    for section, block in enumerate(blocks):
        if time.monotonic() >= deadline:
            raise NativeUnavailable("index deadline")
        encoded = json.dumps(block, ensure_ascii=False).encode("utf-8")
        hi = pos + len(encoded)
        if raw[pos:hi] != encoded:
            raise NativeUnavailable("unexpected parsed JSON encoding")
        spans.append([pos, hi])
        pos = hi + 2  # ', ' between objects
        value = compact(block["text"])
        for start in range(0, len(value), _WIDTH):
            chunk = value[max(0, start - _OVERLAP):start + _WIDTH]
            index.append(chunk.encode("utf-8") + b"\n")
            rows.append(section)
    return b"".join(index), {"spans": spans, "rows": rows}


def line_hits(binary, path, query, case, context, deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise NativeUnavailable("search deadline")
    # The native context count is only an output bound. Excerpt length remains
    # the user's character count against the original, unnormalized text.
    args = [binary, "-a", "-h", "-n", "-F", "--color=never", "-m", str(_MAX_MATCHES),
            "-C", "1" if context else "0"]
    if not case:
        args.append("-i")
    args += ["--", compact(query), str(path)]
    try:
        # Even before the read cap, output is finite: -m × (1 + 2 × -C)
        # × the maximum UTF-8 size of one pre-chunked index line.
        with tempfile.TemporaryFile() as result:
            call = subprocess.run(args, stdout=result, stderr=subprocess.DEVNULL,
                                  timeout=min(5, remaining), check=False, shell=False,
                                  env=_env(), creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if call.returncode == 1:
                return []
            if call.returncode != 0:
                raise NativeUnavailable("GNU grep error")
            if result.tell() > _STDOUT_LIMIT:
                raise NativeUnavailable("native output limit")
            result.seek(0)
            payload = result.read(_STDOUT_LIMIT + 1)
            if len(payload) > _STDOUT_LIMIT:
                raise NativeUnavailable("native output limit")
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise NativeUnavailable("native search unavailable or timed out") from exc
    hits = [int(m[1]) for row in payload.split(b"\n") if (m := re.match(rb"([1-9][0-9]*):", row))]
    if len(hits) >= _MAX_MATCHES or not hits:
        # Can't establish that pagination is complete; use the old search.
        raise NativeUnavailable("native match limit or unexpected output")
    return hits


def candidates(parsed, index, map_file, query, case, context, deadline, atomic):
    binary = executable()
    if not binary or not eligible(query):
        raise NativeUnavailable("unsupported executable or keyword")
    # These paths were constructed from the same scoped, validated digest.
    source = parsed.stat()
    stamp = [source.st_size, source.st_mtime_ns]
    try:
        mapping = json.loads(map_file.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        mapping = None
    if not index.is_file() or not mapping or mapping.get("source") != stamp:
        data, mapping = make_index(parsed.read_bytes(), deadline)
        mapping["source"] = stamp
        atomic(index, data)
        atomic(map_file, json.dumps(mapping, separators=(",", ":")).encode("utf-8"))
    hits = line_hits(binary, index, query, case, context, deadline)
    sections = sorted({mapping["rows"][n - 1] for n in hits})
    blocks = []
    with parsed.open("rb") as fh:
        for section in sections:
            lo, hi = mapping["spans"][section]
            if not 1 <= lo < hi <= source.st_size:
                raise NativeUnavailable("invalid line mapping")
            fh.seek(lo)
            blocks.append((section + 1, json.loads(fh.read(hi - lo))))
    return blocks
