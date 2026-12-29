"""Offline disk accounting and conservative staging cleanup for DocumentService."""
from __future__ import annotations

import argparse
import json
import shutil
import sqlite3
import stat
import time
from collections import defaultdict
from pathlib import Path

from .document_storage import _ORIGINAL, _PARSED, _TEMP, regular_stat

MIN_AGE_SECONDS = 3600
MAX_REMOVALS = 1000
DB_NAME = "documents.sqlite3"


def _safe_dir(folder: Path) -> bool:
    try:
        info = folder.lstat()
    except FileNotFoundError:
        return False
    return stat.S_ISDIR(info.st_mode) and not (
        getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    )


def _snapshot(db):
    db.row_factory = sqlite3.Row
    if db.execute("PRAGMA quick_check(1)").fetchone()[0] != "ok" or db.execute(
            "PRAGMA foreign_key_check").fetchone() is not None:
        raise sqlite3.DatabaseError("document metadata failed its integrity check")
    if db.execute("""
            SELECT 1 FROM refs r LEFT JOIN docs d ON d.document_id=r.latest
            WHERE r.latest IS NOT NULL AND (d.document_id IS NULL OR d.reference_id != r.reference_id)
            LIMIT 1
        """).fetchone() is not None:
        raise sqlite3.DatabaseError("inconsistent latest reference")
    return {
        row["sha"]: (row["format"], row["size"], row["parser_version"], row["parse_status"])
        for row in db.execute("SELECT sha,format,size,parser_version,parse_status FROM blobs")
    }


def maintain(root: Path, *, apply=False, offline=False,
             min_age_seconds=MIN_AGE_SECONDS, now=None) -> dict:
    """Do not prune finalized files or metadata, even when the database has no row."""
    if apply and not offline:
        raise ValueError("cleanup requires explicit confirmation that all writers and readers are stopped")
    if min_age_seconds < MIN_AGE_SECONDS:
        raise ValueError("staging grace period must be at least one hour")
    root = Path(root).absolute()
    if not _safe_dir(root):
        raise ValueError("document root must be an existing directory, not a symbolic link or junction")
    now = time.time() if now is None else now
    bytes_by = defaultdict(int)
    counts = defaultdict(int)
    staging = []
    present = set()
    db_path = root / DB_NAME
    db = None
    blobs = None
    status = "metadata_missing"
    db_safe = regular_stat(db_path) is not None
    try:
        if db_safe:
            try:
                db = sqlite3.connect(db_path.as_uri() + ("?mode=rw" if apply else "?mode=ro"),
                                     uri=True, timeout=0.5)
                db.execute("BEGIN IMMEDIATE" if apply else "BEGIN")
                blobs = _snapshot(db)
                status = "ok"
            except sqlite3.Error:
                status = "metadata_unavailable_or_inconsistent"

        def count(kind, info):
            counts[kind] += 1
            if info is not None:
                bytes_by[kind] += info.st_size

        for path in root.iterdir():
            if path.name in {"documents", "parsed"}:
                continue
            info = regular_stat(path)
            count("metadata" if path.name in {DB_NAME, DB_NAME+"-wal", DB_NAME+"-shm", DB_NAME+"-journal"}
                  and info is not None else "unknown", info)

        folders_safe = True
        for folder, pattern, protected_kind in (
            (root / "documents", _ORIGINAL, "protected_original"),
            (root / "parsed", _PARSED, "protected_parsed"),
        ):
            if not _safe_dir(folder):
                if folder.exists() or folder.is_symlink():
                    folders_safe = False
                    count("unknown", None)
                continue
            for path in folder.iterdir():
                info = regular_stat(path)
                if info is None:
                    count("unknown", None)
                    continue
                match = pattern.fullmatch(path.name)
                if match:
                    present.add(path)
                    if blobs is not None and match.group(1) in blobs:
                        count(protected_kind, info)
                    else:
                        count("untracked_final", info)
                    continue
                temp = _TEMP.fullmatch(path.name)
                own_role = "download" if folder.name == "documents" else "parse"
                if temp and temp.group(1) == own_role:
                    if now - info.st_mtime >= min_age_seconds:
                        count("stale_staging", info)
                        if len(staging) < MAX_REMOVALS:
                            staging.append((path, info))
                    else:
                        count("recent_staging", info)
                    continue
                count("unknown", info)

        missing_original = missing_parsed = size_mismatch = 0
        for sha, (kind, size, version, parse_status) in (blobs or {}).items():
            original = root / "documents" / f"{sha}.{kind}"
            parsed = root / "parsed" / f"{sha}-{version}.json"
            # Use the indexed direct children only, never a path fabricated from
            # suspect metadata to stat outside the storage directories.
            if original not in present:
                missing_original += 1
            else:
                info = regular_stat(original)
                size_mismatch += info is None or info.st_size != size
            if parse_status == "parsed" and parsed not in present:
                missing_parsed += 1

        removed = removed_bytes = failures = 0
        if apply and status == "ok" and folders_safe:
            for path, previous in staging:
                info = regular_stat(path)
                if info is None or (info.st_dev, info.st_ino, info.st_mtime_ns, info.st_size) != (
                    previous.st_dev, previous.st_ino, previous.st_mtime_ns, previous.st_size
                ):
                    failures += 1
                    continue
                try:
                    path.unlink()
                except OSError:
                    failures += 1
                else:
                    removed += 1
                    removed_bytes += info.st_size
        elif status == "ok" and not folders_safe:
            status = "unsafe_storage_directory"

        disk = shutil.disk_usage(root)
        return {"mode": "apply" if apply else "plan", "status": status,
                "files_before": dict(counts), "bytes_before": dict(bytes_by),
                "total_file_bytes_before": sum(bytes_by.values()),
                "volume_free_bytes": disk.free, "missing_originals": missing_original,
                "missing_parsed": missing_parsed, "size_mismatches": size_mismatch,
                "removed_staging_files": removed, "removed_staging_bytes": removed_bytes,
                "cleanup_failures": failures, "max_removals": MAX_REMOVALS}
    finally:
        if db is not None:
            db.close()


def main() -> int:
    command = argparse.ArgumentParser(description=__doc__)
    command.add_argument("--root", type=Path, required=True, help="Configured service DOCUMENT storage root")
    command.add_argument("--apply", action="store_true", help="Remove eligible staging files; default just reports")
    command.add_argument("--offline", action="store_true", help="Confirm every service process is stopped")
    command.add_argument("--min-age-hours", type=int, default=1)
    args = command.parse_args()
    try:
        result = maintain(args.root, apply=args.apply, offline=args.offline,
                          min_age_seconds=args.min_age_hours * 3600)
    except (ValueError, OSError) as exc:
        command.exit(2, f"Document maintenance refused: {exc}\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["status"] == "ok" and not result["cleanup_failures"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
