"""脚本侧配置读取：把两个服务包加入 sys.path，分别取各自的 Settings。

脚本不属于任一服务，因此不能 import 旧的 ``app.config``。这里只做路径注入，
真正读取配置仍然走各服务自己的 ``core.config``，避免出现第三份配置。
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for _path in (ROOT, ROOT / "services" / "api-service", ROOT / "services" / "agent-service"):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))


def api_settings():
    from api_service.core.config import get_settings

    return get_settings()


def agent_settings():
    from agent_service.core.config import get_settings

    return get_settings()