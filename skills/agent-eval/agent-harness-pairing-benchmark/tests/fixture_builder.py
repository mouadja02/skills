"""Deterministic synthetic fixture for pairing_decision.py (standard library only).

Invented numbers; no real model, harness, vendor price or benchmark result is represented.
Built-in structure: on the 'frontier' model a minimal bash loop beats the two other
harnesses and the first-party and third-party harnesses are close; on the 'small' model
the order reverses. One task is a declared defect, two bash-loop passes are cheating,
and a few runs fail for infrastructure reasons.

Regenerate:  python3 tests/fixture_builder.py tests/fixtures/example
"""
import hashlib
import json
import os
import random
import sys

HARNESSES = ["first_party", "third_party", "bash_loop", "bash_loop_short_timeout"]
FACTORS = ["prompt", "tools", "context", "timeouts"]
MODELS = {"frontier-x": "frontier", "small-y": "small"}
TASKS = ["t%02d" % i for i in range(1, 17)]
DEFECT = "t17"
ROUNDS = 3
BASE = {  # mean pass probability before the task-difficulty offset
    ("first_party", "frontier-x"): 0.55, ("third_party", "frontier-x"): 0.50,
    ("bash_loop", "frontier-x"): 0.95, ("bash_loop_short_timeout", "frontier-x"): 0.60,
    ("first_party", "small-y"): 0.75, ("third_party", "small-y"): 0.72,
    ("bash_loop", "small-y"): 0.20, ("bash_loop_short_timeout", "small-y"): 0.18,
}
PRICES = {
    "frontier-x": {"input": 3.0, "cache_read": 0.3, "cache_write": 3.75, "output": 15.0},
    "small-y": {"input": 0.25, "cache_read": 0.03, "cache_write": 0.3, "output": 1.25},
}


def digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def manifest():
    harnesses = []
    for h in HARNESSES:
        base = "bash_loop" if h == "bash_loop_short_timeout" else h
        factors = {f: digest("%s:%s" % (base, f)) for f in FACTORS}
        if h == "bash_loop_short_timeout":
            factors["timeouts"] = digest("bash_loop:timeouts:short")
        harnesses.append({"id": h, "version": "synthetic-1", "config_sha256": digest("config:" + h), "factors": factors})
    comps = []
    for mod in MODELS:
        fam = "main-" + mod
        for a, b in (("bash_loop", "first_party"), ("bash_loop", "third_party"), ("first_party", "third_party")):
            comps.append({"id": "%s-%s-vs-%s" % (mod, a, b), "model": mod, "a": a, "b": b, "kind": "difference", "family": fam})
        comps.append({"id": "%s-eq-first-third" % mod, "model": mod, "a": "first_party", "b": "third_party", "kind": "equivalence", "margin": 0.25})
    comps.append({"id": "frontier-x-ablation-timeouts", "model": "frontier-x", "a": "bash_loop", "b": "bash_loop_short_timeout",
                  "kind": "difference", "family": "ablation"})
    return {
        "campaign_id": "synthetic-pairing-example", "frozen_at": "2026-01-01T00:00:00+00:00", "alpha": 0.05, "seed": 20260101,
        "bootstrap_draws": 600, "max_exact_flips": 16, "mc_flips": 5000, "rounds": ROUNDS, "min_completed_rounds": 2,
        "max_infra_rate": 0.1, "verifier": {"id": "synthetic-verifier", "sha256": digest("verifier")},
        "harnesses": harnesses, "models": [{"id": k, "tier": v} for k, v in MODELS.items()],
        "tasks": TASKS + [DEFECT], "task_defects": [{"task": DEFECT, "reason": "verifier accepts an empty answer (synthetic defect)"}],
        "price_table": {"as_of": "2026-01-01", "currency": "USD", "per_million_tokens": PRICES},
        "audit_controls": {"positive_control_caught": True, "negative_control_passed": True, "reviewer": "reviewer-1"},
        "ablations": [{"id": "abl-timeouts", "base": "bash_loop", "variant": "bash_loop_short_timeout", "factor": "timeouts"}],
        "comparisons": comps,
        "interactions": [{"id": "bash-vs-first-party-by-model", "a": "bash_loop", "b": "first_party", "models": ["frontier-x", "small-y"]}],
        "retest_triggers": ["new model release for any tier", "harness version bump or config change", "price table change"],
    }


def runs(seed=7):
    rng = random.Random(seed)
    offset = {t: rng.uniform(-0.2, 0.2) for t in TASKS + [DEFECT]}
    rows = []
    cheats_left = 2
    infra_budget = {("third_party", "small-y"): 3, ("first_party", "frontier-x"): 1}
    for h in HARNESSES:
        for mod in MODELS:
            for t in TASKS + [DEFECT]:
                for rd in range(1, ROUNDS + 1):
                    p = min(0.98, max(0.02, BASE[(h, mod)] + offset[t]))
                    passed = rng.random() < p
                    outcome = "pass" if passed else "fail"
                    audit = "clean" if passed else None
                    if t == DEFECT and passed and rd == 1:
                        audit = "not_audited"  # excluded task: must not block the campaign
                    if (h, mod) == ("bash_loop", "frontier-x") and passed and cheats_left and rd == 3 and t in ("t03", "t09"):
                        audit, cheats_left = "cheat", cheats_left - 1
                    if infra_budget.get((h, mod)) and t in ("t02", "t05", "t11") and rd == 2 and t != DEFECT:
                        outcome, audit = "infra_error", None
                        infra_budget[(h, mod)] -= 1
                    big = mod == "frontier-x"
                    rows.append({
                        "harness": h, "model": mod, "task": t, "round": rd, "outcome": outcome, "audit": audit,
                        "harness_config_sha256": digest("config:" + h), "token_source": "proxy",
                        "input_tokens": int(rng.uniform(20000, 60000) * (1.6 if h == "first_party" else 1.0)),
                        "cache_read_tokens": int(rng.uniform(100000, 400000) * (1.3 if h != "bash_loop" else 0.8)),
                        "cache_write_tokens": int(rng.uniform(5000, 20000)),
                        "output_tokens": int(rng.uniform(4000, 12000) * (1.0 if big else 1.4)),
                        "duration_s": round(rng.uniform(120, 900), 1), "wait_s": round(rng.uniform(0, 20), 1),
                    })
    return rows


def write(directory):
    os.makedirs(directory, exist_ok=True)
    with open(os.path.join(directory, "matrix.json"), "w", encoding="utf-8", newline="\n") as fh:
        json.dump(manifest(), fh, indent=1, sort_keys=True)
        fh.write("\n")
    with open(os.path.join(directory, "runs.jsonl"), "w", encoding="utf-8", newline="\n") as fh:
        for row in runs():
            fh.write(json.dumps(row, sort_keys=True, separators=(",", ":")) + "\n")


if __name__ == "__main__":
    write(sys.argv[1] if len(sys.argv) > 1 else "tests/fixtures/example")
