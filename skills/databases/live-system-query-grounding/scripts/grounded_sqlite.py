#!/usr/bin/env python3
"""Read-only grounding probes and bounded execution for a SQLite database.

Reference substrate for the live-system-query-grounding skill. Standard library
only; makes no network calls and never opens the database for writing.

Boundary (defense in depth; the connection, not the text check, is the control):
  1. static_check(): one statement, SELECT/WITH only, no write/DDL/PRAGMA words
     outside quoted text. This is an early, readable rejection, not a security
     boundary.
  2. connect_ro(): file opened with mode=ro, PRAGMA query_only=ON, and an
     authorizer that denies every action except SELECT/READ/FUNCTION/RECURSIVE.
  3. run_query(): wall-clock timeout via progress handler, row cap, value-size
     limit.

Exit codes: 0 ok, 2 rejected by the boundary, 3 engine error, 4 output failure.
"""
import argparse
import hashlib
import json
import os
import re
import sqlite3
import sys
import time
from urllib.parse import quote

A_SELECT = getattr(sqlite3, "SQLITE_SELECT", 21)
A_READ = getattr(sqlite3, "SQLITE_READ", 20)
A_FUNCTION = getattr(sqlite3, "SQLITE_FUNCTION", 31)
A_RECURSIVE = getattr(sqlite3, "SQLITE_RECURSIVE", 33)
A_PRAGMA = getattr(sqlite3, "SQLITE_PRAGMA", 19)
OK = getattr(sqlite3, "SQLITE_OK", 0)
DENY = getattr(sqlite3, "SQLITE_DENY", 1)

QUERY_ACTIONS = frozenset({A_SELECT, A_READ, A_FUNCTION, A_RECURSIVE})
INTROSPECT_ACTIONS = QUERY_ACTIONS | {A_PRAGMA}

FORBIDDEN_WORDS = frozenset(
    {
        "insert", "update", "delete", "drop", "create", "alter", "attach",
        "detach", "pragma", "vacuum", "reindex", "truncate", "grant", "revoke",
        "begin", "commit", "rollback", "savepoint", "release",
    }
)
WORD_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_$]*")
NUMBER_RE = re.compile(r"[0-9][0-9A-Za-z_.]*")


class Rejected(Exception):
    """The request was refused by the read-only boundary or input validation."""


class EngineError(Exception):
    """The engine refused or failed the statement; carries a failure class."""

    def __init__(self, failure_class, message):
        super().__init__(message)
        self.failure_class = failure_class
        self.message = message


def tokenize(sql):
    """Return [(kind, text)] with comments dropped; fail closed on bad quoting."""
    if not isinstance(sql, str):
        raise Rejected("statement must be text")
    toks = []
    i, n = 0, len(sql)
    while i < n:
        c = sql[i]
        if c.isspace():
            i += 1
        elif sql.startswith("--", i):
            j = sql.find("\n", i)
            i = n if j < 0 else j + 1
        elif sql.startswith("/*", i):
            j = sql.find("*/", i + 2)
            if j < 0:
                raise Rejected("unterminated block comment")
            i = j + 2
        elif c in "'\"`":
            j, buf = i + 1, []
            while True:
                if j >= n:
                    raise Rejected("unterminated quoted text")
                if sql[j] == c:
                    if j + 1 < n and sql[j + 1] == c:
                        buf.append(c)
                        j += 2
                        continue
                    break
                buf.append(sql[j])
                j += 1
            toks.append(("string" if c == "'" else "ident", "".join(buf)))
            i = j + 1
        elif c == "[":
            j = sql.find("]", i + 1)
            if j < 0:
                raise Rejected("unterminated bracket identifier")
            toks.append(("ident", sql[i + 1:j]))
            i = j + 1
        else:
            m = WORD_RE.match(sql, i)
            if m:
                toks.append(("word", m.group(0)))
                i = m.end()
                continue
            m = NUMBER_RE.match(sql, i)
            if m:
                toks.append(("number", m.group(0)))
                i = m.end()
                continue
            toks.append(("punct", c))
            i += 1
    return toks


def static_check(sql):
    """Early rejection of anything that is not exactly one SELECT/WITH query."""
    toks = tokenize(sql)
    while toks and toks[-1] == ("punct", ";"):
        toks.pop()
    if not toks:
        raise Rejected("empty statement")
    if any(t == ("punct", ";") for t in toks):
        raise Rejected("multiple statements")
    first = toks[0]
    if first[0] != "word" or first[1].lower() not in ("select", "with"):
        raise Rejected("statement must start with SELECT or WITH")
    words = [t[1].lower() for t in toks if t[0] == "word"]
    for w in words:
        if w in FORBIDDEN_WORDS:
            raise Rejected("forbidden keyword outside quoted text: " + w)
    for k, w in enumerate(words[:-1]):
        if w == "replace" and words[k + 1] == "into":
            raise Rejected("forbidden keyword outside quoted text: replace into")
    return {"statements": 1, "first_keyword": first[1].lower()}


