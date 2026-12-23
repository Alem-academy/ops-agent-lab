from pathlib import Path

from opslab import db
from opslab.audit import AuditLog
from opslab.gate import Gate
from opslab.policy import Policy

POLICY = Policy.load(Path(__file__).resolve().parent.parent / "policy.toml")


def make_gate():
    conn = db.connect(":memory:")
    db.seed(conn)
    audit = AuditLog()
    return conn, Gate(conn, POLICY, role="agent", audit=audit), audit


def test_read_runs_and_is_audited():
    conn, gate, audit = make_gate()
    result = gate.call("get_stock", {"sku": "SKU-1001"})
    assert result["status"] == "ok"
    assert result["result"]["qty"] == 120
    assert audit.entries()[-1]["decision"] == "allowed"


def test_write_waits_for_approval_and_then_runs():
    conn, gate, audit = make_gate()
    result = gate.call("create_order", {"counterparty": "Ромашка", "sku": "SKU-1001", "qty": 10})
    assert result["status"] == "pending_approval"
    assert conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 3

    approved = gate.approve(result["approval_id"], by="manager")
    assert approved["status"] == "ok"
    assert approved["result"]["total"] == 14500
    assert conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 4
    decisions = [e["decision"] for e in audit.entries()]
    assert decisions == ["approval_required", "approved"]


def test_rejected_action_does_not_run():
    _, gate, audit = make_gate()
    result = gate.call("create_order", {"counterparty": "Ромашка", "sku": "SKU-1001", "qty": 2})
    gate.reject(result["approval_id"], by="manager", reason="no budget")
    assert audit.entries()[-1]["decision"] == "rejected"
    assert gate.approve(result["approval_id"])["status"] == "error"  # already decided


def test_denied_action_is_not_queued():
    conn, gate, audit = make_gate()
    result = gate.call("delete_order", {"order_id": 1})
    assert result["status"] == "denied"
    assert gate.pending() == []
    assert conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 3
    assert audit.entries()[-1]["decision"] == "denied"


def test_approval_does_not_override_an_explicit_deny():
    conn, gate, _ = make_gate()
    conn.execute(
        "INSERT INTO approvals (id, tool, args, preview, status, created_at) VALUES (?, ?, ?, ?, 'pending', ?)",
        ("APR-TEST", "delete_order", '{"order_id": 1}', "delete_order: 1", "2026-01-01T00:00:00+00:00"),
    )
    conn.commit()
    assert gate.approve("APR-TEST", by="manager")["status"] == "denied"
    assert conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 3


def test_tool_error_is_returned_and_audited():
    _, gate, audit = make_gate()
    result = gate.call("get_stock", {"sku": "SKU-9999"})
    assert result["status"] == "error"
    assert "unknown sku" in result["reason"]
