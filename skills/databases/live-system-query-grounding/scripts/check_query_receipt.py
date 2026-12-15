#!/usr/bin/env python3
"""Validate a live-system query-grounding receipt (fail closed).

Usage: check_query_receipt.py RECEIPT.json [--db FIXTURE.sqlite]

Without --db the receipt is checked structurally and for internal consistency.
With --db (SQLite reference substrate) the claims are re-verified live: schema
fingerprint, every probe, every literal binding, and the final query's result
digest are recomputed through the read-only boundary in grounded_sqlite.py.

Exit codes: 0 valid, 1 invalid, 2 unusable input.
"""
import argparse
import json
import os
import re
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import grounded_sqlite as gs  # noqa: E402

HEX64 = re.compile(r"^[0-9a-f]{64}$")
FAILURE_CLASSES = {
    "unknown_column", "unknown_table", "ambiguous_column", "syntax", "authority",
    "timeout", "static_rejected", "zero_result", "wrong_value", "semantic",
    "engine_error",
}
STATUSES = {"answered", "abstained"}


class Unusable(Exception):
    pass


def _no_dupes(pairs):
    out = {}
    for k, v in pairs:
        if k in out:
            raise Unusable("duplicate JSON key: " + k)
        out[k] = v
    return out


def _reject_const(name):
    raise Unusable("non-standard JSON constant: " + name)


def load(path):
    try:
        with open(path, "rb") as fh:
            text = fh.read().decode("utf-8")
        data = json.loads(text, object_pairs_hook=_no_dupes, parse_constant=_reject_const)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, RecursionError) as exc:
        raise Unusable("cannot read receipt: " + str(exc))
    if not isinstance(data, dict):
        raise Unusable("receipt must be a JSON object")
    return data


def is_int(x):
    return isinstance(x, int) and not isinstance(x, bool)


def nonempty_str(x):
    return isinstance(x, str) and x.strip() != ""


