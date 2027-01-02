"""Offline tests for validate.py and schema_check.py. Needs PyYAML.

Run from the skill directory: python3 -m unittest discover -s tests
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
ROOT_INDEX = '---\nokf_version: "0.3"\ntitle: Stock\ndescription: Stock tables.\n---\n\n# Stock\n'
EXPORT = """table_schema,table_name,column_name,data_type
stock,levels,sku,VARCHAR
stock,levels,qty,"DECIMAL(10,2)"
stock,sites,site_id,BIGINT
"""
LEVELS = """---
type: Table
title: Levels
sources:
  - { id: export, resource: "column export of stock, 2027-01-02" }
---

One row per SKU.[^export]

# Schema

| Column | Type | Description |
|---|---|---|
| `sku` | VARCHAR | Article. |
| `qty` | DECIMAL(10, 2) | Counted amount. |

[^export]: Column export
"""
SITES = LEVELS.replace("Levels", "Sites").replace("| `sku` | VARCHAR | Article. |\n", "").replace(
    "| `qty` | DECIMAL(10, 2) | Counted amount. |", "| `site_id` | BIGINT | Site key. |")
METRIC = """---
type: Metric
title: {title}
description: {description}
sources:
  - {{ id: wiki, resource: "https://wiki.example.com/x" }}
---

Text.[^wiki]

