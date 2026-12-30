"""Offline tests for the live-system-query-grounding reference substrate.

Run from the skill directory: python3 -m unittest discover -s tests
All data is synthetic and built in a temporary directory.
"""
import copy
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
SKILL = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(SKILL, "scripts"))
sys.path.insert(0, HERE)

import check_query_receipt as cq  # noqa: E402
import fixture  # noqa: E402
import grounded_sqlite as gs  # noqa: E402

ENV = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")


def sha(path):
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.db = fixture.build(os.path.join(self.tmp, "fixture.sqlite"))


class StaticCheck(unittest.TestCase):
    def test_accepts_select_and_with(self):
        self.assertEqual(gs.static_check("SELECT 1;")["first_keyword"], "select")
        gs.static_check("WITH t AS (SELECT 1 AS x) SELECT x FROM t")
        gs.static_check("select replace('a','a','b')")

    def test_rejects_non_select_forms(self):
        for sql in [
            "INSERT INTO t VALUES (1)", "SELECT 1; DROP TABLE t", "UPDATE t SET a=1",
            "PRAGMA writable_schema=1", "ATTACH 'x' AS y", "REPLACE INTO t VALUES (1)",
            "SELECT 1 FROM t; SELECT 2", "", "   ;  ", "EXPLAIN SELECT 1", "VACUUM",
            "WITH x AS (SELECT 1) DELETE FROM t",
        ]:
            with self.assertRaises(gs.Rejected, msg=sql):
                gs.static_check(sql)

    def test_quoted_text_and_comments_are_not_keywords(self):
        gs.static_check("SELECT 'drop table x; --' AS a")
        gs.static_check('SELECT "update" FROM t')
        gs.static_check("SELECT 1 -- ; DROP TABLE t")
        gs.static_check("SELECT /* ; delete */ 1")

    def test_hidden_second_statement_after_comment_is_rejected(self):
        with self.assertRaises(gs.Rejected):
            gs.static_check("SELECT 1 /* x */ ; /* y */ DROP TABLE t")

    def test_unterminated_quoting_fails_closed(self):
        for sql in ["SELECT 'abc", "SELECT /* abc", 'SELECT "abc', "SELECT [abc", "SELECT 'a''"]:
            with self.assertRaises(gs.Rejected, msg=sql):
                gs.static_check(sql)

    def test_non_text_input_rejected(self):
        for bad in (None, 5, b"SELECT 1"):
            with self.assertRaises(gs.Rejected):
                gs.static_check(bad)

    def test_string_literal_extraction_handles_escapes(self):
        self.assertEqual(gs.string_literals("SELECT 'it''s', \"id\", 'x' -- 'no'"), ["it's", "x"])


class BoundaryDefenseInDepth(Base):
    def test_connection_refuses_writes_even_if_static_check_is_bypassed(self):
        before = sha(self.db)
        con = gs.connect_ro(self.db)
        for sql in [
            "INSERT INTO countries VALUES ('XX','Nowhere')",
            "DELETE FROM orders",
            "DROP TABLE orders",
            "CREATE TABLE z (a)",
            "ATTACH DATABASE ':memory:' AS m",
            "PRAGMA query_only=OFF",
        ]:
            with self.assertRaises(sqlite3.Error, msg=sql):
                con.execute(sql)
        con.close()
        self.assertEqual(before, sha(self.db))

    def test_missing_database_is_not_created(self):
        missing = os.path.join(self.tmp, "absent.sqlite")
        with self.assertRaises(gs.Rejected):
            gs.run_query(missing, "SELECT 1")
        self.assertFalse(os.path.exists(missing))

    def test_runaway_query_times_out(self):
        sql = "WITH RECURSIVE r(n) AS (SELECT 1 UNION ALL SELECT n+1 FROM r) SELECT COUNT(*) FROM r"
        with self.assertRaises(gs.EngineError) as ctx:
            gs.run_query(self.db, sql, timeout_s=0.3)
        self.assertEqual(ctx.exception.failure_class, "timeout")

    def test_row_cap_marks_truncation(self):
        out = gs.run_query(self.db, "SELECT id FROM orders ORDER BY id", row_cap=5)
        self.assertEqual((out["row_count"], out["truncated"]), (5, True))
        out = gs.run_query(self.db, "SELECT id FROM orders ORDER BY id", row_cap=500)
        self.assertEqual((out["row_count"], out["truncated"]), (30, False))

    def test_digest_ignores_row_order_but_not_content(self):
        a = gs.run_query(self.db, "SELECT id FROM orders ORDER BY id")["digest"]
        b = gs.run_query(self.db, "SELECT id FROM orders ORDER BY id DESC")["digest"]
        c = gs.run_query(self.db, "SELECT id FROM orders WHERE id > 1")["digest"]
        self.assertEqual(a, b)
        self.assertNotEqual(a, c)

    def test_oversized_value_fails_instead_of_allocating(self):
        with self.assertRaises(gs.EngineError):
            gs.run_query(self.db, "SELECT zeroblob(2000000)")

    def test_failure_classes(self):
        cases = {
            "SELECT nope FROM orders": "unknown_column",
            "SELECT id FROM nope": "unknown_table",
            "SELECT FROM": "syntax",
            "SELECT id FROM orders o JOIN customers c ON 1=1 WHERE id=1": "ambiguous_column",
        }
        for sql, klass in cases.items():
            with self.assertRaises(gs.EngineError, msg=sql) as ctx:
                gs.explain(self.db, sql)
            self.assertEqual(ctx.exception.failure_class, klass, sql)

    def test_explain_compiles_without_executing(self):
        out = gs.explain(self.db, "SELECT * FROM orders WHERE customer_id = 1")
        self.assertTrue(out["ok"])
        self.assertTrue(out["plan"])