def validate(r, db=None):
    errors, warnings = [], []
    err = errors.append

    if r.get("schema_version") != 1:
        err("schema_version must be 1")
    if not nonempty_str(r.get("request")):
        err("request must be a non-empty string")
    auth = r.get("authority")
    if not isinstance(auth, dict) or auth.get("read_only") is not True or not nonempty_str(auth.get("mechanism")):
        err("authority must declare read_only=true and a non-empty mechanism")
    budget = r.get("budget")
    ok_budget = (
        isinstance(budget, dict)
        and is_int(budget.get("max_tool_calls")) and budget["max_tool_calls"] >= 1
        and is_int(budget.get("max_repairs")) and budget["max_repairs"] >= 0
        and is_int(budget.get("row_cap")) and budget["row_cap"] >= 1
    )
    if not ok_budget:
        err("budget needs integer max_tool_calls>=1, max_repairs>=0, row_cap>=1")
    fp = r.get("schema_fingerprint")
    if not (isinstance(fp, str) and HEX64.match(fp)):
        err("schema_fingerprint must be 64 lowercase hex characters")
    calls = r.get("tool_calls")
    if not is_int(calls) or calls < 0:
        err("tool_calls must be a non-negative integer")
    elif ok_budget and calls > budget["max_tool_calls"]:
        err("tool_calls %d exceeds budget %d" % (calls, budget["max_tool_calls"]))
    for key in ("probes", "attempts", "literal_bindings"):
        if not isinstance(r.get(key), list):
            err(key + " must be a list")
    if not isinstance(r.get("assumptions"), list) or not all(nonempty_str(a) for a in r.get("assumptions", [])):
        err("assumptions must be a list of non-empty strings (may be empty)")
    ungrounded = r.get("ungrounded_literals", [])
    if not isinstance(ungrounded, list):
        err("ungrounded_literals must be a list")
        ungrounded = []
    decision = r.get("decision")
    if not isinstance(decision, dict) or decision.get("status") not in STATUSES:
        err("decision.status must be one of " + ", ".join(sorted(STATUSES)))
        return errors, warnings, {}
    if errors and not all(isinstance(r.get(k), list) for k in ("probes", "attempts", "literal_bindings")):
        return errors, warnings, {}

    probes, by_id = r["probes"], {}
    for i, pr in enumerate(probes):
        tag = "probes[%d]" % i
        if not isinstance(pr, dict):
            err(tag + " must be an object")
            continue
        pid = pr.get("id")
        if not nonempty_str(pid) or pid in by_id:
            err(tag + ": id must be a unique non-empty string")
            continue
        by_id[pid] = pr
        vals, cnts = pr.get("values"), pr.get("counts")
        if pr.get("kind") != "values" or not nonempty_str(pr.get("table")) or not nonempty_str(pr.get("column")):
            err(tag + ": kind must be 'values' with table and column")
        if not isinstance(vals, list) or not isinstance(cnts, list) or len(vals) != len(cnts):
            err(tag + ": values and counts must be lists of equal length")
            continue
        if not is_int(pr.get("distinct_total")) or pr.get("truncated") != (pr["distinct_total"] > len(vals)):
            err(tag + ": truncated must equal distinct_total > len(values)")
        if pr.get("schema_fingerprint") != fp:
            err(tag + ": captured under a different schema fingerprint (stale probe)")
        if pr.get("digest") != gs.probe_digest(pr):
            err(tag + ": digest does not match probe content")

    attempts = r["attempts"]
    max_attempts = 1 + budget["max_repairs"] if ok_budget else None
    if max_attempts is not None and len(attempts) > max_attempts:
        err("%d attempts exceed 1 + max_repairs (%d)" % (len(attempts), max_attempts))
    accepted = []
    for i, at in enumerate(attempts):
        tag = "attempts[%d]" % i
        if not isinstance(at, dict):
            err(tag + " must be an object")
            continue
        if at.get("n") != i + 1:
            err(tag + ": n must be contiguous starting at 1")
        if not nonempty_str(at.get("query")):
            err(tag + ": query must be a non-empty string")
        for flag in ("static_ok", "explain_ok", "executed"):
            if not isinstance(at.get(flag), bool):
                err(tag + ": " + flag + " must be boolean")
        if at.get("outcome") == "rejected":
            if at.get("failure_class") not in FAILURE_CLASSES:
                err(tag + ": rejected attempts need failure_class in " + ", ".join(sorted(FAILURE_CLASSES)))
        elif at.get("outcome") == "accepted":
            accepted.append(i)
            res = at.get("result")
            if not (isinstance(res, dict) and is_int(res.get("row_count")) and res["row_count"] >= 0
                    and isinstance(res.get("truncated"), bool) and isinstance(res.get("digest"), str)
                    and HEX64.match(res["digest"])):
                err(tag + ": accepted attempts need result{row_count,truncated,digest}")
            if not (at.get("static_ok") is True and at.get("explain_ok") is True and at.get("executed") is True):
                err(tag + ": accepted attempt must have static_ok, explain_ok and executed all true")
        else:
            err(tag + ": outcome must be 'accepted' or 'rejected'")
    if len(accepted) > 1 or (accepted and accepted[0] != len(attempts) - 1):
        err("only the last attempt may be accepted, and at most one")

    info = {"attempts": len(attempts), "probes": len(probes), "status": decision["status"]}
    final = None
    if decision["status"] == "abstained":
        me = decision.get("missing_evidence")
        if not (isinstance(me, list) and me and all(nonempty_str(x) for x in me)):
            err("abstained decision needs a non-empty missing_evidence list")
        if accepted:
            err("abstained although an attempt is marked accepted; mark it rejected with a failure_class")
        for forbidden in ("answer", "result", "query", "final_attempt"):
            if decision.get(forbidden) not in (None, ""):
                err("abstained decision must not carry " + forbidden)
    else:
        if not accepted:
            err("answered decision requires an accepted final attempt")
        elif decision.get("final_attempt") != len(attempts) or accepted[0] != len(attempts) - 1:
            err("decision.final_attempt must equal the last attempt number, and that attempt must be the accepted one")
        else:
            final = attempts[-1]
    if final is not None and isinstance(final.get("query"), str):
        info["final_query"] = final["query"]
        try:
            gs.static_check(final["query"])
            literals = gs.string_literals(final["query"])
            names = gs.referenced_names(final["query"])
        except gs.Rejected as exc:
            err("final query fails the static check: " + str(exc))
            literals, names = [], set()
        bound = {}
        for i, b in enumerate(r["literal_bindings"]):
            tag = "literal_bindings[%d]" % i
            if not isinstance(b, dict) or not isinstance(b.get("literal"), str):
                err(tag + " must be an object with a string literal")
                continue
            pr = by_id.get(b.get("probe"))
            if pr is None:
                err(tag + ": probe '%s' not found" % b.get("probe"))
                continue
            if (pr.get("table"), pr.get("column")) != (b.get("table"), b.get("column")):
                err(tag + ": table/column do not match the cited probe")
            if b["literal"] not in (pr.get("values") or []):
                err(tag + ": literal %r is not among the sampled stored values" % b["literal"])
            if str(b.get("column", "")).lower() not in names or str(b.get("table", "")).lower() not in names:
                err(tag + ": final query does not reference %s.%s" % (b.get("table"), b.get("column")))
            bound[b["literal"]] = b
        waived = {}
        for i, u in enumerate(ungrounded):
            if not (isinstance(u, dict) and isinstance(u.get("literal"), str) and nonempty_str(u.get("reason"))):
                err("ungrounded_literals[%d] needs literal and a non-empty reason" % i)
            else:
                waived[u["literal"]] = u["reason"]
        for lit in literals:
            if lit not in bound and lit not in waived:
                err("string literal %r has neither a grounded binding nor a stated waiver" % lit)
        for lit in bound:
            if lit not in literals:
                warnings.append("binding for %r is unused by the final query" % lit)
        if waived:
            warnings.append("%d literal(s) waived without live grounding" % len(waived))
        res = final.get("result") or {}
        if res.get("row_count") == 0 and not nonempty_str(decision.get("empty_result_explanation")):
            err("zero-row result needs decision.empty_result_explanation")
        if res.get("truncated") is True and not (isinstance(decision.get("limitations"), list) and decision["limitations"]):
            err("truncated result needs a non-empty decision.limitations list")

    if db is not None:
        live_checks(r, db, final, by_id, errors, info)
    else:
        warnings.append("structural check only: pass --db to re-verify evidence live")
    info["mode"] = "live" if db is not None else "structural"
    return errors, warnings, info


