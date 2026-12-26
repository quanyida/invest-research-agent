"""Validated declarations and exposure queries; no per-Run objects are cached."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Registry:
    tools: dict
    skills: dict
    servers: dict

    def category(self, name):
        return [spec for spec, *_ in self.tools.values() if spec["category"] == name]

    def exposed(self, audience):
        return (item for item in self.tools.values() if item[0]["exposure"][audience])

    def get_llm_tools(self):
        return self.exposed("llm")

    def get_internal_tools(self):
        return self.exposed("internal")
