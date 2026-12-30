"""Offline tests for screen_sensitivity.py (standard library only).

Run from the skill directory:  PYTHONDONTWRITEBYTECODE=1 python3 tests/test_screen_sensitivity.py
"""
import contextlib
import copy
import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import fixture_builder as fb  # noqa: E402

spec = importlib.util.spec_from_file_location("screen_sensitivity", os.path.join(HERE, "..", "scripts", "screen_sensitivity.py"))
ss = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ss)


def cli(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = ss.main(list(argv))
    return code, out.getvalue(), err.getvalue()


class Case(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = self._tmp.name
        self.c = fb.campaign()
        self.rows = fb.pairs()
        self.run_cfg = fb.run_config(self.c)
        self.task = fb.task_success()

    def tearDown(self):
        self._tmp.cleanup()

    def score(self, resp=None, policy="screen_reader", extra=(), **kw):
        resp = resp if resp is not None else fb.responses(self.rows, policy=policy, **kw)
        p = fb.write_all(self.dir, self.c, self.rows, resp, self.run_cfg, self.task)
        args = ["score", "--campaign", p["campaign.json"], "--pairs", p["pairs.jsonl"],
                "--responses", p["responses.jsonl"], "--run-config", p["run.json"],
                "--task-success", p["task_success.json"], *extra]
        code, out, err = cli(*args)
        return code, (json.loads(out) if out.strip().startswith("{") else out), err

    def scope(self, report, name):
        return next(s for s in report["scopes"] if s["scope"] == name)


class Equivalence(unittest.TestCase):
    eq = {"pointer_tolerance": 0.25, "text_similarity": 0.8, "use_target_box": False}

    def act(self, kind, point=None, value=None):
        return ss.canonical(kind, point, value)

    def test_pointer_tolerance_boundary(self):
        a = self.act("click", (0.0, 0.0))
        self.assertTrue(ss.match(a, self.act("click", (0.25, 0.0)), None, self.eq))      # == tolerance
        self.assertFalse(ss.match(a, self.act("click", (0.2501, 0.0)), None, self.eq))   # just outside
        self.assertTrue(ss.match(a, self.act("click", (0.2499, 0.0)), None, self.eq))    # just inside
        self.assertFalse(ss.match(a, self.act("double_click", (0.0, 0.0)), None, self.eq))

    def test_target_box_only_when_enabled(self):
        box = [0.0, 0.0, 0.9, 0.9]
        a, b = self.act("click", (0.1, 0.1)), self.act("click", (0.8, 0.8))
        self.assertFalse(ss.match(a, b, box, self.eq))
        self.assertTrue(ss.match(a, b, box, dict(self.eq, use_target_box=True)))
        self.assertFalse(ss.match(a, self.act("click", (0.95, 0.95)), box, dict(self.eq, use_target_box=True)))

    def test_text_similarity_boundary(self):
        a = self.act("type", value="abcde")
        self.assertTrue(ss.match(a, self.act("type", value="abcdx"), None, self.eq))     # 0.8 exactly
        self.assertFalse(ss.match(a, self.act("type", value="abcxx"), None, self.eq))    # 0.6
        self.assertTrue(ss.match(self.act("type", value="  Hello   World "), self.act("type", value="hello world"), None, self.eq))
        self.assertTrue(ss.match(self.act("type", value=""), self.act("type", value="  "), None, self.eq))

    def test_key_and_scroll_canonical(self):
        self.assertTrue(ss.match(self.act("key", value="Ctrl+S"), self.act("key", value=["ctrl", "s"]), None, self.eq))
        self.assertFalse(ss.match(self.act("key", value="ctrl+s"), self.act("key", value="s+ctrl"), None, self.eq))
        self.assertTrue(ss.match(self.act("scroll", value=3), self.act("scroll", value=100), None, self.eq))
        self.assertFalse(ss.match(self.act("scroll", value=3), self.act("scroll", value=-3), None, self.eq))
        self.assertFalse(ss.match(self.act("scroll", value=1), self.act("hscroll", value=1), None, self.eq))


class Statistic(unittest.TestCase):
    def test_known_values(self):
        self.assertAlmostEqual(ss.ssi_from_sums(4.0, 0.75), 0.625)
        self.assertEqual(ss.ssi_from_sums(0.0, 0.0), None)
        self.assertAlmostEqual(ss.ssi_from_sums(2.0, 0.0), 1.0)
        self.assertAlmostEqual(ss.ssi_from_sums(2.0, 1.0), 0.0)

    def test_pooled_differs_from_mean_of_inputs(self):
        inputs = [(1.0, 1.0, 0.0), (0.5, 0.5, 0.5), (0.75, 0.25, 0.25)]
        pooled = ss.ssi_from_sums(sum(a + b for a, b, _ in inputs), sum(c for _, _, c in inputs))
        mean = sum(ss.ssi_from_sums(a + b, c) for a, b, c in inputs) / 3
        self.assertAlmostEqual(pooled, 0.625)
        self.assertAlmostEqual(mean, 0.5)

    def test_pair_stats_identical_and_disjoint(self):
        eq = Equivalence.eq
        a = [ss.canonical("click", (0.1, 0.1), None)] * 4
        b = [ss.canonical("click", (0.9, 0.9), None)] * 4
        self.assertEqual(ss.pair_stats(a, a, None, eq), (1.0, 1.0, 1.0))
        self.assertEqual(ss.pair_stats(a, b, None, eq), (1.0, 1.0, 0.0))

    def test_bootstrap_resamples_trajectories_and_is_deterministic(self):
        stats = [("t%d" % j, 1.0, 1.0, (j % 5) / 4) for j in range(20) for _ in range(2)]
        first = ss.bootstrap(stats, 300, 1, "s")
        self.assertEqual(first, ss.bootstrap(stats, 300, 1, "s"))
        self.assertNotEqual(first, ss.bootstrap(stats, 300, 2, "s"))
        self.assertNotEqual(first, ss.bootstrap(stats, 300, 1, "other-scope"))
        # the same inputs treated as independent trajectories give a falsely narrower interval
        flat = [("u%d" % i, a, b, c) for i, (_, a, b, c) in enumerate(stats)]
        ungrouped = ss.bootstrap(flat, 300, 1, "s")
        self.assertGreater(first[1] - first[0], ungrouped[1] - ungrouped[0])


class Scoring(Case):
    def test_screen_reader_is_sensitive_and_trusted(self):
        code, r, err = self.score(extra=["--fail-on-verdict"])
        self.assertEqual((code, err), (0, ""), r)
        self.assertTrue(r["trusted"])
        s = self.scope(r, "state_change:all")
        self.assertGreater(s["ci95"][0], 0.5)
        self.assertEqual(s["verdict"], "sensitive")
        self.assertEqual(self.scope(r, "null_control:all")["verdict"], "control_ok")
        self.assertEqual(self.scope(r, "cosmetic_control:all")["verdict"], "control_ok")
        names = {x["scope"] for x in r["scopes"]}
        self.assertTrue({"level=screen", "level=element", "area_bin=<2%", "area_bin=>=2%"} <= names)

    def test_replay_policy_is_insensitive_and_fails_gate(self):
        code, r, _ = self.score(policy="replay", extra=["--fail-on-verdict"])
        self.assertEqual(code, 1)
        s = self.scope(r, "state_change:all")
        self.assertEqual(s["verdict"], "insensitive")
        self.assertLess(s["ssi"], 0.2)
        self.assertEqual(r["joint_reading"]["classification"], "insensitive_sensitivity_high_success")
        self.assertIn("replay", r["joint_reading"]["note"])
        code, _, _ = self.score(policy="replay")
        self.assertEqual(code, 0)  # without the flag a verdict is reported, not enforced

    def test_oversensitive_policy_fails_cosmetic_control(self):
        code, r, _ = self.score(policy="oversensitive")
        self.assertEqual(code, 3)
        self.assertIn("control_not_trusted", r["blockers"])
        self.assertEqual(self.scope(r, "cosmetic_control:all")["verdict"], "control_failed")

    def test_task_success_is_a_separate_axis(self):
        _, r, _ = self.score()
        self.assertEqual(r["task_success"]["value"], 0.62)
        self.assertEqual(r["joint_reading"]["classification"], "sensitive_sensitivity_high_success")
        self.task = fb.task_success(0.1)
        _, r, _ = self.score()
        self.assertEqual(r["joint_reading"]["classification"], "sensitive_sensitivity_low_success")
        self.assertIn("not replay", r["joint_reading"]["note"])
        ssi_values = {s["scope"]: s["ssi"] for s in r["scopes"]}
        self.assertGreater(ssi_values["state_change:all"], 0.5)  # success never changes the sensitivity number

    def test_least_sensitive_examples_listed(self):
        _, r, _ = self.score(policy="replay")
        ex = r["least_sensitive_inputs"]
        self.assertEqual(len(ex), 3)
        self.assertTrue(all(e["pair_id"].startswith("sc-") for e in ex))
        self.assertLessEqual(ex[0]["pair_ssi"], ex[-1]["pair_ssi"])

    def test_markdown_report(self):
        code, text, _ = self.score(extra=["--format", "md"])
        self.assertEqual(code, 0)
        for needle in ("Trusted: yes", "Task success (separate axis)", "state_change:all", "Least sensitive inputs", "not whether the action is correct"):
            self.assertIn(needle, text)

    def test_all_unique_samples_leave_input_undefined(self):
        resp = fb.responses(self.rows)
        for r in resp:
            if r["pair_id"] == "sc-00":
                i = r["sample_index"] + (0.1 if r["arm"] == "original" else 0.55)
                r["action"] = {"type": "click", "point": [i / 10, 1 - i / 10], "value": None}
        code, r, _ = self.score(resp=resp)
        self.assertEqual(self.scope(r, "state_change:all")["undefined_inputs"], 1)
        self.assertNotIn("sc-00", [e["pair_id"] for e in r["least_sensitive_inputs"]])


class FailClosed(Case):
    def test_unparsed_excluded_and_rate_gated(self):
        code, r, _ = self.score(unparsed=0.05, seed=3)
        self.assertEqual(code, 0, r)
        self.assertGreater(r["parsing"]["unparsed_rate"], 0)
        code, r, _ = self.score(unparsed=0.3, seed=3)
        self.assertEqual(code, 3)
        self.assertIn("unparsed_rate_above_threshold", r["blockers"])

    def test_unparsed_samples_never_coincide(self):
        resp = fb.responses(self.rows)
        for r in resp:
            if r["pair_id"] == "sc-01":
                r["status"], r["action"] = "unparsed", None
        code, r, _ = self.score(resp=resp)
        self.assertIn("sc-01", r["counts"]["insufficient_valid_samples"])
        self.assertEqual(self.scope(r, "state_change:all")["inputs"], 11)

    def test_confounded_history_is_invalid(self):
        self.rows[0]["swapped"]["history_sha256"] = fb.sha("different history")
        resp = fb.responses(self.rows)
        code, r, _ = self.score(resp=resp)
        self.assertEqual(code, 3)
        bad = {i["pair_id"]: i["reasons"] for i in r["counts"]["invalid_pairs"]}
        self.assertIn("confounded_history", bad["sc-00"])
        self.assertEqual(self.scope(r, "state_change:all")["inputs"], 11)

    def test_edit_review_and_screen_identity_rules(self):
        self.rows[0]["edit_review"]["state_changing"] = False
        self.rows[1]["swapped"]["screenshot_sha256"] = self.rows[1]["original"]["screenshot_sha256"]
        self.rows[12]["swapped"]["screenshot_sha256"] = fb.sha("changed")   # null control whose screens differ
        self.rows[18]["edit_review"]["state_changing"] = True               # cosmetic control mis-reviewed
        code, r, _ = self.score(resp=fb.responses(self.rows))
        bad = {i["pair_id"]: i["reasons"] for i in r["counts"]["invalid_pairs"]}
        self.assertIn("edit_not_reviewed_as_state_changing", bad["sc-00"])
        self.assertIn("edit_did_not_change_screenshot", bad["sc-01"])
        self.assertIn("null_control_screens_differ", bad["nc-00"])
        self.assertIn("cosmetic_control_reviewed_as_state_changing", bad["cc-00"])
        self.assertEqual(code, 3)

    def test_missing_samples_are_incomplete(self):
        resp = [r for r in fb.responses(self.rows) if not (r["pair_id"] == "sc-02" and r["arm"] == "swapped" and r["sample_index"] == 7)]
        code, r, _ = self.score(resp=resp)
        self.assertEqual(code, 3)
        self.assertEqual(r["counts"]["incomplete_pairs"][0]["pair_id"], "sc-02")
        self.assertIn("incomplete_samples", r["blockers"])

    def test_context_mismatch_detected(self):
        resp = fb.responses(self.rows)
        resp[0]["context"]["screenshot_sha256"] = fb.sha("some other screen")
        code, r, _ = self.score(resp=resp)
        self.assertEqual(code, 3)
        self.assertIn("context_mismatch_original", r["counts"]["invalid_pairs"][0]["reasons"])

    def test_protocol_deviation(self):
        self.run_cfg["sampling"]["temperature"] = 0.7
        self.run_cfg["policy"]["version"] = "1"
        code, r, _ = self.score()
        self.assertEqual(code, 3)
        self.assertEqual(len(r["protocol_deviations"]), 2)

    def test_missing_null_control_blocks(self):
        self.rows = [p for p in self.rows if p["kind"] != "null_control"]
        code, r, _ = self.score()
        self.assertEqual(code, 3)
        self.assertIn("no_null_control", r["blockers"])

    def test_low_n_stratum_is_inconclusive(self):
        self.c["min_trajectories_per_stratum"] = 7
        _, r, _ = self.score()
        s = self.scope(r, "level=screen")
        self.assertTrue(s["low_n"])
        self.assertEqual(s["verdict"], "inconclusive")

    def test_check_only_prints_no_scores(self):
        code, r, _ = self.score(extra=["--check-only"])
        self.assertEqual(code, 0)
        self.assertNotIn("scopes", r)


class MalformedInput(Case):
    def write_and_run(self, mutate_campaign=None, resp=None, pairs_text=None, task=None):
        c = copy.deepcopy(self.c)
        if mutate_campaign:
            mutate_campaign(c)
        p = fb.write_all(self.dir, c, self.rows, resp or fb.responses(self.rows), self.run_cfg, task or self.task)
        if pairs_text is not None:
            with open(p["pairs.jsonl"], "w", encoding="utf-8") as h:
                h.write(pairs_text)
        return cli("score", "--campaign", p["campaign.json"], "--pairs", p["pairs.jsonl"],
                   "--responses", p["responses.jsonl"], "--run-config", p["run.json"])

    def test_missing_thresholds_have_no_default(self):
        code, _, err = self.write_and_run(lambda c: c["thresholds"].pop("min_ssi"))
        self.assertEqual(code, 2)
        self.assertIn("min_ssi", err)

    def test_bad_campaign_values(self):
        for mutate in (lambda c: c["sampling"].update(n=1), lambda c: c["sampling"].update(temperature=True),
                       lambda c: c["equivalence"].update(text_similarity=0), lambda c: c["bootstrap"].update(draws=10),
                       lambda c: c["thresholds"].update(max_unparsed_rate=2)):
            self.assertEqual(self.write_and_run(mutate)[0], 2)

    def test_nan_infinity_duplicate_keys_and_huge_ints(self):
        good = json.dumps(fb.responses(self.rows)[0], sort_keys=True)
        base = [good] + [json.dumps(r, sort_keys=True) for r in fb.responses(self.rows)[1:]]
        for bad_line in (good.replace('"sample_index": 0', '"sample_index": NaN'),
                         good.replace('"status"', '"status": "ok", "status"', 1),
                         good.replace('0.', '1e999999999', 1)):
            p = fb.write_all(self.dir, self.c, self.rows, [], self.run_cfg, self.task)
            with open(p["responses.jsonl"], "w", encoding="utf-8") as h:
                h.write("\n".join([bad_line] + base[1:]) + "\n")
            code, _, err = cli("score", "--campaign", p["campaign.json"], "--pairs", p["pairs.jsonl"],
                               "--responses", p["responses.jsonl"], "--run-config", p["run.json"])
            self.assertEqual(code, 2, bad_line[:80])

    def test_bad_ledger_shapes(self):
        resp = fb.responses(self.rows)
        shapes = []
        for edit in (lambda r: r.update(pair_id="nope"), lambda r: r.update(pair_id=["x"]), lambda r: r.update(arm="both"),
                     lambda r: r.update(sample_index=8), lambda r: r.update(sample_index=True), lambda r: r.update(status="maybe"),
                     lambda r: r["action"].update(type="teleport"), lambda r: r["action"].update(type=["click"]),
                     lambda r: r["action"].update(point=[1.5, 0.2]), lambda r: r["action"].update(point=[0.5]),
                     lambda r: r["action"].update(point=[True, 0.2]), lambda r: r.pop("context")):
            copy_resp = copy.deepcopy(resp)
            edit(copy_resp[0])
            shapes.append(copy_resp)
        dup = copy.deepcopy(resp)
        dup[1] = copy.deepcopy(dup[0])
        shapes.append(dup)
        for shape in shapes:
            self.assertEqual(self.write_and_run(resp=shape)[0], 2)

    def test_non_pointer_action_validation(self):
        resp = fb.responses(self.rows)
        for action in ({"type": "type", "value": 5}, {"type": "key", "value": []}, {"type": "scroll", "value": "up"},
                       {"type": "type", "point": [0.1, 0.1], "value": "x"}):
            bad = copy.deepcopy(resp)
            bad[0]["action"] = action
            self.assertEqual(self.write_and_run(resp=bad)[0], 2, action)

    def test_bad_pairs(self):
        text = "\n".join(json.dumps(r) for r in self.rows)
        self.assertEqual(self.write_and_run(pairs_text=text + "\n" + text.splitlines()[0] + "\n")[0], 2)   # duplicate pair_id
        self.assertEqual(self.write_and_run(pairs_text="")[0], 2)                                         # empty ledger
        self.assertEqual(self.write_and_run(pairs_text="{not json}\n")[0], 2)
        broken = copy.deepcopy(self.rows)
        broken[0].pop("edit_review")
        self.assertEqual(self.write_and_run(pairs_text="\n".join(json.dumps(r) for r in broken))[0], 2)
        broken = copy.deepcopy(self.rows)
        broken[0]["target_box"] = [0, 0, 2, 1]
        self.assertEqual(self.write_and_run(pairs_text="\n".join(json.dumps(r) for r in broken))[0], 2)
        broken = copy.deepcopy(self.rows)
        broken[0].pop("level")
        self.assertEqual(self.write_and_run(pairs_text="\n".join(json.dumps(r) for r in broken))[0], 2)

    def test_bad_task_success(self):
        self.assertEqual(self.score_with_task({"metric": "m", "value": float("inf"), "n": 3, "source": "s"}), 2)
        self.assertEqual(self.score_with_task({"metric": "m", "value": 0.5, "n": 0, "source": "s"}), 2)

    def score_with_task(self, task):
        p = fb.write_all(self.dir, self.c, self.rows, fb.responses(self.rows), self.run_cfg, None)
        path = os.path.join(self.dir, "task.json")
        with open(path, "w", encoding="utf-8") as h:
            json.dump(task, h)   # allow_nan default writes Infinity, which the loader must reject
        return cli("score", "--campaign", p["campaign.json"], "--pairs", p["pairs.jsonl"], "--responses", p["responses.jsonl"],
                   "--run-config", p["run.json"], "--task-success", path)[0]

    def test_missing_file_and_unwritable_output(self):
        self.assertEqual(cli("score", "--campaign", "/nonexistent/c.json", "--pairs", "x", "--responses", "y", "--run-config", "z")[0], 2)
        p = fb.write_all(self.dir, self.c, self.rows, fb.responses(self.rows), self.run_cfg, self.task)
        code, _, err = cli("score", "--campaign", p["campaign.json"], "--pairs", p["pairs.jsonl"], "--responses", p["responses.jsonl"],
                           "--run-config", p["run.json"], "--out", os.path.join(self.dir, "missing-dir", "report.json"))
        self.assertEqual(code, 2)
        self.assertIn("output failed", err)

    def test_out_file_is_written_atomically(self):
        p = fb.write_all(self.dir, self.c, self.rows, fb.responses(self.rows), self.run_cfg, self.task)
        out = os.path.join(self.dir, "report.md")
        code, stdout, _ = cli("score", "--campaign", p["campaign.json"], "--pairs", p["pairs.jsonl"], "--responses", p["responses.jsonl"],
                              "--run-config", p["run.json"], "--format", "md", "--out", out)
        self.assertEqual((code, stdout), (0, ""))
        with open(out, encoding="utf-8") as handle:
            self.assertIn("Screen-state sensitivity report", handle.read())
        self.assertFalse(os.path.exists(out + ".tmp"))


class BundledExample(unittest.TestCase):
    def test_bundled_fixtures_score(self):
        base = os.path.join(HERE, "fixtures", "example")
        code, out, err = cli("score", "--campaign", os.path.join(base, "campaign.json"), "--pairs", os.path.join(base, "pairs.jsonl"),
                             "--responses", os.path.join(base, "responses.jsonl"), "--run-config", os.path.join(base, "run.json"),
                             "--task-success", os.path.join(base, "task_success.json"))
        self.assertEqual((code, err), (0, ""))
        report = json.loads(out)
        self.assertTrue(report["trusted"])
        overall = next(s for s in report["scopes"] if s["scope"] == "state_change:all")
        self.assertTrue(0.5 < overall["ssi"] < 0.9, overall)
        self.assertTrue({e["pair_id"] for e in report["least_sensitive_inputs"]} <= {"sc-02", "sc-05", "sc-08", "sc-11"})
        self.assertEqual(report["joint_reading"]["classification"], "not_classified")  # inconclusive verdict is never read jointly
        self.assertGreater(report["least_sensitive_inputs"][0]["modal_original"]["count"], 4)


if __name__ == "__main__":
    unittest.main(verbosity=1)
