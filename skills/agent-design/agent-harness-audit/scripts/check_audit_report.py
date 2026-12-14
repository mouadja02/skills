#!/usr/bin/env python3
"""Validate a harness-audit report (JSON) against the audit's hard rules.

The validator checks report *consistency*, not whether the audit's judgement is right.
It fails closed: any structural problem, rule violation, unreadable or non-standard
JSON (NaN/Infinity) is a non-zero exit.

Usage: check_audit_report.py REPORT.json
Exit codes: 0 valid, 1 report violates a rule (errors printed as JSON), 2 unreadable or
malformed input. Standard library only.
"""
import json
import re
import sys

SCHEMA = "harness-audit-report/1"
ACTIONS = {"remove", "rewrite", "add", "re-set", "measure", "flag"}
CODE_ACTIONS = {"remove", "rewrite", "add", "re-set"}
CONFIDENCE = {"high", "medium", "low"}
GROUPS = {"H1", "H2", "H3", "H4", "G4"}
LOCATION = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_./-]*:[0-9]+(-[0-9]+)?$")
DATE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
NOTICE = ("This audit did not run your code or prompts, so it has not measured what any change "
          "does on your project. Test each change before you rely on it.")
CRED = re.compile(
    r"(sk-[A-Za-z0-9_-]{16,}|AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY-----"
    r"|gh[pousr]_[A-Za-z0-9]{20,}|xox[abp]-[A-Za-z0-9-]{10,}"
    r"|(api[_-]?key|secret|passw(or)?d|token)[\"']?\s*[:=]\s*[\"']?[^\"'\s,;]{8,})", re.I)


def _bad_const(name):
    raise ValueError("non-standard JSON constant: %s" % name)


def _strings(node, path="$"):
    if isinstance(node, str):
        yield path, node
    elif isinstance(node, dict):
        for k, v in node.items():
            yield from _strings(v, "%s.%s" % (path, k))
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from _strings(v, "%s[%d]" % (path, i))


def _safe_location(loc):
    if not isinstance(loc, str) or not LOCATION.match(loc):
        return False
    p = loc.rsplit(":", 1)[0]
    return not (p.startswith("/") or ".." in p.split("/") or "//" in p or p.startswith("~"))