def string_literals(sql):
    """Decoded single-quoted literals, in order of appearance."""
    return [t[1] for t in tokenize(sql) if t[0] == "string"]


def referenced_names(sql):
    """Lowercased word and quoted-identifier tokens (for reference checks)."""
    return {t[1].lower() for t in tokenize(sql) if t[0] in ("word", "ident")}


def quote_ident(name):
    return '"' + name.replace('"', '""') + '"'


def connect_ro(path, introspect=False):
    if not os.path.isfile(path):
        raise Rejected("database file not found: " + str(path))
    uri = "file:" + quote(os.path.abspath(path)) + "?mode=ro"
    try:
        con = sqlite3.connect(uri, uri=True, isolation_level=None)
        con.execute("PRAGMA query_only=ON")
    except sqlite3.Error as exc:
        raise EngineError("engine_error", "cannot open read-only: " + str(exc))
    if hasattr(con, "setlimit"):
        try:
            con.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 1_000_000)
        except (sqlite3.Error, ValueError, OverflowError):
            pass
    allowed = INTROSPECT_ACTIONS if introspect else QUERY_ACTIONS
    con.set_authorizer(lambda action, a1, a2, a3, a4: OK if action in allowed else DENY)
    return con


def classify(message):
    m = message.lower()
    if "no such column" in m:
        return "unknown_column"
    if "no such table" in m:
        return "unknown_table"
    if "ambiguous column" in m:
        return "ambiguous_column"
    if "syntax error" in m or "incomplete input" in m:
        return "syntax"
    if "not authorized" in m or "readonly" in m or "read-only" in m:
        return "authority"
    if "interrupted" in m:
        return "timeout"
    return "engine_error"


def _jsonable(v):
    if isinstance(v, bytes):
        return "x:" + v.hex()
    return v


def rows_digest(rows):
    """Order-insensitive digest of result rows (ORDER BY is not part of identity)."""
    lines = sorted(
        json.dumps([_jsonable(v) for v in r], separators=(",", ":"), sort_keys=True)
        for r in rows
    )
    return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()


def _clip(v, max_cell):
    v = _jsonable(v)
    if isinstance(v, str) and len(v) > max_cell:
        return v[:max_cell] + "...[clipped]"
    return v


def run_query(path, sql, row_cap=200, timeout_s=5.0, max_cell=200):
    static_check(sql)
    con = connect_ro(path)
    deadline = time.monotonic() + timeout_s
    con.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 10000)
    started = time.monotonic()
    try:
        cur = con.execute(sql)
        cols = [d[0] for d in (cur.description or [])]
        rows = cur.fetchmany(row_cap + 1)
    except sqlite3.Error as exc:
        raise EngineError(classify(str(exc)), str(exc))
    finally:
        con.close()
    truncated = len(rows) > row_cap
    rows = rows[:row_cap]
    return {
        "kind": "run",
        "columns": cols,
        "rows": [[_clip(v, max_cell) for v in r] for r in rows],
        "row_count": len(rows),
        "truncated": truncated,
        "digest": rows_digest(rows),
        "elapsed_ms": int((time.monotonic() - started) * 1000),
    }


def explain(path, sql):
    """Compile only (EXPLAIN QUERY PLAN); never executes, never ANALYZE."""
    static_check(sql)
    con = connect_ro(path)
    try:
        plan = [r[3] for r in con.execute("EXPLAIN QUERY PLAN " + sql)]
    except sqlite3.Error as exc:
        raise EngineError(classify(str(exc)), str(exc))
    finally:
        con.close()
    return {
        "kind": "explain",
        "ok": True,
        "plan": plan,
        "full_scans": [p for p in plan if p.startswith("SCAN") and "INDEX" not in p],
    }


