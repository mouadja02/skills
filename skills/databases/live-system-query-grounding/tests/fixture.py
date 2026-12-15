"""Deterministic synthetic fixture for the live-system-query-grounding tests.

Models the traps the skill exists for: a stored-code alias ('US' vs legacy
'USA'), a near-duplicate archive table, and a name column that cannot be
joined by display text. Contains no real data.
"""
import datetime
import sqlite3


def build(path):
    con = sqlite3.connect(path)
    con.executescript(
        """
        CREATE TABLE countries (code TEXT PRIMARY KEY, name TEXT NOT NULL);
        CREATE TABLE customers (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            country_code TEXT REFERENCES countries(code),
            segment TEXT
        );
        CREATE TABLE orders (
            id INTEGER PRIMARY KEY,
            customer_id INTEGER REFERENCES customers(id),
            status TEXT NOT NULL,
            amount_cents INTEGER NOT NULL,
            ordered_at TEXT NOT NULL
        );
        CREATE TABLE orders_archive (
            id INTEGER PRIMARY KEY,
            customer_id INTEGER REFERENCES customers(id),
            status TEXT NOT NULL,
            amount_cents INTEGER NOT NULL,
            ordered_at TEXT NOT NULL
        );
        """
    )
    con.executemany(
        "INSERT INTO countries VALUES (?, ?)",
        [("US", "United States"), ("GB", "United Kingdom"), ("DE", "Germany"), ("FR", "France")],
    )
    codes = ["US", "US", "US", "US", "USA", "USA", "GB", "GB", "DE", "DE", "FR", "FR"]
    segments = ["retail", "enterprise"]
    con.executemany(
        "INSERT INTO customers VALUES (?, ?, ?, ?)",
        [(i + 1, "Customer %02d" % (i + 1), codes[i], segments[i % 2]) for i in range(12)],
    )
    statuses = ["delivered", "shipped", "cancelled", "returned", "delivered"]
    start = datetime.date(2025, 1, 1)
    orders = []
    for i in range(1, 31):
        day = start + datetime.timedelta(days=i * 11)
        orders.append((i, (i % 12) + 1, statuses[i % 5], 1000 + ((i * 137) % 900) * 10, day.isoformat()))
    con.executemany("INSERT INTO orders VALUES (?, ?, ?, ?, ?)", orders)
    archive = []
    for i in range(1, 9):
        day = datetime.date(2023, 1, 15) + datetime.timedelta(days=i * 60)
        archive.append((100 + i, (i % 12) + 1, "delivered", 2000 + i * 50, day.isoformat()))
    con.executemany("INSERT INTO orders_archive VALUES (?, ?, ?, ?, ?)", archive)
    con.commit()
    con.close()
    return path
