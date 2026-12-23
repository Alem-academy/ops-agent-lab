from pathlib import Path

from opslab.policy import Policy

POLICY = Policy.load(Path(__file__).resolve().parent.parent / "policy.toml")


def test_read_is_allowed():
    assert POLICY.decide("agent", "get_stock", {"sku": "SKU-1001"}).action == "allow"


def test_write_requires_approval():
    assert POLICY.decide("agent", "create_order", {"qty": 10}, total=14500).action == "approval"


def test_destructive_is_denied():
    assert POLICY.decide("agent", "delete_order", {"order_id": 1}).action == "deny"
    assert POLICY.decide("agent", "issue_refund", {"order_id": 1, "amount": 10}).action == "deny"


def test_limit_blocks_large_order():
    decision = POLICY.decide("agent", "create_order", {"qty": 1000}, total=1_450_000)
    assert decision.action == "deny"
    assert "limit" in decision.reason


def test_unknown_tool_and_role_are_denied():
    assert POLICY.decide("agent", "drop_database", {}).action == "deny"
    assert POLICY.decide("intern", "get_stock", {}).action == "deny"


def test_manager_can_do_anything():
    assert POLICY.decide("manager", "delete_order", {"order_id": 1}).action == "allow"
