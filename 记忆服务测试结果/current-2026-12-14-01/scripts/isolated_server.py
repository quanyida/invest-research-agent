"""隔离实例启动入口：Windows 下 psycopg async 需要 Selector 事件循环。"""
from __future__ import annotations

import asyncio
import sys

if sys.platform.startswith("win"):
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

import uvicorn  # noqa: E402

if __name__ == "__main__":
    uvicorn.run("memsvc.main:app", host="127.0.0.1", port=8867, log_level="warning")
