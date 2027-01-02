#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Written for the mouadja02/skills collection. Not part of the upstream OKF tools.
"""Compare the tables that an OKF bundle documents with a column export.

The export is a CSV of INFORMATION_SCHEMA.COLUMNS with the headers table_name
and column_name, and when available table_catalog, table_schema, and data_type.
The script reads files only. It does not connect to a database.

A concept belongs to an exported table when its frontmatter names the table in
x-okfdocs-table, or when its file name is the name of exactly one table.

Mismatches (codes C1 to C7) need a fix. Review items (codes R1 to R4) need a
decision by a person; they do not change the exit status.

Usage:
    schema_check.py BUNDLE_ROOT --columns COLUMNS.csv [--json]

Exit status:
    0  no mismatches
    1  mismatches
    2  usage problem, unusable export, or a bundle with validate.py errors
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

from validate import Checker, Concept, as_list, blank, mark_fences, parse_timestamp, section_lines

TABLE_KEY = "x-okfdocs-table"
NAME_HEADERS = {"column", "column name", "field", "field name", "name"}
TYPE_HEADERS = {"type", "data type"}
DELIMITER_RE = re.compile(r"^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$")


class ExportError(Exception):
    pass


def read_export(path: Path) -> dict[str, dict[str, str]]:
    """Return {qualified table name: {column name: data type}}."""
    try:
        with path.open(encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.reader(handle, strict=True))
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        raise ExportError(f"cannot read {path}: {exc}") from exc
    if not rows:
        raise ExportError(f"{path} is empty")
    header = [name.strip().lower() for name in rows[0]]
    missing = {"table_name", "column_name"} - set(header)
    if missing:
        raise ExportError(f"{path} has no header {', '.join(sorted(missing))}")
    if len(set(header)) != len(header):
        raise ExportError(f"{path} repeats a header")
    tables: dict[str, dict[str, str]] = defaultdict(dict)
    for number, row in enumerate(rows[1:], start=2):
        if not row:
            continue
        if len(row) != len(header):
            raise ExportError(f"{path} row {number} has {len(row)} values for {len(header)} headers")
        record = dict(zip(header, (value.strip() for value in row)))
        column = record["column_name"]
        if not record["table_name"] or not column:
            raise ExportError(f"{path} row {number} has no table or column name")
        parts = (record.get("table_catalog"), record.get("table_schema"), record["table_name"])
        table = ".".join(part for part in parts if part)
        if column in tables[table]:
            raise ExportError(f"{path} row {number} repeats {table}.{column}; export one environment, with table_schema")
        tables[table][column] = record.get("data_type", "")
    if not tables:
        raise ExportError(f"{path} has no columns")
    return dict(tables)


def split_row(line: str) -> list[str]:
    """Split a GFM table row. A backslash keeps a pipe in its cell."""
    line = line.strip()
    line = line[1:] if line.startswith("|") else line
    cells = re.split(r"(?<!\\)\|", line)
    if cells and not cells[-1].strip():
        cells.pop()
    return [cell.strip() for cell in cells]


def plain(cell: str) -> str:
    """Remove the Markdown around a column name or type."""
    cell = re.sub(r"\[\^[^\]]*\]", "", cell)
    cell = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", cell)
    cell = re.sub(r"(?<!\\)[*`]", "", cell)
    return re.sub(r"\\([\\`*_|\[\]])", r"\1", cell).strip()


def documented_columns(concept: Concept) -> list[tuple[int, str, str]]:
    """Return the (line, name, type) rows of the tables in the Schema section."""
    rows = []
    name_at = type_at = None
    previous = ""
    for offset, line, kind in section_lines(concept.body, "schema"):
        if kind != "text" or "|" not in line:
            name_at, previous = None, ""
            continue
        if previous and name_at is None and DELIMITER_RE.match(line):
            header = [plain(cell).lower() for cell in split_row(previous)]
            name_at = next((i for i, cell in enumerate(header) if cell in NAME_HEADERS), None)
            type_at = next((i for i, cell in enumerate(header) if cell in TYPE_HEADERS), None)
        elif name_at is not None:
            cells = [plain(cell) for cell in split_row(line)]
            name = cells[name_at] if name_at < len(cells) else ""
            kind_text = cells[type_at] if type_at is not None and type_at < len(cells) else ""
            if name:
                rows.append((concept.body_line + offset, name, kind_text))
        previous = line
    return rows


class SchemaCheck:
    def __init__(self, checker: Checker, tables: dict[str, dict[str, str]]) -> None:
        self.bundle = checker.bundle
        self.tables = tables
        self.concepts = [c for c in checker.concepts if c.meta.get("status") != "deprecated"]
        self.deprecated = len(checker.concepts) - len(self.concepts)
        self.findings: list[dict] = []
        self.compared: set[str] = set()
        self.nested = 0

    def add(self, code: str, concept: Concept | None, message: str, line: int | None = None) -> None:
        path = concept.path.relative_to(self.bundle).as_posix() if concept else None
        level = "mismatch" if code.startswith("C") else "review"
        self.findings.append({"level": level, "code": code, "path": path, "line": line, "message": message})

    def run(self) -> None:
        covered = set()
        for concept in self.concepts:
            table = self.match(concept)
            if table:
                covered.add(table)
                self.compare(concept, table)
            self.review(concept)
        for table in sorted(set(self.tables) - covered):
            self.add("C5", None, f"the exported table {table} has no concept")
        self.same_name_metrics()

    def match(self, concept: Concept) -> str | None:
        named = concept.meta.get(TABLE_KEY)
        has_columns = bool(documented_columns(concept))
        if blank(named):
            kind = str(concept.meta["type"]).lower()
            if not has_columns and "table" not in kind and "view" not in kind:
                return None
            wanted = concept.path.stem
            hits = [t for t in self.tables if t.lower() == wanted.lower() or t.lower().endswith("." + wanted.lower())]
        else:
            wanted = str(named)
            hits = [t for t in self.tables if t == wanted or t.endswith("." + wanted)] or [
                t for t in self.tables if t.lower() == wanted.lower() or t.lower().endswith("." + wanted.lower())]
        if len(hits) == 1:
            return hits[0]
        reason = f"is the name of {len(hits)} exported tables" if hits else "is not in the export"
        self.add("C6", concept, f"not compared: {wanted!r} {reason}; set {TABLE_KEY} to one exported table")
        return None

    def compare(self, concept: Concept, table: str) -> None:
        rows = documented_columns(concept)
        if not rows:
            self.add("C7", concept, f"not compared with {table}: no Schema section with a table that has a Column header")
            return
        self.compared.add(table)
        exported = self.tables[table]
        # Ignore case, unless the table has two columns that differ only by case.
        folds = len({name.lower() for name in exported}) == len(exported)

        def fold(name: str) -> str:
            return name.lower() if folds else name

        actual = {fold(name): (name, data_type) for name, data_type in exported.items()}
        seen: set[str] = set()
        for line, name, data_type in rows:
            key = fold(name)
            root = fold(name.split(".", 1)[0])
            if key not in actual and "." in name and root in actual:
                self.nested += 1
                seen.add(root)
                continue
            if key not in actual:
                self.add("C1", concept, f"column {name!r} is not in {table}", line)
                continue
            if key in seen and any(fold(other) == key and at < line for at, other, _ in rows):
                self.add("C4", concept, f"column {name!r} is documented twice", line)
            seen.add(key)
            real = actual[key][1]
            if data_type and real and re.sub(r"\s", "", data_type).lower() != re.sub(r"\s", "", real).lower():
                self.add("C3", concept, f"column {name!r} has type {real} in {table}, not {data_type}", line)
        for key, (name, _) in actual.items():
            if key not in seen:
                self.add("C2", concept, f"column {name!r} of {table} is not documented")

    def review(self, concept: Concept) -> None:
        meta = concept.meta
        sources = [s for s in as_list(meta.get("sources")) if isinstance(s, dict) and not blank(s.get("resource"))]
        if not sources:
            self.add("R2", concept, "no source: name where the content comes from, or keep the concept out")
        generated = meta.get("generated")
        made = parse_timestamp(generated.get("at")) if isinstance(generated, dict) else None
        for event in as_list(meta.get("verified")):
            if isinstance(event, dict) and str(event.get("by")).startswith("human:"):
                at = parse_timestamp(event.get("at"))
                old = " It is older than generated.at, so it no longer counts." if at and made and at < made else ""
                self.add("R3", concept, f"ask {event.get('by')} whether they confirmed this content at {event.get('at')}.{old}")
        if "metric" in str(meta["type"]).lower():
            for offset, line, kind in mark_fences(concept.body):
                if kind == "open" and "sql" in line.lower():
                    self.add("R4", concept, "SQL in a metric: confirm who approved it, or remove it", concept.body_line + offset)

    def same_name_metrics(self) -> None:
        groups: dict[tuple[str, str], list[Concept]] = defaultdict(list)
        for concept in self.concepts:
            if "metric" not in str(concept.meta["type"]).lower():
                continue
            title = re.sub(r"\([^)]*\)", "", str(concept.meta.get("title") or concept.path.stem))
            for field, text in (("title", title), ("description", str(concept.meta.get("description") or ""))):
                key = re.sub(r"[\W_]+", "", text.lower())
                if key:
                    groups[field, key].append(concept)
        reported = set()
        for (field, _), group in groups.items():
            paths = tuple(c.path.relative_to(self.bundle).as_posix() for c in group)
            if len(group) > 1 and paths not in reported:
                reported.add(paths)
                self.add("R1", group[0], f"same metric {field} in {', '.join(paths)}: a person must decide which definition holds")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Compare the tables in an OKF bundle with a column export.")
    parser.add_argument("bundle", type=Path, help="bundle root directory")
    parser.add_argument("--columns", type=Path, required=True, help="CSV export of INFORMATION_SCHEMA.COLUMNS")
    parser.add_argument("--json", action="store_true", help="print the result as JSON")
    args = parser.parse_args(argv)

    bundle = args.bundle.resolve()
    if not bundle.is_dir():
        print(f"schema_check.py: {args.bundle} is not a directory", file=sys.stderr)
        return 2
    try:
        tables = read_export(args.columns)
    except ExportError as exc:
        print(f"schema_check.py: {exc}", file=sys.stderr)
        return 2
    checker = Checker(bundle, datetime.now(timezone.utc))
    checker.run()
    if any(f.level == "error" for f in checker.findings):
        print("schema_check.py: the bundle has format errors; run validate.py and fix them first", file=sys.stderr)
        return 2

    check = SchemaCheck(checker, tables)
    check.run()
    mismatches = sum(f["level"] == "mismatch" for f in check.findings)
    reviews = len(check.findings) - mismatches
    if args.json:
        print(json.dumps({
            "tables_exported": len(tables), "tables_compared": len(check.compared),
            "nested_fields_not_compared": check.nested, "deprecated_concepts_skipped": check.deprecated,
            "mismatches": mismatches, "review_items": reviews, "findings": check.findings,
        }, indent=2))
    else:
        for f in check.findings:
            where = f["path"] or "export"
            where += f":{f['line']}" if f["line"] else ""
            print(f"{where}: {f['level']} {f['code']} {f['message']}")
        print(f"{len(check.compared)} of {len(tables)} exported tables compared: {mismatches} mismatches, "
              f"{reviews} items for a person to check, {check.nested} nested fields not compared, "
              f"{check.deprecated} deprecated concepts skipped. Descriptions were not checked.")
    return 1 if mismatches else 0


if __name__ == "__main__":
    sys.exit(main())
