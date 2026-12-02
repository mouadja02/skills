#!/usr/bin/env python3
"""Cost per completed task from LLM usage logs, with what-if levers.

Reads JSON Lines, one API response's usage per line. Recognised fields:
  Anthropic: input_tokens, output_tokens, cache_read_input_tokens, cache_creation_input_tokens
  OpenAI:    prompt_tokens, completion_tokens, prompt_tokens_details.cached_tokens
  Optional:  task_id (groups requests into one task), success (true/false), batch (true/false)
A line may hold the usage object directly or under a "usage" key.

Prices are per million tokens and must come from the provider's current pricing page; nothing is
hard-coded. Cache multipliers default to Anthropic's documented 5-minute-TTL write (1.25x) and a
0.1x read; pass the values for your model and provider.

Usage:
  python3 cost_per_task.py usage.jsonl --input-price 2 --output-price 10 \
      [--cache-read-mult 0.1] [--cache-write-mult 1.25] [--batch-discount 0.5] [--json]

Standard library only.
"""

import argparse
import json
import math
import sys
from collections import defaultdict

TOKEN_FIELDS = (
    "prompt_tokens",
    "completion_tokens",
    "input_tokens",
    "output_tokens",
    "cache_read_input_tokens",
    "cache_creation_input_tokens",
)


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
    usage = record.get("usage", record)
    if not isinstance(usage, dict):
        fail(f"{label}.usage: expected an object")
    if not any(field in usage for field in TOKEN_FIELDS):
        fail(f"{label}.usage: no recognized token fields")

    has_openai = any(field in usage for field in ("prompt_tokens", "completion_tokens"))
    has_anthropic = any(field in usage for field in ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))
    if has_openai and has_anthropic:
        fail(f"{label}.usage: mixes OpenAI and Anthropic token fields")

    if has_openai:
        details = usage.get("prompt_tokens_details") or {}
        if not isinstance(details, dict):
            fail(f"{label}.usage.prompt_tokens_details: expected an object")
        prompt = nonnegative_int(usage.get("prompt_tokens", 0), f"{label}.usage.prompt_tokens")
        cached = nonnegative_int(details.get("cached_tokens", 0), f"{label}.usage.prompt_tokens_details.cached_tokens")
        if cached > prompt:
            fail(f"{label}: cached_tokens exceeds prompt_tokens")
        return {
            "input": prompt - cached,
            "output": nonnegative_int(usage.get("completion_tokens", 0), f"{label}.usage.completion_tokens"),
            "cache_read": cached,
            "cache_write": 0,
        }

    return {
        "input": nonnegative_int(usage.get("input_tokens", 0), f"{label}.usage.input_tokens"),
        "output": nonnegative_int(usage.get("output_tokens", 0), f"{label}.usage.output_tokens"),
        "cache_read": nonnegative_int(usage.get("cache_read_input_tokens", 0), f"{label}.usage.cache_read_input_tokens"),
        "cache_write": nonnegative_int(usage.get("cache_creation_input_tokens", 0), f"{label}.usage.cache_creation_input_tokens"),
    }


def cost(token_counts, args, batch=False):
    value = (
        token_counts["input"] * args.input_price
        + token_counts["cache_write"] * args.input_price * args.cache_write_mult
        + token_counts["cache_read"] * args.input_price * args.cache_read_mult
        + token_counts["output"] * args.output_price
    ) / 1_000_000
    return value * (1 - args.batch_discount) if batch else value


def load(path):
    records = []
    with open(path, encoding="utf-8") as handle:
        for number, line in enumerate(handle, 1):
            if not line.strip():
                continue
            value = strict_json(line, f"{path}:{number}")
            if not isinstance(value, dict):
                fail(f"{path}:{number}: expected an object")
            records.append(value)
    if not records:
        fail(f"{path}: no usage records")
    return records


