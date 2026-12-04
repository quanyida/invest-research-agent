# -*- coding: utf-8 -*-
"""服务启动入口。

不能直接用 `uvicorn memsvc.main:app` 之外的方式启动，
因为 Windows 上 psycopg 的异步模式必须跑在 SelectorEventLoop 上，
而 uvicorn 默认会建 ProactorEventLoop。这里先设好策略再交给 uvicorn。
"""
from __future__ import annotations

import asyncio
import sys

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

import uvicorn  # noqa: E402


def main() -> None:
    uvicorn.run(
        "memsvc.main:app",
        host="127.0.0.1",
        port=8765,
        log_level="info",
        loop="asyncio",
    )


if __name__ == "__main__":
    main()
