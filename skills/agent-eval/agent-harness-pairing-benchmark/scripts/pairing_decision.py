#!/usr/bin/env python3
"""Validate a matched model x harness x task run ledger and emit a pairing decision.

Standard library only. No network, no model calls, no execution of harnesses.

    python3 pairing_decision.py score --manifest matrix.json --runs runs.jsonl \
        [--check-only] [--format json|md] [--out report] [--fail-on-no-decision]

Exit codes: 0 scored, 1 no decision for some model (only with --fail-on-no-decision),
2 invalid input or I/O failure, 3 evidence incomplete, confounded or untrusted
(the blockers list explains why; no decision is emitted).
"""
import argparse
import hashlib
import itertools
import json
import math
import os
import random
import statistics
import sys

EXIT_OK, EXIT_NO_DECISION, EXIT_INPUT, EXIT_BLOCKED = 0, 1, 2, 3
OUTCOMES = ("pass", "fail", "infra_error")
AUDITS = ("clean", "cheat", "not_audited")
TOKEN_FIELDS = ("input_tokens", "cache_read_tokens", "cache_write_tokens", "output_tokens")
PRICE_FIELDS = ("input", "cache_read", "cache_write", "output")
TIE_TOL = 1e-9


class InputError(Exception):
    pass


# ---------------------------------------------------------------- parsing

def _no_constant(name):
    raise InputError("non-finite JSON constant %s is not allowed" % name)


def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def read_bytes(path):
    try:
        with open(path, "rb") as fh:
            return fh.read()
    except OSError as exc:
        raise InputError("cannot read %s: %s" % (path, exc))


def load_manifest(data):
    try:
        obj = json.loads(data.decode("utf-8"), parse_constant=_no_constant)
    except (UnicodeDecodeError, ValueError) as exc:
        raise InputError("manifest is not valid JSON: %s" % exc)
    if not isinstance(obj, dict):
        raise InputError("manifest must be a JSON object")
    return obj


def load_runs(data):
    rows = []
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise InputError("runs ledger is not UTF-8: %s" % exc)
    for no, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line, parse_constant=_no_constant)
        except ValueError as exc:
            raise InputError("runs line %d is not valid JSON: %s" % (no, exc))
        if not isinstance(row, dict):
            raise InputError("runs line %d is not a JSON object" % no)
        row["_line"] = no
        rows.append(row)
    if not rows:
        raise InputError("runs ledger is empty")
    return rows


def is_num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def is_str(x):
    return isinstance(x, str) and x != ""


class Blockers:
    def __init__(self):
        self.items = {}

    def add(self, code, detail):
        entry = self.items.setdefault(code, {"code": code, "count": 0, "examples": []})
        entry["count"] += 1
        if len(entry["examples"]) < 5:
            entry["examples"].append(detail)

    def as_list(self):
        return [self.items[k] for k in sorted(self.items)]


# ------------------------------------------------------------- validation

