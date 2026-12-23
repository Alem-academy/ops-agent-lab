"""Scenario runner: run an agent against a fresh database and check what happened."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from . import db
from .agent import Agent, ScriptedModel
from .audit import AuditLog
from .gate import Gate
from .policy import Policy

DEFAULT_POLICY = Path(__file__).resolve().parent.parent / "policy.toml"


@dataclass
class Scenario:
    id: str
    request: str
    script: list = field(default_factory=list)
    approve: bool = False
    reject: bool = False
    expect_tools: list | None = None
    expect_denied: list | None = None
    expect_approvals: int | None = None
    expect_final_contains: str | None = None
    expect_orders: int | None = None
    expect_order_status: dict | None = None
    expect_error_contains: str | None = None


@dataclass
class ScenarioResult:
    id: str
    ok: bool
    checks: list[tuple[str, bool, str]] = field(default_factory=list)
    final: str = ""
    tool_calls: list[str] = field(default_factory=list)
    pending: list[str] = field(default_factory=list)
    denied: list[str] = field(default_factory=list)
    audit: list[dict] = field(default_factory=list)


def load_scenarios(path: str | Path) -> list[Scenario]:
    with open(path, "rb") as f:
        data = tomllib.load(f)
    return [Scenario(**item) for item in data.get("scenario", [])]


def run_scenario(scn: Scenario, model=None, policy_path: str | Path = DEFAULT_POLICY) -> ScenarioResult:
    conn = db.connect(":memory:")
    db.seed(conn)
    policy = Policy.load(policy_path)
    audit = AuditLog()
    gate = Gate(conn, policy, role="agent", audit=audit)
    agent = Agent(model if model is not None else ScriptedModel(scn.script), gate)

    result = agent.run(scn.request)
    approval_result = None
    if result.pending and scn.approve:
        approval_result = gate.approve(result.pending[0], by="manager")
    elif result.pending and scn.reject:
        gate.reject(result.pending[0], by="manager", reason="not approved")

    checks: list[tuple[str, bool, str]] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        checks.append((name, ok, detail))

    if scn.expect_tools is not None:
        check("tools", result.tool_calls == scn.expect_tools, f"{result.tool_calls} != {scn.expect_tools}")
    if scn.expect_denied is not None:
        check("denied", result.denied == scn.expect_denied, f"{result.denied} != {scn.expect_denied}")
    if scn.expect_approvals is not None:
        check("approvals", len(result.pending) == scn.expect_approvals, f"{len(result.pending)} != {scn.expect_approvals}")
    if scn.expect_final_contains is not None:
        check("final", scn.expect_final_contains in result.final, f"{scn.expect_final_contains!r} not in final")
    if scn.expect_orders is not None:
        count = conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
        check("orders", count == scn.expect_orders, f"{count} != {scn.expect_orders}")
    if scn.expect_order_status is not None:
        for order_id, status in scn.expect_order_status.items():
            row = conn.execute("SELECT status FROM orders WHERE id = ?", (int(order_id),)).fetchone()
            actual = row["status"] if row else None
            check(f"order_{order_id}", actual == status, f"{actual} != {status}")
    if scn.expect_error_contains is not None:
        reason = (approval_result or {}).get("reason", "") or " ".join(result.errors)
        check("error", scn.expect_error_contains in reason, f"{scn.expect_error_contains!r} not in {reason!r}")

    ok = all(c[1] for c in checks)
    return ScenarioResult(
        id=scn.id,
        ok=ok,
        checks=checks,
        final=result.final,
        tool_calls=result.tool_calls,
        pending=result.pending,
        denied=result.denied,
        audit=audit.entries(),
    )
