import asyncio
import importlib.util
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("quota_guard", Path(__file__).with_name("quota_guard.py"))
quota_guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(quota_guard)


def test_real_tavily_plan_codes_cancel_and_cleanup(tmp_path):
    log = tmp_path / "worker.log"
    finished = []

    async def task():
        try:
            log.write_bytes(b'HTTP Request: POST https://api.tavily.com/search "HTTP/1.1 432 "\n' * 3)
            await asyncio.sleep(20)
        finally:
            finished.append(True)

    with pytest.raises(quota_guard.SearchQuotaExhausted):
        asyncio.run(quota_guard.guard_collection(task(), log, interval=.001))
    assert finished == [True]


def test_no_false_stop_when_another_provider_or_user_mentions_432(tmp_path):
    log = tmp_path / "worker.log"
    log.write_bytes(b'HTTP Request: POST https://other.example/search "HTTP/1.1 432 "\n' * 4)
    async def task():
        await asyncio.sleep(.003)
        return 17
    assert asyncio.run(quota_guard.guard_collection(task(), log, interval=.001)) == 17
