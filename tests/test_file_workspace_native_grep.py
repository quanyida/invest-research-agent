import json
import subprocess
import time

import pytest

from agent_service.file_workspace import native_grep as native
from agent_service.file_workspace.downloader import WorkspaceError
from agent_service.file_workspace.workspace import Workspace, _put_json
from tests.test_file_workspace import URL, deadline, provider


def _fake_pdf(ws, fmt, blocks):
    # The format-specific parsers are unchanged. Model the exact cached
    # section contract, including Chinese text and every location shape.
    digest = str(len(list(ws.path.glob("*.ref.json"))) + 1) * 64
    fid = digest[:32]
    _put_json(ws.path / (fid + ".ref.json"), {
        "file_id": fid, "filename": "sample." + fmt, "format": fmt, "size": 100,
        "sha256": digest, "version": 1, "status": "parsed", "expires_at": int(time.time()) + 600,
        "source_url": URL,
    })
    _put_json(ws.path / f"{digest}.{fmt}.v1.parsed.json", blocks)
    return fid


@pytest.mark.parametrize(("fmt", "location"), [
    ("pdf", {"page": 86}),
    ("pptx", {"slide": 12}),
    ("docx", {"heading": "财报", "paragraph": 13}),
    ("xlsx", {"sheet": "资产负债表", "row": 10, "cells": "A10:F10"}),
    ("md", {"heading": "附注", "line": 91, "end_line": 97}),
    ("txt", {"line": 2, "end_line": 5, "heading": ""}),
])
def test_native_location_source_excerpt_and_literal_parity(tmp_path, monkeypatch, fmt, location):
    if not native.executable():
        pytest.skip("GNU grep not installed")
    ws = Workspace(tmp_path, "t", "u", "c")
    text = ("z" * 4092) + "租 \n赁负债 -n.[*] ABC İ ı ſ K" + ("z" * 80)
    fid = _fake_pdf(ws, fmt, [{"location": location, "text": text}])
    args = [("租赁负债", False), ("-n.[*]", True), ("abc", False), ("abc", True), ("i", False),
            ("s", False), ("k", False), (".[*]", True), ("not found", True)]
    monkeypatch.setenv("FILE_WORKSPACE_GREP_BACKEND", "python")
    original = [ws.grep(q, fid, case, 7, 0, 6, deadline()) for q, case in args]
    monkeypatch.setenv("FILE_WORKSPACE_GREP_BACKEND", "system")
    calls = []
    original_call = native.line_hits
    def observed(*a, **k):
        calls.append(a[2])
        return original_call(*a, **k)
    monkeypatch.setattr(native, "line_hits", observed)
    assert [ws.grep(q, fid, case, 7, 0, 6, deadline()) for q, case in args] == original
    assert len(calls) == len(args)
    row, = original[0]["hits"]
    assert row["location"] == location | {"section": 1}
    assert row["excerpt"] == "zzzzzzz租 \n赁负债 -n.[*]"
    assert row["source_url"] == URL and row["sha256"] and row["version"] == 1


def test_multifile_pagination_acl_and_cleanup(tmp_path, monkeypatch):
    ws = Workspace(tmp_path, "t", "u", "c")
    x = ws.ingest(URL, None, deadline(), fetch=provider(b"# Header\nneedle data"))["file_id"]
    y = ws.ingest(URL + "/next", None, deadline(), fetch=provider(b"# Other\nneedle data"))["file_id"]
    monkeypatch.setenv("FILE_WORKSPACE_GREP_BACKEND", "system")
    a = ws.grep("needle", None, False, 5, 0, 1, deadline())
    b = ws.grep("needle", None, False, 5, a["next_offset"], 1, deadline())
    assert {a["hits"][0]["file_id"], b["hits"][0]["file_id"]} == {x, y}
    assert b["next_offset"] is None
    other = Workspace(tmp_path, "t", "not-u", "c")
    with pytest.raises(WorkspaceError, match="FILE_NOT_FOUND"):
        other.grep("needle", x, False, 5, 0, 1, deadline())
    ref = ws.path / (x + ".ref.json")
    meta = json.loads(ref.read_text(encoding="utf-8"))
    meta["expires_at"] = 0
    _put_json(ref, meta)
    ws.cleanup()
    assert not list(ws.path.glob(meta["sha256"] + ".*.grep-v1.*"))


@pytest.mark.parametrize("fault", ["missing", "timeout", "too_much_output"])
def test_bounded_native_failures_keep_python_results(tmp_path, monkeypatch, fault):
    ws = Workspace(tmp_path, "t", "u", "c")
    fid = ws.ingest(URL, None, deadline(), fetch=provider(b"needle"))["file_id"]
    monkeypatch.setenv("FILE_WORKSPACE_GREP_BACKEND", "system")
    monkeypatch.setattr(native, "executable", lambda: None if fault == "missing" else "/fake/grep")
    def fake_run(argv, **kw):
        assert isinstance(argv, list) and not kw["shell"] and 0 < kw["timeout"] <= 5
        assert argv[-3:] == ["--", "needle", argv[-1]]
        assert "-F" in argv and "-n" in argv and "-m" in argv and "-C" in argv
        assert kw["env"]["LC_ALL"] == "C"
        if fault == "timeout":
            raise subprocess.TimeoutExpired(argv, kw["timeout"])
        kw["stdout"].write(b"0" * (native._STDOUT_LIMIT + 1))
        return subprocess.CompletedProcess(argv, 0)
    monkeypatch.setattr(native.subprocess, "run", fake_run)
    assert ws.grep("needle", fid, False, 7, 0, 6, deadline())["hits"][0]["excerpt"] == "needle"
    with pytest.raises(WorkspaceError, match="FILE_TIMEOUT"):
        ws.grep("needle", fid, False, 7, 0, 6, time.monotonic() - 1)