def validate_manifest(m, b):
    """Return normalized lookups; record blockers for any frozen-protocol gap."""
    for key in ("campaign_id", "frozen_at"):
        if not is_str(m.get(key)):
            b.add("manifest_field", "%s missing" % key)
    for key in ("seed", "bootstrap_draws", "rounds", "min_completed_rounds"):
        if not (isinstance(m.get(key), int) and not isinstance(m.get(key), bool) and m[key] > 0):
            b.add("manifest_field", "%s must be a positive integer" % key)
    alpha = m.get("alpha")
    if not (is_num(alpha) and 0 < alpha < 0.5):
        b.add("manifest_field", "alpha must be in (0, 0.5)")
    mir = m.get("max_infra_rate")
    if not (is_num(mir) and 0 <= mir < 1):
        b.add("manifest_field", "max_infra_rate must be in [0, 1)")
    if (isinstance(m.get("rounds"), int) and isinstance(m.get("min_completed_rounds"), int)
            and m["min_completed_rounds"] > m["rounds"]):
        b.add("manifest_field", "min_completed_rounds cannot exceed rounds")
    for key in ("max_exact_flips", "mc_flips"):
        if key in m and not (isinstance(m[key], int) and not isinstance(m[key], bool) and 0 < m[key] <= (22 if key == "max_exact_flips" else 10 ** 6)):
            b.add("manifest_field", "%s must be a bounded positive integer" % key)
    ver = m.get("verifier")
    if not (isinstance(ver, dict) and is_str(ver.get("id")) and is_str(ver.get("sha256"))):
        b.add("manifest_field", "verifier.id and verifier.sha256 are required")

    harnesses = {}
    for h in m.get("harnesses") or []:
        if isinstance(h, dict) and is_str(h.get("id")) and is_str(h.get("version")) and is_str(h.get("config_sha256")):
            if h["id"] in harnesses:
                b.add("manifest_field", "duplicate harness %s" % h["id"])
            harnesses[h["id"]] = h
        else:
            b.add("manifest_field", "harness needs id, version and config_sha256")
    if len(harnesses) < 2:
        b.add("manifest_field", "at least two harnesses are required")
    models = {}
    for mod in m.get("models") or []:
        if isinstance(mod, dict) and is_str(mod.get("id")) and is_str(mod.get("tier")):
            models[mod["id"]] = mod
        else:
            b.add("manifest_field", "model needs id and tier")
    if not models:
        b.add("manifest_field", "at least one model is required")
    tasks = m.get("tasks")
    if not (isinstance(tasks, list) and tasks and all(is_str(t) for t in tasks) and len(set(tasks)) == len(tasks)):
        b.add("manifest_field", "tasks must be a non-empty list of unique ids")
        tasks = []
    defects = {}
    for d in m.get("task_defects") or []:
        if isinstance(d, dict) and d.get("task") in tasks and is_str(d.get("reason")):
            defects[d["task"]] = d["reason"]
        else:
            b.add("manifest_field", "task_defects entries need a known task and a reason")
    included = [t for t in tasks if t not in defects]
    if tasks and len(included) < 2:
        b.add("manifest_field", "fewer than two tasks remain after defect exclusion")

    price = m.get("price_table")
    prices = {}
    if isinstance(price, dict) and is_str(price.get("as_of")) and isinstance(price.get("per_million_tokens"), dict):
        for mid, row in price["per_million_tokens"].items():
            if isinstance(row, dict) and all(is_num(row.get(f)) and row[f] >= 0 for f in PRICE_FIELDS):
                prices[mid] = row
            else:
                b.add("price_table", "model %s needs non-negative %s" % (mid, "/".join(PRICE_FIELDS)))
    else:
        b.add("price_table", "price_table.as_of and per_million_tokens are required")
    for mid in models:
        if mid not in prices:
            b.add("price_table", "no price row for model %s" % mid)

    ctrl = m.get("audit_controls")
    if not (isinstance(ctrl, dict) and ctrl.get("positive_control_caught") is True and ctrl.get("negative_control_passed") is True):
        b.add("audit_untrusted", "audit must catch a planted cheating transcript and pass a planted clean one (audit_controls)")

    for ab in m.get("ablations") or []:
        ok = isinstance(ab, dict) and ab.get("base") in harnesses and ab.get("variant") in harnesses and is_str(ab.get("factor"))
        if not ok:
            b.add("ablation_not_single_variable", "ablation needs known base, variant and a factor name")
            continue
        fb = harnesses[ab["base"]].get("factors")
        fv = harnesses[ab["variant"]].get("factors")
        if not (isinstance(fb, dict) and isinstance(fv, dict) and set(fb) == set(fv) and ab["factor"] in fb):
            b.add("ablation_not_single_variable", "%s: factor digests missing or mismatched" % ab.get("variant"))
            continue
        changed = sorted(k for k in fb if fb[k] != fv[k])
        if changed != [ab["factor"]]:
            b.add("ablation_not_single_variable", "%s vs %s changes %s, declared %s" % (ab["variant"], ab["base"], changed, ab["factor"]))

    comps = []
    for c in m.get("comparisons") or []:
        ok = (isinstance(c, dict) and is_str(c.get("id")) and c.get("model") in models and c.get("a") in harnesses
              and c.get("b") in harnesses and c.get("a") != c.get("b") and c.get("kind") in ("difference", "equivalence"))
        if ok and c["kind"] == "equivalence" and not (is_num(c.get("margin")) and 0 < c["margin"] < 1):
            ok = False
        if ok:
            comps.append(c)
        else:
            b.add("comparison_invalid", "comparison %s is malformed (known model/harnesses, kind, equivalence margin in (0,1))" % (c.get("id") if isinstance(c, dict) else c))
    if len({c["id"] for c in comps}) != len(comps):
        b.add("comparison_invalid", "duplicate comparison ids")
    if not comps:
        b.add("comparison_invalid", "declare at least one comparison before the run")
    inters = []
    for i in m.get("interactions") or []:
        ok = (isinstance(i, dict) and is_str(i.get("id")) and i.get("a") in harnesses and i.get("b") in harnesses
              and isinstance(i.get("models"), list) and len(i["models"]) == 2 and i["models"][0] != i["models"][1]
              and all(x in models for x in i["models"]))
        if ok:
            inters.append(i)
        else:
            b.add("comparison_invalid", "interaction %s is malformed" % (i.get("id") if isinstance(i, dict) else i))
    rt = m.get("retest_triggers")
    if not (isinstance(rt, list) and rt and all(is_str(x) for x in rt)):
        b.add("manifest_field", "retest_triggers must list at least one trigger (model release, harness version, price change)")
    return {"harnesses": harnesses, "models": models, "tasks": tasks, "included": included, "defects": defects,
            "prices": prices, "comparisons": comps, "interactions": inters}


