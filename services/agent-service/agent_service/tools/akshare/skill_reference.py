"""Run-bound reference reader and privacy-safe audit of native Skill calls."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from time import perf_counter

from agentscope.message import TextBlock, ToolResultState
from agentscope.middleware import MiddlewareBase
from agentscope.permission import PermissionBehavior, PermissionDecision
from agentscope.tool import FunctionTool, ToolChunk, ToolResponse
from opentelemetry import trace
from opentelemetry.trace import Status, StatusCode

from .catalog import GROUP_SKILLS

FINANCIAL_SKILL_NAMES = frozenset(GROUP_SKILLS.values())
REFERENCES = ("interface-index.md", "data-guide.md")
REFERENCE_TOOL = "read_financial_skill_reference"
_MAX_REFERENCE_BYTES = 64 * 1024
# AgentScope's default renders absolute paths too. No need to expose filesystem
# locations: Skill uses an exact name and references are a separate allowlist.
SKILL_METADATA_TEMPLATE = """<agent-skills>
相关 Skill 是领域知识与工作流，不是已注册工具；需要使用时调用 {{ skill_viewer }} 读取正文。可使用多个相关 Skill。
{% for skill in skills %}<skill>
<name>{{ skill.name }}</name>
<description>{{ skill.description }}</description>
</skill>
{% endfor %}</agent-skills>"""


def _error(text):
    return ToolChunk(content=[TextBlock(text=text)], state=ToolResultState.ERROR)


def _read_reference(folder, reference):
    """Never accept an arbitrary filesystem path or follow a link outside it."""
    base = folder.resolve(strict=True)
    directory = base / "references"
    path = directory / reference
    if (folder.is_symlink() or directory.is_symlink() or path.is_symlink()
            or path.resolve(strict=True).parent != directory or not path.is_file()):
        raise ValueError("Invalid reference file")
    with path.open("rb") as stream:
        data = stream.read(_MAX_REFERENCE_BYTES + 1)
    if len(data) > _MAX_REFERENCE_BYTES:
        raise ValueError("Reference too large")
    return data.decode("utf-8")


class FinancialSkillAudit(MiddlewareBase):
    """Observe AgentScope's actual tool execution, never synthesize activation."""

    def __init__(self, paths):
        self.paths = {Path(p).name: Path(p) for p in paths if Path(p).name in FINANCIAL_SKILL_NAMES}
        self.activated = set()
        self.events = []
        self.metadata_names = None

    async def read_reference(self, skill: str, reference: str):
        if skill not in self.paths or reference not in REFERENCES:
            return _error("未知或未启用的金融 Skill / reference。")
        if skill not in self.activated:
            return _error("请先调用 Skill 读取对应 SKILL.md，再按需读取 reference。")
        try:
            text = await asyncio.to_thread(_read_reference, self.paths[skill], reference)
        except (OSError, ValueError, UnicodeError):
            return _error("参考资料不可读取；请使用现有工具和官方契约。")
        return ToolChunk(content=[TextBlock(text=text)])

    def tool(self):
        return FunctionTool(
            self.read_reference, name=REFERENCE_TOOL,
            description="读取已激活的官方 AKShare 分类 Skill 的部署内接口索引或口径指南；仅当需要更具体资料时使用。不是文件系统搜索、取数或工具注册。",
            input_schema={"type": "object", "properties": {
                "skill": {"type": "string", "enum": sorted(self.paths)},
                "reference": {"type": "string", "enum": list(REFERENCES)},
            }, "required": ["skill", "reference"], "additionalProperties": False},
            is_read_only=True, is_concurrency_safe=True,
            permission=PermissionDecision(behavior=PermissionBehavior.ALLOW, message="Deployed read-only skill reference"),
        )

    async def on_model_call(self, agent, input_kwargs, next_handler):
        if self.metadata_names is None:
            # Check the actual model request; do not log the system prompt.
            messages = input_kwargs.get("messages") or []
            system = messages[0].get_text_content() if messages else ""
            self.metadata_names = sorted(name for name in self.paths if f"<name>{name}</name>" in system)
            current = trace.get_current_span()
            if current.get_span_context().is_valid:
                with trace.get_tracer("agentscope", "2.0.12").start_as_current_span(
                    "skill_metadata", attributes={"gen_ai.operation.name": "skill_metadata",
                        "invest.skill.stage": "metadata", "invest.skill.names": json.dumps(self.metadata_names),
                        "invest.skill.metadata_count": len(self.metadata_names)},
                    record_exception=False, set_status_on_exception=False,
                ) as span:
                    span.set_status(Status(StatusCode.OK))
        return await next_handler(**input_kwargs)

    async def on_acting(self, agent, input_kwargs, next_handler):
        call = input_kwargs.get("tool_call")
        name = getattr(call, "name", None)
        if name not in {"Skill", REFERENCE_TOOL}:
            async for item in next_handler(**input_kwargs):
                yield item
            return
        try:
            args = json.loads(call.input)
            skill = args.get("skill") if isinstance(args, dict) else None
            reference = args.get("reference") if isinstance(args, dict) else None
        except (ValueError, TypeError):
            skill = reference = None
        if skill not in self.paths or (name == REFERENCE_TOOL and reference not in REFERENCES):
            async for item in next_handler(**input_kwargs):
                yield item
            return
        start = perf_counter()
        stage = "body_read" if name == "Skill" else "reference_read"
        final_state = None
        async for item in next_handler(**input_kwargs):
            if isinstance(item, ToolResponse):
                final_state = item.state
                success = final_state == ToolResultState.SUCCESS
                if stage == "body_read" and success:
                    self.activated.add(skill)
                event = {"skill": skill, "stage": stage,
                         "tool_call_id": call.id, "status": "success" if success else "error",
                         "elapsed_ms": round((perf_counter() - start) * 1000, 2)}
                if stage == "reference_read":
                    event["reference"] = reference
                self.events.append(event)
                span = trace.get_current_span()
                span.set_attribute("invest.skill.name", skill)
                span.set_attribute("invest.skill.stage", stage)
                if stage == "reference_read":
                    span.set_attribute("invest.skill.reference", reference)
                span.set_attribute("invest.skill.status", event["status"])
            yield item

    def summary(self):
        successes = [e for e in self.events if e["status"] == "success"]
        return {
            "metadata_names": self.metadata_names or [],
            "activated_skills": sorted(self.activated),
            "body_read_count": sum(e["stage"] == "body_read" for e in successes),
            "reference_read_count": sum(e["stage"] == "reference_read" for e in successes),
            "skill_events": list(self.events),
        }
