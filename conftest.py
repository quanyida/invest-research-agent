"""让 monorepo 里的两个服务包和共享 contracts 在测试期可导入。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
for path in (
    ROOT,
    ROOT / "services" / "api-service",
    ROOT / "services" / "agent-service",
):
    value = str(path)
    if value not in sys.path:
        sys.path.insert(0, value)
# The standalone service uses its own pinned provider and test environment.
collect_ignore = ["services/investment-data-platform/tests"]
