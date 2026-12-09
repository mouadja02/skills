#!/usr/bin/env python3
"""Offline tests for failure_identity_audit.py. Synthetic data only; no network, no models."""
from __future__ import annotations

import copy
import importlib.util
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "failure_identity_audit.py"
FIX = ROOT / "tests" / "fixtures"
SPEC = importlib.util.spec_from_file_location("failure_identity_audit", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
fia = importlib.util.module_from_spec(SPEC)
sys.modules["failure_identity_audit"] = fia
SPEC.loader.exec_module(fia)


def load_campaign() -> dict:
    return json.loads((FIX / "campaign.json").read_text(encoding="utf-8"))


def load_rows() -> list[dict]:
    return [json.loads(line) for line in (FIX / "observations.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]


def to_jsonl(rows: list[dict]) -> str:
    return "".join(json.dumps(r) + "\n" for r in rows)


def report_for(campaign: dict, rows: list[dict]) -> dict:
    camp = fia.validate_campaign(copy.deepcopy(campaign))
    index = fia.validate_observations(to_jsonl(rows), camp)
    return fia.build_report(camp, index)


def cell(report: dict, target: str, variant: str, shape: str, config: str = "default") -> dict:
    found = [c for c in report["cells"] if (c["target"], c["variant"], c["shape"], c["config_id"]) == (target, variant, shape, config)]
    assert len(found) == 1, (target, variant, shape, config, len(found))
    return found[0]


def find(rows, target, variant, shape, arm, config="default"):
    out = [r for r in rows if (r["target"], r["variant"], r["shape"], r["arm"], r.get("config_id", "default")) == (target, variant, shape, arm, config)]
    assert len(out) == 1, (target, variant, shape, arm)
    return out[0]


class FixtureMatrix(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = report_for(load_campaign(), load_rows())

    def verdicts(self, target, variant):
        return [cell(self.report, target, variant, s)["verdict"] for s in ("ordinary_error", "empty_error_text", "structured_error")]

    def test_complete_and_counts(self):
        self.assertTrue(self.report["complete"])
        self.assertEqual(self.report["counts"], {"conditional_witness": 2, "policy_contrast": 1, "preserved": 4,
                                                 "unresolved": 1, "unsupported": 1, "violation": 7})

    def test_composed_serializer_losses(self):
        self.assertEqual(self.verdicts("framework-a", "baseline"), ["violation"] * 3)
        lost = [cell(self.report, "framework-a", "fix-first-serializer", s)["lost_at"] for s in ("ordinary_error", "empty_error_text", "structured_error")]
        self.assertEqual(lost, ["outgoing", "converted", "outgoing"])
        self.assertEqual(self.verdicts("framework-a", "fix-both-serializers"), ["preserved", "violation", "preserved"])
        self.assertEqual(cell(self.report, "framework-a", "baseline", "ordinary_error")["attribution"], "exact")

    def test_repair_classification(self):
        got = {(r["variant"], r["shape"]): r["classification"] for r in self.report["repairs"]}
        self.assertEqual(got[("fix-first-serializer", "ordinary_error")], "partially_repaired_loss_moved")
        self.assertEqual(got[("fix-first-serializer", "empty_error_text")], "unrepaired")
        self.assertEqual(got[("fix-both-serializers", "ordinary_error")], "repaired")
        self.assertEqual(got[("fix-both-serializers", "empty_error_text")], "partially_repaired_loss_moved")
        self.assertEqual(len(got), 6)

    def test_identical_decisions_hide_divergent_counters(self):
        c = cell(self.report, "framework-b", "baseline", "ordinary_error")
        self.assertEqual(c["verdict"], "policy_contrast")
        self.assertTrue(c["hidden_divergence"])
        self.assertEqual(c["divergence"], ["error_counter"])
        self.assertFalse(cell(self.report, "framework-b", "baseline", "structured_error")["hidden_divergence"])
        self.assertEqual(self.verdicts("framework-b", "baseline"), ["policy_contrast", "preserved", "unresolved"])

    def test_config_sensitive_witness_is_not_a_violation(self):
        c = cell(self.report, "framework-c", "baseline", "structured_error", "strict-mode")
        self.assertEqual(c["verdict"], "conditional_witness")
        self.assertEqual(cell(self.report, "framework-c", "baseline", "structured_error")["verdict"], "preserved")
        self.assertEqual(len(self.report["config_sensitive"]), 1)
        self.assertEqual(cell(self.report, "framework-c", "baseline", "ordinary_error")["verdict"], "conditional_witness")
        self.assertEqual(cell(self.report, "framework-c", "baseline", "empty_error_text")["verdict"], "unsupported")


class VerdictRules(unittest.TestCase):
    def setUp(self):
        self.camp = load_campaign()
        self.rows = load_rows()

    def obligation(self, target, shape):
        return next(o for o in self.camp["obligations"] if o["target"] == target and o["shape"] == shape)

    def test_documented_projection_is_disclosed_erosion(self):
        self.obligation("framework-a", "ordinary_error")["documented_projection"] = True
        self.assertEqual(cell(report_for(self.camp, self.rows), "framework-a", "baseline", "ordinary_error")["verdict"], "disclosed_erosion")

    def test_conditional_confirmed_and_refuted(self):
        o = self.obligation("framework-c", "ordinary_error")
        o["condition_confirmed"] = True
        self.assertEqual(cell(report_for(self.camp, self.rows), "framework-c", "baseline", "ordinary_error")["verdict"], "violation")
        o["condition_confirmed"] = False
        self.assertEqual(cell(report_for(self.camp, self.rows), "framework-c", "baseline", "ordinary_error")["verdict"], "not_applicable")

    def test_loss_at_non_required_layer_is_recovered(self):
        self.obligation("framework-c", "ordinary_error")["required_layers"] = ["converted"]
        self.assertEqual(cell(report_for(self.camp, self.rows), "framework-c", "baseline", "ordinary_error")["verdict"], "recovered")

    def test_policy_contrast_and_unresolved_levels_with_loss(self):
        self.obligation("framework-a", "ordinary_error")["level"] = "policy_contrast"
        self.obligation("framework-a", "empty_error_text")["level"] = "unresolved"
        rep = report_for(self.camp, self.rows)
        self.assertEqual(cell(rep, "framework-a", "baseline", "ordinary_error")["verdict"], "policy_contrast")
        self.assertEqual(cell(rep, "framework-a", "baseline", "empty_error_text")["verdict"], "unresolved")

    def test_final_status_alone_is_incomplete_not_violation(self):
        r = find(self.rows, "framework-a", "baseline", "ordinary_error", "failure")
        r["identity"] = {"wire": True, "converted": None, "outgoing": None}
        c = cell(report_for(self.camp, self.rows), "framework-a", "baseline", "ordinary_error")
        self.assertEqual(c["verdict"], "incomplete")
        self.assertIn("final status alone", c["reasons"][0])

    def test_wire_not_failed_is_invalid_fixture(self):
        find(self.rows, "framework-a", "baseline", "ordinary_error", "failure")["identity"]["wire"] = False
        rep = report_for(self.camp, self.rows)
        self.assertEqual(cell(rep, "framework-a", "baseline", "ordinary_error")["verdict"], "invalid_fixture")
        self.assertFalse(rep["complete"])

    def test_reference_that_loses_identity_is_invalid_reference(self):
        find(self.rows, "framework-a", "baseline", "ordinary_error", "error_channel")["identity"]["outgoing"] = False
        self.assertEqual(cell(report_for(self.camp, self.rows), "framework-a", "baseline", "ordinary_error")["verdict"], "invalid_reference")

    def test_failing_control_invalidates_cells(self):
        ctl = find(self.rows, "framework-a", "baseline", "success_control", "control")
        ctl["identity"]["converted"] = True
        rep = report_for(self.camp, self.rows)
        self.assertEqual({cell(rep, "framework-a", "baseline", s)["verdict"] for s in self.camp["shapes"]}, {"invalid_control"})

    def test_missing_arm_is_incomplete(self):
        self.rows.remove(find(self.rows, "framework-a", "baseline", "ordinary_error", "error_channel"))
        rep = report_for(self.camp, self.rows)
        self.assertIn("error_channel", cell(rep, "framework-a", "baseline", "ordinary_error")["reasons"][0])
        self.rows.remove(find(self.rows, "framework-b", "baseline", "success_control", "control"))
        rep = report_for(self.camp, self.rows)
        self.assertEqual(cell(rep, "framework-b", "baseline", "empty_error_text")["verdict"], "incomplete")

    def test_required_default_config_is_never_skipped(self):
        rows = [r for r in self.rows if r["target"] != "framework-b"]
        rep = report_for(self.camp, rows)
        self.assertEqual(cell(rep, "framework-b", "baseline", "ordinary_error")["verdict"], "incomplete")


class StrictInput(unittest.TestCase):
    def setUp(self):
        self.camp = fia.validate_campaign(load_campaign())
        self.rows = load_rows()

    def bad_rows(self, rows):
        with self.assertRaises(fia.AuditError):
            fia.validate_observations(to_jsonl(rows), self.camp)

    def test_truthy_non_boolean_identity_rejected(self):
        for bad in ("false", 0, 1, "", [], {}):
            rows = copy.deepcopy(self.rows)
            rows[0]["identity"]["converted"] = bad
            self.bad_rows(rows)

    def test_non_boolean_source_failed_and_counters_rejected(self):
        for field, bad in (("source_failed", 1), ("source_failed", "true"), ("error_counter", True),
                           ("error_counter", -1), ("error_counter", 1.5), ("retry_counter", "2"),
                           ("error_counter", 10**12), ("continue_decision", "go"), ("workflow_status", "ok"),
                           ("text_preserved", "yes"), ("config_id", ""), ("evidence", "  ")):
            rows = copy.deepcopy(self.rows)
            rows[0][field] = bad
            self.bad_rows(rows)

    def test_nonstandard_json_constants_rejected(self):
        for literal in ("NaN", "Infinity", "-Infinity", "1e999"):
            text = to_jsonl(self.rows[:1]).replace('"error_counter": 0', f'"error_counter": {literal}', 1)
            text = text if literal in text else text.replace("}\n", f', "error_counter": {literal}}}\n')
            with self.assertRaises(fia.AuditError):
                fia.validate_observations(text, self.camp)

    def test_duplicate_keys_and_records_rejected(self):
        with self.assertRaises(fia.AuditError):
            fia.validate_observations('{"target": "a", "target": "b"}\n', self.camp)
        self.bad_rows(self.rows + [self.rows[0]])

    def test_unknown_fields_missing_fields_and_references_rejected(self):
        for mutate in (lambda r: r.update(extra=1), lambda r: r.pop("evidence"), lambda r: r.update(target="nope"),
                       lambda r: r.update(variant="nope"), lambda r: r.update(shape="nope"), lambda r: r.update(arm="nope"),
                       lambda r: r["identity"].update(bogus=True)):
            rows = copy.deepcopy(self.rows)
            mutate(rows[1])
            self.bad_rows(rows)

    def test_unsupported_cell_and_missing_error_channel_rejected(self):
        extra = copy.deepcopy(find(self.rows, "framework-c", "baseline", "structured_error", "failure"))
        extra["shape"] = "empty_error_text"
        self.bad_rows(self.rows + [extra])
        extra = copy.deepcopy(find(self.rows, "framework-c", "baseline", "structured_error", "failure"))
        extra["arm"] = "error_channel"
        self.bad_rows(self.rows + [extra])
        ctl = copy.deepcopy(find(self.rows, "framework-a", "baseline", "success_control", "control"))
        ctl["shape"] = "ordinary_error"
        self.bad_rows([ctl])

    def test_unhashable_references_are_invalid_input_not_crashes(self):
        for field in ("variant", "target", "shape", "arm", "config_id"):
            rows = copy.deepcopy(self.rows)
            rows[1][field] = ["x"]
            self.bad_rows(rows)
        for mutate in (lambda c: c["obligations"][0].update(target=["x"]),
                       lambda c: c["unsupported"][0].update(shape={"a": 1}),
                       lambda c: c["targets"][0]["variants"][1].update(fix_of=["baseline"])):
            c = load_campaign()
            mutate(c)
            with self.assertRaises(fia.AuditError):
                fia.validate_campaign(c)

    def test_raw_unicode_line_separator_inside_a_string_is_one_record(self):
        row = copy.deepcopy(self.rows[0])
        row["evidence"] = "receipt\u2028with-separator"
        index = fia.validate_observations(json.dumps(row, ensure_ascii=False) + "\n", self.camp)
        self.assertEqual(len(index), 1)

    def test_empty_and_malformed_observations_rejected(self):
        for text in ("", "\n\n", "{not json}\n", "[]\n", "42\n"):
            with self.assertRaises(fia.AuditError):
                fia.validate_observations(text, self.camp)

    def test_campaign_shape_errors_rejected(self):
        def mutated(fn):
            c = load_campaign()
            fn(c)
            with self.assertRaises(fia.AuditError):
                fia.validate_campaign(c)
        mutated(lambda c: c["unsupported"].clear())
        mutated(lambda c: c.update(layers=["wire"]))
        mutated(lambda c: c.update(shapes=["success_control"]))
        mutated(lambda c: c["targets"][0]["variants"][1].update(fix_of="missing"))
        mutated(lambda c: c["targets"][0]["variants"][1].update(fix_of="fix-first-serializer"))
        mutated(lambda c: c["targets"][1].update(error_channel="maybe"))
        mutated(lambda c: c["targets"][1].pop("version"))
        mutated(lambda c: c["obligations"][0].update(level="critical"))
        mutated(lambda c: c["obligations"][0].update(basis=""))
        mutated(lambda c: c["obligations"][0].update(required_layers=["wire"]))
        mutated(lambda c: c["obligations"].append(copy.deepcopy(c["obligations"][0])))
        mutated(lambda c: next(o for o in c["obligations"] if o["level"] == "conditional").update(condition_confirmed="no"))
        mutated(lambda c: c["obligations"][0].update(documented_projection="yes"))
        mutated(lambda c: next(o for o in c["obligations"] if o["level"] == "conditional").pop("condition"))
        mutated(lambda c: c["unsupported"][0].update(reason=""))
        mutated(lambda c: c.update(unexpected=1))
        mutated(lambda c: c["targets"].append(copy.deepcopy(c["targets"][0])))

    def test_expected_invalid_fixtures_parse_then_fail_for_the_intended_reason(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad-campaign.txt"
            c = load_campaign()
            c["unsupported"] = []
            bad.write_text(json.dumps(c), encoding="utf-8")
            parsed = json.loads(bad.read_text(encoding="utf-8"))
            self.assertIsInstance(parsed, dict)
            with self.assertRaises(fia.AuditError) as ctx:
                fia.validate_campaign(parsed)
            self.assertIn("neither an obligation nor an unsupported reason", str(ctx.exception))


class Template(unittest.TestCase):
    def test_shipped_template_is_a_valid_campaign(self):
        raw = json.loads((ROOT / "templates" / "campaign.json").read_text(encoding="utf-8"))
        camp = fia.validate_campaign(raw)
        self.assertEqual(len(camp["obligations"]), 3)
        self.assertEqual(camp["layers"][0], "wire")


class Cli(unittest.TestCase):
    def run_cli(self, *args, env=None):
        full_env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        return subprocess.run([sys.executable, "-B", str(SCRIPT), *args], capture_output=True, text=True, env=full_env, timeout=60)

    def base(self):
        return ["audit", "--campaign", str(FIX / "campaign.json"), "--observations", str(FIX / "observations.jsonl")]

    def test_exit_codes(self):
        self.assertEqual(self.run_cli(*self.base()).returncode, 0)
        self.assertEqual(self.run_cli(*self.base(), "--fail-on-violation").returncode, 1)
        self.assertEqual(self.run_cli(*self.base(), "--check-only").returncode, 0)
        proc = self.run_cli("audit", "--campaign", str(FIX / "missing.json"), "--observations", str(FIX / "observations.jsonl"))
        self.assertEqual(proc.returncode, 2)
        self.assertIn("cannot read", proc.stderr)

    def test_incomplete_report_exits_3(self):
        with tempfile.TemporaryDirectory() as tmp:
            rows = [r for r in load_rows() if r["arm"] != "control" or r["target"] != "framework-b"]
            obs = Path(tmp) / "obs.txt"
            obs.write_text(to_jsonl(rows), encoding="utf-8")
            proc = self.run_cli("audit", "--campaign", str(FIX / "campaign.json"), "--observations", str(obs), "--format", "md")
            self.assertEqual(proc.returncode, 3)
            self.assertIn("Complete: NO", proc.stdout)

    def test_out_is_private_atomic_and_write_failure_is_exit_2(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "report.json"
            proc = self.run_cli(*self.base(), "--out", str(out))
            self.assertEqual(proc.returncode, 0)
            self.assertEqual(proc.stdout, "")
            self.assertEqual(stat.S_IMODE(out.stat().st_mode), 0o600)
            self.assertTrue(json.loads(out.read_text(encoding="utf-8"))["complete"])
            self.assertEqual([p.name for p in Path(tmp).iterdir()], ["report.json"])
            proc = self.run_cli(*self.base(), "--out", str(Path(tmp) / "no-such-dir" / "r.json"))
            self.assertEqual(proc.returncode, 2)
            self.assertIn("I/O failure", proc.stderr)

    def test_markdown_matrix(self):
        proc = self.run_cli(*self.base(), "--format", "md")
        self.assertIn("| framework-a / fix-both-serializers | preserved | violation@outgoing | preserved |", proc.stdout)
        self.assertIn("candidate defect until the host contract is reviewed", proc.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=1)