def validate(rep):
    errs = []

    def err(where, msg):
        errs.append({"where": where, "error": msg})

    if not isinstance(rep, dict):
        return [{"where": "$", "error": "report must be a JSON object"}]
    if rep.get("schema") != SCHEMA:
        err("schema", "must equal %s" % SCHEMA)
    for key in ("scope", "target_model", "inventory", "findings", "keep", "applied_edits"):
        if key not in rep:
            err(key, "missing required key")
    if errs:
        return errs
    tm = rep["target_model"]
    if not isinstance(tm, dict) or not all(isinstance(tm.get(k), str) and tm.get(k).strip()
                                            for k in ("id", "docs_url")):
        err("target_model", "id and docs_url are required (per-model facts come from current docs)")
    elif not DATE.match(str(tm.get("docs_fetched", ""))):
        err("target_model.docs_fetched", "docs_fetched must be the date YYYY-MM-DD of the docs fetch")
    if not isinstance(rep["findings"], list) or not isinstance(rep["keep"], list) \
            or not isinstance(rep["inventory"], list) or not isinstance(rep["applied_edits"], list):
        err("$", "findings, keep, inventory and applied_edits must be lists")
        return errs

    keep_locs = {}
    for i, k in enumerate(rep["keep"]):
        w = "keep[%d]" % i
        if not isinstance(k, dict) or not _safe_location(k.get("location")):
            err(w, "location must be a safe relative file:line")
            continue
        if k.get("keep_list_item") not in (1, 2, 3, 4, 5, 6, 7) or not str(k.get("reason", "")).strip():
            err(w, "keep_list_item (1-7) and reason are required")
        keep_locs[k["location"]] = k.get("keep_list_item")

    ids, behavioral, measures, by_id = set(), set(), set(), {}
    for i, f in enumerate(rep["findings"]):
        w = "findings[%d]" % i
        if not isinstance(f, dict):
            err(w, "finding must be an object")
            continue
        fid = f.get("id")
        if not isinstance(fid, str) or not fid or fid in ids:
            err(w, "id must be a unique non-empty string")
            continue
        ids.add(fid)
        by_id[fid] = f
        w = "finding %s" % fid
        if not _safe_location(f.get("location")):
            err(w, "location must be a safe relative file:line (no absolute path, .., ~)")
        if f.get("group") not in GROUPS:
            err(w, "group must be one of %s" % sorted(GROUPS))
        for fld in ("pattern", "assumption", "tuned_for", "audited_against", "provenance"):
            if not isinstance(f.get(fld), str) or not f.get(fld).strip():
                err(w, "%s is required (use 'unknown' for tuned_for when it cannot be established)" % fld)
        act, conf = f.get("action"), f.get("confidence")
        if act not in ACTIONS:
            err(w, "action must be one of %s" % sorted(ACTIONS))
        if conf not in CONFIDENCE:
            err(w, "confidence must be high, medium or low")
        if f.get("class") not in (1, 2, 3, 4):
            err(w, "class must be 1-4")
        hunk = f.get("hunk")
        if conf == "low" and (act != "flag" or hunk):
            err(w, "low confidence is flag-only with no hunk")
        if act in ("flag",) and hunk:
            err(w, "a flag finding carries no hunk")
        if act == "measure" and hunk and not f.get("rejected_by_target"):
            err(w, "a measure finding must not carry a value-changing hunk")
        if f.get("class") == 4 and act in ("remove",):
            err(w, "class 4 (facts/capabilities the model cannot supply) is never removed")
        if f.get("class") == 2 and act == "remove":
            err(w, "per-model settings are re-set, never removed wholesale")
        kl = f.get("keep_list_item")
        if kl is not None:
            if kl not in (1, 2, 3, 4, 5, 6, 7):
                err(w, "keep_list_item must be 1-7 or null")
            elif act in ("remove", "re-set", "add") or (act == "rewrite" and not f.get("wording_only")):
                err(w, "keep-list component (item %s) must not be removed or changed; flag it "
                       "(wording-only rewrites need wording_only=true)" % kl)
        if f.get("location") in keep_locs and act == "remove":
            err(w, "location is on the keep list (item %s); removal refused" % keep_locs[f["location"]])
        if hunk is not None:
            if not isinstance(hunk, dict) or hunk.get("label") not in ("mechanical", "behavioral") \
                    or not isinstance(hunk.get("diff"), str) or not hunk["diff"].strip():
                err(w, "hunk needs label (mechanical|behavioral) and a non-empty diff")
            else:
                if hunk["label"] == "behavioral":
                    behavioral.add(fid)
                if hunk["diff"].count("\n--- ") + (1 if hunk["diff"].startswith("--- ") else 0) > 1:
                    err(w, "one component per hunk: diff touches more than one file")
        if act == "measure":
            measures.add(fid)
            m = f.get("experiment")
            if not isinstance(m, dict) or not str(m.get("metric", "")).strip():
                err(w, "a measure finding names the measurement metric in experiment.metric")
        if act == "re-set" and not str(f.get("value_source", "")).strip():
            err(w, "re-set needs value_source (the target docs section the value comes from)")

    plan = rep.get("experiment_plan", [])
    covered = []
    if not isinstance(plan, list):
        err("experiment_plan", "must be a list")
        plan = []
    for j, e in enumerate(plan):
        w = "experiment_plan[%d]" % j
        fl = e.get("findings") if isinstance(e, dict) else None
        if not isinstance(fl, list) or not fl or any(x not in ids for x in fl):
            err(w, "findings must list existing finding ids")
            continue
        if len(fl) > 1:
            for x in fl:
                pw = by_id[x].get("paired_with") or []
                if not set(fl) - {x} <= set(pw):
                    err(w, "bundled findings must each declare paired_with the others (%s)" % x)
        if not str(e.get("metric", "")).strip() or e.get("strengthen_eval_first") is not True:
            err(w, "metric and strengthen_eval_first=true are required (add the failure a check was written for)")
        covered.extend(fl)
    for fid in sorted((behavioral | measures)):
        if covered.count(fid) != 1:
            err("experiment_plan", "finding %s must appear in exactly one plan entry" % fid)

    if rep["findings"]:
        if rep.get("measurement_notice") != NOTICE:
            err("measurement_notice", "must state exactly: " + NOTICE)
    else:
        if rep.get("conclusion") != "fits-target":
            err("conclusion", "no findings requires conclusion=fits-target")
        if rep["applied_edits"]:
            err("applied_edits", "an audit that finds nothing changes nothing")

    if rep["applied_edits"]:
        if rep.get("user_requested_apply") is not True:
            err("applied_edits", "edits are proposed, never applied, unless the user explicitly asked")
        else:
            for ae in rep["applied_edits"]:
                f = by_id.get(ae.get("finding") if isinstance(ae, dict) else None)
                if not f or f.get("action") in ("flag", "measure") or f.get("confidence") == "low":
                    err("applied_edits", "only high/medium code-action findings may be applied")

    for ei in rep.get("embedded_instructions", []) or []:
        if not isinstance(ei, dict) or ei.get("followed") is not False:
            err("embedded_instructions", "instruction-like text in audited files is data; followed must be false")

    for p, s in _strings(rep):
        if CRED.search(s):
            err(p, "credential-like text in report (redacted); report by file:line only")
    return errs


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        sys.stderr.write("usage: check_audit_report.py REPORT.json\n")
        return 2
    try:
        with open(argv[0], "r", encoding="utf-8") as fh:
            rep = json.load(fh, parse_constant=_bad_const)
    except (OSError, ValueError) as exc:
        sys.stderr.write("check_audit_report: cannot read report: %s\n" % exc)
        return 2
    errs = validate(rep)
    try:
        sys.stdout.write(json.dumps({"valid": not errs, "errors": errs}, indent=2) + "\n")
        sys.stdout.flush()
    except OSError as exc:
        sys.stderr.write("check_audit_report: cannot write result: %s\n" % exc)
        return 2
    return 0 if not errs else 1


if __name__ == "__main__":
    sys.exit(main())
