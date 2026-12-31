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
from agent_service.tools.mcp.client import create_http_client
from agent_service.tools.mcp.middleware import MCPGovernance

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
                if group == "mcp":
                    for tool in spec["tools"]:
                        full = f"mcp__{name}__{tool['name']}"
                        if full in names:
                            raise ValueError(f"duplicate registration: {full}")
                        names.add(full)
                    target[name] = spec
                    continue
                impl = spec["implementation"]
                validators.fields(impl, ("module", "function"))
                root = "agent_service.tools.tool."
                binding = resolve(impl["module"], impl["function"], root)
                guard = resolve(*spec["availability"].split(":", 1), root) if "availability" in spec else None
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

    def skills(self, *, dynamic=None):
        from agent_service.tools.akshare.catalog import GROUP_SKILLS

        legacy = {"financial-data-workflow", "research-document-workflow"}
        official = set(GROUP_SKILLS.values())
        platform = manifest.env_bool("INVESTMENT_DATA_MCP_ENABLED", False)
        if dynamic is None:
            dynamic = platform and manifest.env_bool("INVESTMENT_DATA_DYNAMIC_TOOLS_ENABLED", False)
        return [(name, str(folder)) for name, (spec, folder) in self.load().skills.items()
                if manifest.enabled(spec)
                and (name not in official or (platform and dynamic))
                and (name not in legacy or not dynamic)]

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

    async def mcp_clients(self, ctx):
        if "read" not in ctx.allowed_permissions or getattr(ctx, "budget", None) is None:
            return []
        clients = []
        for spec in self.load().servers.values():
            enabled_env = spec.get("enabled_env")
            if (not spec["enabled"] or (enabled_env and not manifest.env_bool(enabled_env, spec.get("enabled_env_default", True)))
                    or not spec["exposure"]["llm"]):
                continue
            exposed = {f"mcp__{spec['name']}__{tool['name']}": tool
                       for tool in spec["tools"] if tool.get("enabled", True)}
            if not exposed:
                continue
            try:
                discovery_timeout = min(spec["discovery_timeout_seconds"], ctx.budget.remaining())
                if discovery_timeout <= 0:
                    continue
                execution_timeout = validators.timeout_seconds(ctx, spec["execution"])
                client = create_http_client(spec, exposed, timeout=max(discovery_timeout, execution_timeout),
                                            governance=MCPGovernance(ctx))
                if client is None:
                    continue
                async with asyncio.timeout(discovery_timeout):
                    tools = await client.list_tools()
                if not tools:
                    continue
            except Exception as exc:
                log.warning("MCP %s unavailable (%s); retaining other tools", spec["name"], type(exc).__name__)
                continue
            clients.append(client)
            for tool in tools:
                ctx.mcp_policies[tool.name] = {
                    "server": spec["name"], "execution": spec["execution"],
                    "result_policy": spec.get("result_policy"),
                    "tool": exposed[tool.name]["name"],
                    "public_research": spec.get("public_research", False),
                }
        return clients

    async def toolkit(self, ctx):
        ctx.mcp_policies = {}
        local = list(self.python_tools(ctx))
        clients = await self.mcp_clients(ctx)
        tool_groups = []
        discovery = None
        if manifest.env_bool("INVESTMENT_DATA_DYNAMIC_TOOLS_ENABLED", False):
            from agent_service.tools.akshare.toolkit import prepare_discovery

            try:
                config = await prepare_discovery(ctx, clients, MCPGovernance(ctx))
                if config:
                    discovery, clients, platform_basic, fallback = config
                    local.extend(platform_basic)
                    local.append(discovery.tool())
                    tool_groups.append(fallback)
            except (ImportError, OSError, ValueError, KeyError, TypeError) as exc:
                log.warning("Official financial discovery unavailable (%s); retaining MCP tools", type(exc).__name__)
        skill_audit = None
        toolkit_kwargs = {}
        if discovery is not None:
            from agent_service.tools.akshare.skill_reference import FinancialSkillAudit, SKILL_METADATA_TEMPLATE

            skill_audit = FinancialSkillAudit(ctx.skill_paths)
            skill_audit.allowed = discovery.definitions
            if skill_audit.paths:
                local.append(skill_audit.tool())
                toolkit_kwargs["skill_instruction_template"] = SKILL_METADATA_TEMPLATE
        elif manifest.env_bool("INVESTMENT_DATA_DYNAMIC_TOOLS_ENABLED", False):
            # If discovery is unavailable, keep the explicit compatibility
            # workflows rather than advertising a path that cannot execute.
            from agent_service.tools.akshare.catalog import GROUP_SKILLS

            official_names = set(GROUP_SKILLS.values())
            if set(getattr(ctx, "allowed_skills", ())) & official_names:
                skills = [(name, path) for name, path in self.skills(dynamic=False)
                          if name in {"financial-data-workflow", "research-document-workflow"}
                          and any(c.name == "investment_data" for c in clients)]
                ctx.allowed_skills = [name for name in ctx.allowed_skills if name not in official_names]
                ctx.skill_paths = [p for p in ctx.skill_paths if Path(p).name not in official_names]
                ctx.allowed_skills.extend(name for name, _ in skills if name not in ctx.allowed_skills)
                ctx.skill_paths.extend(path for _, path in skills if path not in ctx.skill_paths)
        ctx.allowed_tools.extend(name for name in [*ctx.mcp_policies, *(tool.name for tool in local)]
                                 if name not in ctx.allowed_tools)
        ctx.mcp_tool_names = frozenset(name for name, policy in ctx.mcp_policies.items()
                                      if policy["public_research"])
        toolkit = Toolkit(tools=local, mcps=clients, tool_groups=tool_groups,
                          skills_or_loaders=[LocalSkillLoader(p) for p in ctx.skill_paths],
                          **toolkit_kwargs)
        if discovery is not None:
            toolkit.financial_discovery = discovery
            toolkit.financial_skill_audit = skill_audit
            discovery.toolkit = toolkit
            discovery.skill_audit = skill_audit
            # No financial search, scoring, or independent tool registration
            # before the model asks for a missing capability in the Reply loop.
        return toolkit