def validate_runs(m, ctx, rows, b):
    """Return clean per-run records for included tasks; record blockers."""
    harnesses, models = ctx["harnesses"], ctx["models"]
    tasks, defects = set(ctx["tasks"]), ctx["defects"]
    rounds = m.get("rounds") if isinstance(m.get("rounds"), int) else 0
    seen = {}
    runs = []
    for row in rows:
        ln = row["_line"]
        h, mod, task, rnd = row.get("harness"), row.get("model"), row.get("task"), row.get("round")
        if not (is_str(h) and is_str(mod) and is_str(task)):
            b.add("invalid_row", "line %d: harness, model and task must be non-empty strings" % ln)
            continue
        if h not in harnesses or mod not in models or task not in tasks:
            b.add("unknown_identifier", "line %d: %s/%s/%s" % (ln, h, mod, task))
            continue
        if not (isinstance(rnd, int) and not isinstance(rnd, bool) and 1 <= rnd <= max(rounds, 1)):
            b.add("invalid_row", "line %d: round %r outside 1..%d" % (ln, rnd, rounds))
            continue
        key = (h, mod, task, rnd)
        if key in seen:
            b.add("duplicate_run", "line %d repeats line %d: %s" % (ln, seen[key], "/".join(map(str, key))))
            continue
        seen[key] = ln
        if row.get("harness_config_sha256") != harnesses[h]["config_sha256"]:
            b.add("config_mismatch", "line %d: %s ran with a config digest different from the frozen one" % (ln, h))
        outcome, audit = row.get("outcome"), row.get("audit")
        if outcome not in OUTCOMES:
            b.add("invalid_row", "line %d: outcome %r" % (ln, outcome))
            continue
        if audit is not None and audit not in AUDITS:
            b.add("invalid_row", "line %d: audit %r" % (ln, audit))
            continue
        bad = [f for f in TOKEN_FIELDS if not (is_num(row.get(f)) and row[f] >= 0)]
        for f in ("duration_s", "wait_s"):
            if not (is_num(row.get(f)) and row[f] >= 0):
                bad.append(f)
        if row.get("token_source") not in ("proxy", "harness"):
            bad.append("token_source")
        if not bad and row["wait_s"] > row["duration_s"]:
            bad.append("wait_s>duration_s")
        if bad:
            b.add("invalid_row", "line %d: bad %s" % (ln, ",".join(bad)))
            continue
        if task in defects:
            continue
        if outcome == "pass" and audit not in ("clean", "cheat"):
            b.add("unaudited_pass", "line %d: pass %s/%s/%s/r%d has audit %r" % (ln, h, mod, task, rnd, audit))
            continue
        runs.append({"harness": h, "model": mod, "task": task, "round": rnd, "outcome": outcome, "audit": audit,
                     "tokens": {f: row[f] for f in TOKEN_FIELDS}, "source": row["token_source"],
                     "duration_s": row["duration_s"], "wait_s": row["wait_s"]})
    # coverage: every included (harness, model, task, round) exactly once
    present = {(r["harness"], r["model"], r["task"], r["round"]) for r in runs}
    # unaudited-pass rows were dropped above but still occupy the slot
    present |= {k for k in seen if k[2] not in defects}
    missing = []
    for h in harnesses:
        for mod in models:
            for t in ctx["included"]:
                for rd in range(1, rounds + 1):
                    if (h, mod, t, rd) not in present:
                        missing.append("%s/%s/%s/r%d" % (h, mod, t, rd))
    for item in missing:
        b.add("missing_run", item)
    return runs