class Probes(Base):
    def test_schema_fingerprint_is_stable_and_detects_drift(self):
        a = gs.schema(self.db)
        self.assertEqual(a["schema_fingerprint"], gs.schema(self.db, counts=False)["schema_fingerprint"])
        self.assertEqual({t["table"]: t.get("row_count") for t in a["tables"]}["orders"], 30)
        drifted = os.path.join(self.tmp, "drift.sqlite")
        shutil.copy(self.db, drifted)
        con = sqlite3.connect(drifted)
        con.execute("ALTER TABLE orders RENAME COLUMN amount_cents TO amount_minor")
        con.commit()
        con.close()
        self.assertNotEqual(a["schema_fingerprint"], gs.schema(drifted)["schema_fingerprint"])

    def test_values_reveal_stored_code_aliases(self):
        rec = gs.values(self.db, "customers", "country_code")
        self.assertEqual(sorted(rec["values"]), ["DE", "FR", "GB", "US", "USA"])
        self.assertFalse(rec["truncated"])
        self.assertEqual(rec["digest"], gs.probe_digest(rec))
        self.assertNotIn("USA", gs.values(self.db, "countries", "code")["values"])

    def test_values_truncation_is_reported(self):
        rec = gs.values(self.db, "orders", "status", limit=2)
        self.assertEqual((len(rec["values"]), rec["truncated"], rec["distinct_total"]), (2, True, 4))

    def test_values_reject_unknown_identifiers_and_injection(self):
        for table, column in [("nope", "x"), ("orders", "nope"), ("orders", 'status" FROM orders; DROP TABLE orders; --')]:
            with self.assertRaises(gs.Rejected):
                gs.values(self.db, table, column)
        for limit in (0, 501, True, "5"):
            with self.assertRaises(gs.Rejected):
                gs.values(self.db, "orders", "status", limit=limit)

    def test_where_fragment_cannot_smuggle_a_second_statement(self):
        before = sha(self.db)
        with self.assertRaises(gs.Rejected):
            gs.values(self.db, "orders", "status", where="1=1; DROP TABLE orders")
        self.assertEqual(before, sha(self.db))

    def test_count_and_value_exists(self):
        self.assertEqual(gs.count(self.db, "orders", "status = 'delivered'")["count"], 12)
        self.assertTrue(gs.value_exists(self.db, "customers", "country_code", "USA"))
        self.assertFalse(gs.value_exists(self.db, "customers", "country_code", "United States"))
        self.assertTrue(gs.value_exists(self.db, "customers", "name", "x' OR '1'='1") is False)


