#!/usr/bin/env python3
import copy
import importlib.util
import json
import math
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("validator", ROOT / "scripts" / "validate_campaign.py")
assert spec is not None and spec.loader is not None
validator = importlib.util.module_from_spec(spec); spec.loader.exec_module(validator)
H = "a" * 64


def manifest():
    return {"campaign_id":"x","manifest_sha256":H,"corpus_sha256":"b"*64,"public_case_ids":["d1"],"hidden_case_ids":["h1"],"evaluator_sha256":"c"*64,"baseline_checkpoint_sha256":"d"*64,"baseline_quality":0.75,"budgets":{"max_trials":4,"max_seconds":3600,"max_cost_usd":20},"promotion":{"min_quality":0.78,"min_delta":0.03,"max_p95_latency_ms":900,"max_cost_usd":10}}


def row(seq, cid, quality, eligible, selected=False, leak=False, evidence=True, cost=4):
    return {"sequence":seq,"campaign_id":"x","manifest_sha256":H,"candidate_id":cid,"checkpoint_sha256":f"{seq:064x}","parent_checkpoint_sha256":"d"*64,"status":"evaluated","quality":quality,"p95_latency_ms":800,"cost_usd":cost,"elapsed_seconds":100,"evidence_valid":evidence,"leakage_detected":leak,"eligible":eligible,"selected":selected,"reason":"fixture"}


class ValidationTests(unittest.TestCase):
    def test_best_valid_not_latest(self):
        rows=[row(1,"c1",.81,True,True),row(2,"c2",.79,True)]
        self.assertEqual(validator.validate(manifest(),rows)["selected"],"c1")

    def test_leaked_high_score_is_ineligible(self):
        rows=[row(1,"leak",.99,False,leak=True),row(2,"clean",.80,True,True)]
        self.assertEqual(validator.validate(manifest(),rows)["selected"],"clean")

    def test_rejects_wrong_selection(self):
        rows=[row(1,"best",.85,True),row(2,"latest",.80,True,True)]
        with self.assertRaisesRegex(ValueError,"best eligible"):
            validator.validate(manifest(),rows)

    def test_rejects_overlap_and_nan(self):
        m=manifest(); m["hidden_case_ids"]=["d1"]
        with self.assertRaises(ValueError): validator.validate(m,[row(1,"c",.8,True,True)])
        m=manifest(); rows=[row(1,"c",math.nan,False)]
        with self.assertRaises(ValueError): validator.validate(m,rows)

    def test_rejects_missing_trial_and_budget_overrun(self):
        rows=[row(2,"c",.8,True,True)]
        with self.assertRaises(ValueError): validator.validate(manifest(),rows)
        m=manifest(); m["budgets"]["max_cost_usd"]=3
        with self.assertRaisesRegex(ValueError,"cost budget"):
            validator.validate(m,[row(1,"c",.8,True,True,cost=4)])
        m=manifest(); m["budgets"]["max_seconds"]=50
        with self.assertRaisesRegex(ValueError,"time budget"):
            validator.validate(m,[row(1,"c",.8,True,True)])

    def test_cli_parse_failure_is_fail_closed(self):
        with tempfile.TemporaryDirectory() as td:
            p=Path(td)/"bad.json"; p.write_text('{"x": NaN}')
            with self.assertRaises(ValueError): validator.load_json(p)


if __name__ == "__main__": unittest.main()
