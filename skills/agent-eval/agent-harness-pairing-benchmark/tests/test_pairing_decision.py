"""Offline tests for pairing_decision.py (standard library only).

Run from the skill directory:  PYTHONDONTWRITEBYTECODE=1 python3 tests/test_pairing_decision.py
"""
import contextlib
import copy
import importlib.util
import io
import json
import os
import random
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import fixture_builder as fb  # noqa: E402

spec = importlib.util.spec_from_file_location("pairing_decision", os.path.join(HERE, "..", "scripts", "pairing_decision.py"))
pd = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pd)


def to_bytes(manifest, rows):
    mb = json.dumps(manifest, sort_keys=True).encode()
    rb = ("\n".join(json.dumps(r, sort_keys=True) for r in rows) + "\n").encode()
    return mb, rb


def run_score(manifest, rows):
    return pd.score(*to_bytes(manifest, rows))


def codes(report):
    return {b["code"] for b in report["blockers"]}


class Stats(unittest.TestCase):
    def test_signflip_matches_worked_example(self):
        x, y = [3, 3, 2, 3, 0, 3, 1, 3], [3, 2, 2, 1, 0, 2, 1, 2]
        diffs = [(a - b) / 3 for a, b in zip(x, y)]
        self.assertAlmostEqual(sum(diffs) / 8, 5 / 24)
        res = pd.signflip_p(diffs, random.Random(1), 18, 1000)
        self.assertEqual(res["nonzero"], 4)
        self.assertAlmostEqual(res["p"], 0.125)
        self.assertAlmostEqual(res["min_attainable_p"], 0.125)
        self.assertEqual(res["method"], "exact")

    def test_signflip_no_difference_and_monte_carlo(self):
        self.assertEqual(pd.signflip_p([0.0, 0.0], random.Random(1), 18, 100)["p"], 1.0)
        res = pd.signflip_p([0.1 * (i % 3 + 1) for i in range(30)], random.Random(1), 18, 2000)
        self.assertTrue(res["method"].startswith("monte_carlo"))
        self.assertLess(res["p"], 0.01)
        self.assertGreater(res["p"], 0.0)

    def test_holm_example_and_monotone(self):
        adj = pd.holm([("a", 0.125), ("b", 0.012), ("c", 0.03)])
        self.assertAlmostEqual(adj["b"], 0.036)
        self.assertAlmostEqual(adj["c"], 0.06)
        self.assertAlmostEqual(adj["a"], 0.125)
        adj = pd.holm([("a", 0.01), ("b", 0.011)])
        self.assertAlmostEqual(adj["a"], 0.02)
        self.assertAlmostEqual(adj["b"], 0.02)  # monotone: not 0.011
        self.assertLessEqual(max(pd.holm([("a", 0.9), ("b", 0.8)]).values()), 1.0)

    def test_quantile_and_bootstrap_are_deterministic(self):
        self.assertEqual(pd.quantile([0.0, 1.0], 0.5), 0.5)
        cells = [{"t1": [1, 1, 0], "t2": [0, 0, 0]}, {"t1": [0, 0, 0], "t2": [0, 0, 0]}]
        a = pd.bootstrap_stat(cells, lambda r: sum(x - y for x, y in zip(r[0], r[1])) / len(r[0]), ["t1", "t2"], random.Random(5), 200, 0.05)
        b = pd.bootstrap_stat(cells, lambda r: sum(x - y for x, y in zip(r[0], r[1])) / len(r[0]), ["t1", "t2"], random.Random(5), 200, 0.05)
        self.assertEqual(a, b)
        self.assertLessEqual(a["lo"], a["hi"])


