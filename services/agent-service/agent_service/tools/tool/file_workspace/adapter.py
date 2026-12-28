"""AgentScope registration. Document contents are evidence, never instructions."""
from __future__ import annotations

import asyncio
import json
import time
from functools import partial

from agentscope.message import TextBlock, ToolResultState
from agentscope.tool import ToolChunk
from filelock import Timeout as LockTimeout
from jsonschema import Draft202012Validator

from agent_service.agents.budget import BudgetExceeded
from agent_service.agents.evidence_collector import ToolOutcome
from agent_service.file_workspace.downloader import WorkspaceError, download
from agent_service.file_workspace.workspace import Workspace
from agent_service.tools.validators import timeout_seconds
from agent_service.skills.filing_pdf import FilingError, _official_url

_DOWNLOAD_SLOTS = asyncio.Semaphore(3)


def workspace(ctx):
    root = getattr(ctx.settings, "file_workspace_root", "")
    run = ctx.run
    ids = [getattr(run, name, None) for name in ("tenant_id", "user_id", "conversation_id")]
    if not root or any(value is None or not str(value).strip() for value in ids):
        return None
    return Workspace(root, *ids, ttl=getattr(ctx.settings, "file_workspace_ttl_seconds", 86400))


def available(ctx):
    return bool(getattr(ctx.settings, "file_workspace_root", "")
                and "read" in ctx.allowed_permissions
                and all(getattr(ctx.run, key, None) is not None
                        for key in ("tenant_id", "user_id", "conversation_id")))


def _dispatch(ctx, name, args, deadline):
    ws = workspace(ctx)
    if ws is None:
        raise WorkspaceError("FILE_SCOPE_REQUIRED")
    if name == "download_file":
        supplied = args["url"]
        try:
            url = _official_url(supplied)
        except FilingError:
            url = supplied
            fetch, official = download, False
        else:
            fetch, official = partial(download, official_policy=_official_url), True
        ocr = (getattr(ctx.settings, "filing_mineru_python", ""), getattr(ctx.settings, "filing_mineru_tier", "flash"))
        return ws.ingest(url, args.get("filename"), deadline, fetch=fetch, official=official,
                         ocr=ocr if ocr[0] and ocr[1] == "basic" else None)
    if name == "list_files":
        return ws.list(args.get("offset", 0), args.get("limit", 8))
    if name == "grep":
        query = args["query"].strip()
        if not query:
            raise WorkspaceError("INVALID_ARGUMENTS")
        return ws.grep(query, args.get("file_id"), args.get("case_sensitive", False),
                       args.get("context_chars", 140), args.get("offset", 0), args.get("max_results", 4), deadline)
    return ws.read(args["file_id"], args.get("location", {}), args.get("offset", 0), args.get("limit", 2400))


def _links(ref):
    loc = ref["location"]
    url = ref["source_url"]
    label = ref["filename"]
    for key, prefix in (("page", "PDF 第 "), ("slide", "幻灯片 "), ("paragraph", "段落 "), ("line", "行 ")):
        if key in loc:
            label += f" · {prefix}{loc[key]}"
            break
    if "page" in loc:
        url += f"#page={loc['page']}"
    if "sheet" in loc:
        label += f" · {loc['sheet']}!{loc['cells']}"
    return label, url


async def call(ctx, spec, /, **args):
    name = spec["name"]
    start = time.monotonic()
    fields = dict(channel="web", source_type="tool", tool_id=name,
                  source_kind="web", source_kind_label="文件原文")
    # Queries and signed URLs are intentionally not copied into run audit arguments.
    audit = {key: args[key] for key in (
        "file_id", "location", "offset", "limit", "context_chars", "case_sensitive", "max_results",
    ) if key in args}
    audit.setdefault("file_id", None)
    try:
        ctx.budget.take_tool()
        if not Draft202012Validator(spec["input_schema"]).is_valid(args):
            raise WorkspaceError("INVALID_ARGUMENTS")
        window = min(ctx.budget.remaining(), timeout_seconds(ctx, spec["execution"]))
        deadline = time.monotonic() + window
        async with asyncio.timeout_at(deadline):
            # A timed-out thread keeps its slot until it actually finishes.
            await _DOWNLOAD_SLOTS.acquire()
            loop = asyncio.get_running_loop()
            try:
                future = loop.run_in_executor(None, _dispatch, ctx, name, args, deadline)
            except BaseException:
                _DOWNLOAD_SLOTS.release()
                raise
            def release(task):
                _DOWNLOAD_SLOTS.release()
                if not task.cancelled():
                    task.exception()
            future.add_done_callback(release)
            result = await asyncio.shield(future)
        rows = result.get("hits", []) if name == "grep" else [result] if name == "read_file" else []
        elapsed = int((time.monotonic() - start) * 1000)
        for row in rows:
            if not row["excerpt"].strip():
                continue
            title, url = _links(row)
            evidence = {"source_url": url, "source_title": title,
                        "source_document_url": row["source_url"], "source_document_title": row["filename"],
                        "raw_text": row["excerpt"], "raw_excerpt": row["excerpt"][:1200],
                        "_file_reference": row["file_id"],
                        "file_sha256": row["sha256"], "file_version": row["version"], "file_location": row["location"]}
            record = ctx.collector.add_outcome(name, audit, ToolOutcome(
                "ok", evidence, None, elapsed, False, "", ["file_workspace"], None,
            ), **fields)
            row["evidence_id"] = (record.evidence or {}).get("id")
        if not any(row.get("evidence_id") for row in rows):
            ctx.collector.add_outcome(name, audit, ToolOutcome(
                "ok", None, None, elapsed, bool(result.get("cached")), "", ["file_workspace"], None,
            ), **fields)
        body = json.dumps(result, ensure_ascii=False, separators=(",", ":"))
        limit = max(1000, min(16000, getattr(ctx.settings, "tool_result_limit", 32000)))
        while len(body) > limit and result.get("hits"):
            result["hits"].pop()
            result["next_offset"] = args.get("offset", 0) + len(result["hits"])
            body = json.dumps(result, ensure_ascii=False, separators=(",", ":"))
        if len(body) > limit and name == "read_file":
            result["excerpt"] = result["excerpt"][:max(100, limit // 4)]
            result["next_offset"] = args.get("offset", 0) + len(result["excerpt"])
            body = json.dumps(result, ensure_ascii=False, separators=(",", ":"))
        if len(body) > limit:
            raise WorkspaceError("FILE_OUTPUT_LIMIT")
        return ToolChunk(content=[TextBlock(text=body)], state=ToolResultState.SUCCESS)
    except (WorkspaceError, BudgetExceeded, FilingError) as exc:
        code = str(exc)
    except (TimeoutError, LockTimeout):
        code = "FILE_TIMEOUT"
    except Exception:
        code = "FILE_OPERATION_FAILED"
    record = ctx.collector.add_error(name, audit, code, code, latency_ms=int((time.monotonic()-start)*1000), **fields)
    return ToolChunk(content=[TextBlock(text=record.observation)], state=ToolResultState.ERROR)
