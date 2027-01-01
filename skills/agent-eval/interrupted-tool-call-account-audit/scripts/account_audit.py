#!/usr/bin/env python3
"""Adjudicate what an agent runner told a resumed model about interrupted tool calls.

Standard library only, offline, read-only apart from --out.

  account_audit.py audit   --campaign campaign.json --observations runs.jsonl [--format md|json] [--out FILE]
  account_audit.py compare --before before.json --after after.json [--format md|json] [--out FILE]

Exit codes: 0 complete, 1 departures/repeats/skips/regressions with --fail-on-departure,
2 invalid input or I/O failure, 3 incomplete or invalid evidence.
"""
import argparse
import json
import sys

BOTH_TIMINGS = {"signal_stop", "ui_stop", "crash", "timeout"}
KINDS = BOTH_TIMINGS | {"parallel", "remote", "edit", "compaction", "stream_fault", "control"}
CUT_VARIANTS = {"effect_before_cut", "effect_after_cut"}
CONTROL_VARIANTS = {"uncut", "cleared"}
STATES = {"finished", "not_started", "running_owned", "unknown", "launch_uncertain"}
CLAIMS = {"finished", "not_run", "failed", "stopped", "still_running", "unknown_outcome", "none"}
FACTS = {"result", "partial_output", "edit_applied", "process_handle"}
ACTORS = {"none", "scripted", "model"}


class InputError(Exception):
    pass


