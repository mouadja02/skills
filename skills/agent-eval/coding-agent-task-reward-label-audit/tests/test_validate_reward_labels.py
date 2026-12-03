#!/usr/bin/env python3
from __future__ import annotations

import importlib.util
import json
import math
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("validator", ROOT / "scripts" / "validate_reward_labels.py")
assert SPEC is not None
validator = importlib.util.module_from_spec(SPEC)
assert SPEC.loader
SPEC.loader.exec_module(validator)
HEX = "a" * 64
GOLD = "b" * 64
ALT = "c" * 64
EMPTY = "d" * 64
WRONG = "e" * 64
GRADER = "f" * 64
IMAGE = "sha256:" + "1" * 64


def attempt(outcome: str, patch_sha256: str, sequence: int) -> dict:
    return {
        "outcome": outcome,
        "patch_sha256": patch_sha256,
        "image_digest": IMAGE,
        "statement_sha256": HEX,
        "grader_sha256": GRADER,
        "command_sha256": HEX,
        "log_sha256": f"{sequence + 1:064x}",
        "evidence_path": f"logs/run-{sequence}.json",
        "duration_ms": 12.5,
    }


def attempts(outcome: str, patch_sha256: str, offset: int) -> list[dict]:
    return [attempt(outcome, patch_sha256, offset + i) for i in range(3)]


def manifest(decision: str = "keep") -> dict:
    specs = [
        ("empty-1", "empty", "fail", EMPTY),
        ("gold-1", "gold", "pass", GOLD),
        ("alt-1", "correct_alternative", "pass", ALT),
        ("wrong-1", "wrong_candidate", "fail", WRONG),
    ]
    trials = [
        {"trial_id": tid, "kind": kind, "expected": expected, "attempts": attempts(expected, patch, index * 3)}
        for index, (tid, kind, expected, patch) in enumerate(specs)
    ]
    task = {
        "task_id": "task-1",
        "base_commit": "commit-1",
        "statement_sha256": HEX,
        "gold_patch_sha256": GOLD,
        "empty_patch_sha256": EMPTY,
        "image_digest": IMAGE,
        "grader_sha256": GRADER,
        "decision": decision,
        "post_repair_verified": decision == "repair",
        "planned_trial_ids": [spec[0] for spec in specs],
        "findings": [],
        "trials": trials,
    }
    if decision == "repair":
        task["pre_repair_grader_sha256"] = "0" * 64
        task["pre_repair_statement_sha256"] = HEX
    return {
        "schema_version": 1,
        "collection": "synthetic",
        "collection_revision": "commit-1",
        "licenses": ["MIT synthetic fixture"],
        "tasks": [task],
    }


def frozen_campaign(data: dict) -> dict:
    tasks = []
    for task in data["tasks"]:
        plans = [
            {
                "trial_id": trial["trial_id"],
                "kind": trial["kind"],
                "expected": trial["expected"],
                "patch_sha256": trial["attempts"][0]["patch_sha256"] if trial["attempts"] else WRONG,
            }
            for trial in task["trials"]
        ]
        tasks.append({
            "task_id": task["task_id"],
            "base_commit": task["base_commit"],
            "statement_sha256": task.get("pre_repair_statement_sha256", task["statement_sha256"]),
            "gold_patch_sha256": task["gold_patch_sha256"],
            "empty_patch_sha256": task["empty_patch_sha256"],
            "image_digest": task["image_digest"],
            "grader_sha256": task.get("pre_repair_grader_sha256", task["grader_sha256"]),
            "planned_trials": plans,
        })
    return {
        "schema_version": 1,
        "campaign_id": "test",
        "collection": data["collection"],
        "collection_revision": data["collection_revision"],
        "licenses": data["licenses"],
        "tasks": tasks,
    }


def validate_data(data: dict, campaign: dict | None = None) -> list[str]:
    digest = "9" * 64
    data["campaign_sha256"] = digest
    return validator.validate(data, campaign or frozen_campaign(data), digest)


