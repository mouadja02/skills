#!/usr/bin/env python3
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).parents[1] / "scripts" / "cost_per_task.py"


def run_cli(rows, *args, raw=None):
    with tempfile.TemporaryDirectory() as directory:
        usage = Path(directory) / "usage.jsonl"
        if raw is None:
            usage.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
        else:
            usage.write_text(raw, encoding="utf-8")
        return subprocess.run(
            [sys.executable, str(SCRIPT), str(usage), "--input-price", "2", "--output-price", "10", "--json", *args],
            capture_output=True,
            text=True,
            check=False,
        )


class CostPerTaskTests(unittest.TestCase):
    def test_valid_profile_groups_calls_and_preserves_task_outcome(self):
        rows = [
            {"task_id": "a", "success": True, "usage": {"input_tokens": 1000, "output_tokens": 100}},
            {"task_id": "a", "success": True, "usage": {"prompt_tokens": 1000, "completion_tokens": 100, "prompt_tokens_details": {"cached_tokens": 800}}},
            {"task_id": "b", "success": False, "batch": True, "usage": {"input_tokens": 500, "output_tokens": 50}},
        ]
        completed = run_cli(rows)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        result = json.loads(completed.stdout)
        self.assertEqual(result["requests"], 3)
        self.assertEqual(result["tasks"], 2)
        self.assertEqual(result["success_rate"], 0.5)
        self.assertIsNotNone(result["cost_per_successful_task"])

    def test_invalid_usage_shapes_and_numbers_fail_closed(self):
        fixtures = [
            ([{"usage": {}}], None, "no recognized token fields"),
            ([{"usage": {"input_tokens": -1}}], None, "non-negative integer"),
            ([{"usage": {"input_tokens": True}}], None, "non-negative integer"),
            ([{"usage": {"prompt_tokens": 1, "prompt_tokens_details": {"cached_tokens": 2}}}], None, "exceeds prompt_tokens"),
            ([{"usage": {"prompt_tokens": 1, "output_tokens": 1}}], None, "mixes OpenAI and Anthropic"),
            ([{"usage": []}], None, "expected an object"),
            (None, '{"usage":{"input_tokens":NaN}}\n', "non-finite JSON number"),
        ]
        for rows, raw, message in fixtures:
            with self.subTest(message=message):
                completed = run_cli(rows or [], raw=raw)
                self.assertEqual(completed.returncode, 2)
                self.assertIn(message, completed.stderr)

    def test_boolean_fields_and_task_outcomes_fail_closed(self):
        fixtures = [
            ({"batch": "false", "usage": {"input_tokens": 1}}, "batch: expected a boolean"),
            ({"success": "false", "usage": {"input_tokens": 1}}, "success: expected a boolean"),
            ({"success": None, "usage": {"input_tokens": 1}}, "success: expected a boolean"),
            ({"task_id": True, "usage": {"input_tokens": 1}}, "task_id: expected"),
        ]
        for row, message in fixtures:
            with self.subTest(message=message):
                completed = run_cli([row])
                self.assertEqual(completed.returncode, 2)
                self.assertIn(message, completed.stderr)

        completed = run_cli([
            {"task_id": "a", "success": True, "usage": {"input_tokens": 1}},
            {"task_id": "a", "success": False, "usage": {"input_tokens": 1}},
        ])
        self.assertEqual(completed.returncode, 2)
        self.assertIn("inconsistent success", completed.stderr)

    def test_invalid_prices_and_discounts_fail_closed(self):
        for args, message in [
            (("--input-price", "-1"), "finite non-negative"),
            (("--cache-read-mult", "nan"), "finite non-negative"),
            (("--batch-discount", "1.1"), "value from 0 to 1"),
        ]:
            with self.subTest(args=args):
                completed = run_cli([{"usage": {"input_tokens": 1}}], *args)
                self.assertEqual(completed.returncode, 2)
                self.assertIn(message, completed.stderr)


if __name__ == "__main__":
    unittest.main()
