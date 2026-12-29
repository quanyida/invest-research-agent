import os
import sqlite3
from uuid import uuid4

import pytest

from app.document_maintenance import maintain
from app.documents import DocumentError, DocumentService
from test_documents import make_pdf, register, use_download


def aged_file(folder, name, data=b"test", age_at=1_000):
    path = folder / name
    path.write_bytes(data)
    os.utime(path, (age_at, age_at))
    return path


def test_offline_maintenance_keeps_all_versions_and_unknown_files(tmp_path, monkeypatch):
    svc = DocumentService(tmp_path)
    payload = [make_pdf()]
    use_download(monkeypatch, svc, payload)
    ref = register(svc)
    historical = svc.download(ref)
    payload[0] = make_pdf("New publication")
    current = svc.download(ref, refresh=True)
    assert historical["document_id"] != current["document_id"]

    old_original = svc.files / (historical["file_sha256"] + ".pdf")
    old_original_bytes = old_original.read_bytes()
    old_parsed = svc.sections / (historical["file_sha256"] + "-" + historical["parser_version"] + ".json")
    # An old parser's artifact and a finalized file without a database row are
    # both ambiguous to GC, even when they look like data platform artifacts.
    old_parser = aged_file(svc.sections, historical["file_sha256"] + "-legacy-v0.json")
    orphan = aged_file(svc.files, f"{'a' * 64}.pdf")
    unknown = aged_file(svc.files, "manual-backup.tmp")
    legacy_tmp = aged_file(svc.files, f"{uuid4().hex}.tmp")
    stale1 = aged_file(svc.files, f"download-stage-{uuid4().hex}.tmp", b"abc")
    stale2 = aged_file(svc.sections, f"parse-stage-{uuid4().hex}.tmp", b"abcdef")
    newer = aged_file(svc.sections, f"parse-stage-{uuid4().hex}.tmp", age_at=4_000)
    plan = maintain(tmp_path, now=4_601)
    assert plan["status"] == "ok"
    assert plan["files_before"]["protected_original"] == 2
    assert plan["files_before"]["protected_parsed"] == 3
    assert plan["files_before"]["untracked_final"] == 1
    assert plan["files_before"]["stale_staging"] == 2 and plan["bytes_before"]["stale_staging"] == 9
    assert plan["total_file_bytes_before"] >= historical["size_bytes"] + current["size_bytes"]
    assert stale1.exists() and stale2.exists()
    with pytest.raises(ValueError, match="confirmation"):
        maintain(tmp_path, apply=True)
    result = maintain(tmp_path, apply=True, offline=True, now=4_601)
    assert result["removed_staging_files"] == 2 and result["removed_staging_bytes"] == 9
    assert not stale1.exists() and not stale2.exists()
    assert all(path.is_file() for path in (old_parser, orphan, unknown, legacy_tmp, newer, old_original, old_parsed))
    assert old_original.read_bytes() == old_original_bytes
    assert svc.read(historical["document_id"], 2)["sections"][0]["text"] == "Operating cash flow"
    assert svc.read(current["document_id"], 2)["sections"][0]["text"] == "New publication"


def test_retry_reuses_orphan_after_crash_and_gc_never_unlinks_it(tmp_path, monkeypatch):
    svc = DocumentService(tmp_path)
    use_download(monkeypatch, svc, [make_pdf()])
    ref = register(svc)
    persist = svc._persist_parse

    def simulated_crash(*args):
        persist(*args)
        raise RuntimeError("injected crash before commit")

    with monkeypatch.context() as local:
        local.setattr(svc, "_persist_parse", simulated_crash)
        with pytest.raises(RuntimeError, match="before commit"):
            svc.download(ref)
    with svc._db() as db:
        assert db.execute("SELECT COUNT(*) FROM docs").fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM blobs").fetchone()[0] == 0
        assert db.execute("SELECT latest FROM refs").fetchone()[0] is None
    audit = maintain(tmp_path, apply=True, offline=True, now=10_000)
    assert audit["files_before"]["untracked_final"] == 2
    assert audit["removed_staging_files"] == 0
    recovered = svc.download(ref)
    assert recovered["parse_status"] == "parsed" and recovered["file_version"] == 1
    assert maintain(tmp_path)["files_before"].get("untracked_final", 0) == 0


def test_missing_original_or_parse_is_reported_and_exact_content_is_repaired(tmp_path, monkeypatch):
    svc = DocumentService(tmp_path)
    pdf = make_pdf()
    calls = use_download(monkeypatch, svc, [pdf])
    ref = register(svc)
    meta = svc.download(ref)
    original = svc.files / (meta["file_sha256"] + ".pdf")
    parsed = svc.sections / (meta["file_sha256"] + "-" + meta["parser_version"] + ".json")
    parsed.unlink()
    original.unlink()
    audited = maintain(tmp_path)
    assert audited["missing_originals"] == audited["missing_parsed"] == 1
    with pytest.raises(DocumentError) as err:
        svc.read(meta["document_id"])
    assert err.value.code == "DOCUMENT_STORAGE_INCONSISTENT"
    repaired = svc.download(ref)
    assert repaired["document_id"] == meta["document_id"] and repaired["file_version"] == 1
    assert original.read_bytes() == pdf and parsed.is_file()
    # A same-size corruption is not accepted as a cache hit either.
    original.write_bytes(bytes(len(pdf)))
    assert not svc.download(ref)["cache_hit"]
    assert len(calls) == 3 and original.read_bytes() == pdf
    parsed.write_text("{", encoding="utf-8")
    assert svc.read(meta["document_id"], 2)["sections"][0]["text"] == "Operating cash flow"
    assert len(calls) == 3  # repair parser cache offline from the verified original


def test_missing_or_inconsistent_or_busy_metadata_never_deletes(tmp_path):
    svc = DocumentService(tmp_path)
    staged = aged_file(svc.files, f"download-stage-{uuid4().hex}.tmp")
    with sqlite3.connect(svc.db) as writer:
        writer.execute("BEGIN IMMEDIATE")
        report = maintain(tmp_path, apply=True, offline=True, now=10_000)
        assert report["status"] == "metadata_unavailable_or_inconsistent"
        assert staged.exists()
    register(svc)
    with svc._db() as db:
        db.execute("UPDATE refs SET latest='not_a_document'")
    report = maintain(tmp_path, apply=True, offline=True, now=10_000)
    assert report["status"] == "metadata_unavailable_or_inconsistent"
    assert staged.is_file()

    no_metadata = tmp_path / "missing-metadata"
    directory = no_metadata / "documents"
    directory.mkdir(parents=True)
    stale = aged_file(directory, f"download-stage-{uuid4().hex}.tmp")
    missing = maintain(no_metadata, apply=True, offline=True, now=10_000)
    assert missing["status"] == "metadata_missing"
    assert stale.exists() and not (no_metadata / "documents.sqlite3").exists()
