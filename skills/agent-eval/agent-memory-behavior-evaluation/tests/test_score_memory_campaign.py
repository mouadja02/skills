#!/usr/bin/env python3
"""Offline tests for score_memory_campaign.py. Synthetic data only."""
from __future__ import annotations

import copy
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "score_memory_campaign.py"
SPEC = importlib.util.spec_from_file_location("scorer", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
scorer = importlib.util.module_from_spec(SPEC)
sys.modules["scorer"] = scorer
SPEC.loader.exec_module(scorer)

MANIFEST = {
    "schema": scorer.SCHEMA,
    "seed": 7,
    "n_boot": 400,
    "min_scenarios_per_probe": 20,
    "max_token_ratio": 2.0,
    "baseline": "plain",
    "no_memory_control": "none",
    "ceiling": "full",
    "systems": {
        "none": {"complexity_rank": 0},
        "plain": {"complexity_rank": 1},
        "facts": {"complexity_rank": 2},
        "notes": {"complexity_rank": 3},
        "full": {"complexity_rank": 4},
    },
    "probes": ["rule", "procedure"],
    "required_probes": ["rule", "procedure"],
}


def rec(sid, probe, system, applied, retrieved=True, tokens=1000, cids=("c1",)):
    return {
        "scenario_id": sid, "probe": probe, "system": system,
        "constraints": [{"id": c, "retrieved": retrieved, "applied": applied} for c in cids],
        "usage": {"input_tokens": tokens, "output_tokens": 100, "latency_ms": 2000},
    }


def campaign(n=24, plain=0.25, facts=0.9, notes=0.3, tokens=None):
    """Deterministic synthetic cohort: first int(rate*n) scenarios pass."""
    tokens = tokens or {}
    rows = []
    for probe in ("rule", "procedure"):
        for i in range(n):
            sid = f"{probe}-{i:02d}"
            for system, rate in (("none", 0.0), ("plain", plain), ("facts", facts), ("notes", notes), ("full", 1.0)):
                rows.append(rec(sid, probe, system, i < int(rate * n), retrieved=system != "none",
                                tokens=tokens.get(system, 1000)))
    return rows


def write(tmp: Path, manifest, rows) -> tuple[Path, Path]:
    m, r = tmp / "m.json", tmp / "r.jsonl"
    m.write_text(json.dumps(manifest))
    r.write_text("\n".join(row if isinstance(row, str) else json.dumps(row) for row in rows) + "\n")
    return m, r


def run_cli(*args):
    return subprocess.run([sys.executable, "-B", str(SCRIPT), *map(str, args)], capture_output=True, text=True)


class ScoringTests(unittest.TestCase):
    def score(self, manifest=None, rows=None):
        with tempfile.TemporaryDirectory() as d:
            m, r = write(Path(d), manifest or MANIFEST, rows or campaign())
            man = scorer.load_manifest(m)
            return scorer.score(man, scorer.load_records(r, man))

    def test_clear_gain_is_promoted_and_is_deterministic(self):
        first, second = self.score(), self.score()
        self.assertEqual(first, second)
        self.assertEqual(first["decision"]["outcome"], "promote")
        self.assertEqual(first["decision"]["system"], "facts")
        paired = first["probes"]["rule"]["paired_vs_baseline"]
        self.assertEqual(paired["facts"]["verdict"], "better")
        self.assertGreater(paired["facts"]["ci_pp"][0], 0)
        self.assertNotEqual(paired["notes"]["verdict"], "better")

    def test_indistinguishable_candidate_keeps_baseline(self):
        card = self.score(rows=campaign(plain=0.5, facts=0.55, notes=0.5))
        self.assertEqual(card["decision"]["outcome"], "keep_baseline_inconclusive")
        self.assertEqual(card["decision"]["system"], "plain")
        self.assertIn("indistinguishable", " ".join(card["decision"]["reasons"]))

    def test_sample_floor_blocks_promotion(self):
        card = self.score(rows=campaign(n=8, plain=0.25, facts=1.0, notes=0.25))
        self.assertFalse(card["probes"]["rule"]["decision_grade"])
        self.assertNotEqual(card["decision"]["outcome"], "promote")
        self.assertTrue(any("sample floor" in r for r in card["decision"]["reasons"]))
        self.assertTrue(card["warnings"])

    def test_token_budget_blocks_expensive_winner(self):
        card = self.score(rows=campaign(tokens={"facts": 9000}))
        self.assertNotEqual(card["decision"]["outcome"], "promote")
        self.assertTrue(any("max_token_ratio" in r for r in card["decision"]["reasons"]))

    def test_simplest_qualified_system_wins_ties(self):
        card = self.score(rows=campaign(notes=0.9))
        self.assertEqual(card["decision"]["system"], "facts")
        self.assertEqual(card["decision"]["also_qualified"], ["notes"])

    def test_retrieval_is_separated_from_application(self):
        rows = campaign(n=24, plain=0.25, facts=0.9, notes=0.25)
        card = self.score(rows=rows)
        notes = card["probes"]["rule"]["systems"]["notes"]
        self.assertEqual(notes["retrieval_rate_pp"], 100.0)
        self.assertEqual(notes["application_rate_pp"], 25.0)
        self.assertEqual(notes["application_given_retrieved_pp"], 25.0)
        self.assertEqual(notes["retrieved_not_applied"], 18)

    def test_no_memory_control_leak_excludes_constraint_for_everyone(self):
        rows = campaign()
        leaky = [r for r in rows if r["scenario_id"] == "rule-00" and r["system"] == "none"][0]
        leaky["constraints"][0]["applied"] = True
        card = self.score(rows=rows)
        self.assertEqual(card["leak_control"]["leaked_constraints"], {"rule-00": ["c1"]})
        self.assertEqual(card["probes"]["rule"]["scenarios"], 23)
        self.assertEqual(card["probes"]["rule"]["dropped_fully_leaked_or_ungraded"], ["rule-00"])

    def test_multi_constraint_scenarios_pool_by_constraint(self):
        rows = []
        for i in range(20):
            for system, passes in (("none", 0), ("plain", 1), ("facts", 2), ("notes", 1), ("full", 2)):
                row = rec(f"rule-{i}", "rule", system, None, cids=("a", "b"))
                row["constraints"][0]["applied"] = passes >= 1
                row["constraints"][1]["applied"] = passes >= 2
                rows.append(row)
        manifest = copy.deepcopy(MANIFEST)
        manifest["probes"] = manifest["required_probes"] = ["rule"]
        card = self.score(manifest=manifest, rows=rows)
        self.assertEqual(card["probes"]["rule"]["systems"]["plain"]["application_rate_pp"], 50.0)
        self.assertEqual(card["probes"]["rule"]["systems"]["facts"]["application_rate_pp"], 100.0)


class FailClosedTests(unittest.TestCase):
    def load(self, manifest=None, rows=None):
        with tempfile.TemporaryDirectory() as d:
            m, r = write(Path(d), manifest or MANIFEST, rows or campaign())
            man = scorer.load_manifest(m)
            return scorer.score(man, scorer.load_records(r, man))

    def assertInvalid(self, fragment, **kwargs):
        with self.assertRaises(scorer.CampaignError) as ctx:
            self.load(**kwargs)
        self.assertIn(fragment, str(ctx.exception))

    def test_unmatched_scenario(self):
        rows = [r for r in campaign() if not (r["scenario_id"] == "rule-03" and r["system"] == "facts")]
        self.assertInvalid("not matched across systems", rows=rows)

    def test_duplicate_record(self):
        rows = campaign()
        rows.append(copy.deepcopy(rows[0]))
        self.assertInvalid("duplicate record", rows=rows)

    def test_constraint_sets_must_match_across_systems(self):
        rows = campaign()
        rows[1]["constraints"][0]["id"] = "other"
        self.assertInvalid("different constraints", rows=rows)

    def test_non_boolean_applied_is_rejected(self):
        rows = campaign()
        rows[0]["constraints"][0]["applied"] = 1
        self.assertInvalid("applied must be true, false or null", rows=rows)

    def test_nan_and_infinity_are_rejected(self):
        rows = [json.dumps(r) for r in campaign()]
        rows[0] = rows[0].replace('"input_tokens": 1000', '"input_tokens": NaN')
        self.assertInvalid("non-finite", rows=rows)
        rows[0] = rows[0].replace("NaN", "Infinity")
        self.assertInvalid("non-finite", rows=rows)

    def test_undeclared_system_and_probe(self):
        rows = campaign()
        rows[0]["system"] = "mystery"
        self.assertInvalid("not declared", rows=rows)
        rows = campaign()
        rows[0]["probe"] = "mystery"
        self.assertInvalid("not declared", rows=rows)

    def test_ungraded_results_fail_unless_budgeted(self):
        rows = campaign()
        rows[3]["constraints"][0]["applied"] = None
        self.assertInvalid("ungraded constraint fraction", rows=rows)
        manifest = copy.deepcopy(MANIFEST)
        manifest["max_ungraded_fraction"] = 0.05
        card = self.load(manifest=manifest, rows=rows)
        self.assertEqual(rows[3]["system"], "notes")
        self.assertEqual(card["probes"]["rule"]["systems"]["notes"]["constraints_graded"], 23)
        self.assertEqual(card["probes"]["rule"]["systems"]["plain"]["constraints_graded"], 24)

    def test_manifest_shape_errors(self):
        for key, value, fragment in (
            ("baseline", "ghost", "baseline must name"),
            ("no_memory_control", "plain", "must be different"),
            ("seed", True, "seed must be an integer"),
            ("n_boot", 5, "n_boot"),
            ("probes", ["rule", "rule"], "unique"),
            ("required_probes", ["absent"], "subset"),
            ("max_ungraded_fraction", 2, "max_ungraded_fraction"),
        ):
            manifest = copy.deepcopy(MANIFEST)
            manifest[key] = value
            with self.subTest(key=key):
                self.assertInvalid(fragment, manifest=manifest)

    def test_empty_and_malformed_records(self):
        self.assertInvalid("no records", rows=[""])
        self.assertInvalid("invalid JSON", rows=["{not json"])
        self.assertInvalid("record must be an object", rows=["[1]"])


class CliTests(unittest.TestCase):
    def test_exit_codes_and_markdown(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            m, r = write(tmp, MANIFEST, campaign())
            ok = run_cli(m, r, "--format", "markdown")
            self.assertEqual(ok.returncode, 0, ok.stderr)
            self.assertIn("promote: facts", ok.stdout)
            self.assertIn("Retrieved but not applied", ok.stdout)
            bad = run_cli(m, tmp / "missing.jsonl")
            self.assertEqual(bad.returncode, 2)
            self.assertIn("INVALID CAMPAIGN", bad.stderr)
            self.assertEqual(bad.stdout, "")
            blocked = run_cli(m, r, "--output", tmp)
            self.assertEqual(blocked.returncode, 3)

    def test_shipped_templates_are_consistent(self):
        manifest = scorer.load_manifest(ROOT / "templates" / "campaign.json")
        rows = (ROOT / "templates" / "records.example.jsonl").read_text().splitlines()
        self.assertEqual(len(rows), len(manifest["systems"]))
        self.assertEqual({json.loads(r)["system"] for r in rows}, set(manifest["systems"]))
        # The one-scenario example is intentionally below the sample floor: it must score but warn.
        card = scorer.score(manifest, scorer.load_records(ROOT / "templates" / "records.example.jsonl", manifest))
        self.assertTrue(card["warnings"])
        self.assertNotEqual(card["decision"]["outcome"], "promote")


if __name__ == "__main__":
    unittest.main()