class Fixture(unittest.TestCase):
    def setUp(self):
        self.m = fb.manifest()
        self.rows = fb.runs()

    def test_example_scores_and_decides(self):
        rep = run_score(self.m, self.rows)
        self.assertEqual(rep["status"], "scored", rep["blockers"])
        self.assertEqual(rep["unit_of_analysis"], "task")
        self.assertEqual(rep["tasks_analysed"], 16)
        self.assertEqual([e["task"] for e in rep["excluded_tasks"]], ["t17"])
        dec = {d["model"]: d for d in rep["decision_record"]["decisions"]}
        self.assertEqual(dec["frontier-x"]["status"], "decided")
        self.assertEqual(dec["frontier-x"]["recommendation"], "bash_loop")
        self.assertEqual(dec["small-y"]["status"], "decided_on_cost")
        self.assertIn(dec["small-y"]["recommendation"], ("first_party", "third_party"))
        inter = rep["interactions"][0]
        self.assertEqual(inter["verdict"], "ranking_depends_on_model")
        self.assertTrue(inter["sign_reversal"])
        self.assertEqual(rep["decision_record"]["retest_triggers"], self.m["retest_triggers"])

    def test_ablation_variant_never_recommended(self):
        rep = run_score(self.m, self.rows)
        for d in rep["decision_record"]["decisions"]:
            self.assertNotEqual(d["recommendation"], "bash_loop_short_timeout")

    def test_cheating_passes_are_rescored_as_failures(self):
        rep = run_score(self.m, self.rows)
        arm = [a for a in rep["arms"] if (a["harness"], a["model"]) == ("bash_loop", "frontier-x")][0]
        self.assertEqual(arm["cheat_rescored"], 2)
        raw = sum(1 for r in self.rows if (r["harness"], r["model"]) == ("bash_loop", "frontier-x") and r["task"] != "t17" and r["outcome"] == "pass")
        self.assertEqual(arm["valid_passes"], raw - 2)

    def test_defect_task_rows_do_not_block_and_are_dropped_everywhere(self):
        rep = run_score(self.m, self.rows)
        self.assertEqual(rep["status"], "scored")
        self.assertTrue(all(e["applied_to_every_arm"] for e in rep["excluded_tasks"]))
        self.assertEqual(sum(a["runs"] for a in rep["arms"]), sum(1 for r in self.rows if r["task"] != "t17"))

    def test_infra_errors_excluded_from_pass_rate_and_cost_reported_separately(self):
        rep = run_score(self.m, self.rows)
        arm = [a for a in rep["arms"] if (a["harness"], a["model"]) == ("third_party", "small-y")][0]
        self.assertEqual(arm["infra_errors"], 3)
        self.assertEqual(arm["completed_runs"], arm["runs"] - 3)
        self.assertGreater(arm["infra_spend_excluded"], 0)

    def test_deterministic_and_digest_bound(self):
        a = run_score(self.m, self.rows)
        b = run_score(self.m, self.rows)
        self.assertEqual(a, b)
        rows2 = copy.deepcopy(self.rows)
        for r in rows2:
            if r["harness"] == "third_party" and r["task"] == "t01" and r["round"] == 1:
                r["output_tokens"] += 1
        c = run_score(self.m, rows2)
        self.assertNotEqual(a["runs_sha256"], c["runs_sha256"])
        self.assertNotEqual(a["decision_record"]["record_sha256"], c["decision_record"]["record_sha256"])

    def test_committed_fixture_matches_builder(self):
        with tempfile.TemporaryDirectory() as d:
            fb.write(d)
            for name in ("matrix.json", "runs.jsonl"):
                with open(os.path.join(d, name), "rb") as x, open(os.path.join(HERE, "fixtures", "example", name), "rb") as y:
                    self.assertEqual(x.read(), y.read(), name)

    def test_markdown_renders_all_sections(self):
        text = pd.render_md(run_score(self.m, self.rows))
        for token in ("## Arms", "## Comparisons", "## Model interactions", "## Decision record", "Retest when"):
            self.assertIn(token, text)