class Receipt(Base):
    def setUp(self):
        super().setUp()
        with open(os.path.join(SKILL, "templates", "receipt.example.json"), encoding="utf-8") as fh:
            self.good = json.load(fh)

    def check(self, receipt, db=True):
        errors, warnings, info = cq.validate(receipt, self.db if db else None)
        return errors

    def has(self, errors, fragment):
        self.assertTrue(any(fragment in e for e in errors), errors)

    def test_example_passes_structurally_and_live(self):
        self.assertEqual(self.check(self.good, db=False), [])
        self.assertEqual(self.check(self.good), [])

    def test_unbound_string_literal_is_rejected(self):
        r = copy.deepcopy(self.good)
        r["attempts"][1]["query"] = r["attempts"][1]["query"].replace("'delivered'", "'Delivered'")
        self.has(self.check(r, db=False), "'Delivered'")

    def test_literal_not_in_sampled_values_is_rejected(self):
        r = copy.deepcopy(self.good)
        r["literal_bindings"][0]["literal"] = "United States"
        r["attempts"][1]["query"] = r["attempts"][1]["query"].replace("'US'", "'United States'")
        self.has(self.check(r, db=False), "not among the sampled stored values")

    def test_binding_to_column_the_query_does_not_use(self):
        r = copy.deepcopy(self.good)
        r["literal_bindings"][2]["column"] = "segment"
        r["probes"][1]["column"] = "segment"
        r["probes"][1]["digest"] = gs.probe_digest(r["probes"][1])
        r["probes"][1]["values"] = ["delivered"]
        r["probes"][1]["counts"] = [1]
        r["probes"][1]["distinct_total"] = 1
        r["probes"][1]["truncated"] = False
        r["probes"][1]["digest"] = gs.probe_digest(r["probes"][1])
        self.has(self.check(r, db=False), "does not reference orders.segment")

    def test_tampered_probe_digest(self):
        r = copy.deepcopy(self.good)
        r["probes"][0]["values"].append("ZZ")
        r["probes"][0]["counts"].append(1)
        self.has(self.check(r, db=False), "digest does not match")

    def test_budget_and_attempt_limits(self):
        r = copy.deepcopy(self.good)
        r["tool_calls"] = 13
        self.has(self.check(r, db=False), "exceeds budget")
        r = copy.deepcopy(self.good)
        r["budget"]["max_repairs"] = 0
        self.has(self.check(r, db=False), "exceed 1 + max_repairs")

    def test_rejected_attempt_needs_failure_class(self):
        r = copy.deepcopy(self.good)
        r["attempts"][0].pop("failure_class")
        self.has(self.check(r, db=False), "failure_class")

    def test_final_query_must_pass_static_check_in_code(self):
        r = copy.deepcopy(self.good)
        r["attempts"][1]["query"] += "; DROP TABLE orders"
        self.has(self.check(r, db=False), "static check")

    def test_zero_rows_and_truncation_need_explanations(self):
        r = copy.deepcopy(self.good)
        r["attempts"][1]["result"]["row_count"] = 0
        self.has(self.check(r, db=False), "empty_result_explanation")
        r = copy.deepcopy(self.good)
        r["attempts"][1]["result"]["truncated"] = True
        self.has(self.check(r, db=False), "limitations")

    def test_accepted_attempt_with_failed_gate_flag(self):
        r = copy.deepcopy(self.good)
        r["attempts"][1]["explain_ok"] = False
        self.has(self.check(r, db=False), "all true")

    def test_abstention_contract(self):
        r = copy.deepcopy(self.good)
        r["attempts"] = r["attempts"][:1]
        r["decision"] = {"status": "abstained", "missing_evidence": ["No column stores customer satisfaction; no table was found by schema inspection."]}
        self.assertEqual(self.check(r, db=False), [])
        r["decision"]["missing_evidence"] = []
        self.has(self.check(r, db=False), "missing_evidence")
        r["decision"] = {"status": "abstained", "missing_evidence": ["x"], "answer": "42"}
        self.has(self.check(r, db=False), "must not carry answer")
        r = copy.deepcopy(self.good)
        r["decision"] = {"status": "abstained", "missing_evidence": ["x"]}
        self.has(self.check(r, db=False), "marked accepted")

    def test_accepted_attempt_not_last_or_non_object_attempt_is_invalid_not_a_crash(self):
        r = copy.deepcopy(self.good)
        r["attempts"].append("not an object")
        r["budget"]["max_repairs"] = 3
        self.has(self.check(r, db=False), "last attempt")
        r = copy.deepcopy(self.good)
        r["attempts"][1]["outcome"] = "rejected"
        r["attempts"][1]["failure_class"] = "semantic"
        r["attempts"][0]["outcome"] = "accepted"
        self.assertTrue(self.check(r, db=False))

    def test_answered_without_accepted_attempt(self):
        r = copy.deepcopy(self.good)
        r["attempts"] = r["attempts"][:1]
        self.has(self.check(r, db=False), "accepted final attempt")

    def test_live_schema_drift_is_detected(self):
        drifted = os.path.join(self.tmp, "drift.sqlite")
        shutil.copy(self.db, drifted)
        con = sqlite3.connect(drifted)
        con.execute("ALTER TABLE orders RENAME COLUMN status TO state")
        con.commit()
        con.close()
        errors, _, _ = cq.validate(self.good, drifted)
        self.has(errors, "schema drift")

    def test_live_value_drift_and_result_mismatch(self):
        changed = os.path.join(self.tmp, "changed.sqlite")
        shutil.copy(self.db, changed)
        con = sqlite3.connect(changed)
        con.execute("UPDATE orders SET status = 'delivered' WHERE id = 1")
        con.execute("UPDATE orders SET amount_cents = amount_cents + 1 WHERE id = 5")
        con.commit()
        con.close()
        errors, _, _ = cq.validate(self.good, changed)
        self.has(errors, "differs from receipt")

    def test_live_literal_that_no_longer_exists(self):
        changed = os.path.join(self.tmp, "gone.sqlite")
        shutil.copy(self.db, changed)
        con = sqlite3.connect(changed)
        con.execute("UPDATE customers SET country_code = 'US' WHERE country_code = 'USA'")
        con.commit()
        con.close()
        errors, _, _ = cq.validate(self.good, changed)
        self.has(errors, "no longer exists")
        self.has(errors, "is stale")