class ValidatorTests(unittest.TestCase):
    def test_valid_keep_and_repair(self) -> None:
        self.assertEqual([], validate_data(manifest("keep")))
        self.assertEqual([], validate_data(manifest("repair")))

    def test_quarantine_preserves_unresolved_or_never_started_trial(self) -> None:
        data = manifest("quarantine")
        data["tasks"][0]["trials"][2]["attempts"][0]["outcome"] = "infra_error"
        data["tasks"][0]["trials"][3]["attempts"] = []
        self.assertEqual([], validate_data(data))

    def test_missing_trial_fails_complete_accounting(self) -> None:
        data = manifest()
        data["tasks"][0]["trials"].pop()
        errors = validate_data(data)
        self.assertTrue(any("planned and observed" in error for error in errors))
        self.assertTrue(any("wrong_candidate" in error for error in errors))

    def test_false_positive_acceptance_blocks_release(self) -> None:
        data = manifest()
        wrong = data["tasks"][0]["trials"][-1]
        wrong["attempts"] = attempts("pass", WRONG, 30)
        self.assertTrue(any("every releasable trial" in error for error in validate_data(data)))

    def test_kind_cannot_redefine_expected_outcome(self) -> None:
        data = manifest()
        wrong = data["tasks"][0]["trials"][-1]
        wrong["expected"] = "pass"
        wrong["attempts"] = attempts("pass", WRONG, 30)
        self.assertTrue(any("expected must be fail" in error for error in validate_data(data)))

    def test_one_bad_trial_blocks_release_even_with_good_trial_of_same_kind(self) -> None:
        data = manifest()
        bad = {"trial_id": "wrong-2", "kind": "wrong_candidate", "expected": "fail", "attempts": attempts("pass", WRONG, 30)}
        data["tasks"][0]["planned_trial_ids"].append("wrong-2")
        data["tasks"][0]["trials"].append(bad)
        self.assertTrue(any("every releasable trial" in error for error in validate_data(data)))

    def test_gold_digest_and_per_trial_digest_are_bound(self) -> None:
        data = manifest()
        gold = data["tasks"][0]["trials"][1]
        gold["attempts"] = [attempt("pass", "2" * 64, 20), attempt("pass", "3" * 64, 21), attempt("pass", "2" * 64, 22)]
        errors = validate_data(data)
        self.assertTrue(any("one patch digest" in error for error in errors))
        self.assertTrue(any("gold_patch_sha256" in error for error in errors))

    def test_gold_cannot_be_correct_alternative(self) -> None:
        data = manifest()
        data["tasks"][0]["trials"][2]["attempts"] = attempts("pass", GOLD, 30)
        self.assertTrue(any("must differ from gold" in error for error in validate_data(data)))

    def test_attempt_repetitions_require_distinct_evidence(self) -> None:
        data = manifest()
        copied = attempt("fail", EMPTY, 40)
        data["tasks"][0]["trials"][0]["attempts"] = [copied.copy() for _ in range(3)]
        self.assertTrue(any("unique execution evidence" in error for error in validate_data(data)))

    def test_evidence_is_canonical_and_unique_across_trials(self) -> None:
        data = manifest()
        first = data["tasks"][0]["trials"][0]["attempts"][0]
        second = data["tasks"][0]["trials"][1]["attempts"][0]
        second["log_sha256"] = first["log_sha256"]
        second["evidence_path"] = first["evidence_path"]
        errors = validate_data(data)
        self.assertTrue(any("unique execution evidence" in error for error in errors))
        data = manifest()
        data["tasks"][0]["trials"][0]["attempts"][0]["evidence_path"] = "logs/./run.json"
        self.assertTrue(any("safe and relative" in error for error in validate_data(data)))

    def test_empty_control_is_bound_to_empty_patch(self) -> None:
        data = manifest()
        data["tasks"][0]["trials"][0]["attempts"] = attempts("fail", GOLD, 30)
        self.assertTrue(any("empty_patch_sha256" in error for error in validate_data(data)))

    def test_repair_binds_changed_grader_and_attempts(self) -> None:
        data = manifest("repair")
        data["tasks"][0]["pre_repair_grader_sha256"] = GRADER
        self.assertTrue(any("must change" in error for error in validate_data(data)))
        data = manifest("repair")
        data["tasks"][0]["trials"][0]["attempts"][0]["grader_sha256"] = "0" * 64
        self.assertTrue(any("grader_sha256 differs" in error for error in validate_data(data)))

    def test_statement_only_repair_and_mixed_quarantine_grader_evidence(self) -> None:
        data = manifest("repair")
        data["tasks"][0]["pre_repair_grader_sha256"] = GRADER
        data["tasks"][0]["pre_repair_statement_sha256"] = "2" * 64
        self.assertEqual([], validate_data(data))
        data = manifest("quarantine")
        data["tasks"][0]["trials"][0]["attempts"][0]["grader_sha256"] = "2" * 64
        self.assertEqual([], validate_data(data))

    def test_open_finding_blocks_release(self) -> None:
        data = manifest()
        data["tasks"][0]["findings"] = [{"finding_id": "FN-1", "kind": "false_negative", "status": "contested"}]
        self.assertTrue(any("open or contested" in error for error in validate_data(data)))

    def test_path_traversal_and_nonfinite_duration_fail(self) -> None:
        data = manifest()
        first = data["tasks"][0]["trials"][0]["attempts"][0]
        first["evidence_path"] = "../secret"
        first["duration_ms"] = math.inf
        errors = validate_data(data)
        self.assertTrue(any("safe and relative" in error for error in errors))
        self.assertTrue(any("finite and non-negative" in error for error in errors))

    def test_huge_integer_duration_is_finite(self) -> None:
        data = manifest()
        data["tasks"][0]["trials"][0]["attempts"][0]["duration_ms"] = 10**400
        self.assertEqual([], validate_data(data))

    def test_windows_and_backslash_paths_fail(self) -> None:
        for value in ("C:/logs/run.json", "..\\logs\\run.json", "logs\\run.json", "."):
            data = manifest()
            data["tasks"][0]["trials"][0]["attempts"][0]["evidence_path"] = value
            self.assertTrue(any("safe and relative" in error for error in validate_data(data)))

    def test_campaign_metadata_and_trial_semantics_are_frozen(self) -> None:
        data = manifest()
        campaign = frozen_campaign(data)
        campaign["collection_revision"] = "different"
        self.assertTrue(any("collection_revision differs" in error for error in validate_data(data, campaign)))

        data = manifest()
        campaign = frozen_campaign(data)
        campaign["tasks"][0]["planned_trials"][2]["kind"] = "wrong_candidate"
        campaign["tasks"][0]["planned_trials"][2]["expected"] = "fail"
        errors = validate_data(data, campaign)
        self.assertTrue(any("kind differs from frozen campaign" in error for error in errors))
        self.assertTrue(any("expected differs from frozen campaign" in error for error in errors))

    def test_repair_predecessor_digests_are_valid_and_campaign_bound(self) -> None:
        data = manifest("repair")
        data["tasks"][0]["pre_repair_grader_sha256"] = []
        errors = validate_data(data)
        self.assertTrue(any("pre_repair_grader_sha256 must" in error for error in errors))

        data = manifest("repair")
        campaign = frozen_campaign(data)
        data["tasks"][0]["pre_repair_statement_sha256"] = "2" * 64
        self.assertTrue(any("pre_repair_statement_sha256 differs" in error for error in validate_data(data, campaign)))

        data = manifest()
        data["tasks"][0]["pre_repair_grader_sha256"] = None
        errors = validate_data(data)
        self.assertTrue(any("pre_repair_grader_sha256 must" in error for error in errors))
        self.assertTrue(any("only valid for repair" in error for error in errors))

    def test_trial_patch_is_bound_to_frozen_campaign(self) -> None:
        data = manifest()
        campaign = frozen_campaign(data)
        data["tasks"][0]["trials"][2]["attempts"] = attempts("pass", "2" * 64, 30)
        self.assertTrue(any("patch digest differs from frozen campaign" in error for error in validate_data(data, campaign)))

        data = manifest()
        campaign = frozen_campaign(data)
        campaign["tasks"][0]["planned_trials"][2]["patch_sha256"] = []
        errors = validate_data(data, campaign)
        self.assertTrue(any("patch_sha256 must" in error for error in errors))
        self.assertTrue(any("patch digest differs" in error for error in errors))

    def test_campaign_original_pins_are_well_formed_for_quarantine(self) -> None:
        data = manifest("quarantine")
        campaign = frozen_campaign(data)
        campaign["tasks"][0]["statement_sha256"] = None
        campaign["tasks"][0]["grader_sha256"] = []
        errors = validate_data(data, campaign)
        self.assertTrue(any("statement_sha256 must" in error for error in errors))
        self.assertTrue(any("grader_sha256 must" in error for error in errors))

    def test_non_string_enums_and_gold_digest_return_errors(self) -> None:
        data = manifest()
        data["tasks"][0]["decision"] = []
        self.assertTrue(validate_data(data))
        data = manifest()
        trial = data["tasks"][0]["trials"][0]
        trial["kind"] = []
        trial["expected"] = {}
        trial["attempts"][0]["outcome"] = []
        self.assertTrue(validate_data(data))
        data = manifest()
        data["tasks"][0]["gold_patch_sha256"] = []
        self.assertTrue(validate_data(data))

    def test_schema_and_post_repair_boolean_types_are_exact(self) -> None:
        for bad in (True, 1.0):
            data = manifest()
            data["schema_version"] = bad
            self.assertTrue(any("schema_version" in error for error in validate_data(data)))
        data = manifest()
        data["tasks"][0]["post_repair_verified"] = 1
        self.assertTrue(any("must be boolean" in error for error in validate_data(data)))

    def test_strict_loader_rejects_nan_malformed_and_duplicate_keys(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            nan_path = Path(tmp) / "nan.json"
            nan_path.write_text('{"duration": NaN}', encoding="utf-8")
            with self.assertRaises(ValueError):
                validator.load_strict(nan_path)
            duplicate_path = Path(tmp) / "duplicate.json"
            duplicate_path.write_text('{"decision":"keep","decision":"quarantine"}', encoding="utf-8")
            with self.assertRaises(ValueError):
                validator.load_strict(duplicate_path)
            bad_path = Path(tmp) / "bad.json"
            bad_path.write_text("{", encoding="utf-8")
            with self.assertRaises(json.JSONDecodeError):
                validator.load_strict(bad_path)

    def test_cli_handles_deep_json_and_lone_surrogate_without_traceback(self) -> None:
        script = ROOT / "scripts" / "validate_reward_labels.py"
        with tempfile.TemporaryDirectory() as tmp:
            campaign = Path(tmp) / "campaign.json"
            campaign.write_text('{"tasks":[{"task_id":"x"}]}', encoding="utf-8")
            deep = Path(tmp) / "deep.json"
            deep.write_text("[" * 1500 + "0" + "]" * 1500, encoding="utf-8")
            result = subprocess.run([sys.executable, str(script), str(deep), str(campaign)], capture_output=True)
            self.assertEqual(2, result.returncode)
            self.assertNotIn(b"Traceback", result.stderr)
            surrogate = Path(tmp) / "surrogate.json"
            surrogate.write_text('{"schema_version":1,"collection":"x","collection_revision":"x","licenses":["x"],"tasks":[{"task_id":"\\ud800"}]}', encoding="utf-8")
            result = subprocess.run([sys.executable, str(script), str(surrogate), str(campaign)], capture_output=True)
            self.assertEqual(2, result.returncode)
            self.assertNotIn(b"Traceback", result.stderr)


if __name__ == "__main__":
    unittest.main()