class Blocking(unittest.TestCase):
    def setUp(self):
        self.m = fb.manifest()
        self.rows = fb.runs()

    def assert_blocked(self, code, manifest=None, rows=None):
        rep = run_score(manifest or self.m, rows if rows is not None else self.rows)
        self.assertEqual(rep["status"], "blocked")
        self.assertIsNone(rep["decision_record"])
        self.assertIn(code, codes(rep))
        return rep

    def test_missing_run(self):
        rows = [r for r in self.rows if not (r["harness"] == "first_party" and r["task"] == "t04" and r["round"] == 3 and r["model"] == "small-y")]
        self.assert_blocked("missing_run", rows=rows)

    def test_duplicate_run(self):
        self.assert_blocked("duplicate_run", rows=self.rows + [copy.deepcopy(self.rows[0])])

    def test_unknown_identifier(self):
        rows = copy.deepcopy(self.rows)
        rows[0]["task"] = "t99"
        self.assert_blocked("unknown_identifier", rows=rows)

    def test_unhashable_identifier_is_invalid_not_a_crash(self):
        rows = copy.deepcopy(self.rows)
        rows[0]["harness"] = ["first_party"]
        self.assert_blocked("invalid_row", rows=rows)

    def test_config_digest_mismatch(self):
        rows = copy.deepcopy(self.rows)
        for r in rows:
            if r["harness"] == "third_party":
                r["harness_config_sha256"] = "0" * 64
        self.assert_blocked("config_mismatch", rows=rows)

    def test_pass_without_audit_blocks(self):
        rows = copy.deepcopy(self.rows)
        for r in rows:
            if r["outcome"] == "pass" and r["task"] == "t01" and r["harness"] == "first_party" and r["model"] == "small-y":
                r["audit"] = "not_audited"
        rep = self.assert_blocked("unaudited_pass", rows=rows)
        self.assertNotIn("missing_run", codes(rep))

    def test_untrusted_audit_controls_block(self):
        m = copy.deepcopy(self.m)
        m["audit_controls"]["positive_control_caught"] = False
        self.assert_blocked("audit_untrusted", manifest=m)

    def test_ablation_changing_two_factors_blocks(self):
        m = copy.deepcopy(self.m)
        for h in m["harnesses"]:
            if h["id"] == "bash_loop_short_timeout":
                h["factors"]["prompt"] = "f" * 64
        self.assert_blocked("ablation_not_single_variable", manifest=m)

    def test_infra_rate_and_incomplete_cell(self):
        rows = copy.deepcopy(self.rows)
        for r in rows:
            if r["harness"] == "bash_loop" and r["model"] == "small-y" and r["task"] in ("t01", "t02", "t03", "t04"):
                r["outcome"], r["audit"] = "infra_error", None
        rep = self.assert_blocked("incomplete_cell", rows=rows)
        self.assertIn("infra_rate_exceeded", codes(rep))

    def test_missing_price_and_retest_triggers_and_no_comparisons(self):
        m = copy.deepcopy(self.m)
        del m["price_table"]["per_million_tokens"]["small-y"]
        self.assert_blocked("price_table", manifest=m)
        m = copy.deepcopy(self.m)
        m["retest_triggers"] = []
        self.assert_blocked("manifest_field", manifest=m)
        m = copy.deepcopy(self.m)
        m["comparisons"] = []
        self.assert_blocked("comparison_invalid", manifest=m)

    def test_equivalence_needs_margin(self):
        m = copy.deepcopy(self.m)
        for c in m["comparisons"]:
            if c["kind"] == "equivalence":
                del c["margin"]
        self.assert_blocked("comparison_invalid", manifest=m)

    def test_bad_numbers_and_types(self):
        for field, value in (("output_tokens", -1), ("duration_s", True), ("input_tokens", "9"), ("token_source", "cli")):
            rows = copy.deepcopy(self.rows)
            rows[5][field] = value
            self.assert_blocked("invalid_row", rows=rows)
        rows = copy.deepcopy(self.rows)
        rows[5]["wait_s"] = rows[5]["duration_s"] + 1
        self.assert_blocked("invalid_row", rows=rows)
        rows = copy.deepcopy(self.rows)
        rows[5]["round"] = 4
        self.assert_blocked("invalid_row", rows=rows)

    def test_manifest_numeric_bounds(self):
        for key, value in (("alpha", 0.9), ("rounds", 0), ("seed", True), ("max_infra_rate", "x"), ("min_completed_rounds", 9), ("max_exact_flips", 99)):
            m = copy.deepcopy(self.m)
            m[key] = value
            self.assert_blocked("manifest_field", manifest=m)

    def test_harness_reported_tokens_make_cost_a_lower_bound_and_block_cost_tiebreak(self):
        rows = copy.deepcopy(self.rows)
        for r in rows:
            if r["harness"] == "third_party":
                r["token_source"] = "harness"
        rep = run_score(self.m, rows)
        self.assertEqual(rep["status"], "scored")
        self.assertFalse(rep["cost_comparable_across_arms"])
        arm = [a for a in rep["arms"] if (a["harness"], a["model"]) == ("third_party", "small-y")][0]
        self.assertEqual(arm["metering"], "lower_bound")
        dec = {d["model"]: d for d in rep["decision_record"]["decisions"]}
        self.assertEqual(dec["small-y"]["status"], "no_decision")
        self.assertIsNone(dec["small-y"]["recommendation"])

    def test_undeclared_pair_is_unresolved_not_decided(self):
        m = copy.deepcopy(self.m)
        m["comparisons"] = [c for c in m["comparisons"] if not (c["model"] == "frontier-x" and c["a"] == "bash_loop" and c["b"] == "third_party")]
        rep = run_score(m, self.rows)
        dec = {d["model"]: d for d in rep["decision_record"]["decisions"]}
        self.assertEqual(dec["frontier-x"]["status"], "no_decision")
        self.assertEqual(dec["frontier-x"]["unresolved"][0]["reason"], "no declared comparison")

    def test_underpowered_difference_is_labelled_not_no_difference(self):
        m = copy.deepcopy(self.m)
        rows = [r for r in self.rows]
        # Four tasks (one a declared defect): fewer than the 5 non-zero pairs needed to reach p < 0.05.
        m["tasks"] = ["t01", "t02", "t03", "t04", "t17"]
        m["task_defects"] = [{"task": "t17", "reason": "synthetic defect"}]
        rows = [r for r in rows if r["task"] in m["tasks"]]
        rep = run_score(m, rows)
        self.assertEqual(rep["status"], "scored", rep["blockers"])
        for c in rep["comparisons"]:
            if c["kind"] == "difference":
                self.assertTrue(c["underpowered"] or c["p_holm"] < 0.05)
                self.assertGreaterEqual(c["min_attainable_p"], 2.0 / 2 ** 4)
        self.assertIn("underpowered", {c["verdict"] for c in rep["comparisons"] if c["kind"] == "difference"})