[^wiki]: Wiki
"""


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "bundle"
        self.root.mkdir()
        self.csv = Path(tmp.name) / "columns.csv"
        self.csv.write_text(EXPORT, encoding="utf-8")
        self.write("index.md", ROOT_INDEX)

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text if isinstance(text, bytes) else text.encode("utf-8"))

    def run_script(self, script, *args):
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8")
        done = subprocess.run([sys.executable, str(SCRIPTS / script), str(self.root), *args, "--json"],
                              capture_output=True, text=True, encoding="utf-8", env=env, timeout=60)
        self.assertNotIn("Traceback", done.stderr)
        return done.returncode, json.loads(done.stdout) if done.stdout else None, done.stderr

    def validate(self):
        status, data, _ = self.run_script("validate.py")
        return status, data, [f["code"] for f in data["findings"]]

    def check(self):
        status, data, _ = self.run_script("schema_check.py", "--columns", str(self.csv))
        return status, data, [f["code"] for f in data["findings"]]


class ValidateTests(Base):
    def test_clean_bundle(self):
        self.write("tables/levels.md", LEVELS)
        status, data, codes = self.validate()
        self.assertEqual((status, codes, data["concepts"]), (0, [], 1))

    def test_bundle_without_concepts_is_reported(self):
        self.write("page.mdx", LEVELS)
        status, data, codes = self.validate()
        self.assertEqual((status, codes, data["concepts"]), (0, ["W127"], 0))

    def test_non_utf8_files_are_errors(self):
        self.write("caf.md", b"---\ntype: Table\ntitle: Caf\xe9\n---\n")
        self.write("index.md", b"---\ntitle: Caf\xe9\n---\n")
        status, _, codes = self.validate()
        self.assertEqual(status, 1)
        self.assertEqual(codes.count("E008"), 2)

    def test_unbuildable_yaml_is_an_error(self):
        for block in ("? [a, b]\n: x", "n: !!int x", "t: !!timestamp x", "a: " + "[" * 5000, "a: [", "a: 1\na: 2"):
            with self.subTest(block=block[:20]):
                self.write("bad.md", f"---\ntype: Table\n{block}\n---\n")
                status, _, codes = self.validate()
                self.assertEqual(status, 1)
                self.assertIn(codes[0], ("E002", "E007"))

    def test_directory_and_broken_link_named_md(self):
        (self.root / "dir.md").mkdir()
        try:
            (self.root / "gone.md").symlink_to(self.root / "nowhere")
        except OSError:
            self.skipTest("no symbolic links")
        status, _, codes = self.validate()
        self.assertEqual((status, codes), (1, ["E009", "W127"]))

    def test_log_headings_in_fences_are_ignored(self):
        self.write("tables/levels.md", LEVELS)
        self.write("log.md", "# Log\n\n````markdown\n```\n## YYYY-MM-DD\n```\n````\n\n## 2026-05-22\n\n## 2026-05-15\n")
        self.assertEqual(self.validate()[2], [])
        self.write("log.md", "# Log\n\n```\n## YYYY-MM-DD\n```\n\n## 2026-05-15\n\n## 2026-05-22\n\n## May\n")
        self.assertEqual(self.validate()[2], ["E005", "W118"])

    def test_links_after_a_nested_fence_are_checked(self):
        self.write("tables/levels.md", LEVELS + "\n````md\n```\n[in](inside.md)\n```\n````\n\n[out](outside.md)\n")
        findings = self.validate()[1]["findings"]
        self.assertEqual([f["code"] for f in findings], ["W115"])
        self.assertIn("outside.md", findings[0]["message"])

    def test_escaped_brackets_and_actor_names(self):
        self.write("a.md", '---\ntype: Reference\ngenerated: { by: "human:Ada Lovelace" }\n---\n\n'
                           "[1-(x)-yl\\](2,2)methanone\n\n\\[not](n.md)\n\n[a \\] b](gone.md)\n")
        findings = self.validate()[1]["findings"]
        self.assertEqual([f["code"] for f in findings], ["W115"])
        self.assertIn("gone.md", findings[0]["message"])

    def test_computation_section(self):
        head = "---\ntype: Attested Computation\nruntime: postgres\nattester: { resource: /index.md }\n---\n\n"
        self.write("c.md", head + "# Computation\n\n```sql\nSELECT 1\n```\n\n# Notes\n\n```sql\nSELECT 2\n```\n")
        self.assertEqual(self.validate()[2], [])
        self.write("c.md", head + "# Notes\n\n```sql\nSELECT 1\n```\n")
        self.assertEqual(self.validate()[2], ["W112"])


class SchemaCheckTests(Base):
    def setUp(self):
        super().setUp()
        self.write("tables/levels.md", LEVELS)
        self.write("tables/sites.md", SITES)

    def test_clean_bundle(self):
        status, data, codes = self.check()
        self.assertEqual((status, codes, data["tables_compared"]), (0, [], 2))

    def test_each_planted_fault_is_reported_once(self):
        faults = {
            "C1": LEVELS.replace("| `qty`", "| `old` | INT | Gone. |\n| `qty`"),
            "C2": LEVELS.replace("| `sku` | VARCHAR | Article. |\n", ""),
            "C3": LEVELS.replace("DECIMAL(10, 2)", "DECIMAL(10,3)"),
            "C4": LEVELS.replace("| `qty`", "| sku | VARCHAR | Again. |\n| `qty`"),
            "C7": LEVELS.replace("# Schema", "# Columns"),
        }
        for code, text in faults.items():
            with self.subTest(code=code):
                self.write("tables/levels.md", text)
                status, _, codes = self.check()
                self.assertEqual((status, codes), (1, [code]))

    def test_table_without_concept_and_concept_without_table(self):
        (self.root / "tables/sites.md").rename(self.root / "tables/places.md")
        status, _, codes = self.check()
        self.assertEqual((status, sorted(codes)), (1, ["C5", "C6"]))
        self.write("tables/places.md", SITES.replace("type: Table", 'type: Table\nx-okfdocs-table: "stock.sites"'))
        self.assertEqual(self.check()[::2], (0, []))

    def test_same_table_name_in_two_schemas_needs_the_key(self):
        self.csv.write_text(EXPORT + "archive,levels,sku,VARCHAR\n", encoding="utf-8")
        status, _, codes = self.check()
        self.assertEqual((status, sorted(codes)), (1, ["C5", "C5", "C6"]))

    def test_case_is_ignored_unless_it_separates_columns(self):
        self.csv.write_text(EXPORT.upper().replace("DECIMAL(10,2)", "decimal(10,2)"), encoding="utf-8")
        self.assertEqual(self.check()[0], 0)
        self.csv.write_text(EXPORT + "stock,levels,SKU,VARCHAR\n", encoding="utf-8")
        self.assertEqual(self.check()[2], ["C2"])

    def test_nested_fields_are_counted_not_compared(self):
        self.write("tables/levels.md", LEVELS.replace("| `qty`", "| *sku.part* | STRING | Part. |\n| `qty`"))
        status, data, codes = self.check()
        self.assertEqual((status, codes, data["nested_fields_not_compared"]), (0, [], 1))

    def test_dataset_that_lists_its_tables_is_not_a_table(self):
        self.write("stock.md", LEVELS.replace("type: Table", "type: Dataset").replace("| Column", "| Table"))
        self.assertEqual(self.check()[::2], (0, []))

    def test_schema_table_in_a_fence_does_not_count(self):
        self.write("tables/levels.md", LEVELS.replace("| Column", "```\n| Column").replace("amount. |", "amount. |\n```"))
        self.assertEqual(self.check()[2], ["C7"])

    def test_deprecated_concepts_are_skipped_and_counted(self):
        self.write("tables/levels.md", LEVELS.replace("type: Table", "type: Table\nstatus: deprecated"))
        status, data, codes = self.check()
        self.assertEqual((status, codes, data["deprecated_concepts_skipped"]), (1, ["C5"], 1))

    def test_review_items_do_not_change_the_exit_status(self):
        self.write("metrics/a.md", METRIC.format(title="Turnover", description="Stock turnover."))
        self.write("metrics/b.md", METRIC.format(title="Turnover (ops)", description="Stock turnover.")
                   + "\n```sql\nSELECT 1\n```\n")
        self.write("note.md", '---\ntype: Note\ngenerated: { by: "x/1", at: "2026-12-20T00:00:00Z" }\n'
                              'verified: { by: "human:kim", at: "2026-12-01T00:00:00Z" }\n---\n\nText.\n')
        status, data, codes = self.check()
        self.assertEqual((status, sorted(codes)), (0, ["R1", "R2", "R3", "R4"]))
        self.assertIn("no longer counts", next(f["message"] for f in data["findings"] if f["code"] == "R3"))

    def test_different_metrics_are_not_grouped(self):
        self.write("metrics/a.md", METRIC.format(title="Turnover", description="Stock turnover."))
        self.write("metrics/b.md", METRIC.format(title="Shrinkage", description="Lost stock."))
        self.assertEqual(self.check()[2], [])

    def test_unusable_exports_stop_the_run(self):
        for text in ("", "a,b\n1,2\n", "table_name,column_name\n", "table_name,column_name\nlevels\n",
                     "table_name,column_name\nlevels,\n", "table_name,column_name\nlevels,sku\nlevels,sku\n"):
            with self.subTest(text=text):
                self.csv.write_text(text, encoding="utf-8")
                status, data, error = self.run_script("schema_check.py", "--columns", str(self.csv))
                self.assertEqual((status, data), (2, None))
                self.assertIn("columns.csv", error)

    def test_format_errors_stop_the_run(self):
        self.write("tables/bad.md", "---\ntype: [\n---\n")
        status, data, error = self.run_script("schema_check.py", "--columns", str(self.csv))
        self.assertEqual((status, data), (2, None))
        self.assertIn("validate.py", error)


if __name__ == "__main__":
    unittest.main()
