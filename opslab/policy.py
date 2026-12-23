"""Policy: which role may call which tool, and what needs a human approval."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Decision:
    action: str  # allow | deny | approval
    reason: str


@dataclass(frozen=True)
class Policy:
    roles: dict

    @classmethod
    def load(cls, path: str | Path) -> "Policy":
        with open(path, "rb") as f:
            data = tomllib.load(f)
        return cls(roles=data.get("roles", {}))

    def decide(self, role: str, tool: str, args: dict, total: float | None = None) -> Decision:
        cfg = self.roles.get(role)
        if cfg is None:
            return Decision("deny", f"unknown role: {role}")
        if tool in cfg.get("deny", []):
            return Decision("deny", f"{tool} is denied for role {role}")
        allowed = cfg.get("allow", [])
        if "*" not in allowed and tool not in allowed:
            return Decision("deny", f"{tool} is not allowed for role {role}")
        limit = cfg.get("limits", {}).get(tool, {}).get("max_total")
        if limit is not None and total is not None and total > limit:
            return Decision("deny", f"total {total:.0f} exceeds the {tool} limit of {limit:.0f}")
        if tool in cfg.get("approval", []):
            return Decision("approval", f"{tool} is a write action and requires human approval")
        return Decision("allow", "allowed by policy")
