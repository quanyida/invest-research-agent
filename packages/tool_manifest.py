"""Read deployment-owned tool metadata without importing Agent or tool code."""
from copy import deepcopy
from functools import lru_cache

import yaml
from yaml.constructor import ConstructorError

from packages.env import ROOT, env_bool

TOOLS_ROOT = ROOT / "services/agent-service/agent_service/tools"
REGISTRY = TOOLS_ROOT / "registry.yaml"


class RegistryError(ValueError):
    """A malformed deployment manifest."""


class UniqueKeysLoader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        self.flatten_mapping(node)
        result = {}
        for key_node, value_node in node.value:
            key = self.construct_object(key_node, deep=deep)
            if key in result:
                raise ConstructorError(None, None, f"duplicate YAML key: {key}", key_node.start_mark)
            result[key] = self.construct_object(value_node, deep=deep)
        return result


@lru_cache(maxsize=8)
def read_manifest(path):
    try:
        if path.stat().st_size > 2 * 1024 * 1024:
            raise ValueError("registry exceeds 2 MiB")
        result = yaml.load(path.read_text("utf-8-sig"), Loader=UniqueKeysLoader)
        if (not isinstance(result, dict) or type(result.get("version")) is not int
                or result["version"] != 1 or set(result) != {"version", "tools", "skills", "mcp"}
                or any(not isinstance(result[k], list) for k in ("tools", "skills", "mcp"))):
            raise ValueError("expected version: 1 and tools/skills/mcp lists")
        return result
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        location = f":{mark.line + 1}:{mark.column + 1}" if mark else ""
        raise RegistryError(f"{path}{location}: invalid YAML") from None
    except (OSError, ValueError, TypeError) as exc:
        raise RegistryError(f"{path}: {exc}") from None


def enabled(spec):
    return spec["enabled"] and (not spec.get("enabled_env") or env_bool(spec["enabled_env"], False))


def operation(spec):
    return deepcopy(dict(spec["operation"], name=spec["name"], description=description(spec),
                         parameters=spec["input_schema"], execution=spec["execution"]))


def description(spec):
    parts = [spec["description"]]
    for key, label in (("use_cases", "Use for"), ("avoid_cases", "Avoid for"),
                       ("workflow", "Workflow"), ("constraints", "Constraints")):
        value = spec.get(key)
        if value:
            parts.append(label + ": " + ("; ".join(value) if isinstance(value, list) else value))
    return "\n".join(parts)