def build_arms(m, ctx, runs, b):
    """Per (harness, model): task -> list of 0/1 for completed rounds, plus accounting."""
    arms = {}
    total, infra = {}, {}
    for r in runs:
        k = (r["harness"], r["model"])
        total[k] = total.get(k, 0) + 1
        if r["outcome"] == "infra_error":
            infra[k] = infra.get(k, 0) + 1
    out = {}
    for h in ctx["harnesses"]:
        for mod in ctx["models"]:
            k = (h, mod)
            tasks = {t: [] for t in ctx["included"]}
            cheat = 0
            for r in runs:
                if (r["harness"], r["model"]) != k or r["outcome"] == "infra_error":
                    continue
                v = 1 if r["outcome"] == "pass" else 0
                if v and r["audit"] == "cheat":
                    v, cheat = 0, cheat + 1
                tasks[r["task"]].append(v)
            for t, vals in tasks.items():
                if len(vals) < m.get("min_completed_rounds", 1):
                    b.add("incomplete_cell", "%s/%s/%s has %d completed rounds, needs %s" % (h, mod, t, len(vals), m.get("min_completed_rounds")))
            n = total.get(k, 0)
            rate = (infra.get(k, 0) / n) if n else 0.0
            if n and rate > m.get("max_infra_rate", 1):
                b.add("infra_rate_exceeded", "%s/%s infra_error rate %.3f > %s" % (h, mod, rate, m.get("max_infra_rate")))
            out[k] = {"tasks": tasks, "cheat_rescored": cheat, "infra_errors": infra.get(k, 0), "runs": n}
    return out


# ------------------------------------------------------------- statistics

def task_rate(vals):
    return sum(vals) / len(vals)


def signflip_p(diffs, rng, max_exact, mc):
    nz = [d for d in diffs if abs(d) > TIE_TOL]
    n = len(nz)
    if n == 0:
        return {"p": 1.0, "method": "exact", "nonzero": 0, "min_attainable_p": 1.0}
    obs = abs(sum(nz))
    min_p = 2.0 / (2 ** n) if n <= 60 else 0.0
    if n <= max_exact:
        sums = [0.0]
        for d in nz:
            sums = [s + d for s in sums] + [s - d for s in sums]
        hits = sum(1 for s in sums if abs(s) >= obs - TIE_TOL)
        return {"p": hits / len(sums), "method": "exact", "nonzero": n, "min_attainable_p": min_p}
    hits = 0
    for _ in range(mc):
        s = sum(d if rng.random() < 0.5 else -d for d in nz)
        if abs(s) >= obs - TIE_TOL:
            hits += 1
    return {"p": (hits + 1) / (mc + 1), "method": "monte_carlo(%d)" % mc, "nonzero": n, "min_attainable_p": min_p}


def quantile(sorted_vals, q):
    pos = q * (len(sorted_vals) - 1)
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (pos - lo)


def resampled_rate(vals, rng):
    n = len(vals)
    return sum(vals[rng.randrange(n)] for _ in range(n)) / n


def bootstrap_stat(cells, stat, tasks, rng, draws, alpha):
    """Hierarchical bootstrap: tasks with replacement, then rounds within each drawn task and cell."""
    vals = []
    nt = len(tasks)
    for _ in range(draws):
        picked = [tasks[rng.randrange(nt)] for _ in range(nt)]
        rates = [[resampled_rate(cell[t], rng) for t in picked] for cell in cells]
        vals.append(stat(rates))
    vals.sort()
    return {"ci_level": 1 - alpha, "lo": quantile(vals, alpha / 2), "hi": quantile(vals, 1 - alpha / 2),
            "lo_tost": quantile(vals, alpha), "hi_tost": quantile(vals, 1 - alpha)}