def analyze(records, args):
    totals = defaultdict(int)
    by_task = defaultdict(lambda: {"cost": 0.0, "success": None, "requests": 0})
    spend = {"input": 0.0, "cache_write": 0.0, "cache_read": 0.0, "output": 0.0}
    actual = all_sync = 0.0

    for index, record in enumerate(records, 1):
        label = f"record {index}"
        token_counts = tokens(record, label)
        for key, value in token_counts.items():
            totals[key] += value

        batch = record.get("batch", False)
        if not isinstance(batch, bool):
            fail(f"{label}.batch: expected a boolean")

        task_id = record.get("task_id", index - 1)
        if isinstance(task_id, bool) or not isinstance(task_id, (str, int)) or str(task_id) == "":
            fail(f"{label}.task_id: expected a non-empty string or integer")
        task = by_task[str(task_id)]

        if "success" in record:
            success = record["success"]
            if not isinstance(success, bool):
                fail(f"{label}.success: expected a boolean")
            if task["success"] is not None and task["success"] is not success:
                fail(f"{label}: inconsistent success values for task {task_id!r}")
            task["success"] = success

        request_cost = cost(token_counts, args, batch)
        actual += request_cost
        all_sync += cost(token_counts, args, False)
        spend["input"] += token_counts["input"] * args.input_price / 1e6
        spend["cache_write"] += token_counts["cache_write"] * args.input_price * args.cache_write_mult / 1e6
        spend["cache_read"] += token_counts["cache_read"] * args.input_price * args.cache_read_mult / 1e6
        spend["output"] += token_counts["output"] * args.output_price / 1e6
        task["cost"] += request_cost
        task["requests"] += 1

    prompt_side = totals["input"] + totals["cache_read"] + totals["cache_write"]
    hit_rate = totals["cache_read"] / prompt_side if prompt_side else 0.0
    succeeded = [task for task in by_task.values() if task["success"] is True]
    known = [task for task in by_task.values() if task["success"] is not None]
    batch_all = all_sync * (1 - args.batch_discount)
    ideal_cache = {**totals, "input": 0, "cache_write": 0, "cache_read": prompt_side}
    ideal_cache_cost = cost(ideal_cache, args)
    spend_total = sum(spend.values())

    return {
        "requests": len(records),
        "tasks": len(by_task),
        "tokens": dict(totals),
        "cache_hit_rate": round(hit_rate, 4),
        "cost_usd": round(actual, 6),
        "cost_share": {key: round(value / spend_total, 4) if spend_total else 0 for key, value in spend.items()},
        "cost_per_request": round(actual / len(records), 6),
        "cost_per_task": round(actual / len(by_task), 6),
        "cost_per_successful_task": round(actual / len(succeeded), 6) if succeeded else None,
        "success_rate": round(len(succeeded) / len(known), 4) if known else None,
        "what_if": {
            "all_requests_batched_usd": round(batch_all, 6),
            "prompt_fully_cached_usd_ceiling": round(ideal_cache_cost, 6),
        },
    }


def main():
    parser = argparse.ArgumentParser(description=(__doc__ or "Profile LLM cost.").split("\n\n")[0])
    parser.add_argument("usage_file")
    parser.add_argument("--input-price", type=float, required=True, help="USD per million uncached input tokens")
    parser.add_argument("--output-price", type=float, required=True, help="USD per million output tokens")
    parser.add_argument("--cache-read-mult", type=float, default=0.1, help="cache read price as a multiple of input price")
    parser.add_argument("--cache-write-mult", type=float, default=1.25, help="cache write price as a multiple of input price")
    parser.add_argument("--batch-discount", type=float, default=0.5, help="discount for batch requests (0.5 = 50%% off)")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    try:
        for name in ("input_price", "output_price", "cache_read_mult", "cache_write_mult", "batch_discount"):
            setattr(args, name, finite_nonnegative(getattr(args, name), f"--{name.replace('_', '-')}"))
        if args.batch_discount > 1:
            fail("--batch-discount: expected a value from 0 to 1")
        result = analyze(load(args.usage_file), args)
    except (OSError, ValueError) as err:
        print(err, file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(result, indent=2, allow_nan=False))
        return 0
    print(f"{result['requests']} requests in {result['tasks']} tasks, cost ${result['cost_usd']:.4f}")
    print(f"  per request ${result['cost_per_request']:.5f} | per task ${result['cost_per_task']:.5f}", end="")
    if result["cost_per_successful_task"] is not None:
        print(f" | per successful task ${result['cost_per_successful_task']:.5f} (success {result['success_rate']:.0%})")
    else:
        print(" | add 'success' to records for cost per completed task")
    print(f"  cache hit rate {result['cache_hit_rate']:.1%} of prompt tokens")
    print("  spend by token type: " + ", ".join(f"{key} {value:.0%}" for key, value in result["cost_share"].items()))
    print(f"  what if every request were batched: ${result['what_if']['all_requests_batched_usd']:.4f}")
    print(f"  ceiling if every prompt token were a cache read: ${result['what_if']['prompt_fully_cached_usd_ceiling']:.4f} (unreachable; bounds the caching lever)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
