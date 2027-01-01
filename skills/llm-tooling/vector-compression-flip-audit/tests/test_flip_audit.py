"""Offline tests for scripts/flip_audit.py. Run: python3 -m unittest discover -s tests"""
import json
import math
import random
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "flip_audit.py"
sys.path.insert(0, str(ROOT / "scripts"))
sys.dont_write_bytecode = True
import flip_audit as fa  # noqa: E402

LIMITS = ["--max-fine-flip", "0.05", "--max-control-flip", "0.05"]


def triple(i, role="fine", **extra):
    return {"id": f"{role}-{i}", "role": role, "contrast": "negation" if role == "fine" else "other-topic",
            "comparison": "query-document", "anchor": f"q{i}", "positive": f"{role} p{i}", "negative": f"{role} n{i}",
            "reviewed": True, **extra}


class Base(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir = Path(folder.name)

    def write(self, name, rows):
        path = self.dir / name
        path.write_text("".join((r if isinstance(r, str) else json.dumps(r)) + "\n" for r in rows), encoding="utf-8")
        return str(path)

    def cli(self, *args):
        done = subprocess.run([sys.executable, "-B", str(SCRIPT), *args], capture_output=True, text=True, timeout=120)
        self.assertNotIn("Traceback", done.stderr)
        return done

    def scores(self, outcomes, n=400, control=None, triples=None, extra=()):
        """outcomes: {index: (positive, negative)} for changed fine items; all others stay (0.9, 0.8)."""
        triples = triples or [triple(i) for i in range(n)] + [triple(i, "control") for i in range(n)]
        rows = []
        for t in triples:
            index = int(t["id"].split("-")[1])
            changes = outcomes if t["role"] == "fine" else (control or {})
            rows.append({"id": t["id"], "setting": "full", "positive": 0.9, "negative": 0.8})
            pair = changes.get(index, (0.9, 0.8))
            if pair != "drop":
                rows.append({"id": t["id"], "setting": "new", "positive": pair[0], "negative": pair[1]})
        return self.write("t.jsonl", triples), self.write("s.jsonl", rows + list(extra))

    def report(self, t, s, *extra):
        done = self.cli("audit", "--triples", t, "--scores", s, *LIMITS, "--format", "json", *extra)
        self.assertIn(done.returncode, (0, 1, 3), done.stderr)
        return done.returncode, json.loads(done.stdout)


class Verdicts(Base):
    def test_cancelling_flips_fail_although_accuracy_is_flat(self):
        triples = [triple(i) for i in range(400)] + [triple(i, "control") for i in range(400)]
        rows = []
        for t in triples:
            i = int(t["id"].split("-")[1])
            right = t["role"] == "control" or i % 2 == 0
            full = (0.9, 0.8) if right else (0.8, 0.9)
            new = full[::-1] if t["role"] == "fine" and i < 120 else full
            for name, pair in (("full", full), ("new", new)):
                rows.append({"id": t["id"], "setting": name, "positive": pair[0], "negative": pair[1]})
        code, report = self.report(self.write("t.jsonl", triples), self.write("s.jsonl", rows), "--require", "new")
        group = report["settings"]["new"]["groups"][0]
        self.assertEqual((group["full_accuracy"], group["compressed_accuracy"]), (0.5, 0.5))
        self.assertEqual((group["flip_rate"], group["right_to_wrong"], group["wrong_to_right"]), (0.3, 60, 60))
        self.assertEqual((code, report["settings"]["new"]["verdict"]), (1, "reject"))
        self.assertTrue(group["full_precision_near_chance"])

    def test_clean_run_is_a_plain_keep(self):
        code, report = self.report(*self.scores({}), "--require", "new")
        self.assertEqual((code, report["settings"]["new"]["verdict"], report["settings"]["new"]["qualifiers"]), (0, "keep", []))

    def test_rate_below_limit_with_wide_interval_is_inconclusive(self):
        t, s = self.scores({i: (0.7, 0.8) for i in range(16)})
        code, report = self.report(t, s, "--require", "new")
        self.assertEqual(report["settings"]["new"]["groups"][0]["flip_rate"], 0.04)
        self.assertEqual((code, report["settings"]["new"]["verdict"]), (3, "inconclusive"))

    def test_ties_count_half(self):
        _, report = self.report(*self.scores({i: (0.8, 0.8) for i in range(100)}))
        group = report["settings"]["new"]["groups"][0]
        self.assertEqual((group["ties"], group["flip_rate"]), (100, 0.125))

    def test_texts_missing_from_the_candidates_are_counted(self):
        outcomes = {0: (None, 0.8), 1: (0.9, None), 2: (None, None)}
        group = self.report(*self.scores(outcomes))[1]["settings"]["new"]["groups"][0]
        self.assertEqual((group["right_to_wrong"], group["not_returned"], group["flip_rate"]), (1, 1, 0.005))
        self.assertEqual(group["candidates_missing"], 3)

    def test_unscored_items_are_never_dropped_silently(self):
        t, s = self.scores({i: "drop" for i in range(31)})
        code, report = self.report(t, s, "--require", "new")
        self.assertEqual((code, report["settings"]["new"]["verdict"]), (3, "incomplete"))
        self.assertEqual(report["settings"]["new"]["groups"][0]["unscored"], 31)

    def test_missing_or_mismatched_control_is_incomplete(self):
        for triples in ([triple(i) for i in range(400)],
                        [triple(i) for i in range(400)]
                        + [triple(i, "control", comparison="document-document") for i in range(400)]):
            code, report = self.report(*self.scores({}, triples=triples), "--require", "new")
            self.assertEqual((code, report["settings"]["new"]["verdict"]), (3, "incomplete"))

    def test_too_few_items_are_incomplete_and_boundary_is_exact(self):
        need = fa.needed(0.05)
        self.assertLessEqual(fa.wilson(0, need)[1], 0.05)
        self.assertGreater(fa.wilson(0, need - 1)[1], 0.05)
        for n, verdict in ((need - 1, "incomplete"), (need, "keep")):
            self.assertEqual(self.report(*self.scores({}, n=n))[1]["settings"]["new"]["verdict"], verdict)

    def test_items_of_one_source_are_not_independent(self):
        triples = [triple(i, source=f"doc{i % 10}") for i in range(400)] + [triple(i, "control") for i in range(400)]
        group = self.report(*self.scores({}, triples=triples))[1]["settings"]["new"]["groups"][0]
        self.assertEqual((group["independent_items"], group["status"]), (10.0, "incomplete"))

    def test_a_good_contrast_does_not_hide_a_bad_one(self):
        triples = ([triple(i) for i in range(100)] + [triple(i, contrast="amount") for i in range(100, 2000)]
                   + [triple(i, "control") for i in range(400)])
        _, report = self.report(*self.scores({i: (0.7, 0.8) for i in range(30)}, triples=triples))
        states = {g["contrast"]: g["status"] for g in report["settings"]["new"]["groups"]}
        self.assertEqual((states["negation"], states["amount"]), ("fail", "pass"))
        self.assertEqual(report["settings"]["new"]["verdict"], "reject")

    def test_control_failure_rejects(self):
        _, report = self.report(*self.scores({}, control={i: (0.7, 0.8) for i in range(100)}))
        self.assertEqual(report["settings"]["new"]["verdict"], "reject")

    def test_rescore_needs_a_passing_second_stage(self):
        bad = {i: (0.7, 0.8) for i in range(100)}
        t, s = self.scores(bad)
        rows = Path(s).read_text().splitlines()
        good = [r.replace('"full"', '"int8"') for r in rows if '"full"' in r]
        s2 = self.write("s2.jsonl", rows + good)
        code, report = self.report(t, s2, "--rescore-with", "int8", "--require", "new")
        self.assertEqual((code, report["settings"]["new"]["verdict"]), (1, "rescore"))
        self.assertIn("candidate list are null", " ".join(report["settings"]["new"]["qualifiers"]))
        worse = [r.replace('"new"', '"int8"') for r in rows if '"new"' in r]
        _, report = self.report(t, self.write("s3.jsonl", rows + worse), "--rescore-with", "int8")
        self.assertEqual(report["settings"]["new"]["verdict"], "reject")

    def test_rescoring_cannot_repair_a_short_candidate_list(self):
        t, s = self.scores({i: (None, None) for i in range(100)})
        rows = Path(s).read_text().splitlines()
        good = [r.replace('"full"', '"int8"') for r in rows if '"full"' in r]
        _, report = self.report(t, self.write("s2.jsonl", rows + good), "--rescore-with", "int8")
        self.assertEqual(report["settings"]["new"]["verdict"], "reject")

    def test_text_report_lists_only_decisions_that_were_right(self):
        t, s = self.scores({0: (0.7, 0.8)}, control={1: (0.7, 0.8)})
        done = self.cli("audit", "--triples", t, "--scores", s, *LIMITS)
        self.assertEqual([x.split()[3] for x in done.stdout.splitlines() if "at risk" in x], ["fine-0"])

    def test_unreviewed_pairs_qualify_the_result(self):
        triples = [triple(i, reviewed=i > 4) for i in range(400)] + [triple(i, "control") for i in range(400)]
        code, report = self.report(*self.scores({}, triples=triples), "--require", "new")
        self.assertEqual(code, 3)
        self.assertIn("5 of 400", report["settings"]["new"]["qualifiers"][0])

    def test_distances_give_the_same_report(self):
        t, s = self.scores({0: (0.7, 0.8), 1: (None, 0.8)})
        flipped = []
        for line in Path(s).read_text().splitlines():
            row = json.loads(line)
            flipped.append({k: (1 - v if isinstance(v, float) else v) for k, v in row.items()})
        d = self.write("d.jsonl", flipped)
        first, second = self.report(t, s)[1], self.report(t, d, "--lower-is-closer")[1]
        keep = lambda r: [{k: v for k, v in g.items() if k != "changed"} for g in r["settings"]["new"]["groups"]]
        self.assertEqual(keep(first)[0]["right_to_wrong"], 2)
        self.assertEqual(keep(first)[0]["flip_rate"], keep(second)[0]["flip_rate"])


class Simulation(Base):
    def vectors(self, n=250, dims=128, noise=0.1):
        rng = random.Random(7)
        gauss = lambda s=1.0: [rng.gauss(0, s) for _ in range(dims)]
        triples, rows = [], []
        for i in range(n):
            base = gauss()
            query = [0.6 * b + x for b, x in zip(base, gauss(0.8))]
            near = [b + x for b, x in zip(base, gauss(noise))]
            for role, negative in (("fine", near), ("control", gauss())):
                t = triple(i, role)
                triples.append(t)
                rows.append({"role": "document", "text": t["positive"], "vector": base})
                rows.append({"role": "document", "text": t["negative"], "vector": negative})
            rows.append({"role": "query", "text": f"q{i}", "vector": query})
        calibration = [{"role": r, "text": f"cal {r} {i}", "vector": gauss()} for i in range(150) for r in ("query", "document")]
        return triples, rows, calibration

    def run_simulation(self, *settings):
        triples, rows, calibration = self.vectors()
        args = ["audit", "--triples", self.write("t.jsonl", triples), "--vectors", self.write("v.jsonl", rows),
                "--calibration", self.write("c.jsonl", calibration), *LIMITS, "--format", "json"]
        for s in settings:
            args += ["--setting", s]
        done = self.cli(*args)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)["settings"]

    def test_formats_order_and_angle_model(self):
        settings = self.run_simulation("float32", "float16", "int8", "int4", "binary", "asym-binary", "binary@32")
        fine = {name: r["groups"][0] for name, r in settings.items()}
        rate = {name: g["flip_rate"] for name, g in fine.items()}
        self.assertEqual(rate["float32"], 0)
        self.assertLess(rate["float16"], 0.01)
        self.assertLessEqual(rate["int8"], rate["int4"])
        self.assertLess(rate["int4"], rate["binary"])
        self.assertLess(rate["binary"], rate["binary@32"])
        self.assertLess(settings["binary"]["groups"][1]["flip_rate"], 0.05)
        for name in ("binary", "binary@32"):
            self.assertAlmostEqual(rate[name], fine[name]["angle_model_flip_rate"], delta=0.07)
        self.assertIn("simulated", " ".join(settings["float32"]["qualifiers"]))

    def test_angle_model_against_random_hyperplanes(self):
        rng = random.Random(3)
        a, p, n = (fa.unit([rng.gauss(0, 1) + (2 if i == 0 else 0) for i in range(6)]) for _ in range(3))
        bits, trials, reversed_ = 64, 1500, 0.0
        for _ in range(trials):
            planes = [[rng.gauss(0, 1) for _ in range(6)] for _ in range(bits)]
            code = [fa.sign_bits([fa.dot(h, x) for h in planes]) for x in (a, p, n)]
            pair = tuple(-(code[0] ^ c).bit_count() for c in code[1:])
            reversed_ += abs(fa.decide(pair) - fa.decide((fa.dot(a, p), fa.dot(a, n))))
        self.assertAlmostEqual(reversed_ / trials, fa.angle_flip_probability(a, p, n, bits), delta=0.04)

    def test_binary_sign_rule_and_float16(self):
        self.assertEqual(fa.sign_bits([1.0, 0.0, -2.0, 0.5]), 0b1001)
        self.assertEqual(fa.decide((0.5, 0.5)), 0.5)
        self.assertIsNone(fa.decide((None, None)))

    def test_simulation_rejects_bad_vectors(self):
        triples, rows, calibration = self.vectors(n=3)
        t, good = self.write("t.jsonl", triples), rows[1:]
        cases = {"zero vector": {**rows[0], "vector": [0.0] * 128}, "dimensions": {**rows[0], "vector": [1.0] * 5},
                 "finite": {**rows[0], "vector": [True] * 128}, "finite numbers": {**rows[0], "vector": [10 ** 400] * 128}}
        for message, bad in cases.items():
            done = self.cli("audit", "--triples", t, "--vectors", self.write("v.jsonl", good + [bad]), "--setting", "binary", *LIMITS)
            self.assertEqual(done.returncode, 2, message)
            self.assertIn(message, done.stderr)
        done = self.cli("audit", "--triples", t, "--vectors", self.write("v.jsonl", good), "--setting", "binary", *LIMITS)
        self.assertIn("no vector", done.stderr)
        v = self.write("v.jsonl", rows)
        for extra, message in (([], "--calibration"), (["--calibration", v], "also occur"),
                               (["--calibration", self.write("c.jsonl", calibration[:20])], "at least 100")):
            done = self.cli("audit", "--triples", t, "--vectors", v, "--setting", "int8", *extra, *LIMITS)
            self.assertEqual(done.returncode, 2)
            self.assertIn(message, done.stderr)
        for setting in ("pq", "binary@0", "binary@999", "Binary"):
            self.assertEqual(self.cli("audit", "--triples", t, "--vectors", v, "--setting", setting, *LIMITS).returncode, 2)