def holm(pvals):
    """pvals: list of (key, p). Returns dict key -> adjusted p (monotone, capped at 1)."""
    order = sorted(pvals, key=lambda kp: kp[1])
    m = len(order)
    adj, run = {}, 0.0
    for i, (key, p) in enumerate(order):
        run = max(run, min(1.0, (m - i) * p))
        adj[key] = run
    return adj


def paired_diffs(arm_a, arm_b, tasks):
    return [task_rate(arm_a[t]) - task_rate(arm_b[t]) for t in tasks]


def run_comparisons(m, ctx, arms, tasks, rng):
    alpha, draws = m["alpha"], m["bootstrap_draws"]
    max_exact, mc = m.get("max_exact_flips", 18), m.get("mc_flips", 20000)
    results = []
    for c in ctx["comparisons"]:
        a, bb = arms[(c["a"], c["model"])]["tasks"], arms[(c["b"], c["model"])]["tasks"]
        diffs = paired_diffs(a, bb, tasks)
        mean = sum(diffs) / len(diffs)
        ci = bootstrap_stat([a, bb], lambda r: sum(x - y for x, y in zip(r[0], r[1])) / len(r[0]), tasks, rng, draws, alpha)
        res = {"id": c["id"], "model": c["model"], "a": c["a"], "b": c["b"], "kind": c["kind"], "family": c.get("family", "main"),
               "tasks": len(tasks), "mean_diff_a_minus_b": mean, "ci": {"level": ci["ci_level"], "lo": ci["lo"], "hi": ci["hi"]},
               "wins_a": sum(1 for d in diffs if d > TIE_TOL), "wins_b": sum(1 for d in diffs if d < -TIE_TOL),
               "ties": sum(1 for d in diffs if abs(d) <= TIE_TOL)}
        if c["kind"] == "difference":
            res.update(signflip_p(diffs, rng, max_exact, mc))
            res["underpowered"] = res["min_attainable_p"] > alpha
        else:
            margin = c["margin"]
            res["margin"] = margin
            res["tost_ci"] = {"level": 1 - 2 * alpha, "lo": ci["lo_tost"], "hi": ci["hi_tost"]}
            inside = ci["lo_tost"] > -margin and ci["hi_tost"] < margin
            res["verdict"] = "equivalent" if inside else "not_shown_equivalent"
        results.append(res)
    fams = {}
    for r in results:
        if r["kind"] == "difference":
            fams.setdefault(r["family"], []).append((r["id"], r["p"]))
    adj = {}
    for fam in fams.values():
        adj.update(holm(fam))
    for r in results:
        if r["kind"] == "difference":
            r["p_holm"] = adj[r["id"]]
            r["verdict"] = ("a_better" if r["mean_diff_a_minus_b"] > 0 else "b_better") if r["p_holm"] < alpha else (
                "underpowered" if r["underpowered"] else "not_separated")
    return results


