"""Small persistence primitives shared by the document store and operator audit."""
from __future__ import annotations

import hashlib
import os
import re
import stat
from pathlib import Path

_TEMP = re.compile(r"^(download|parse)-stage-[0-9a-f]{12}4[0-9a-f]{3}[89ab][0-9a-f]{15}\.tmp$")
_ORIGINAL = re.compile(r"^([0-9a-f]{64})\.(pdf|xlsx)$")
_PARSED = re.compile(r"^([0-9a-f]{64})-[a-z0-9][a-z0-9-]{0,79}\.json$")


def regular_stat(path: Path):
    """Ignore symbolic links and Windows reparse points, including junctions."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    return info if (stat.S_ISREG(info.st_mode) and not (
        getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    )) else None


def stored_file_matches(path: Path, expected_size: int, expected_sha: str) -> bool:
    try:
        info = regular_stat(path)
        if info is None or info.st_size != expected_size:
            return False
        with path.open("rb") as stream:
            return hashlib.file_digest(stream, "sha256").hexdigest() == expected_sha
    except OSError:
        return False


def publish_staged(staging: Path, final: Path) -> None:
    """Move a flushed same-volume staged file into its canonical name."""
    with staging.open("r+b") as stream:
        os.fsync(stream.fileno())
    os.replace(staging, final)
    # Linux can also flush the containing directory entry. Windows callers check
    # missing/corrupt files on reuse rather than assuming power-loss atomicity.
    if os.name == "posix":
        fd = os.open(final.parent, os.O_DIRECTORY | os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