class Cli(Base):
    def run_cli(self, script, *args):
        return subprocess.run([sys.executable, os.path.join(SKILL, "scripts", script), *args],
                              capture_output=True, text=True, env=ENV, timeout=60)

    def test_probe_cli_exit_codes(self):
        ok = self.run_cli("grounded_sqlite.py", self.db, "values", "orders", "status")
        self.assertEqual(ok.returncode, 0)
        self.assertEqual(json.loads(ok.stdout)["kind"], "values")
        rej = self.run_cli("grounded_sqlite.py", self.db, "run", "DROP TABLE orders")
        self.assertEqual((rej.returncode, json.loads(rej.stdout)["error"]), (2, "rejected"))
        eng = self.run_cli("grounded_sqlite.py", self.db, "explain", "SELECT nope FROM orders")
        self.assertEqual((eng.returncode, json.loads(eng.stdout)["failure_class"]), (3, "unknown_column"))

    def test_receipt_cli_exit_codes(self):
        example = os.path.join(SKILL, "templates", "receipt.example.json")
        self.assertEqual(self.run_cli("check_query_receipt.py", example, "--db", self.db).returncode, 0)
        bad = os.path.join(self.tmp, "bad.json")
        with open(example, encoding="utf-8") as fh:
            r = json.load(fh)
        r["tool_calls"] = 99
        with open(bad, "w", encoding="utf-8") as fh:
            json.dump(r, fh)
        self.assertEqual(self.run_cli("check_query_receipt.py", bad).returncode, 1)

    def test_unusable_inputs_exit_2(self):
        cases = {
            "nan.json": '{"schema_version": NaN}',
            "dup.json": '{"schema_version": 1, "schema_version": 1}',
            "list.json": "[1, 2]",
            "broken.json": "{",
        }
        for name, body in cases.items():
            path = os.path.join(self.tmp, name)
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(body)
            self.assertEqual(self.run_cli("check_query_receipt.py", path).returncode, 2, name)
        self.assertEqual(self.run_cli("check_query_receipt.py", os.path.join(self.tmp, "missing.json")).returncode, 2)

    def test_malformed_receipt_shapes_are_invalid_not_crashes(self):
        for body in [{}, {"schema_version": 1}, {"schema_version": 1, "decision": "x"},
                     {"schema_version": 1, "decision": {"status": "answered"}, "probes": 1, "attempts": {}, "literal_bindings": None}]:
            errors, _, _ = cq.validate(body)
            self.assertTrue(errors)


if __name__ == "__main__":
    unittest.main()