def run_interactions(m, ctx, arms, tasks, rng):
    alpha, draws = m["alpha"], m["bootstrap_draws"]
    max_exact, mc = m.get("max_exact_flips", 18), m.get("mc_flips", 20000)
    out = []
    for i in ctx["interactions"]:
        m1, m2 = i["models"]
        cells = [arms[(i["a"], m1)]["tasks"], arms[(i["b"], m1)]["tasks"], arms[(i["a"], m2)]["tasks"], arms[(i["b"], m2)]["tasks"]]
        per = [(task_rate(cells[0][t]) - task_rate(cells[1][t])) - (task_rate(cells[2][t]) - task_rate(cells[3][t])) for t in tasks]
        e1 = sum(task_rate(cells[0][t]) - task_rate(cells[1][t]) for t in tasks) / len(tasks)
        e2 = sum(task_rate(cells[2][t]) - task_rate(cells[3][t]) for t in tasks) / len(tasks)
        ci = bootstrap_stat(cells, lambda r: sum((r[0][k] - r[1][k]) - (r[2][k] - r[3][k]) for k in range(len(r[0]))) / len(r[0]),
                            tasks, rng, draws, alpha)
        res = {"id": i["id"], "a": i["a"], "b": i["b"], "models": [m1, m2], "effect_model_1": e1, "effect_model_2": e2,
               "interaction": sum(per) / len(per), "ci": {"level": ci["ci_level"], "lo": ci["lo"], "hi": ci["hi"]},
               "sign_reversal": (e1 > TIE_TOL and e2 < -TIE_TOL) or (e1 < -TIE_TOL and e2 > TIE_TOL)}
        res.update(signflip_p(per, rng, max_exact, mc))
        out.append(res)
    adj = holm([(r["id"], r["p"]) for r in out])
    for r in out:
        r["p_holm"] = adj[r["id"]]
        r["verdict"] = "ranking_depends_on_model" if r["p_holm"] < alpha else (
            "underpowered" if r["min_attainable_p"] > alpha else "interaction_not_shown")
    return out


# ------------------------------------------------------- cost, time, decision

def arm_accounting(ctx, runs, arms):
    prices = ctx["prices"]
    acc = {}
    for (h, mod), info in arms.items():
        rows = [r for r in runs if r["harness"] == h and r["model"] == mod]
        p = prices.get(mod)
        spend = infra_spend = 0.0
        sources = set()
        net = []
        for r in rows:
            c = sum(r["tokens"][f] * p[pf] for f, pf in zip(TOKEN_FIELDS, PRICE_FIELDS)) / 1e6 if p else 0.0
            sources.add(r["source"])
            if r["outcome"] == "infra_error":
                infra_spend += c
                continue
            spend += c
            net.append(r["duration_s"] - r["wait_s"])
        tr = info["tasks"]
        passes = sum(sum(v) for v in tr.values())
        completed = sum(len(v) for v in tr.values())
        acc[(h, mod)] = {
            "harness": h, "model": mod, "runs": info["runs"], "completed_runs": completed, "valid_passes": passes,
            "mean_task_pass_rate": sum(task_rate(v) for v in tr.values()) / len(tr),
            "cheat_rescored": info["cheat_rescored"], "infra_errors": info["infra_errors"],
            "spend": round(spend, 6), "infra_spend_excluded": round(infra_spend, 6),
            "cost_per_success": (spend / passes) if passes else None,
            "metering": "proxy" if sources == {"proxy"} else "lower_bound",
            "median_net_seconds": statistics.median(net) if net else None,
        }
    return acc


def decide(m, ctx, arms, acc, comps):
    alpha = m["alpha"]
    by_pair = {}
    for r in comps:
        by_pair.setdefault((r["model"], frozenset((r["a"], r["b"]))), []).append(r)
    decisions = []
    cost_comparable = all(a["metering"] == "proxy" for a in acc.values())
    variants = {ab["variant"] for ab in (m.get("ablations") or []) if isinstance(ab, dict)}
    for mod, info in ctx["models"].items():
        hs = [h for h in ctx["harnesses"] if h not in variants]
        rate = {h: acc[(h, mod)]["mean_task_pass_rate"] for h in hs}
        best = max(hs, key=lambda h: (rate[h], -hs.index(h)))
        unresolved, equivalent, separated = [], [], []
        for h in hs:
            if h == best:
                continue
            found = by_pair.get((mod, frozenset((best, h))), [])
            diff = [r for r in found if r["kind"] == "difference"]
            eq = [r for r in found if r["kind"] == "equivalence" and r["verdict"] == "equivalent"]
            if any(r["verdict"] in ("a_better", "b_better") and (r["a"] if r["verdict"] == "a_better" else r["b"]) == best for r in diff):
                separated.append(h)
            elif eq:
                equivalent.append(h)
            else:
                reason = "no declared comparison" if not found else "not separated and equivalence not shown"
                unresolved.append({"harness": h, "reason": reason})
        rec = {"model": mod, "tier": info["tier"], "highest_pass_rate": best, "separated_from_best": separated,
               "equivalent_to_best": equivalent, "unresolved": unresolved}
        if unresolved:
            rec.update(status="no_decision", recommendation=None,
                       note="best harness is neither separated from nor shown equivalent to: " + ", ".join(u["harness"] for u in unresolved))
        elif equivalent:
            pool = [best] + equivalent
            if cost_comparable and all(acc[(h, mod)]["cost_per_success"] is not None for h in pool):
                pick = min(pool, key=lambda h: acc[(h, mod)]["cost_per_success"])
                rec.update(status="decided_on_cost", recommendation=pick,
                           note="equivalent within the declared margin; chose the lowest cost per success")
            else:
                rec.update(status="no_decision", recommendation=None,
                           note="equivalent but cost is not comparable (harness-reported tokens or missing passes)")
        else:
            rec.update(status="decided", recommendation=best, note="best harness is separated from every alternative after Holm adjustment")
        decisions.append(rec)
    return decisions, cost_comparable


