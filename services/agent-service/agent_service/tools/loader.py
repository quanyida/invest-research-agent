"""Build the existing AgentScope toolkit from deployment-owned declarations."""
import asyncio
import logging
import re
from functools import lru_cache, partial
from importlib import import_module
from pathlib import Path

from agentscope.message import TextBlock, ToolResultState
from agentscope.permission import PermissionBehavior, PermissionDecision
from agentscope.skill import LocalSkillLoader
from agentscope.tool import FunctionTool, ToolChunk, Toolkit
from jsonschema import Draft202012Validator, SchemaError, ValidationError

from packages import tool_manifest as manifest
from agent_service.agents.budget import BudgetExceeded
from agent_service.tools import validators
from agent_service.tools.registry import Registry

log = logging.getLogger(__name__)


def resolve(module, name, prefix):
    if (not isinstance(module, str) or not module.startswith(prefix)
            or not re.fullmatch(r"[a-zA-Z_]\w*(?:\.[a-zA-Z_]\w*)+", module)
            or not isinstance(name, str) or not re.fullmatch(r"[a-zA-Z_]\w*", name)
            or name.startswith("__")):
        raise ValueError(f"implementation must be under {prefix}")
    value = getattr(import_module(module), name)
    if not callable(value):
        raise ValueError(f"{module}:{name} is not callable")
    return value


@lru_cache(maxsize=8)
def load_registry(path):
    cfg = manifest.read_manifest(path)
    tools, skills, servers = {}, {}, {}
    names = set()
    for group, target, validate in (
        ("tools", tools, validators.native),
        ("skills", skills, partial(validators.skill, root=path.parent)),
        ("mcp", servers, validators.mcp),
    ):
        for i, spec in enumerate(cfg[group]):
            label = spec.get("name", i) if isinstance(spec, dict) else i
            try:
                result = validate(spec)
                name = spec["name"]
                if name in names:
                    raise ValueError("duplicate registration name")
                names.add(name)
                if group == "skills":
                    target[name] = (spec, result)
                    continue
                impl = spec["implementation"]
                validators.fields(impl, ("module", "function"))
                root = "agent_service.tools.tool." if group == "tools" else "agent_service.tools.mcp."
                binding = resolve(impl["module"], impl["function"], root)
                guard = None
                if group == "mcp":
                    for tool in spec["tools"]:
                        full = f"mcp__{name}__{tool['name']}"
                        if full in names:
                            raise ValueError(f"duplicate registration: {full}")
                        names.add(full)
                elif "availability" in spec:
                    guard = resolve(*spec["availability"].split(":", 1), root)
                target[name] = (spec, binding, guard)
            except (ValueError, TypeError, KeyError, AttributeError, ImportError, SchemaError) as exc:
                raise manifest.RegistryError(f"{path}: {group}[{label}]: {exc}") from None
    return Registry(tools, skills, servers)


async def invoke_handler(ctx, spec, handler, /, **args):
    """Default contract for new async Python handlers; legacy adapters audit themselves."""
    if spec["name"] not in ctx.allowed_tools or "read" not in ctx.allowed_permissions:
        code = "TOOL_NOT_ALLOWED"
    else:
        try:
            ctx.budget.take_tool()
            Draft202012Validator(spec["input_schema"]).validate(args)
            async with asyncio.timeout(min(ctx.budget.remaining(), validators.timeout_seconds(ctx, spec["execution"]))):
                return await handler(ctx, **args)
        except BudgetExceeded as exc:
            code = str(exc)
        except ValidationError:
            code = "INVALID_ARGUMENTS"
        except TimeoutError:
            code = "TOOL_TIMEOUT"
        except Exception as exc:
            log.warning("Tool %s failed (%s)", spec["name"], type(exc).__name__)
            code = "TOOL_ERROR"
    return ToolChunk(content=[TextBlock(text=code)], state=ToolResultState.ERROR)


class ToolLoader:
    def __init__(self, config_path=None):
        self.config_path = Path(config_path or manifest.REGISTRY)

    def load(self):
        return load_registry(self.config_path)

    def operations(self):
        return {spec["name"]: manifest.operation(spec)
                for spec, *_ in self.load().get_llm_tools()
                if manifest.enabled(spec) and "operation" in spec}

    def skills(self):
        return [(name, str(folder)) for name, (spec, folder) in self.load().skills.items()
                if manifest.enabled(spec)]

    def python_tools(self, ctx):
        for spec, binding, available in self.load().get_llm_tools():
            if not manifest.enabled(spec) or (available and not available(ctx)):
                continue
            name = spec["name"]
            if "operation" in spec:
                if name in ctx.operations:
                    tool = binding(ctx, ctx.operations[name])
                    if tool is not None:
                        yield tool
                continue
            if "read" not in ctx.allowed_permissions:
                continue
            function = (partial(binding, ctx, spec) if spec.get("binding") == "native"
                        else partial(invoke_handler, ctx, spec, binding))
            yield FunctionTool(
                function, name=name, description=manifest.description(spec),
                input_schema=spec["input_schema"], is_read_only=spec.get("read_only", True),
                permission=PermissionDecision(behavior=PermissionBehavior.ALLOW,
                                              message="deployed Run-bound tool"),
            )

    async def mcp_tools(self, ctx):
        if "read" not in ctx.allowed_permissions:
            return []
        result = []
        for spec, discover, _ in self.load().servers.values():
            if not manifest.enabled(spec) or not spec["exposure"]["llm"]:
                continue
            tools = {f"mcp__{spec['name']}__{tool['name']}": tool for tool in spec["tools"] if tool.get("enabled", True)}
            if not tools:
                continue
            found = []
            try:
                async with asyncio.timeout(min(spec["discovery_timeout_seconds"], ctx.budget.remaining())):
                    for tool in await discover(ctx, spec, tools):
                        if tool.name in tools and tool.is_read_only:
                            Draft202012Validator.check_schema(tool.input_schema)
                            found.append(tool)
                if len({tool.name for tool in found}) != len(found):
                    raise ValueError("duplicate MCP discovery result")
                result.extend(found)
            except Exception as exc:
                log.warning("MCP %s unavailable (%s); retaining other tools", spec["name"], type(exc).__name__)
        return result

    async def toolkit(self, ctx):
        local = list(self.python_tools(ctx))
        operations = [tool for tool in local if tool.name in ctx.operations]
        native = [tool for tool in local if tool.name not in ctx.operations]
        external = await self.mcp_tools(ctx)
        ctx.allowed_tools.extend(tool.name for tool in [*external, *native] if tool.name not in ctx.allowed_tools)
        research = {f"mcp__{spec['name']}__{tool['name']}"
                    for spec, *_ in self.load().servers.values() if spec.get("public_research", False)
                    for tool in spec["tools"]}
        ctx.mcp_tool_names = frozenset(tool.name for tool in external if tool.name in research)
        return Toolkit(tools=[*operations, *external, *native],
                       skills_or_loaders=[LocalSkillLoader(p) for p in ctx.skill_paths])