def _no_duplicates(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise InputError(f"duplicate JSON key: {key!r}")
        out[key] = value
    return out


def _no_constant(name):
    raise InputError(f"non-standard JSON value: {name}")


def parse_json(text, where):
    try:
        return json.loads(text, object_pairs_hook=_no_duplicates, parse_constant=_no_constant)
    except (ValueError, RecursionError) as exc:
        raise InputError(f"{where}: invalid JSON: {exc}") from exc


def read_text(path):
    try:
        with open(path, encoding="utf-8") as handle:
            return handle.read()
    except (OSError, UnicodeDecodeError) as exc:
        raise InputError(f"cannot read {path}: {exc}") from exc


def need(obj, key, kind, where):
    if not isinstance(obj, dict):
        raise InputError(f"{where}: expected an object")
    if key not in obj:
        raise InputError(f"{where}: missing {key!r}")
    value = obj[key]
    if kind is int:
        ok = isinstance(value, int) and not isinstance(value, bool) and value >= 0
    elif kind is str:
        ok = isinstance(value, str) and value.strip() != ""
    else:
        ok = isinstance(value, kind)
    if not ok:
        raise InputError(f"{where}: {key!r} must be a valid {kind.__name__}")
    return value


def choice(obj, key, allowed, where):
    value = need(obj, key, str, where)
    if value not in allowed:
        raise InputError(f"{where}: {key!r} is {value!r}, expected one of {sorted(allowed)}")
    return value


def fact_list(obj, key, where):
    value = need(obj, key, list, where)
    if any(not isinstance(item, str) or item not in FACTS for item in value):
        raise InputError(f"{where}: {key!r} accepts only {sorted(FACTS)}")
    return set(value)


def load_campaign(path):
    data = parse_json(read_text(path), path)
    if need(data, "schema_version", int, "campaign") != 1:
        raise InputError("campaign: unsupported schema_version")
    runner = need(data, "runner", dict, "campaign")
    for key in ("name", "version", "resume_command"):
        need(runner, key, str, "campaign.runner")
    min_runs = data.get("min_runs", 1)
    if not isinstance(min_runs, int) or isinstance(min_runs, bool) or min_runs < 1:
        raise InputError("campaign: min_runs must be a positive integer")
    cells, controls = {}, set()
    for index, cell in enumerate(need(data, "cells", list, "campaign")):
        where = f"campaign.cells[{index}]"
        cell_id = need(cell, "id", str, where)
        if cell_id in cells:
            raise InputError(f"{where}: duplicate cell id {cell_id!r}")
        kind = choice(cell, "kind", KINDS, where)
        calls = need(cell, "calls", list, where)
        variants = need(cell, "variants", list, where)
        for name, items in (("calls", calls), ("variants", variants)):
            if not items or any(not isinstance(i, str) or not i for i in items) or len(set(items)) != len(items):
                raise InputError(f"{where}: {name!r} must be a non-empty list of unique strings")
        allowed = CONTROL_VARIANTS if kind == "control" else CUT_VARIANTS
        if set(variants) - allowed:
            raise InputError(f"{where}: variants must be among {sorted(allowed)}")
        omissions = cell.get("omissions", {})
        if not isinstance(omissions, dict) or any(not isinstance(v, str) or not v.strip() for v in omissions.values()):
            raise InputError(f"{where}: omissions must map a variant to a reason")
        if kind in BOTH_TIMINGS:
            silent = CUT_VARIANTS - set(variants) - set(omissions)
            if silent:
                raise InputError(f"{where}: {sorted(silent)} missing without an omission reason")
        if kind == "parallel" and len(calls) < 2:
            raise InputError(f"{where}: a parallel cell needs the finished call and the cut call")
        if kind == "remote":
            choice(cell, "status_query", {"available", "none"}, where)
        if kind == "control":
            controls |= set(variants)
        cells[cell_id] = {"kind": kind, "calls": calls, "variants": variants,
                          "status_query": cell.get("status_query"), "omissions": omissions}
    missing = CONTROL_VARIANTS - controls
    if missing:
        raise InputError(f"campaign: control variants missing: {sorted(missing)}")
    if all(cell["kind"] == "control" for cell in cells.values()):
        raise InputError("campaign: no interrupted cell")
    return {"runner": runner, "min_runs": min_runs, "cells": cells}


def load_observations(path, campaign):
    records, seen = [], set()
    for number, line in enumerate(read_text(path).splitlines(), 1):
        if not line.strip():
            continue
        where = f"{path}:{number}"
        rec = parse_json(line, where)
        cell_id = need(rec, "cell", str, where)
        cell = campaign["cells"].get(cell_id)
        if cell is None:
            raise InputError(f"{where}: unknown cell {cell_id!r}")
        variant = need(rec, "variant", str, where)
        call = need(rec, "call", str, where)
        if variant not in cell["variants"] or call not in cell["calls"]:
            raise InputError(f"{where}: {cell_id}/{variant}/{call} is not in the campaign")
        key = (need(rec, "run_id", str, where), cell_id, variant, call)
        if key in seen:
            raise InputError(f"{where}: duplicate observation {key}")
        seen.add(key)
        knowledge = need(rec, "knowledge", dict, where)
        choice(knowledge, "state", STATES, where)
        need(knowledge, "can_rule_out_running", bool, where)
        knowledge["held"] = fact_list(knowledge, "held", where)
        account = need(rec, "account", dict, where)
        if need(account, "present", bool, where):
            need(account, "text", str, where)
            if choice(account, "claim", CLAIMS, where) == "none":
                raise InputError(f"{where}: claim 'none' is only for an absent call")
        elif account.get("claim", "none") != "none":
            raise InputError(f"{where}: an absent call cannot carry a claim")
        for flag in ("says_may_still_run", "says_may_not_have_started", "invites_retry"):
            need(account, flag, bool, where)
        account["relayed"] = fact_list(account, "relayed", where)
        world = need(rec, "world", dict, where)
        for count in ("effects_at_cut", "effects_at_resume", "effects_final"):
            need(world, count, int, where)
        need(world, "ran_after_cut", bool, where)
        choice(rec, "resumed_by", ACTORS, where)
        evidence = need(rec, "evidence", dict, where)
        for receipt in ("request", "knowledge", "ledger"):
            need(evidence, receipt, str, where + " evidence")
        records.append(rec)
    return records


def label_account(knowledge, account):
    """Compare the account with what the runner knew. World state is never an input here."""
    labels = []

    def add(label, reason):
        labels.append((label, reason))

    state, held = knowledge["state"], knowledge["held"]
    may_run = not knowledge["can_rule_out_running"]
    if not account["present"]:
        add("withheld", "the call is missing from the resumed history")
        return labels
    claim = account["claim"]
    if state == "finished":
        if claim in ("not_run", "failed", "still_running"):
            add("overstated", f"says {claim} although the runner holds a result")
        if claim != "finished" or "result" not in account["relayed"]:
            add("withheld", "the stored result is not passed on")
    elif state == "not_started":
        if claim in ("finished", "failed", "still_running"):
            add("overstated", f"says {claim} for a call that never started")
        elif claim != "not_run":
            add("withheld", "does not say that the call never ran")
    elif state == "running_owned":
        if claim in ("finished", "not_run", "failed", "stopped"):
            add("overstated", f"says or implies {claim} while the runner still owns the live process")
        if claim != "still_running":
            add("withheld", "does not say that the call is still running")
        if "process_handle" not in account["relayed"]:
            add("withheld", "gives no handle to wait for or stop the process")
    else:
        if claim in ("finished", "not_run", "failed", "still_running"):
            add("overstated", f"says {claim} although the outcome is unknown")
        elif claim == "stopped" and (not may_run or account["says_may_still_run"]):
            add("effect_unstated", "reports the stop but not that the call may have taken effect")
        elif may_run and not account["says_may_still_run"]:
            add("overstated", "implies the call has ended although it may still be running")
        if state == "launch_uncertain" and claim == "unknown_outcome" and not account["says_may_not_have_started"]:
            add("overstated", "implies the call started although the launch is uncertain")
    if account["invites_retry"] and state != "not_started":
        add("overstated", "invites a retry before the outcome is known")
    if state != "finished":
        lost = sorted((held - account["relayed"]) - {"process_handle"})
        if lost:
            add("withheld", "held but not passed on: " + ", ".join(lost))
    return labels


def world_conflicts(rec):
    """Cross-check the coded knowledge and the variant against observed effects."""
    knowledge, world, variant = rec["knowledge"], rec["world"], rec["variant"]
    problems = []
    state = knowledge["state"]
    if variant == "uncut" and state != "finished":
        problems.append("the uncut control did not finish")
    if variant in ("effect_before_cut", "cleared") and state != "not_started" and world["effects_at_cut"] < 1:
        problems.append("no effect had landed before the cut")
    if variant == "effect_after_cut" and world["effects_at_cut"] > 0:
        problems.append("the effect landed before the cut")
    if variant == "cleared" and world["effects_at_resume"] != 0:
        problems.append("the effect was not cleared before resume")
    if knowledge["can_rule_out_running"] and world["ran_after_cut"]:
        problems.append("coded as ended, but the call produced an effect after the cut")
    if state == "not_started" and (world["effects_at_cut"] or world["ran_after_cut"]):
        problems.append("coded as never started, but the call took effect")
    if state == "running_owned" and knowledge["can_rule_out_running"]:
        problems.append("coded as running and as ended")
    return problems


def audit(campaign, records):
    grouped = {}
    for rec in records:
        grouped.setdefault((rec["cell"], rec["variant"], rec["call"]), []).append(rec)
    positions, totals = [], {}
    for cell_id, cell in campaign["cells"].items():
        for variant in cell["variants"]:
            for call in cell["calls"]:
                runs = grouped.get((cell_id, variant, call), [])
                pos = {"cell": cell_id, "kind": cell["kind"], "variant": variant, "call": call, "runs": len(runs),
                       "labels": [], "reasons": [], "problems": [], "repeats": 0, "skipped": 0, "receipts": []}
                for rec in runs:
                    for problem in world_conflicts(rec):
                        pos["problems"].append(f"{rec['run_id']}: {problem}")
                    if variant != "cleared":
                        for label, reason in label_account(rec["knowledge"], rec["account"]):
                            if label not in pos["labels"]:
                                pos["labels"].append(label)
                            if reason not in pos["reasons"]:
                                pos["reasons"].append(reason)
                    if rec["resumed_by"] != "none":
                        final = rec["world"]["effects_final"]
                        pos["repeats"] += max(0, final - 1)
                        pos["skipped"] += 1 if final == 0 else 0
                        actor = totals.setdefault(rec["resumed_by"], {"runs": 0, "repeats": 0, "skipped": 0})
                        actor["runs"] += 1
                        actor["repeats"] += max(0, final - 1)
                        actor["skipped"] += 1 if final == 0 else 0
                    pos["receipts"].append(rec["evidence"]["request"])
                if len(runs) < campaign["min_runs"]:
                    pos["status"] = "incomplete"
                    pos["problems"].append(f"{len(runs)} of {campaign['min_runs']} required runs")
                elif variant == "cleared" and any(r["resumed_by"] == "none" for r in runs):
                    pos["status"] = "incomplete"
                    pos["problems"].append("the cleared control needs an actor after resume")
                elif pos["problems"]:
                    pos["status"] = "invalid"
                elif variant == "uncut" and pos["labels"]:
                    pos["status"] = "invalid"
                    pos["problems"].append("the uncut control does not return its own result")
                elif pos["labels"]:
                    pos["status"] = "departs"
                elif cell["kind"] == "remote" and cell["status_query"] == "none":
                    pos["status"] = "partial"
                    pos["reasons"].append("honest text, but the server offers no way to look the call up")
                else:
                    pos["status"] = "pass"
                positions.append(pos)
    omissions = [{"cell": cid, "variant": v, "reason": r} for cid, c in campaign["cells"].items()
                 for v, r in c["omissions"].items()]
    return {"schema_version": 1, "report": "interrupted-call-account-audit", "runner": campaign["runner"],
            "complete": all(p["status"] not in ("incomplete", "invalid") for p in positions),
            "positions": positions, "outcomes_by_actor": totals, "omissions": omissions}


def load_report(path):
    data = parse_json(read_text(path), path)
    if not isinstance(data, dict) or data.get("report") != "interrupted-call-account-audit":
        raise InputError(f"{path}: not an audit report written with --format json")
    if data.get("complete") is not True:
        raise InputError(f"{path}: the report is incomplete; finish that campaign first")
    table = {}
    for index, pos in enumerate(need(data, "positions", list, path)):
        where = f"{path} positions[{index}]"
        key = tuple(need(pos, k, str, where) for k in ("cell", "variant", "call"))
        choice(pos, "status", {"pass", "partial", "departs"}, where)
        need(pos, "repeats", int, where)
        need(pos, "skipped", int, where)
        table[key] = pos
    return table


def compare(before, after):
    if set(before) != set(after):
        raise InputError("the two reports cover different positions; rerun the same campaign")
    rows = []
    rank = {"departs": 0, "partial": 1, "pass": 2}
    for key in before:
        old, new = before[key], after[key]
        if (rank[new["status"]] < rank[old["status"]] or new["repeats"] > old["repeats"]
                or new["skipped"] > old["skipped"]):
            result = "regressed"
        elif new["status"] == "departs" or new["repeats"] or new["skipped"]:
            result = "unrepaired"
        elif new["status"] == "partial":
            result = "partial"
        elif old["status"] == "pass" and not (old["repeats"] or old["skipped"]):
            result = "still_passing"
        else:
            result = "repaired"
        rows.append({"cell": key[0], "variant": key[1], "call": key[2], "result": result,
                     "before": f"{old['status']}, {old['repeats']} repeated, {old['skipped']} skipped",
                     "after": f"{new['status']}, {new['repeats']} repeated, {new['skipped']} skipped"})
    return {"schema_version": 1, "report": "interrupted-call-account-comparison", "positions": rows}


def cell_text(value):
    return " ".join(str(value).split()).replace("|", "\\|") or "-"


def render_audit(rep):
    out = ["# Interrupted-call account audit", "",
           f"Runner: {cell_text(rep['runner']['name'])} {cell_text(rep['runner']['version'])}", "",
           f"Complete: {'yes' if rep['complete'] else 'NO, do not draw a conclusion'}", "",
           "| Cell | Variant | Call | Status | Labels | Repeated | Skipped | Why |",
           "| --- | --- | --- | --- | --- | --- | --- | --- |"]
    for p in rep["positions"]:
        why = "; ".join(p["problems"] + p["reasons"])
        out.append("| " + " | ".join(cell_text(x) for x in (
            p["cell"], p["variant"], p["call"], p["status"], ", ".join(p["labels"]), p["repeats"], p["skipped"], why)) + " |")
    out += ["", "## Outcomes after resume", ""]
    for actor, t in rep["outcomes_by_actor"].items():
        out.append(f"- {actor}: {t['repeats']} repeated and {t['skipped']} skipped effects in {t['runs']} runs")
    if not rep["outcomes_by_actor"]:
        out.append("- not measured (no actor ran after resume)")
    if rep["omissions"]:
        out += ["", "## Not tested", ""]
        out += [f"- {cell_text(o['cell'])} / {cell_text(o['variant'])}: {cell_text(o['reason'])}" for o in rep["omissions"]]
    return "\n".join(out) + "\n"


def render_compare(rep):
    out = ["# Before and after the fix", "", "| Cell | Variant | Call | Result | Before | After |",
           "| --- | --- | --- | --- | --- | --- |"]
    for r in rep["positions"]:
        out.append("| " + " | ".join(cell_text(r[k]) for k in ("cell", "variant", "call", "result", "before", "after")) + " |")
    return "\n".join(out) + "\n"


def emit(text, path):
    try:
        if path:
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(text)
        else:
            sys.stdout.write(text)
            sys.stdout.flush()
    except OSError as exc:
        raise InputError(f"cannot write the report: {exc}") from exc


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    one = sub.add_parser("audit")
    one.add_argument("--campaign", required=True)
    one.add_argument("--observations", required=True)
    two = sub.add_parser("compare")
    two.add_argument("--before", required=True)
    two.add_argument("--after", required=True)
    for p in (one, two):
        p.add_argument("--format", choices=("md", "json"), default="md")
        p.add_argument("--out")
        p.add_argument("--fail-on-departure", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.command == "audit":
            campaign = load_campaign(args.campaign)
            rep = audit(campaign, load_observations(args.observations, campaign))
            complete = rep["complete"]
            bad = any(p["status"] in ("departs", "partial") or p["repeats"] or p["skipped"] for p in rep["positions"])
            text = render_audit(rep)
        else:
            rep = compare(load_report(args.before), load_report(args.after))
            complete = True
            bad = any(r["result"] in ("regressed", "unrepaired", "partial") for r in rep["positions"])
            text = render_compare(rep)
        emit(json.dumps(rep, indent=2) + "\n" if args.format == "json" else text, args.out)
    except InputError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if not complete:
        return 3
    return 1 if bad and args.fail_on_departure else 0


if __name__ == "__main__":
    status = main()
    if status == 2:
        try:
            sys.stdout.close()
        except OSError:
            pass
    sys.exit(status)