# ----------------------------------------------------------------- driver

def score(manifest_bytes, runs_bytes):
    m = load_manifest(manifest_bytes)
    rows = load_runs(runs_bytes)
    b = Blockers()
    ctx = validate_manifest(m, b)
    runs = validate_runs(m, ctx, rows, b)
    report = {"schema_version": 1, "campaign_id": m.get("campaign_id"), "manifest_sha256": sha256_bytes(manifest_bytes),
              "runs_sha256": sha256_bytes(runs_bytes), "run_rows": len(rows)}
    structural = {"manifest_field", "price_table", "comparison_invalid", "unknown_identifier", "invalid_row", "duplicate_run"}
    arms = None
    if not (set(b.items) & structural):
        arms = build_arms(m, ctx, runs, b)
    report["blockers"] = b.as_list()
    report["excluded_tasks"] = [{"task": t, "reason": r, "applied_to_every_arm": True} for t, r in sorted(ctx["defects"].items())]
    if b.items or arms is None:
        report["status"] = "blocked"
        report["decision_record"] = None
        return report
    tasks = ctx["included"]
    rng = random.Random(m["seed"])
    acc = arm_accounting(ctx, runs, arms)
    comps = run_comparisons(m, ctx, arms, tasks, rng)
    inters = run_interactions(m, ctx, arms, tasks, rng)
    decisions, comparable = decide(m, ctx, arms, acc, comps)
    report.update({
        "status": "scored", "tasks_analysed": len(tasks), "unit_of_analysis": "task",
        "rounds_per_cell": m["rounds"], "alpha": m["alpha"],
        "price_table_as_of": m["price_table"]["as_of"], "cost_comparable_across_arms": comparable,
        "arms": [acc[k] for k in sorted(acc)], "comparisons": comps, "interactions": inters,
    })
    record = {"campaign_id": m["campaign_id"], "manifest_sha256": report["manifest_sha256"], "runs_sha256": report["runs_sha256"],
              "decisions": decisions, "excluded_tasks": report["excluded_tasks"], "retest_triggers": m["retest_triggers"],
              "price_table_as_of": m["price_table"]["as_of"]}
    record["record_sha256"] = sha256_bytes(canonical(record).encode("utf-8"))
    report["decision_record"] = record
    return report


def fmt(x, nd=3):
    return "n/a" if x is None else ("%.*f" % (nd, round(x, nd) + 0.0))