class Input(Base):
    def test_invalid_triples(self):
        cases = ([triple(0), triple(0)], [triple(0), triple(1, anchor="q0", positive="fine p0", negative="fine n0")],
                 [triple(0, negative="fine p0")], [triple(0, role="other")], [triple(0, comparison="x")],
                 [triple(0, anchor=" ")], [triple(0, reviewed="yes")], [triple(0, source=3)], ["[]"], ["{"], [])
        for rows in cases:
            self.assertEqual(self.cli("texts", "--triples", self.write("t.jsonl", rows)).returncode, 2, rows)
        self.assertEqual(self.cli("texts", "--triples", str(self.dir / "absent")).returncode, 2)

    def test_invalid_scores(self):
        ok = {"id": "fine-0", "setting": "new", "positive": 1, "negative": 0}
        full = {**ok, "setting": "full"}
        cases = {"non-finite": [full, '{"id": "fine-0", "setting": "new", "positive": NaN, "negative": 0}'],
                 "cannot be null": [{**full, "positive": None}, ok], "duplicate score": [full, ok, ok],
                 "unknown triple": [full, {**ok, "id": "x"}], "is missing": [full, {"id": "fine-0", "setting": "new", "positive": 1}],
                 "0 of 1": [ok], "no compressed": [full]}
        t = self.write("t.jsonl", [triple(0)])
        for message, rows in cases.items():
            done = self.cli("audit", "--triples", t, "--scores", self.write("s.jsonl", rows), *LIMITS)
            self.assertEqual(done.returncode, 2, message)
            self.assertIn(message, done.stderr)

    def test_limits_and_unknown_settings(self):
        t, s = self.scores({}, n=5)
        for limit in ("0", "1", "nan", "-1"):
            done = self.cli("audit", "--triples", t, "--scores", s, "--max-fine-flip", limit, "--max-control-flip", "0.05")
            self.assertEqual(done.returncode, 2)
        self.assertEqual(self.cli("audit", "--triples", t, "--scores", s, *LIMITS, "--require", "nope").returncode, 2)

    def test_texts_lists_each_role_and_text_once(self):
        t = self.write("t.jsonl", [triple(0), triple(0, "control", positive="fine p0")])
        rows = [json.loads(x) for x in self.cli("texts", "--triples", t).stdout.splitlines()]
        self.assertEqual(len(rows), 4)
        self.assertEqual(rows[0], {"role": "query", "text": "q0"})

    def test_output_failure_is_reported(self):
        t, s = self.scores({}, n=5)
        done = self.cli("audit", "--triples", t, "--scores", s, *LIMITS, "--out", str(self.dir / "no" / "report"))
        self.assertEqual(done.returncode, 2)

    def test_example_files_work(self):
        out = self.cli("texts", "--triples", str(ROOT / "templates" / "triples.example.jsonl"))
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertTrue(math.isfinite(len(out.stdout)))


if __name__ == "__main__":
    unittest.main()
