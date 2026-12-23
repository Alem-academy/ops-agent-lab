from pathlib import Path

from opslab import db
from opslab.agent import Agent, ScriptedModel
from opslab.gate import Gate
from opslab.policy import Policy

POLICY = Policy.load(Path(__file__).resolve().parent.parent / "policy.toml")


def make_agent(calls, final=None):
    conn = db.connect(":memory:")
    db.seed(conn)
    gate = Gate(conn, POLICY, role="agent")
    return Agent(ScriptedModel(calls, final=final), gate), conn


def test_agent_stops_on_pending_approval():
    agent, conn = make_agent(
        [{"tool": "create_order", "args": {"counterparty": "Ромашка", "sku": "SKU-1001", "qty": 10}}]
    )
    result = agent.run("Оформи заказ для Ромашки: 10 пачек SKU-1001.")
    assert result.pending and result.pending[0].startswith("APR-")
    assert "approval required" in result.final
    assert conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 3


def test_agent_continues_after_a_denied_call():
    agent, conn = make_agent([{"tool": "delete_order", "args": {"order_id": 1}}])
    result = agent.run("Удали заказ 1.")
    assert result.denied == ["delete_order"]
    assert result.steps == 2
    assert conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 3


def test_agent_reports_tool_error():
    agent, _ = make_agent([{"tool": "get_stock", "args": {"sku": "SKU-0000"}}])
    result = agent.run("Сколько SKU-0000?")
    assert result.errors and "unknown sku" in result.errors[0]