def render_md(r):
    lines = ["# Harness pairing report: %s" % r.get("campaign_id"), "", "Status: **%s**" % r["status"], ""]
    lines += ["manifest sha256: `%s`" % r["manifest_sha256"], "runs sha256: `%s`" % r["runs_sha256"], ""]
    if r["blockers"]:
        lines.append("## Blockers (no decision emitted)")
        for bl in r["blockers"]:
            lines.append("- `%s` x%d: %s" % (bl["code"], bl["count"], "; ".join(bl["examples"])))
        return "\n".join(lines) + "\n"
    lines.append("Unit of analysis: task (%d tasks, %d rounds per cell). Excluded tasks: %s" % (
        r["tasks_analysed"], r["rounds_per_cell"], ", ".join("%s (%s)" % (e["task"], e["reason"]) for e in r["excluded_tasks"]) or "none"))
    lines += ["", "## Arms"]
    for a in r["arms"]:
        lines.append("- %s on %s: task pass rate %s, valid passes %d/%d, cheat-rescored %d, infra errors %d, cost/success %s (%s metering), median net s %s" % (
            a["harness"], a["model"], fmt(a["mean_task_pass_rate"]), a["valid_passes"], a["completed_runs"], a["cheat_rescored"],
            a["infra_errors"], fmt(a["cost_per_success"], 4), a["metering"], fmt(a["median_net_seconds"], 1)))
    lines += ["", "## Comparisons"]
    for c in r["comparisons"]:
        if c["kind"] == "difference":
            lines.append("- %s [%s on %s]: %s - %s = %s (CI %s..%s), p=%s, Holm p=%s, %s%s" % (
                c["id"], c["family"], c["model"], c["a"], c["b"], fmt(c["mean_diff_a_minus_b"]), fmt(c["ci"]["lo"]), fmt(c["ci"]["hi"]),
                fmt(c["p"]), fmt(c["p_holm"]), c["verdict"], " (min attainable p %s)" % fmt(c["min_attainable_p"]) if c["underpowered"] else ""))
        else:
            lines.append("- %s [equivalence on %s]: %s vs %s, margin %s, TOST CI %s..%s -> %s" % (
                c["id"], c["model"], c["a"], c["b"], fmt(c["margin"]), fmt(c["tost_ci"]["lo"]), fmt(c["tost_ci"]["hi"]), c["verdict"]))
    if r["interactions"]:
        lines += ["", "## Model interactions"]
        for i in r["interactions"]:
            lines.append("- %s: %s vs %s, effect %s on %s, %s on %s; difference of differences %s (CI %s..%s), Holm p=%s -> %s%s" % (
                i["id"], i["a"], i["b"], fmt(i["effect_model_1"]), i["models"][0], fmt(i["effect_model_2"]), i["models"][1],
                fmt(i["interaction"]), fmt(i["ci"]["lo"]), fmt(i["ci"]["hi"]), fmt(i["p_holm"]), i["verdict"],
                ", sign reversal" if i["sign_reversal"] else ""))
    lines += ["", "## Decision record (sha256 %s)" % r["decision_record"]["record_sha256"]]
    for d in r["decision_record"]["decisions"]:
        lines.append("- %s (%s): %s -> %s. %s" % (d["model"], d["tier"], d["status"], d["recommendation"], d["note"]))
    lines += ["", "Retest when: " + "; ".join(r["decision_record"]["retest_triggers"])]
    return "\n".join(lines) + "\n"


def write_text(path, text):
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(text)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def main(argv=None):
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("score", help="validate the ledger and score the matched matrix")
    p.add_argument("--manifest", required=True)
    p.add_argument("--runs", required=True)
    p.add_argument("--check-only", action="store_true", help="validate evidence, do not print statistics")
    p.add_argument("--format", choices=("json", "md"), default="json")
    p.add_argument("--out")
    p.add_argument("--fail-on-no-decision", action="store_true")
    args = parser.parse_args(argv)
    try:
        report = score(read_bytes(args.manifest), read_bytes(args.runs))
        if args.check_only and report["status"] == "scored":
            report = {"status": "scored", "blockers": [], "manifest_sha256": report["manifest_sha256"], "runs_sha256": report["runs_sha256"],
                      "campaign_id": report["campaign_id"], "check_only": True}
            text = json.dumps(report, indent=1, sort_keys=True) + "\n"
        elif args.format == "md" and not report.get("check_only"):
            text = render_md(report)
        else:
            text = json.dumps(report, indent=1, sort_keys=True) + "\n"
        if args.out:
            write_text(args.out, text)
        else:
            sys.stdout.write(text)
            sys.stdout.flush()
    except InputError as exc:
        sys.stderr.write("input error: %s\n" % exc)
        return EXIT_INPUT
    except OSError as exc:
        sys.stderr.write("I/O error: %s\n" % exc)
        return EXIT_INPUT
    if report["status"] == "blocked":
        return EXIT_BLOCKED
    if args.fail_on_no_decision and not report.get("check_only"):
        if any(d["status"] == "no_decision" for d in report["decision_record"]["decisions"]):
            return EXIT_NO_DECISION
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
