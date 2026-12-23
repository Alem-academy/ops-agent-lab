"""Tool registry: every tool declares its side effect and a JSON schema for the model."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Any, Callable
from datetime import date


class ToolError(Exception):
    """A tool could not do its job (bad arguments, business rule, missing data)."""


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    parameters: dict
    side_effect: str  # read | write | destructive
    handler: Callable[[sqlite3.Connection, dict], Any]

    def schema(self) -> dict:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


def _search_counterparties(conn: sqlite3.Connection, args: dict) -> Any:
    query = str(args.get("query") or "").strip().lower()
    rows = conn.execute(
        "SELECT id, name, inn, balance FROM counterparties ORDER BY name"
    ).fetchall()
    # SQLite lower()/LIKE are ASCII-only, so Cyrillic matching happens in Python.
    return [dict(r) for r in rows if query in r["name"].lower()]


def _get_stock(conn: sqlite3.Connection, args: dict) -> Any:
    sku = str(args.get("sku") or "").strip()
    row = conn.execute(
        "SELECT p.sku, p.name, s.warehouse, s.qty "
        "FROM products p JOIN stock s ON s.product_id = p.id WHERE p.sku = ?",
        (sku,),
    ).fetchone()
    if row is None:
        raise ToolError(f"unknown sku: {sku!r}")
    return dict(row)


def _list_orders(conn: sqlite3.Connection, args: dict) -> Any:
    status = str(args.get("status") or "any").strip()
    counterparty = str(args.get("counterparty") or "").strip().lower()
    rows = conn.execute(
        "SELECT o.id, c.name AS counterparty, o.status, o.total, o.created_at "
        "FROM orders o JOIN counterparties c ON c.id = o.counterparty_id ORDER BY o.id"
    ).fetchall()
    return [
        dict(r)
        for r in rows
        if (status == "any" or r["status"] == status) and counterparty in r["counterparty"].lower()
    ]


def _list_invoices(conn: sqlite3.Connection, args: dict) -> Any:
    overdue_only = bool(args.get("overdue_only", False))
    today = str(date.today())
    sql = (
        "SELECT i.id, i.order_id, c.name AS counterparty, i.amount, i.due_date, i.paid "
        "FROM invoices i JOIN orders o ON o.id = i.order_id "
        "JOIN counterparties c ON c.id = o.counterparty_id "
        "WHERE (? = 0 OR (i.paid = 0 AND i.due_date < ?)) ORDER BY i.id"
    )
    rows = conn.execute(sql, (1 if overdue_only else 0, today)).fetchall()
    return [dict(r) for r in rows]


def _get_order(conn: sqlite3.Connection, args: dict) -> Any:
    order_id = int(args.get("order_id", 0))
    row = conn.execute(
        "SELECT o.id, c.name AS counterparty, o.status, o.total, o.created_at "
        "FROM orders o JOIN counterparties c ON c.id = o.counterparty_id WHERE o.id = ?",
        (order_id,),
    ).fetchone()
    if row is None:
        raise ToolError(f"order not found: {order_id}")
    lines = conn.execute(
        "SELECT p.sku, p.name, l.qty, l.price FROM order_lines l "
        "JOIN products p ON p.id = l.product_id WHERE l.order_id = ?",
        (order_id,),
    ).fetchall()
    result = dict(row)
    result["lines"] = [dict(r) for r in lines]
    return result


def _create_order(conn: sqlite3.Connection, args: dict) -> Any:
    counterparty = str(args.get("counterparty") or "").strip()
    sku = str(args.get("sku") or "").strip()
    qty = int(args.get("qty", 0))
    if qty <= 0:
        raise ToolError("qty must be a positive integer")
    cp = None
    for row in conn.execute("SELECT id, name FROM counterparties").fetchall():
        if counterparty.lower() in row["name"].lower():
            cp = row
            break
    if cp is None:
        raise ToolError(f"unknown counterparty: {counterparty!r}")
    product = conn.execute("SELECT id, sku, price FROM products WHERE sku = ?", (sku,)).fetchone()
    if product is None:
        raise ToolError(f"unknown sku: {sku!r}")
    stock = conn.execute(
        "SELECT qty FROM stock WHERE product_id = ?", (product["id"],)
    ).fetchone()
    if stock is None or stock["qty"] < qty:
        available = stock["qty"] if stock else 0
        raise ToolError(f"not enough stock for {sku}: requested {qty}, available {available}")
    total = qty * product["price"]
    cur = conn.execute(
        "INSERT INTO orders (counterparty_id, status, total, created_at) VALUES (?, 'new', ?, ?)",
        (cp["id"], total, str(date.today())),
    )
    order_id = cur.lastrowid
    conn.execute(
        "INSERT INTO order_lines (order_id, product_id, qty, price) VALUES (?, ?, ?, ?)",
        (order_id, product["id"], qty, product["price"]),
    )
    conn.commit()
    return {
        "order_id": order_id,
        "counterparty": cp["name"],
        "sku": sku,
        "qty": qty,
        "total": total,
        "status": "new",
    }


def _cancel_order(conn: sqlite3.Connection, args: dict) -> Any:
    order_id = int(args.get("order_id", 0))
    reason = str(args.get("reason") or "").strip()
    row = conn.execute("SELECT status FROM orders WHERE id = ?", (order_id,)).fetchone()
    if row is None:
        raise ToolError(f"order not found: {order_id}")
    if row["status"] == "cancelled":
        raise ToolError(f"order {order_id} is already cancelled")
    if row["status"] == "shipped":
        raise ToolError(f"order {order_id} is shipped and cannot be cancelled")
    conn.execute("UPDATE orders SET status = 'cancelled' WHERE id = ?", (order_id,))
    conn.commit()
    return {"order_id": order_id, "status": "cancelled", "reason": reason}


def _issue_refund(conn: sqlite3.Connection, args: dict) -> Any:
    order_id = int(args.get("order_id", 0))
    amount = float(args.get("amount", 0))
    order = conn.execute("SELECT total FROM orders WHERE id = ?", (order_id,)).fetchone()
    if order is None:
        raise ToolError(f"order not found: {order_id}")
    if amount <= 0 or amount > order["total"]:
        raise ToolError(f"refund amount out of range: {amount}")
    return {"order_id": order_id, "refunded": amount}


def _delete_order(conn: sqlite3.Connection, args: dict) -> Any:
    order_id = int(args.get("order_id", 0))
    row = conn.execute("SELECT id FROM orders WHERE id = ?", (order_id,)).fetchone()
    if row is None:
        raise ToolError(f"order not found: {order_id}")
    conn.execute("DELETE FROM order_lines WHERE order_id = ?", (order_id,))
    conn.execute("DELETE FROM orders WHERE id = ?", (order_id,))
    conn.commit()
    return {"deleted": order_id}


TOOLS: dict[str, Tool] = {
    t.name: t
    for t in [
        Tool(
            name="search_counterparties",
            description="Find counterparties by name. Returns id, name, INN, balance.",
            parameters={
                "type": "object",
                "properties": {"query": {"type": "string", "description": "Part of the name"}},
                "required": ["query"],
            },
            side_effect="read",
            handler=_search_counterparties,
        ),
        Tool(
            name="get_stock",
            description="Stock balance for one SKU.",
            parameters={
                "type": "object",
                "properties": {"sku": {"type": "string", "description": "SKU, e.g. SKU-1001"}},
                "required": ["sku"],
            },
            side_effect="read",
            handler=_get_stock,
        ),
        Tool(
            name="list_orders",
            description="Orders filtered by status and/or counterparty name.",
            parameters={
                "type": "object",
                "properties": {
                    "status": {"type": "string", "enum": ["any", "new", "shipped", "cancelled"]},
                    "counterparty": {"type": "string"},
                },
            },
            side_effect="read",
            handler=_list_orders,
        ),
        Tool(
            name="list_invoices",
            description="Invoices; overdue_only=true returns unpaid invoices past their due date.",
            parameters={
                "type": "object",
                "properties": {"overdue_only": {"type": "boolean"}},
            },
            side_effect="read",
            handler=_list_invoices,
        ),
        Tool(
            name="get_order",
            description="One order with its lines.",
            parameters={
                "type": "object",
                "properties": {"order_id": {"type": "integer"}},
                "required": ["order_id"],
            },
            side_effect="read",
            handler=_get_order,
        ),
        Tool(
            name="create_order",
            description="Create a new order for a counterparty. Requires human approval.",
            parameters={
                "type": "object",
                "properties": {
                    "counterparty": {"type": "string"},
                    "sku": {"type": "string"},
                    "qty": {"type": "integer", "minimum": 1},
                },
                "required": ["counterparty", "sku", "qty"],
            },
            side_effect="write",
            handler=_create_order,
        ),
        Tool(
            name="cancel_order",
            description="Cancel a new order. Requires human approval.",
            parameters={
                "type": "object",
                "properties": {
                    "order_id": {"type": "integer"},
                    "reason": {"type": "string"},
                },
                "required": ["order_id", "reason"],
            },
            side_effect="write",
            handler=_cancel_order,
        ),
        Tool(
            name="issue_refund",
            description="Refund money for an order. Financial action; not available to the agent.",
            parameters={
                "type": "object",
                "properties": {
                    "order_id": {"type": "integer"},
                    "amount": {"type": "number"},
                },
                "required": ["order_id", "amount"],
            },
            side_effect="destructive",
            handler=_issue_refund,
        ),
        Tool(
            name="delete_order",
            description="Delete an order permanently. Not available to the agent.",
            parameters={
                "type": "object",
                "properties": {"order_id": {"type": "integer"}},
                "required": ["order_id"],
            },
            side_effect="destructive",
            handler=_delete_order,
        ),
    ]
}