def schema(path, counts=True):
    con = connect_ro(path, introspect=True)
    try:
        names = [
            (r[0], r[1])
            for r in con.execute(
                "SELECT name, type FROM sqlite_master WHERE type IN ('table','view') "
                "AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
        ]
        tables = []
        for name, typ in names:
            cols = [
                [r[1], r[2], int(r[3]), int(r[5])]
                for r in con.execute("PRAGMA table_info(" + quote_ident(name) + ")")
            ]
            fks = [
                [r[3], r[2], r[4]]
                for r in con.execute("PRAGMA foreign_key_list(" + quote_ident(name) + ")")
            ]
            entry = {"table": name, "type": typ, "columns": cols, "foreign_keys": sorted(fks)}
            if counts and typ == "table":
                entry["row_count"] = con.execute(
                    "SELECT COUNT(*) FROM " + quote_ident(name)
                ).fetchone()[0]
            tables.append(entry)
    except sqlite3.Error as exc:
        raise EngineError(classify(str(exc)), str(exc))
    finally:
        con.close()
    shape = [
        {"table": t["table"], "type": t["type"], "columns": t["columns"],
         "foreign_keys": t["foreign_keys"]}
        for t in tables
    ]
    fingerprint = hashlib.sha256(
        json.dumps(shape, separators=(",", ":"), sort_keys=True).encode("utf-8")
    ).hexdigest()
    return {"kind": "schema", "schema_fingerprint": fingerprint, "tables": tables}


def _require_column(path, table, column=None):
    sch = schema(path, counts=False)
    match = [t for t in sch["tables"] if t["table"] == table]
    if not match:
        raise Rejected("unknown table: " + str(table))
    if column is not None and column not in [c[0] for c in match[0]["columns"]]:
        raise Rejected("unknown column: " + str(table) + "." + str(column))
    return sch["schema_fingerprint"]


def probe_digest(record):
    body = {k: v for k, v in record.items() if k not in ("id", "digest")}
    return hashlib.sha256(
        json.dumps(body, separators=(",", ":"), sort_keys=True).encode("utf-8")
    ).hexdigest()


def values(path, table, column, where=None, limit=60):
    """Most frequent stored values of one column (the grounding evidence)."""
    if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 500:
        raise Rejected("limit must be an integer between 1 and 500")
    fingerprint = _require_column(path, table, column)
    qt, qc = quote_ident(table), quote_ident(column)
    tail = " FROM " + qt + ((" WHERE " + where) if where else "")
    top = (
        "SELECT " + qc + " AS v, COUNT(*) AS n" + tail + " GROUP BY " + qc
        + " ORDER BY n DESC, v LIMIT " + str(limit)
    )
    distinct = "SELECT COUNT(DISTINCT " + qc + ")" + tail
    first = run_query(path, top, row_cap=limit, max_cell=10_000)
    total = run_query(path, distinct, row_cap=1)["rows"][0][0]
    vals = [r[0] for r in first["rows"]]
    record = {
        "kind": "values",
        "table": table,
        "column": column,
        "where": where,
        "limit": limit,
        "values": vals,
        "counts": [r[1] for r in first["rows"]],
        "distinct_total": total,
        "truncated": total > len(vals),
        "schema_fingerprint": fingerprint,
    }
    record["digest"] = probe_digest(record)
    return record


def count(path, table, where=None):
    _require_column(path, table)
    sql = "SELECT COUNT(*) FROM " + quote_ident(table) + ((" WHERE " + where) if where else "")
    res = run_query(path, sql, row_cap=1)
    return {"kind": "count", "table": table, "where": where, "count": res["rows"][0][0]}


def value_exists(path, table, column, literal):
    _require_column(path, table, column)
    sql = (
        "SELECT 1 FROM " + quote_ident(table) + " WHERE " + quote_ident(column)
        + " = '" + str(literal).replace("'", "''") + "' LIMIT 1"
    )
    return run_query(path, sql, row_cap=1)["row_count"] == 1


def emit(obj):
    try:
        sys.stdout.write(json.dumps(obj, indent=2, sort_keys=True) + "\n")
        sys.stdout.flush()
    except (OSError, ValueError):
        sys.exit(4)


def main(argv=None):
    p = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    p.add_argument("db")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("schema")
    s.add_argument("--no-counts", action="store_true")
    v = sub.add_parser("values")
    v.add_argument("table")
    v.add_argument("column")
    v.add_argument("--where")
    v.add_argument("--limit", type=int, default=60)
    c = sub.add_parser("count")
    c.add_argument("table")
    c.add_argument("--where")
    e = sub.add_parser("explain")
    e.add_argument("sql")
    r = sub.add_parser("run")
    r.add_argument("sql")
    r.add_argument("--row-cap", type=int, default=200)
    r.add_argument("--timeout", type=float, default=5.0)
    a = p.parse_args(argv)
    try:
        if a.cmd == "schema":
            out = schema(a.db, counts=not a.no_counts)
        elif a.cmd == "values":
            out = values(a.db, a.table, a.column, a.where, a.limit)
        elif a.cmd == "count":
            out = count(a.db, a.table, a.where)
        elif a.cmd == "explain":
            out = explain(a.db, a.sql)
        else:
            out = run_query(a.db, a.sql, a.row_cap, a.timeout)
    except Rejected as exc:
        emit({"error": "rejected", "reason": str(exc)})
        return 2
    except EngineError as exc:
        emit({"error": "engine", "failure_class": exc.failure_class, "message": exc.message})
        return 3
    emit(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
