#!/usr/bin/env python3
"""Screen-state sensitivity scorer for computer-use agents (standard library only).

Reads a frozen campaign, a ledger of matched screen pairs and a ledger of every
sampled action, validates that only the current screenshot differs inside each
pair, and reports a chance-corrected Screen Sensitivity Index (SSI) with
trajectory-level bootstrap intervals, control results, parse-failure rates and
the least sensitive inputs. It never calls a model and never touches a GUI.

    SSI = 1 - 2 * sum(K_os) / sum(K_oo + K_ss)

K_oo / K_ss: fraction of coinciding sample pairs inside the original / swapped
context. K_os: fraction of coinciding pairs across the two contexts.
0 means both screens give the same action distribution (however random the
agent is); 1 means they never give the same action.

Exit codes: 0 scored and no gate failed, 1 gate failed (only with
--fail-on-verdict), 2 invalid input or I/O failure, 3 evidence incomplete,
confounded, deviating from the frozen protocol, or controls missing/untrusted.
"""
import argparse
import collections
import json
import math
import os
import random
import sys

VERSION = "1.0.0"
EXIT_OK, EXIT_VERDICT, EXIT_INPUT, EXIT_INCOMPLETE = 0, 1, 2, 3

POINTER = frozenset({"click", "double_click", "right_click", "middle_click", "triple_click",
                     "mouse_move", "drag", "mouse_down", "mouse_up"})
OTHER = frozenset({"type", "key", "scroll", "hscroll", "wait", "terminate"})
KINDS = ("state_change", "null_control", "cosmetic_control")
ARMS = ("original", "swapped")
CONTEXT_FIELDS = ("instruction_sha256", "history_sha256", "screenshot_sha256")


class InputError(Exception):
    """Malformed input; maps to exit code 2."""


# ---------------------------------------------------------------- parsing

def _reject_constant(name):
    raise InputError("non-finite JSON constant %s is not allowed" % name)