def live_checks(r, db, final, by_id, errors, info):
    try:
        live = gs.schema(db, counts=False)["schema_fingerprint"]
        if live != r.get("schema_fingerprint"):
            errors.append("schema drift: live fingerprint differs from the receipt")
        for pid, pr in by_id.items():
            if pr.get("kind") != "values":
                continue
            fresh = gs.values(db, pr["table"], pr["column"], pr.get("where"), pr.get("limit", 60))
            if fresh["digest"] != gs.probe_digest(pr) or fresh["values"] != pr["values"]:
                errors.append("probe '%s' is stale: live values differ" % pid)
        for b in r.get("literal_bindings", []):
            if isinstance(b, dict) and not gs.value_exists(db, b.get("table"), b.get("column"), b.get("literal")):
                errors.append("literal %r no longer exists in %s.%s" % (b.get("literal"), b.get("table"), b.get("column")))
        if final is not None and isinstance(final.get("query"), str):
            gs.explain(db, final["query"])
            row_cap = r["budget"]["row_cap"]
            out = gs.run_query(db, final["query"], row_cap=row_cap)
            res = final.get("result") or {}
            for key in ("row_count", "truncated", "digest"):
                if out[key] != res.get(key):
                    errors.append("live %s %r differs from receipt %r" % (key, out[key], res.get(key)))
            info["live_row_count"] = out["row_count"]
    except gs.Rejected as exc:
        errors.append("live verification rejected: " + str(exc))
    except gs.EngineError as exc:
        errors.append("live verification engine error (%s): %s" % (exc.failure_class, exc.message))


def main(argv=None):
    p = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    p.add_argument("receipt")
    p.add_argument("--db")
    a = p.parse_args(argv)
    try:
        receipt = load(a.receipt)
        errors, warnings, info = validate(receipt, a.db)
        text = json.dumps({"ok": not errors, "errors": errors, "warnings": warnings, "info": info},
                          indent=2, sort_keys=True) + "\n"
    except Unusable as exc:
        text = json.dumps({"ok": False, "errors": [str(exc)], "warnings": [], "info": {}}, indent=2) + "\n"
        code = 2
    else:
        code = 0 if not errors else 1
    try:
        sys.stdout.write(text)
        sys.stdout.flush()
    except (OSError, ValueError):
        return 4
    return code


if __name__ == "__main__":
    sys.exit(main())
