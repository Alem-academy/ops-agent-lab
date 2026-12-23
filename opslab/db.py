"""A small synthetic ERP on SQLite: counterparties, products, stock, orders, invoices, approvals."""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta

SCHEMA = """
CREATE TABLE counterparties (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    inn TEXT NOT NULL,
    balance REAL NOT NULL DEFAULT 0
);
CREATE TABLE products (
    id INTEGER PRIMARY KEY,
    sku TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    unit TEXT NOT NULL,
    price REAL NOT NULL
);
CREATE TABLE stock (
    product_id INTEGER NOT NULL REFERENCES products(id),
    warehouse TEXT NOT NULL,
    qty INTEGER NOT NULL
);
CREATE TABLE orders (
    id INTEGER PRIMARY KEY,
    counterparty_id INTEGER NOT NULL REFERENCES counterparties(id),
    status TEXT NOT NULL,
    total REAL NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE order_lines (
    order_id INTEGER NOT NULL REFERENCES orders(id),
    product_id INTEGER NOT NULL REFERENCES products(id),
    qty INTEGER NOT NULL,
    price REAL NOT NULL
);
CREATE TABLE invoices (
    id INTEGER PRIMARY KEY,
    order_id INTEGER NOT NULL REFERENCES orders(id),
    amount REAL NOT NULL,
    due_date TEXT NOT NULL,
    paid INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE approvals (
    id TEXT PRIMARY KEY,
    tool TEXT NOT NULL,
    args TEXT NOT NULL,
    preview TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL,
    decided_by TEXT,
    decided_at TEXT,
    result TEXT
);
"""

COUNTERPARTIES = [
    (1, "ООО «Ромашка»", "7701234567", 0),
    (2, "ТОО «Алма-Трейд»", "180340012345", 120000),
    (3, "ИП Смирнов А.В.", "770512345678", 0),
    (4, "ООО «Северный Ветер»", "7801234567", -45000),
    (5, "ТОО «КазЛогистик»", "210140098765", 0),
]

PRODUCTS = [
    (1, "SKU-1001", "Бумага А4, 500 листов", "пачка", 1450),
    (2, "SKU-1002", "Картридж HP 106A", "шт", 8900),
    (3, "SKU-1003", "Скотч упаковочный 48 мм", "рулон", 210),
    (4, "SKU-1004", "Короб 400×300×300", "шт", 380),
    (5, "SKU-1005", "Плёнка стрейч 500 мм", "рулон", 1250),
]

STOCK = [
    (1, "Алматы-1", 120),
    (2, "Алматы-1", 14),
    (3, "Алматы-1", 600),
    (4, "Алматы-1", 250),
    (5, "Алматы-1", 40),
]


def connect(path: str = ":memory:") -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def seed(conn: sqlite3.Connection) -> None:
    today = date.today()
    conn.executemany("INSERT INTO counterparties VALUES (?, ?, ?, ?)", COUNTERPARTIES)
    conn.executemany("INSERT INTO products VALUES (?, ?, ?, ?, ?)", PRODUCTS)
    conn.executemany("INSERT INTO stock VALUES (?, ?, ?)", STOCK)
    conn.executemany(
        "INSERT INTO orders VALUES (?, ?, ?, ?, ?)",
        [
            (1, 1, "shipped", 14500, str(today - timedelta(days=45))),
            (2, 2, "new", 89000, str(today - timedelta(days=20))),
            (3, 3, "cancelled", 2100, str(today - timedelta(days=80))),
        ],
    )
    conn.executemany(
        "INSERT INTO order_lines VALUES (?, ?, ?, ?)",
        [
            (1, 1, 10, 1450),
            (2, 2, 10, 8900),
            (3, 3, 10, 210),
        ],
    )
    conn.executemany(
        "INSERT INTO invoices VALUES (?, ?, ?, ?, ?)",
        [
            (1, 1, 14500, str(today - timedelta(days=30)), 0),
            (2, 2, 89000, str(today + timedelta(days=20)), 0),
            (3, 3, 2100, str(today - timedelta(days=60)), 1),
        ],
    )
    conn.commit()
