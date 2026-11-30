#!/usr/bin/env python3
"""Fail-closed validator for a bounded RAG optimization campaign."""
import argparse
import json
import math
import re
import sys
from pathlib import Path

HEX = re.compile(r"^[0-9a-f]{64}$")
STATUSES = {"submitted", "failed", "rejected", "evaluated"}


def fail(message):
    raise ValueError(message)


def finite_number(value, name, minimum=0):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < minimum:
        fail(f"{name} must be a finite number >= {minimum}")


def load_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"), parse_constant=lambda x: fail(f"non-finite JSON value: {x}"))
    except (OSError, json.JSONDecodeError) as exc:
        fail(f"cannot read manifest: {exc}")


def load_jsonl(path):
    rows = []
    try:
        for number, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
            if not line.strip():
                fail(f"ledger line {number} is blank")
            value = None
            try:
                value = json.loads(line, parse_constant=lambda x: fail(f"non-finite JSON value: {x}"))
            except json.JSONDecodeError as exc:
                fail(f"ledger line {number} is invalid JSON: {exc}")
            if not isinstance(value, dict):
                fail(f"ledger line {number} must be an object")
            rows.append(value)
    except OSError as exc:
        fail(f"cannot read ledger: {exc}")
    if not rows:
        fail("ledger must contain at least one row")
    return rows


def validate(manifest, rows):
    if not isinstance(manifest, dict):
        fail("manifest must be an object")
    required = {"campaign_id", "manifest_sha256", "corpus_sha256", "public_case_ids", "hidden_case_ids", "evaluator_sha256", "baseline_checkpoint_sha256", "baseline_quality", "budgets", "promotion"}
    missing = required - manifest.keys()
    if missing:
        fail(f"manifest missing: {', '.join(sorted(missing))}")
    for key in ("manifest_sha256", "corpus_sha256", "evaluator_sha256", "baseline_checkpoint_sha256"):
        if not isinstance(manifest[key], str) or not HEX.fullmatch(manifest[key]):
            fail(f"{key} must be lowercase SHA-256")
    public, hidden = manifest["public_case_ids"], manifest["hidden_case_ids"]
    if not isinstance(public, list) or not public or not all(isinstance(x, str) and x for x in public):
        fail("public_case_ids must be a non-empty string list")
    if not isinstance(hidden, list) or not hidden or not all(isinstance(x, str) and x for x in hidden):
        fail("hidden_case_ids must be a non-empty string list")
    if len(set(public)) != len(public) or len(set(hidden)) != len(hidden) or set(public) & set(hidden):
        fail("public and hidden case IDs must be unique and disjoint")
    budgets, promotion = manifest["budgets"], manifest["promotion"]
    finite_number(manifest["baseline_quality"], "baseline_quality", 0)
    for key in ("max_trials", "max_seconds", "max_cost_usd"):
        finite_number(budgets.get(key), f"budgets.{key}", 0)
    if int(budgets["max_trials"]) != budgets["max_trials"] or budgets["max_trials"] < 1:
        fail("budgets.max_trials must be a positive integer")
    for key in ("min_quality", "min_delta", "max_p95_latency_ms", "max_cost_usd"):
        finite_number(promotion.get(key), f"promotion.{key}", 0)
    if len(rows) > budgets["max_trials"]:
        fail("ledger exceeds max_trials")
    seen_ids, seen_checkpoints, selected, eligible = set(), set(), [], []
    total_cost = 0.0
    total_seconds = 0.0
    for expected, row in enumerate(rows, 1):
        if row.get("sequence") != expected:
            fail("ledger sequence must start at 1 and be contiguous")
        if row.get("campaign_id") != manifest["campaign_id"] or row.get("manifest_sha256") != manifest["manifest_sha256"]:
            fail(f"row {expected} is not bound to the manifest")
        cid, checkpoint = row.get("candidate_id"), row.get("checkpoint_sha256")
        if not isinstance(cid, str) or not cid or cid in seen_ids:
            fail(f"row {expected} has missing or duplicate candidate_id")
        if not isinstance(checkpoint, str) or not HEX.fullmatch(checkpoint) or checkpoint in seen_checkpoints:
            fail(f"row {expected} has invalid or duplicate checkpoint_sha256")
        seen_ids.add(cid); seen_checkpoints.add(checkpoint)
        status = row.get("status")
        if status not in STATUSES:
            fail(f"row {expected} has invalid status")
        cost = row.get("cost_usd")
        if cost is not None:
            finite_number(cost, f"row {expected} cost_usd", 0); total_cost += cost
        elapsed = row.get("elapsed_seconds")
        finite_number(elapsed, f"row {expected} elapsed_seconds", 0)
        total_seconds += elapsed
        is_eligible = row.get("eligible")
        is_selected = row.get("selected")
        if not isinstance(is_eligible, bool) or not isinstance(is_selected, bool):
            fail(f"row {expected} eligible/selected must be booleans")
        if status != "evaluated" and (is_eligible or is_selected):
            fail(f"row {expected} is not evaluated but is eligible/selected")
        if status == "evaluated":
            for key in ("quality", "p95_latency_ms", "cost_usd"):
                finite_number(row.get(key), f"row {expected} {key}", 0)
            expected_eligible = bool(row.get("evidence_valid") is True and row.get("leakage_detected") is False and row["quality"] >= promotion["min_quality"] and row["quality"] >= manifest["baseline_quality"] + promotion["min_delta"] and row["p95_latency_ms"] <= promotion["max_p95_latency_ms"] and row["cost_usd"] <= promotion["max_cost_usd"])
            if is_eligible != expected_eligible:
                fail(f"row {expected} eligibility contradicts frozen gates")
        if is_eligible: eligible.append(row)
        if is_selected: selected.append(row)
    if total_cost > budgets["max_cost_usd"]:
        fail("ledger exceeds campaign cost budget")
    if total_seconds > budgets["max_seconds"]:
        fail("ledger exceeds campaign time budget")
    if len(selected) > 1:
        fail("more than one candidate is selected")
    if eligible:
        best = sorted(eligible, key=lambda r: (-r["quality"], r["cost_usd"], r["p95_latency_ms"], r["sequence"]))[0]
        if len(selected) != 1 or selected[0]["candidate_id"] != best["candidate_id"]:
            fail("selected candidate is not the best eligible checkpoint")
    elif selected:
        fail("an ineligible candidate is selected")
    return {"campaign_id": manifest["campaign_id"], "rows": len(rows), "eligible": len(eligible), "selected": selected[0]["candidate_id"] if selected else None, "total_cost_usd": total_cost, "total_elapsed_seconds": total_seconds}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--ledger", required=True)
    args = parser.parse_args()
    try:
        result = validate(load_json(args.manifest), load_jsonl(args.ledger))
        print(json.dumps({"valid": True, **result}, sort_keys=True), flush=True)
        return 0
    except (ValueError, KeyError, TypeError) as exc:
        print(json.dumps({"valid": False, "error": str(exc)}, sort_keys=True), flush=True)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
