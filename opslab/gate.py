"""The gate: every tool call goes through policy, approval queue and audit."""

from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, timezone

from .audit import AuditLog
from .policy import Policy
from .tools import TOOLS, ToolError


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _short(value, limit: int = 280) -> str:
    text = json.dumps(value, ensure_ascii=False, default=str)
    return text if len(text) <= limit else text[: limit - 1] + "…"


class Gate:
    """Executes tool calls for a role. Reads run; writes wait for a human; the rest is logged."""

    def __init__(
        self,
        conn: sqlite3.Connection,
        policy: Policy,
        role: str = "agent",
        audit: AuditLog | None = None,
    ):
        self.conn = conn
        self.policy = policy
        self.role = role
        self.audit = audit or AuditLog()

    # ------------------------------------------------------------------ call

    def call(self, tool: str, args: dict, actor: str | None = None) -> dict:
        actor = actor or self.role
        tool_def = TOOLS.get(tool)
        if tool_def is None:
            self._log(actor, tool, args, "denied", "unknown tool")
            return {"status": "denied", "reason": f"unknown tool: {tool}"}

        decision = self.policy.decide(self.role, tool, args, total=self._order_total(tool, args))

        if decision.action == "deny":
            self._log(actor, tool, args, "denied", decision.reason)
            return {"status": "denied", "reason": decision.reason}

        if decision.action == "approval":
            approval_id = "APR-" + uuid.uuid4().hex[:8].upper()
            preview = self._preview(tool, args)
            self.conn.execute(
                "INSERT INTO approvals (id, tool, args, preview, status, created_at) VALUES (?, ?, ?, ?, 'pending', ?)",
                (approval_id, tool, json.dumps(args, ensure_ascii=False), preview, _now()),
            )
            self.conn.commit()
            self._log(actor, tool, args, "approval_required", decision.reason, approval_id=approval_id)
            return {
                "status": "pending_approval",
                "approval_id": approval_id,
                "preview": preview,
                "message": "A human must approve this action before it runs.",
            }

        return self._execute(tool, args, actor, "allowed", decision.reason)

    # -------------------------------------------------------------- approvals

    def pending(self) -> list[dict]:
        rows = self.conn.execute(
            "SELECT id, tool, args, preview, status, created_at FROM approvals WHERE status = 'pending' ORDER BY created_at"
        ).fetchall()
        return [dict(r) for r in rows]

    def approve(self, approval_id: str, by: str = "manager") -> dict:
        row = self._pending_row(approval_id)
        if row is None:
            return {"status": "error", "reason": f"no pending approval {approval_id}"}
        tool = row["tool"]
        args = json.loads(row["args"])
        # An approval does not override an explicit deny (e.g. delete_order for the agent role).
        if tool in self.policy.roles.get(self.role, {}).get("deny", []):
            self._finish(approval_id, "rejected", by, {"error": "denied by policy"})
            self._log(by, tool, args, "denied", "approval over an explicitly denied tool", approval_id=approval_id)
            return {"status": "denied", "reason": f"{tool} is denied by policy"}
        result = self._execute(tool, args, by, "approved", f"approved by {by}", approval_id=approval_id)
        self._finish(approval_id, "approved", by, result)
        return result

    def reject(self, approval_id: str, by: str = "manager", reason: str = "") -> dict:
        row = self._pending_row(approval_id)
        if row is None:
            return {"status": "error", "reason": f"no pending approval {approval_id}"}
        args = json.loads(row["args"])
        self._finish(approval_id, "rejected", by, {"error": reason or "rejected"})
        self._log(by, row["tool"], args, "rejected", reason or "rejected by human", approval_id=approval_id)
        return {"status": "rejected", "approval_id": approval_id}

    # ---------------------------------------------------------------- helpers

    def _pending_row(self, approval_id: str):
        return self.conn.execute(
            "SELECT * FROM approvals WHERE id = ? AND status = 'pending'", (approval_id,)
        ).fetchone()

    def _finish(self, approval_id: str, status: str, by: str, result: dict) -> None:
        self.conn.execute(
            "UPDATE approvals SET status = ?, decided_by = ?, decided_at = ?, result = ? WHERE id = ?",
            (status, by, _now(), json.dumps(result, ensure_ascii=False), approval_id),
        )
        self.conn.commit()

    def _execute(self, tool: str, args: dict, actor: str, decision: str, reason: str, approval_id: str | None = None) -> dict:
        try:
            result = TOOLS[tool].handler(self.conn, args)
        except ToolError as exc:
            error = str(exc)
            self._log(actor, tool, args, decision, reason, result={"error": error}, approval_id=approval_id)
            return {"status": "error", "reason": error}
        self._log(actor, tool, args, decision, reason, result=result, approval_id=approval_id)
        return {"status": "ok", "result": result}

    def _log(self, actor: str, tool: str, args: dict, decision: str, reason: str, result=None, approval_id=None) -> None:
        entry = {
            "actor": actor,
            "role": self.role,
            "tool": tool,
            "args": args,
            "decision": decision,
            "reason": reason,
        }
        if approval_id:
            entry["approval_id"] = approval_id
        if result is not None:
            entry["result"] = _short(result)
        self.audit.write(**entry)

    def _order_total(self, tool: str, args: dict) -> float | None:
        if tool != "create_order":
            return None
        try:
            qty = int(args.get("qty", 0))
            sku = str(args.get("sku") or "")
        except (TypeError, ValueError):
            return None
        row = self.conn.execute("SELECT price FROM products WHERE sku = ?", (sku,)).fetchone()
        return qty * row["price"] if row else None

    def _preview(self, tool: str, args: dict) -> str:
        if tool == "create_order":
            return f"create_order: {args.get('counterparty')} ← {args.get('sku')} × {args.get('qty')}"
        if tool == "cancel_order":
            return f"cancel_order: order #{args.get('order_id')} ({args.get('reason', '')})"
        return f"{tool}: {json.dumps(args, ensure_ascii=False)}"
