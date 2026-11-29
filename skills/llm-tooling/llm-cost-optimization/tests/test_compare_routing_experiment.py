#!/usr/bin/env python3
import importlib.util
import json
import math
import tempfile
import types
import unittest
from pathlib import Path

SCRIPT = Path(__file__).parents[1] / "scripts" / "compare_routing_experiment.py"
spec = importlib.util.spec_from_file_location("compare_routing_experiment", SCRIPT)
assert spec is not None and spec.loader is not None
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class Args(types.SimpleNamespace):
    input_price = 2.0
    output_price = 10.0
    cache_read_mult = 0.1
    cache_write_mult = 1.25
    batch_discount = 0.5
    baseline_arm = "baseline"
    quality_tolerance = 0.0


def record(arm, task, trial, role, success, input_tokens=1000, output_tokens=100, model=None):
    value = {
        "arm": arm,
        "task_id": task,
        "trial": trial,
        "role": role,
        "success": success,
        "usage": {"input_tokens": input_tokens, "output_tokens": output_tokens},
    }
    if model:
        value["selected_model"] = model
    return value


class CompareRoutingExperimentTests(unittest.TestCase):
    def test_matched_arms_include_router_cost_and_decision(self):
        rows = []
        for arm in ("baseline", "candidate"):
            for trial in (1, 2):
                for task in ("a", "b"):
                    success = not (task == "b" and trial == 1)
                    if arm == "candidate":
                        rows.append(record(arm, task, trial, "router", success, 100, 10))
                        rows.append(record(arm, task, trial, "answer", success, 500, 50, "small"))
                    else:
                        rows.append(record(arm, task, trial, "answer", success, 1000, 100, "large"))
        result = module.analyze(rows, {"a", "b"}, Args())
        self.assertEqual(result["arms"]["candidate"]["calls_by_role"], {"answer": 4, "router": 4})
        self.assertGreater(result["arms"]["candidate"]["cost_by_role_usd"]["router"], 0)
        self.assertTrue(result["arms"]["candidate"]["routing_evidence_complete"])
        self.assertEqual(result["arms"]["candidate"]["selected_model_calls_by_role"]["answer"], {"small": 4})
        self.assertTrue(result["decisions"]["candidate"]["pareto_eligible"])

    def test_missing_heldout_task_fails_closed(self):
        rows = [record("baseline", "a", 1, "answer", True), record("candidate", "a", 1, "answer", True)]
        with self.assertRaisesRegex(ValueError, "task set mismatch"):
            module.analyze(rows, {"a", "b"}, Args())

    def test_mismatched_trials_fail_closed(self):
        rows = [
            record("baseline", "a", 1, "answer", True),
            record("baseline", "a", 2, "answer", True),
            record("candidate", "a", 1, "answer", True),
        ]
        with self.assertRaisesRegex(ValueError, "do not match baseline"):
            module.analyze(rows, {"a"}, Args())

    def test_inconsistent_task_outcome_fails_closed(self):
        rows = [record("baseline", "a", 1, "router", True), record("baseline", "a", 1, "answer", False)]
        with self.assertRaisesRegex(ValueError, "inconsistent success"):
            module.analyze(rows, {"a"}, Args())

    def test_nonfinite_and_invalid_tokens_fail_closed(self):
        row = record("baseline", "a", 1, "answer", True)
        row["usage"]["input_tokens"] = -1
        with self.assertRaisesRegex(ValueError, "non-negative integer"):
            module.analyze([row], {"a"}, Args())
        with self.assertRaisesRegex(ValueError, "non-finite JSON number"):
            module.strict_json('{"x":NaN}', "fixture")
        with self.assertRaisesRegex(ValueError, "finite non-negative"):
            module.finite_nonnegative(math.inf, "price")
        empty = record("baseline", "a", 1, "answer", True)
        empty["usage"] = {}
        with self.assertRaisesRegex(ValueError, "no recognized token fields"):
            module.analyze([empty], {"a"}, Args())

    def test_manifest_rejects_duplicates(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "tasks.json"
            path.write_text(json.dumps(["a", "a"]), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "duplicate"):
                module.load_manifest(path)

    def test_non_boolean_batch_fails_closed(self):
        row = record("baseline", "a", 1, "answer", True)
        row["batch"] = "false"
        with self.assertRaisesRegex(ValueError, "expected a boolean"):
            module.analyze([row], {"a"}, Args())


if __name__ == "__main__":
    unittest.main()