def _no_duplicates(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise InputError("duplicate JSON key %r" % key)
        out[key] = value
    return out


def _loads(text, where):
    try:
        return json.loads(text, parse_constant=_reject_constant, object_pairs_hook=_no_duplicates)
    except InputError as exc:
        raise InputError("%s: %s" % (where, exc))
    except (ValueError, RecursionError) as exc:
        raise InputError("%s: invalid JSON (%s)" % (where, exc))


def _read(path):
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return handle.read()
    except (OSError, UnicodeDecodeError) as exc:
        raise InputError("cannot read %s: %s" % (path, exc))


def load_json(path):
    return _loads(_read(path), path)


def load_jsonl(path):
    rows = []
    for number, line in enumerate(_read(path).splitlines(), 1):
        if line.strip():
            rows.append((number, _loads(line, "%s line %d" % (path, number))))
    return rows


def _num(value):
    """Finite real number (bool excluded) or None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except OverflowError:
        return None
    return number if math.isfinite(number) else None


def _int(value, minimum):
    return isinstance(value, int) and not isinstance(value, bool) and value >= minimum


def _str(value):
    return isinstance(value, str) and value.strip() != ""


def _need(condition, message):
    if not condition:
        raise InputError(message)


# ---------------------------------------------------------------- campaign

def validate_campaign(c):
    _need(isinstance(c, dict), "campaign must be an object")
    _need(_str(c.get("campaign_id")), "campaign.campaign_id must be a non-empty string")
    policy = c.get("policy")
    _need(isinstance(policy, dict) and _str(policy.get("id")), "campaign.policy.id is required")
    s = c.get("sampling")
    _need(isinstance(s, dict), "campaign.sampling is required")
    _need(_int(s.get("n"), 2), "campaign.sampling.n must be an integer >= 2")
    for key in ("temperature", "top_p"):
        _need(_num(s.get(key)) is not None, "campaign.sampling.%s must be a finite number" % key)
    b = c.get("bootstrap")
    _need(isinstance(b, dict) and _int(b.get("draws"), 100) and _int(b.get("seed"), 0),
          "campaign.bootstrap needs integer draws >= 100 and seed >= 0")
    e = c.get("equivalence")
    _need(isinstance(e, dict), "campaign.equivalence is required")
    tol = _num(e.get("pointer_tolerance"))
    _need(tol is not None and tol > 0, "campaign.equivalence.pointer_tolerance must be > 0")
    sim = _num(e.get("text_similarity"))
    _need(sim is not None and 0 < sim <= 1, "campaign.equivalence.text_similarity must be in (0, 1]")
    _need(isinstance(e.get("use_target_box"), bool), "campaign.equivalence.use_target_box must be a boolean")
    strata = c.get("strata")
    _need(isinstance(strata, list) and all(_str(x) for x in strata), "campaign.strata must be a list of field names")
    _need(_int(c.get("min_trajectories_per_stratum"), 1), "campaign.min_trajectories_per_stratum must be an integer >= 1")
    t = c.get("thresholds")
    _need(isinstance(t, dict), "campaign.thresholds is required and must be frozen before the run")
    for key in ("min_ssi", "max_control_ssi", "max_unparsed_rate"):
        _need(_num(t.get(key)) is not None, "campaign.thresholds.%s is required (no default is assumed)" % key)
    _need(0 <= t["max_unparsed_rate"] <= 1, "campaign.thresholds.max_unparsed_rate must be in [0, 1]")
    if "min_task_success" in t:
        _need(_num(t["min_task_success"]) is not None, "campaign.thresholds.min_task_success must be a number")
    top = c.get("top_insensitive", 5)
    _need(_int(top, 0), "campaign.top_insensitive must be an integer >= 0")
    return c


def _context(value, where):
    _need(isinstance(value, dict), "%s must be an object" % where)
    for field in CONTEXT_FIELDS:
        _need(_str(value.get(field)), "%s.%s must be a non-empty string" % (where, field))
    return {field: value[field] for field in CONTEXT_FIELDS}


def validate_pairs(rows, strata_fields):
    pairs = {}
    for number, row in rows:
        where = "pairs line %d" % number
        _need(isinstance(row, dict), "%s must be an object" % where)
        pid = row.get("pair_id")
        _need(_str(pid), "%s: pair_id must be a non-empty string" % where)
        _need(pid not in pairs, "%s: duplicate pair_id %r" % (where, pid))
        _need(_str(row.get("trajectory")), "%s: trajectory must be a non-empty string" % where)
        _need(_int(row.get("step"), 0), "%s: step must be an integer >= 0" % where)
        _need(row.get("kind") in KINDS, "%s: kind must be one of %s" % (where, ", ".join(KINDS)))
        for field in strata_fields:
            _need(_str(row.get(field)), "%s: stratum field %r must be a non-empty string" % (where, field))
        box = row.get("target_box")
        if box is not None:
            ok = isinstance(box, list) and len(box) == 4 and all(_num(v) is not None and 0 <= v <= 1 for v in box)
            _need(ok, "%s: target_box must be [x, y, w, h] in [0, 1]" % where)
        review = row.get("edit_review")
        if row["kind"] != "null_control":
            ok = (isinstance(review, dict) and isinstance(review.get("state_changing"), bool)
                  and _str(review.get("reviewer")) and _str(review.get("rationale")))
            _need(ok, "%s: edit_review needs boolean state_changing, reviewer and rationale" % where)
        pairs[pid] = {
            "pair_id": pid, "trajectory": row["trajectory"], "step": row["step"], "kind": row["kind"],
            "fields": {f: row[f] for f in strata_fields},
            "box": [float(v) for v in box] if box is not None else None,
            "review": review,
            "original": _context(row.get("original"), where + ": original"),
            "swapped": _context(row.get("swapped"), where + ": swapped"),
        }
    _need(pairs, "pairs ledger is empty")
    return pairs


def _action(value, where):
    _need(isinstance(value, dict), "%s: action must be an object" % where)
    kind = value.get("type")
    _need(isinstance(kind, str) and (kind in POINTER or kind in OTHER), "%s: unknown action type %r (use status 'unparsed' for parse failures)" % (where, kind))
    point = value.get("point")
    val = value.get("value")
    if kind in POINTER:
        ok = isinstance(point, list) and len(point) == 2 and all(_num(v) is not None and 0 <= v <= 1 for v in point)
        _need(ok, "%s: pointer action needs point [x, y] in [0, 1]" % where)
        point = (float(point[0]), float(point[1]))
        val = None
    else:
        _need(point is None, "%s: only pointer actions carry a point" % where)
        point = None
        if kind == "type":
            _need(isinstance(val, str), "%s: type action needs a string value" % where)
        elif kind == "key":
            ok = isinstance(val, str) or (isinstance(val, list) and all(isinstance(k, str) for k in val))
            _need(ok and val, "%s: key action needs a string or list of strings" % where)
        elif kind in ("scroll", "hscroll"):
            _need(_num(val) is not None, "%s: scroll needs a finite number" % where)
        elif kind == "terminate":
            _need(val is None or isinstance(val, str), "%s: terminate value must be a string or null" % where)
        else:
            val = None
    return canonical(kind, point, val)


def validate_responses(rows, pairs, n):
    ledger = {}
    seen = set()
    for number, row in rows:
        where = "responses line %d" % number
        _need(isinstance(row, dict), "%s must be an object" % where)
        pid, arm, index = row.get("pair_id"), row.get("arm"), row.get("sample_index")
        _need(_str(pid) and pid in pairs, "%s: unknown pair_id %r" % (where, pid))
        _need(arm in ARMS, "%s: arm must be original or swapped" % where)
        _need(_int(index, 0) and index < n, "%s: sample_index must be an integer in [0, %d)" % (where, n))
        _need((pid, arm, index) not in seen, "%s: duplicate sample %s/%s/%d" % (where, pid, arm, index))
        seen.add((pid, arm, index))
        status = row.get("status")
        _need(status in ("ok", "unparsed"), "%s: status must be ok or unparsed" % where)
        context = _context(row.get("context"), where + ": context")
        action = _action(row.get("action"), where) if status == "ok" else None
        ledger.setdefault(pid, {"original": {}, "swapped": {}})[arm][index] = (status, context, action)
    return ledger


def canonical(kind, point, value):
    if kind in POINTER:
        return (kind, point, None)
    if kind in ("type", "terminate"):
        return (kind, None, " ".join(str(value or "").split()).casefold())
    if kind == "key":
        keys = value.split("+") if isinstance(value, str) else value
        keys = tuple(k.strip(" \"'[]").casefold() for k in keys)
        return (kind, None, tuple(k for k in keys if k))
    if kind in ("scroll", "hscroll"):
        number = float(value)
        return (kind, None, (number > 0) - (number < 0))
    return (kind, None, None)


# ---------------------------------------------------------------- matching

def edit_distance(a, b):
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        new = [i]
        for j, y in enumerate(b, 1):
            new.append(min(row[j] + 1, new[j - 1] + 1, row[j - 1] + (x != y)))
        row = new
    return row[-1]


def match(a, b, box, eq):
    if a[0] != b[0]:
        return False
    if a[0] == "type" or a[0] == "terminate":
        longest = max(len(a[2]), len(b[2]))
        return longest == 0 or 1 - edit_distance(a[2], b[2]) / longest >= eq["text_similarity"]
    if a[0] in POINTER:
        (x1, y1), (x2, y2) = a[1], b[1]
        if box is not None and eq["use_target_box"]:
            inside = lambda x, y: box[0] <= x <= box[0] + box[2] and box[1] <= y <= box[1] + box[3]
            if inside(x1, y1) and inside(x2, y2):
                return True
        return math.hypot(x1 - x2, y1 - y2) <= eq["pointer_tolerance"]
    return a[2] == b[2]


def pair_stats(original, swapped, box, eq):
    def within(items):
        total = hits = 0
        for i in range(len(items)):
            for j in range(i + 1, len(items)):
                total += 1
                hits += match(items[i], items[j], box, eq)
        return hits / total
    cross = [match(a, b, box, eq) for a in original for b in swapped]
    return within(original), within(swapped), sum(cross) / len(cross)


def ssi_from_sums(den, cross):
    return None if den <= 0 else 1 - 2 * cross / den


def percentile(sorted_values, q):
    position = (len(sorted_values) - 1) * q
    low, high = int(math.floor(position)), int(math.ceil(position))
    return sorted_values[low] + (sorted_values[high] - sorted_values[low]) * (position - low)


def bootstrap(stats, draws, seed, scope):
    """95% interval from a bootstrap over trajectories (never over single inputs)."""
    groups = collections.defaultdict(lambda: [0.0, 0.0])
    for traj, koo, kss, kos in stats:
        groups[traj][0] += koo + kss
        groups[traj][1] += kos
    names = sorted(groups)
    rng = random.Random("%d|%s" % (seed, scope))
    values = []
    for _ in range(draws):
        den = cross = 0.0
        for name in rng.choices(names, k=len(names)):
            den += groups[name][0]
            cross += groups[name][1]
        value = ssi_from_sums(den, cross)
        if value is not None:
            values.append(value)
    if len(values) < 0.9 * draws:
        return None
    values.sort()
    return [percentile(values, 0.025), percentile(values, 0.975)]


# ---------------------------------------------------------------- scoring

def score(campaign, pairs, ledger, run, task_success):
    eq = campaign["equivalence"]
    n = campaign["sampling"]["n"]
    thresholds = campaign["thresholds"]
    blockers = []

    deviations = []
    if run.get("campaign_id") != campaign["campaign_id"]:
        deviations.append("campaign_id: frozen %r, run %r" % (campaign["campaign_id"], run.get("campaign_id")))
    run_policy = run.get("policy") if isinstance(run.get("policy"), dict) else {}
    for key in ("id", "version"):
        if campaign["policy"].get(key) != run_policy.get(key):
            deviations.append("policy.%s: frozen %r, run %r" % (key, campaign["policy"].get(key), run_policy.get(key)))
    run_sampling = run.get("sampling") if isinstance(run.get("sampling"), dict) else {}
    for key in ("n", "temperature", "top_p"):
        if campaign["sampling"][key] != run_sampling.get(key):
            deviations.append("sampling.%s: frozen %r, run %r" % (key, campaign["sampling"][key], run_sampling.get(key)))
    if deviations:
        blockers.append("protocol_deviation")

    invalid, incomplete, thin = [], [], []
    usable = []
    total_expected = unparsed = present = 0
    unparsed_by_arm = {arm: [0, 0] for arm in ARMS}
    for pid in sorted(pairs):
        pair = pairs[pid]
        reasons = []
        if pair["original"]["instruction_sha256"] != pair["swapped"]["instruction_sha256"]:
            reasons.append("confounded_instruction")
        if pair["original"]["history_sha256"] != pair["swapped"]["history_sha256"]:
            reasons.append("confounded_history")
        same_screen = pair["original"]["screenshot_sha256"] == pair["swapped"]["screenshot_sha256"]
        review = pair["review"]
        if pair["kind"] == "null_control" and not same_screen:
            reasons.append("null_control_screens_differ")
        if pair["kind"] != "null_control" and same_screen:
            reasons.append("edit_did_not_change_screenshot")
        if pair["kind"] == "state_change" and review["state_changing"] is not True:
            reasons.append("edit_not_reviewed_as_state_changing")
        if pair["kind"] == "cosmetic_control" and review["state_changing"] is not False:
            reasons.append("cosmetic_control_reviewed_as_state_changing")
        samples = ledger.get(pid, {"original": {}, "swapped": {}})
        missing = [arm for arm in ARMS if len(samples[arm]) != n]
        for arm in ARMS:
            total_expected += n
            present += len(samples[arm])
            for status, context, _ in samples[arm].values():
                unparsed_by_arm[arm][1] += 1
                if status == "unparsed":
                    unparsed += 1
                    unparsed_by_arm[arm][0] += 1
                if context != pair[arm]:
                    if "context_mismatch_%s" % arm not in reasons:
                        reasons.append("context_mismatch_%s" % arm)
        if reasons:
            invalid.append({"pair_id": pid, "reasons": reasons})
        if missing:
            incomplete.append({"pair_id": pid, "arms_missing_samples": missing,
                               "have": {arm: len(samples[arm]) for arm in ARMS}})
        if reasons or missing:
            continue
        ok = {arm: [s[2] for _, s in sorted(samples[arm].items()) if s[0] == "ok"] for arm in ARMS}
        if any(len(ok[arm]) < 2 for arm in ARMS):
            thin.append(pid)
            continue
        koo, kss, kos = pair_stats(ok["original"], ok["swapped"], pair["box"], eq)
        usable.append({"pair": pair, "koo": koo, "kss": kss, "kos": kos, "ok": ok})
    if invalid:
        blockers.append("invalid_pairs")
    if incomplete:
        blockers.append("incomplete_samples")
    rate = unparsed / present if present else 0.0
    if rate > thresholds["max_unparsed_rate"]:
        blockers.append("unparsed_rate_above_threshold")
    kinds_present = {p["kind"] for p in pairs.values()}
    if "null_control" not in kinds_present:
        blockers.append("no_null_control")
    if "state_change" not in kinds_present:
        blockers.append("no_state_change_pairs")

    scopes = []

    def add_scope(name, kind, items):
        stats = [(i["pair"]["trajectory"], i["koo"], i["kss"], i["kos"]) for i in items]
        den = sum(s[1] + s[2] for s in stats)
        cross = sum(s[3] for s in stats)
        value = ssi_from_sums(den, cross)
        trajectories = len({s[0] for s in stats})
        interval = bootstrap(stats, campaign["bootstrap"]["draws"], campaign["bootstrap"]["seed"], name) if stats else None
        low_n = trajectories < campaign["min_trajectories_per_stratum"]
        undefined = sum(1 for s in stats if s[1] + s[2] <= 0)
        if kind == "state_change":
            if value is None or interval is None or low_n:
                verdict = "inconclusive"
            elif interval[0] >= thresholds["min_ssi"]:
                verdict = "sensitive"
            elif interval[1] < thresholds["min_ssi"]:
                verdict = "insensitive"
            else:
                verdict = "inconclusive"
        else:
            if value is None or interval is None:
                verdict = "control_inconclusive"
            else:
                verdict = "control_ok" if interval[1] <= thresholds["max_control_ssi"] else "control_failed"
        scopes.append({"scope": name, "kind": kind, "ssi": value, "ci95": interval, "inputs": len(stats),
                       "trajectories": trajectories, "undefined_inputs": undefined, "low_n": low_n, "verdict": verdict})

    for kind in KINDS:
        items = [i for i in usable if i["pair"]["kind"] == kind]
        if not items:
            continue
        add_scope("%s:all" % kind, kind, items)
        if kind == "state_change":
            for field in campaign["strata"]:
                for value in sorted({i["pair"]["fields"][field] for i in items}):
                    add_scope("%s=%s" % (field, value), kind,
                              [i for i in items if i["pair"]["fields"][field] == value])
    by_name = {s["scope"]: s for s in scopes}
    if any(s["verdict"] in ("control_failed", "control_inconclusive") for s in scopes if s["kind"] != "state_change"):
        blockers.append("control_not_trusted")
    if "null_control" in kinds_present and "null_control:all" not in by_name:
        blockers.append("no_scored_null_control")
    if "state_change" in kinds_present and "state_change:all" not in by_name:
        blockers.append("no_scored_state_change_pairs")

    examples = []
    ranked = [i for i in usable if i["pair"]["kind"] == "state_change" and i["koo"] + i["kss"] > 0]
    ranked.sort(key=lambda i: (1 - 2 * i["kos"] / (i["koo"] + i["kss"]), -i["kos"], i["pair"]["pair_id"]))
    for item in ranked[:campaign.get("top_insensitive", 5)]:
        def modal(arm):
            clusters = []   # greedy clusters under the campaign's own equivalence rule
            for action in item["ok"][arm]:
                for cluster in clusters:
                    if match(cluster[0], action, item["pair"]["box"], eq):
                        cluster[1] += 1
                        break
                else:
                    clusters.append([action, 1])
            best = sorted(clusters, key=lambda c: (-c[1], repr(c[0])))[0]
            return {"action": _render(best[0]), "count": best[1], "of": len(item["ok"][arm])}
        examples.append({"pair_id": item["pair"]["pair_id"], "trajectory": item["pair"]["trajectory"],
                         "step": item["pair"]["step"], "strata": item["pair"]["fields"],
                         "k_oo": item["koo"], "k_ss": item["kss"], "k_os": item["kos"],
                         "pair_ssi": 1 - 2 * item["kos"] / (item["koo"] + item["kss"]),
                         "modal_original": modal("original"), "modal_swapped": modal("swapped")})

    joint = joint_reading(by_name.get("state_change:all"), task_success, thresholds, blockers)
    return {
        "scorer_version": VERSION,
        "campaign_id": campaign["campaign_id"],
        "policy": campaign["policy"],
        "trusted": not blockers,
        "blockers": sorted(set(blockers)),
        "protocol_deviations": deviations,
        "counts": {"pairs": len(pairs), "scored_pairs": len(usable), "invalid_pairs": invalid,
                   "incomplete_pairs": incomplete, "insufficient_valid_samples": thin,
                   "samples_expected": total_expected, "samples_present": present},
        "parsing": {"unparsed_rate": rate, "unparsed_by_arm": {a: {"unparsed": v[0], "samples": v[1]} for a, v in unparsed_by_arm.items()},
                    "max_unparsed_rate": thresholds["max_unparsed_rate"],
                    "rule": "unparsed samples are excluded from agreement and never count as coinciding"},
        "scopes": scopes,
        "task_success": task_success,
        "joint_reading": joint,
        "least_sensitive_inputs": examples,
        "thresholds": thresholds,
        "caveats": ["SSI measures dependence of the action on the screen, not whether the action is correct.",
                    "Intervals resample trajectories; they do not cover policy, prompt or edit-construction variance.",
                    "Results are valid only for the frozen edit set, sampling settings and equivalence rules."],
    }


def _render(action):
    kind, point, value = action
    if point is not None:
        return "%s(%.3f, %.3f)" % (kind, point[0], point[1])
    return "%s(%s)" % (kind, value) if value is not None else kind


def joint_reading(scope, task_success, thresholds, blockers):
    if task_success is None:
        return {"classification": "not_reported", "note": "no task-success result supplied; sensitivity cannot be read alone as grounding"}
    if blockers or scope is None or scope["verdict"] == "inconclusive" or "min_task_success" not in thresholds:
        return {"classification": "not_classified",
                "note": "needs a trusted run, a decisive sensitivity verdict and a frozen min_task_success"}
    high = task_success["value"] >= thresholds["min_task_success"]
    table = {
        ("sensitive", True): "screen-conditioned and succeeding",
        ("sensitive", False): "reads the screen but fails tasks: inspect grounding and planning errors, not replay",
        ("insensitive", True): "succeeds without depending on the screen: the benchmark may be solvable by replay; do not read success as grounding",
        ("insensitive", False): "neither screen-conditioned nor successful",
    }
    return {"classification": "%s_sensitivity_%s_success" % (scope["verdict"], "high" if high else "low"),
            "note": table[(scope["verdict"], high)]}


def validate_task_success(value):
    _need(isinstance(value, dict), "task success file must be an object")
    _need(_str(value.get("metric")) and _str(value.get("source")), "task success needs metric and source")
    _need(_num(value.get("value")) is not None, "task success value must be a finite number")
    _need(_int(value.get("n"), 1), "task success n must be an integer >= 1")
    ci = value.get("ci95")
    if ci is not None:
        _need(isinstance(ci, list) and len(ci) == 2 and all(_num(v) is not None for v in ci), "task success ci95 must be [low, high]")
    return {k: value[k] for k in ("metric", "value", "n", "source") } | ({"ci95": ci} if ci is not None else {})


# ---------------------------------------------------------------- output

def _fmt(value):
    return "n/a" if value is None else "%.3f" % value


def render_md(report):
    out = ["# Screen-state sensitivity report", "",
           "Campaign `%s`, policy `%s`, scorer %s" % (report["campaign_id"], report["policy"]["id"], report["scorer_version"]), "",
           "**Trusted: %s**" % ("yes" if report["trusted"] else "no"), ""]
    if report["blockers"]:
        out += ["Blockers: " + ", ".join(report["blockers"]), ""]
    for line in report["protocol_deviations"]:
        out.append("- protocol deviation: " + line)
    c = report["counts"]
    out += ["## Coverage", "",
            "- pairs: %d, scored: %d, invalid: %d, incomplete: %d, too few parsed samples: %d" % (
                c["pairs"], c["scored_pairs"], len(c["invalid_pairs"]), len(c["incomplete_pairs"]), len(c["insufficient_valid_samples"])),
            "- samples present/expected: %d/%d" % (c["samples_present"], c["samples_expected"]),
            "- unparsed rate: %s (max %s)" % (_fmt(report["parsing"]["unparsed_rate"]), report["parsing"]["max_unparsed_rate"])]
    for item in c["invalid_pairs"]:
        out.append("- invalid %s: %s" % (item["pair_id"], ", ".join(item["reasons"])))
    out += ["", "## Sensitivity (SSI)", ""]
    for s in report["scopes"]:
        ci = "n/a" if s["ci95"] is None else "[%s, %s]" % (_fmt(s["ci95"][0]), _fmt(s["ci95"][1]))
        out.append("- `%s`: SSI %s, 95%% CI %s, inputs %d, trajectories %d%s%s -> **%s**" % (
            s["scope"], _fmt(s["ssi"]), ci, s["inputs"], s["trajectories"],
            ", low_n" if s["low_n"] else "", ", %d undefined input(s)" % s["undefined_inputs"] if s["undefined_inputs"] else "", s["verdict"]))
    out += ["", "## Task success (separate axis)", ""]
    ts = report["task_success"]
    out.append("- not supplied" if ts is None else "- %s = %s (n=%d, source %s)" % (ts["metric"], ts["value"], ts["n"], ts["source"]))
    out.append("- joint reading: %s. %s" % (report["joint_reading"]["classification"], report["joint_reading"]["note"]))
    out += ["", "## Least sensitive inputs", ""]
    for e in report["least_sensitive_inputs"]:
        out.append("- `%s` (traj %s step %d): pair SSI %s; original mode %s x%d/%d; swapped mode %s x%d/%d" % (
            e["pair_id"], e["trajectory"], e["step"], _fmt(e["pair_ssi"]),
            e["modal_original"]["action"], e["modal_original"]["count"], e["modal_original"]["of"],
            e["modal_swapped"]["action"], e["modal_swapped"]["count"], e["modal_swapped"]["of"]))
    if not report["least_sensitive_inputs"]:
        out.append("- none scored")
    out += ["", "## Caveats", ""] + ["- " + line for line in report["caveats"]]
    return "\n".join(out) + "\n"


def write_output(text, path):
    if path is None:
        sys.stdout.write(text)
        sys.stdout.flush()
        return
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        handle.write(text)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, path)


def main(argv=None):
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("score", help="validate ledgers and score sensitivity")
    p.add_argument("--campaign", required=True)
    p.add_argument("--pairs", required=True)
    p.add_argument("--responses", required=True)
    p.add_argument("--run-config", required=True, help="actual run settings, compared with the frozen campaign")
    p.add_argument("--task-success", help="optional JSON with metric, value, n, source (reported as a separate axis)")
    p.add_argument("--format", choices=("json", "md"), default="json")
    p.add_argument("--out")
    p.add_argument("--check-only", action="store_true", help="validate and list blockers without printing scores")
    p.add_argument("--fail-on-verdict", action="store_true", help="exit 1 when the overall verdict is insensitive")
    args = parser.parse_args(argv)
    try:
        campaign = validate_campaign(load_json(args.campaign))
        pairs = validate_pairs(load_jsonl(args.pairs), campaign["strata"])
        ledger = validate_responses(load_jsonl(args.responses), pairs, campaign["sampling"]["n"])
        run = load_json(args.run_config)
        _need(isinstance(run, dict), "run config must be an object")
        task = validate_task_success(load_json(args.task_success)) if args.task_success else None
        report = score(campaign, pairs, ledger, run, task)
        if args.check_only:
            report = {k: report[k] for k in ("campaign_id", "trusted", "blockers", "protocol_deviations", "counts", "parsing")}
            text = json.dumps(report, indent=2, sort_keys=True) + "\n"
        else:
            text = json.dumps(report, indent=2, sort_keys=True) + "\n" if args.format == "json" else render_md(report)
        write_output(text, args.out)
    except InputError as exc:
        sys.stderr.write("error: %s\n" % exc)
        return EXIT_INPUT
    except OSError as exc:
        sys.stderr.write("error: output failed: %s\n" % exc)
        return EXIT_INPUT
    if report["blockers"]:
        return EXIT_INCOMPLETE
    if args.fail_on_verdict and not args.check_only:
        overall = [s for s in report["scopes"] if s["scope"] == "state_change:all"]
        if overall and overall[0]["verdict"] == "insensitive":
            return EXIT_VERDICT
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