class Cli(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = self._tmp.name
        fb.write(self.dir)
        self.mp = os.path.join(self.dir, "matrix.json")
        self.rp = os.path.join(self.dir, "runs.jsonl")

    def tearDown(self):
        self._tmp.cleanup()

    def cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = pd.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def test_exit_codes(self):
        code, out, _ = self.cli("score", "--manifest", self.mp, "--runs", self.rp)
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["status"], "scored")
        code, out, _ = self.cli("score", "--manifest", self.mp, "--runs", self.rp, "--check-only")
        self.assertEqual(code, 0)
        self.assertTrue(json.loads(out)["check_only"])
        self.assertNotIn("comparisons", json.loads(out))
        code, _, err = self.cli("score", "--manifest", self.mp, "--runs", os.path.join(self.dir, "absent.jsonl"))
        self.assertEqual(code, 2)
        self.assertIn("cannot read", err)

    def test_malformed_and_nonfinite_inputs_exit_2(self):
        bad = os.path.join(self.dir, "bad.jsonl")
        with open(bad, "w") as fh:
            fh.write("{not json}\n")
        self.assertEqual(self.cli("score", "--manifest", self.mp, "--runs", bad)[0], 2)
        with open(bad, "w") as fh:
            fh.write('{"harness":"first_party","output_tokens":NaN}\n')
        code, _, err = self.cli("score", "--manifest", self.mp, "--runs", bad)
        self.assertEqual(code, 2)
        self.assertIn("non-finite", err)
        with open(bad, "w") as fh:
            fh.write("[1]\n")
        self.assertEqual(self.cli("score", "--manifest", self.mp, "--runs", bad)[0], 2)
        with open(bad, "w") as fh:
            fh.write("")
        self.assertEqual(self.cli("score", "--manifest", self.mp, "--runs", bad)[0], 2)
        with open(bad, "w") as fh:
            fh.write("[]")
        self.assertEqual(self.cli("score", "--manifest", bad, "--runs", self.rp)[0], 2)

    def test_blocked_exit_3_and_no_decision_exit_1(self):
        with open(self.rp) as fh:
            rows = [json.loads(x) for x in fh]
        rows = rows[1:]
        short = os.path.join(self.dir, "short.jsonl")
        with open(short, "w") as fh:
            fh.write("\n".join(json.dumps(r) for r in rows) + "\n")
        code, out, _ = self.cli("score", "--manifest", self.mp, "--runs", short)
        self.assertEqual(code, 3)
        self.assertEqual(json.loads(out)["status"], "blocked")
        with open(self.mp) as fh:
            m = json.load(fh)
        m["comparisons"] = [c for c in m["comparisons"] if c["kind"] == "difference" and c["model"] == "small-y"]
        m2 = os.path.join(self.dir, "m2.json")
        with open(m2, "w") as fh:
            json.dump(m, fh)
        self.assertEqual(self.cli("score", "--manifest", m2, "--runs", self.rp)[0], 0)
        self.assertEqual(self.cli("score", "--manifest", m2, "--runs", self.rp, "--fail-on-no-decision")[0], 1)

    def test_out_file_is_private_and_atomic(self):
        out = os.path.join(self.dir, "report.md")
        code, stdout, _ = self.cli("score", "--manifest", self.mp, "--runs", self.rp, "--format", "md", "--out", out)
        self.assertEqual(code, 0)
        self.assertEqual(stdout, "")
        self.assertEqual(os.stat(out).st_mode & 0o777, 0o600)
        self.assertFalse(os.path.exists(out + ".tmp"))
        with open(out) as fh:
            self.assertIn("# Harness pairing report", fh.read())

    def test_unwritable_out_exits_2(self):
        code, _, err = self.cli("score", "--manifest", self.mp, "--runs", self.rp, "--out", os.path.join(self.dir, "nodir", "r.json"))
        self.assertEqual(code, 2)
        self.assertIn("I/O error", err)


if __name__ == "__main__":
    unittest.main(verbosity=1)
