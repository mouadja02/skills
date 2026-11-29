#!/usr/bin/env python3
"""Compare matched LLM-routing experiment arms from call-level JSONL.

Every record must identify arm, task_id, trial, role, success, and usage. Prices
are supplied at runtime. The held-out task manifest is mandatory so a missing
failed task cannot silently improve an arm.
"""

import argparse
import json
import math
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROLES = {"answer", "escalation", "router", "retry", "repair"}
TOKEN_FIELDS = ("input", "output", "cache_read", "cache_write")


def fail(message):
    raise ValueError(message)


def strict_json(text, source):
    try:
        return json.loads(text, parse_constant=lambda value: fail(f"{source}: non-finite JSON number {value}"))
    except json.JSONDecodeError as err:
        fail(f"{source}: not valid JSON ({err.msg})")


def nonnegative_int(value, label):
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        fail(f"{label}: expected a non-negative integer")
    return value


def finite_nonnegative(value, label):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        fail(f"{label}: expected a finite non-negative number")
    return float(value)


def tokens(record, label):
    usage = record.get("usage")
    if not isinstance(usage, dict):
        fail(f"{label}.usage: expected an object")
    if "prompt_tokens" in usage or "completion_tokens" in usage:
        details = usage.get("prompt_tokens_details") or {}
        if not isinstance(details, dict):
            fail(f"{label}.usage.prompt_tokens_details: expected an object")
        prompt = nonnegative_int(usage.get("prompt_tokens", 0), f"{label}.usage.prompt_tokens")
        cached = nonnegative_int(details.get("cached_tokens", 0), f"{label}.usage.prompt_tokens_details.cached_tokens")
        if cached > prompt:
            fail(f"{label}: cached_tokens exceeds prompt_tokens")
        return {"input": prompt - cached, "output": nonnegative_int(usage.get("completion_tokens", 0), f"{label}.usage.completion_tokens"), "cache_read": cached, "cache_write": 0}
    if not any(key in usage for key in ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")):
        fail(f"{label}.usage: no recognized token fields")
    return {
        "input": nonnegative_int(usage.get("input_tokens", 0), f"{label}.usage.input_tokens"),
        "output": nonnegative_int(usage.get("output_tokens", 0), f"{label}.usage.output_tokens"),
        "cache_read": nonnegative_int(usage.get("cache_read_input_tokens", 0), f"{label}.usage.cache_read_input_tokens"),
        "cache_write": nonnegative_int(usage.get("cache_creation_input_tokens", 0), f"{label}.usage.cache_creation_input_tokens"),
    }


def load_manifest(path):
    data = strict_json(Path(path).read_text(encoding="utf-8"), str(path))
    if not isinstance(data, list):
        fail(f"{path}: expected a non-empty JSON array of task-id strings")
    if not data or any(not isinstance(item, str) or not item for item in data):
        fail(f"{path}: expected a non-empty JSON array of task-id strings")
    if len(data) != len(set(data)):
        fail(f"{path}: duplicate task ids")
    return set(data)


def load_calls(path):
    records = []
    for number, raw in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
        if not raw.strip():
            continue
        value = strict_json(raw, f"{path}:{number}")
        if not isinstance(value, dict):
            fail(f"{path}:{number}: expected an object")
        records.append(value)
    if not records:
        fail(f"{path}: no call records")
    return records


def call_cost(t, args, batch):
    value = (
        t["input"] * args.input_price
        + t["output"] * args.output_price
        + t["cache_read"] * args.input_price * args.cache_read_mult
        + t["cache_write"] * args.input_price * args.cache_write_mult
    ) / 1_000_000
    return value * (1 - args.batch_discount) if batch else value


def analyze(records, expected_tasks, args):
    tasks = {}
    arm_trials = defaultdict(set)
    arm_totals = defaultdict(lambda: {"cost": 0.0, "roles": Counter(), "role_cost": defaultdict(float), "tokens": Counter(), "models_by_role": defaultdict(Counter), "routing_evidence_complete": True})

    for index, record in enumerate(records, 1):
        label = f"record {index}"
        arm = record.get("arm")
        task_id = record.get("task_id")
        trial = record.get("trial")
        role = record.get("role")
        success = record.get("success")
        if not isinstance(arm, str) or not arm:
            fail(f"{label}.arm: expected a non-empty string")
        if not isinstance(task_id, str) or not task_id:
            fail(f"{label}.task_id: expected a non-empty string")
        if isinstance(trial, bool) or not isinstance(trial, (str, int)) or str(trial) == "":
            fail(f"{label}.trial: expected a non-empty string or integer")
        if role not in ROLES:
            fail(f"{label}.role: expected one of {sorted(ROLES)}")
        if not isinstance(success, bool):
            fail(f"{label}.success: expected a boolean task outcome")
        t = tokens(record, label)
        key = (arm, str(trial), task_id)
        previous = tasks.setdefault(key, success)
        if previous is not success:
            fail(f"{label}: inconsistent success values for {key}")
        arm_trials[arm].add(str(trial))
        total = arm_totals[arm]
        batch = record.get("batch", False)
        if not isinstance(batch, bool):
            fail(f"{label}.batch: expected a boolean")
        cost = call_cost(t, args, batch)
        total["cost"] += cost
        total["roles"][role] += 1
        total["role_cost"][role] += cost
        total["tokens"].update(t)
        model = record.get("selected_model")
        if model is not None:
            if not isinstance(model, str) or not model:
                fail(f"{label}.selected_model: expected a non-empty string")
            total["models_by_role"][role][model] += 1
        elif role in {"answer", "escalation", "retry"}:
            total["routing_evidence_complete"] = False

    if args.baseline_arm not in arm_trials:
        fail(f"baseline arm {args.baseline_arm!r} is absent")
    baseline_trials = arm_trials[args.baseline_arm]
    for arm, trials in arm_trials.items():
        if trials != baseline_trials:
            fail(f"arm {arm!r}: trials {sorted(trials)} do not match baseline {sorted(baseline_trials)}")
        for trial in trials:
            observed = {task for candidate, candidate_trial, task in tasks if candidate == arm and candidate_trial == trial}
            if observed != expected_tasks:
                fail(f"arm {arm!r} trial {trial!r}: task set mismatch; missing={sorted(expected_tasks - observed)}, extra={sorted(observed - expected_tasks)}")

    arms = {}
    for arm in sorted(arm_trials):
        total = arm_totals[arm]
        outcomes = [success for (candidate, _, _), success in tasks.items() if candidate == arm]
        successes = sum(outcomes)
        cost_per_success = total["cost"] / successes if successes else None
        prompt = total["tokens"]["input"] + total["tokens"]["cache_read"] + total["tokens"]["cache_write"]
        arms[arm] = {
            "calls": sum(total["roles"].values()),
            "task_attempts": len(outcomes),
            "successful_task_attempts": successes,
            "success_rate": round(successes / len(outcomes), 6),
            "cost_usd": round(total["cost"], 6),
            "cost_per_successful_task_usd": round(cost_per_success, 6) if cost_per_success is not None else None,
            "calls_by_role": dict(sorted(total["roles"].items())),
            "cost_by_role_usd": {key: round(value, 6) for key, value in sorted(total["role_cost"].items())},
            "cache_hit_rate": round(total["tokens"]["cache_read"] / prompt, 6) if prompt else 0.0,
            "selected_model_calls_by_role": {
                role: dict(sorted(models.items())) for role, models in sorted(total["models_by_role"].items())
            },
            "routing_evidence_complete": total["routing_evidence_complete"],
        }

    baseline = arms[args.baseline_arm]
    decisions = {}
    for arm, metrics in arms.items():
        if arm == args.baseline_arm:
            continue
        quality_floor = metrics["success_rate"] >= baseline["success_rate"] - args.quality_tolerance
        lower_cost = metrics["cost_per_successful_task_usd"] is not None and baseline["cost_per_successful_task_usd"] is not None and metrics["cost_per_successful_task_usd"] < baseline["cost_per_successful_task_usd"]
        decisions[arm] = {"meets_quality_floor": quality_floor, "lower_cost_per_successful_task": lower_cost, "pareto_eligible": quality_floor and lower_cost}

    return {"baseline_arm": args.baseline_arm, "heldout_tasks": len(expected_tasks), "trials": sorted(baseline_trials), "quality_tolerance": args.quality_tolerance, "arms": arms, "decisions": decisions}


def main():
    parser = argparse.ArgumentParser(description=(__doc__ or "Compare routing experiment arms.").split("\n\n")[0])
    parser.add_argument("calls_file")
    parser.add_argument("--task-manifest", required=True)
    parser.add_argument("--baseline-arm", default="baseline")
    parser.add_argument("--input-price", type=float, required=True)
    parser.add_argument("--output-price", type=float, required=True)
    parser.add_argument("--cache-read-mult", type=float, default=0.1)
    parser.add_argument("--cache-write-mult", type=float, default=1.25)
    parser.add_argument("--batch-discount", type=float, default=0.5)
    parser.add_argument("--quality-tolerance", type=float, default=0.0)
    args = parser.parse_args()
    try:
        for name in ("input_price", "output_price", "cache_read_mult", "cache_write_mult", "batch_discount", "quality_tolerance"):
            setattr(args, name, finite_nonnegative(getattr(args, name), f"--{name.replace('_', '-')}"))
        if args.batch_discount > 1:
            fail("--batch-discount: expected a value from 0 to 1")
        if args.quality_tolerance > 1:
            fail("--quality-tolerance: expected a value from 0 to 1")
        result = analyze(load_calls(args.calls_file), load_manifest(args.task_manifest), args)
        print(json.dumps(result, indent=2, sort_keys=True, allow_nan=False))
    except (OSError, ValueError) as err:
        print(err, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
