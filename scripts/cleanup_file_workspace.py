"""TTL maintenance for idle File Workspace scopes."""
import os
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services/agent-service"))

from filelock import Timeout
from agent_service.file_workspace.workspace import Workspace


def main():
    configured = os.getenv("FILE_WORKSPACE_ROOT", "").strip()
    if not configured:
        raise SystemExit("FILE_WORKSPACE_ROOT must be set")
    root = Path(configured).resolve(strict=True)
    checked = skipped = 0
    for child in root.iterdir():
        if (not re.fullmatch(r"[0-9a-f]{64}", child.name)
                or child.is_symlink() or not child.is_dir()):
            continue
        try:
            Workspace.cleanup_directory(child)
        except (Timeout, OSError, ValueError):
            skipped += 1
        else:
            checked += 1
    print(f"scopes_checked={checked} scopes_skipped={skipped}")
    return int(skipped > 0)


if __name__ == "__main__":
    raise SystemExit(main())
