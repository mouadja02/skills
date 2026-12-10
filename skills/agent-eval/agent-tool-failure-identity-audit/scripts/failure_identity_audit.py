#!/usr/bin/env python3
"""Failure-identity audit: adjudicate matched tool-failure executions.

Input: a frozen campaign (targets, ordered identity layers, fault shapes, named
obligations) and JSONL observations from matched executions:

  failure        the failed tool result goes through the converter under test
  error_channel  the same failure goes through the host's own error channel
  control        a successful call goes through the same path

Output: a framework-by-failure-shape verdict matrix. The script is standard
library only, performs no network or model calls, and never executes the
systems under test. It validates strictly and fails closed.

Exit codes: 0 complete and no violation, 1 violation present and
--fail-on-violation given, 2 invalid input or I/O failure, 3 incomplete or
invalid cells.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

CONTROL_SHAPE = "success_control"
ARMS = ("failure", "error_channel", "control")
LEVELS = ("direct", "conditional", "unresolved", "policy_contrast")
DECISIONS = ("continue", "stop")
STATUSES = ("failed", "succeeded", "running")
ERROR_CHANNELS = ("available", "none")
INVALID_VERDICTS = ("invalid_fixture", "invalid_reference", "invalid_control", "incomplete")
OBS_ALLOWED = {
    "target", "variant", "shape", "arm", "config_id", "source_failed", "identity",
    "continue_decision", "error_counter", "retry_counter", "workflow_status",
    "text_preserved", "evidence",
}
OBS_REQUIRED = {"target", "variant", "shape", "arm", "source_failed", "identity", "evidence"}
CAMPAIGN_ALLOWED = {
    "campaign_id", "layers", "shapes", "default_config", "targets", "obligations",
    "unsupported", "notes",
}
MAX_COUNTER = 10**9


class AuditError(Exception):
    """Invalid input. Reported on stderr with exit code 2."""


# ---------------------------------------------------------------- strict JSON


def _reject_constant(name: str) -> Any:
    raise AuditError(f"non-finite JSON constant {name!r} is not allowed")


def _finite_float(text: str) -> float:
    value = float(text)
    if not math.isfinite(value):
        raise AuditError(f"non-finite JSON number {text!r} is not allowed")
    return value


def _no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise AuditError(f"duplicate JSON key {key!r}")
        out[key] = value
    return out


def loads(text: str, where: str) -> Any:
    try:
        return json.loads(
            text,
            parse_constant=_reject_constant,
            parse_float=_finite_float,
            object_pairs_hook=_no_duplicates,
        )
    except json.JSONDecodeError as exc:
        raise AuditError(f"{where}: invalid JSON: {exc}") from exc
    except AuditError as exc:
        raise AuditError(f"{where}: {exc}") from exc


def read_text(path: str) -> str:
    try:
        return Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise AuditError(f"cannot read {path}: {exc}") from exc


# ------------------------------------------------------------------ validation


def _is_str(value: Any) -> bool:
    return type(value) is str and value.strip() != ""


def _is_bool(value: Any) -> bool:
    return type(value) is bool


def _is_count(value: Any) -> bool:
    return type(value) is int and 0 <= value <= MAX_COUNTER


def _unique_strings(value: Any, where: str, minimum: int) -> list[str]:
    if type(value) is not list or len(value) < minimum:
        raise AuditError(f"{where}: expected a list of at least {minimum} strings")
    if not all(_is_str(v) for v in value):
        raise AuditError(f"{where}: entries must be non-empty strings")
    if len(set(value)) != len(value):
        raise AuditError(f"{where}: entries must be unique")
    return list(value)


def validate_campaign(raw: Any) -> dict[str, Any]:
    if type(raw) is not dict:
        raise AuditError("campaign must be a JSON object")
    unknown = set(raw) - CAMPAIGN_ALLOWED
    if unknown:
        raise AuditError(f"campaign: unknown fields {sorted(unknown)}")
    if not _is_str(raw.get("campaign_id")):
        raise AuditError("campaign: campaign_id must be a non-empty string")
    layers = _unique_strings(raw.get("layers"), "campaign.layers", 2)
    shapes = _unique_strings(raw.get("shapes"), "campaign.shapes", 1)
    if CONTROL_SHAPE in shapes:
        raise AuditError(f"campaign.shapes: {CONTROL_SHAPE!r} is reserved for the control arm")
    if not _is_str(raw.get("default_config")):
        raise AuditError("campaign: default_config must be a non-empty string")

    targets_raw = raw.get("targets")
    if type(targets_raw) is not list or not targets_raw:
        raise AuditError("campaign.targets must be a non-empty list")
    targets: dict[str, dict[str, Any]] = {}
    for t in targets_raw:
        if type(t) is not dict:
            raise AuditError("campaign.targets entries must be objects")
        tid = t.get("id")
        if not _is_str(tid) or tid in targets:
            raise AuditError(f"campaign.targets: missing or duplicate id {tid!r}")
        if not _is_str(t.get("version")):
            raise AuditError(f"target {tid}: version (pinned) must be a non-empty string")
        if t.get("error_channel") not in ERROR_CHANNELS:
            raise AuditError(f"target {tid}: error_channel must be one of {ERROR_CHANNELS}")
        variants_raw = t.get("variants")
        if type(variants_raw) is not list or not variants_raw:
            raise AuditError(f"target {tid}: variants must be a non-empty list")
        variants: dict[str, dict[str, Any]] = {}
        for v in variants_raw:
            if type(v) is not dict or not _is_str(v.get("id")) or v["id"] in variants:
                raise AuditError(f"target {tid}: variant needs a unique string id")
            if set(v) - {"id", "fix_of"}:
                raise AuditError(f"target {tid}: variant {v['id']}: unknown fields")
            variants[v["id"]] = v
        for v in variants.values():
            fix_of = v.get("fix_of")
            if fix_of is not None and (not _is_str(fix_of) or fix_of not in variants or fix_of == v["id"]):
                raise AuditError(f"target {tid}: variant {v['id']}: fix_of must name another variant")
        if all(v.get("fix_of") is not None for v in variants.values()):
            raise AuditError(f"target {tid}: at least one variant must not be a fix")
        targets[tid] = {"id": tid, "version": t["version"], "error_channel": t["error_channel"],
                        "variants": variants}

    obligations: dict[tuple[str, str], dict[str, Any]] = {}
    for o in raw.get("obligations", []):
        if type(o) is not dict:
            raise AuditError("campaign.obligations entries must be objects")
        allowed = {"target", "shape", "level", "basis", "required_layers", "condition",
                   "condition_confirmed", "documented_projection"}
        if set(o) - allowed:
            raise AuditError(f"obligation {o.get('target')}/{o.get('shape')}: unknown fields")
        key = (o.get("target"), o.get("shape"))
        if not (_is_str(key[0]) and _is_str(key[1])) or key[0] not in targets or key[1] not in shapes:
            raise AuditError(f"obligation {key}: unknown target or shape")
        if key in obligations:
            raise AuditError(f"obligation {key}: duplicate")
        if o.get("level") not in LEVELS:
            raise AuditError(f"obligation {key}: level must be one of {LEVELS}")
        if not _is_str(o.get("basis")):
            raise AuditError(f"obligation {key}: basis (citation) is required")
        required = o.get("required_layers", layers[1:])
        required = _unique_strings(required, f"obligation {key}.required_layers", 1)
        if not set(required) <= set(layers[1:]):
            raise AuditError(f"obligation {key}: required_layers must be non-wire campaign layers")
        if o["level"] == "conditional" and not _is_str(o.get("condition")):
            raise AuditError(f"obligation {key}: conditional level needs a condition")
        confirmed = o.get("condition_confirmed")
        if confirmed is not None and not _is_bool(confirmed):
            raise AuditError(f"obligation {key}: condition_confirmed must be true, false or null")
        projection = o.get("documented_projection", False)
        if not _is_bool(projection):
            raise AuditError(f"obligation {key}: documented_projection must be boolean")
        obligations[key] = {"level": o["level"], "basis": o["basis"], "required_layers": required,
                            "condition": o.get("condition"), "condition_confirmed": confirmed,
                            "documented_projection": projection}

    unsupported: dict[tuple[str, str], str] = {}
    for u in raw.get("unsupported", []):
        if type(u) is not dict or set(u) != {"target", "shape", "reason"}:
            raise AuditError("campaign.unsupported entries need exactly target, shape, reason")
        key = (u["target"], u["shape"])
        if not (_is_str(key[0]) and _is_str(key[1])) or key[0] not in targets or key[1] not in shapes \
                or not _is_str(u["reason"]):
            raise AuditError(f"unsupported {key}: unknown target/shape or empty reason")
        if key in unsupported or key in obligations:
            raise AuditError(f"unsupported {key}: duplicate or also has an obligation")
        unsupported[key] = u["reason"]

    for tid in targets:
        for shape in shapes:
            if (tid, shape) not in obligations and (tid, shape) not in unsupported:
                raise AuditError(f"cell {tid}/{shape} has neither an obligation nor an unsupported reason")

    return {"campaign_id": raw["campaign_id"], "layers": layers, "shapes": shapes,
            "default_config": raw["default_config"], "targets": targets,
            "obligations": obligations, "unsupported": unsupported}


def validate_observations(text: str, campaign: dict[str, Any]) -> dict[tuple, dict[str, Any]]:
    layers = campaign["layers"]
    index: dict[tuple, dict[str, Any]] = {}
    count = 0
    for lineno, line in enumerate(text.split("\n"), 1):
        if not line.strip():
            continue
        where = f"observations line {lineno}"
        ob = loads(line, where)
        count += 1
        if type(ob) is not dict:
            raise AuditError(f"{where}: must be an object")
        if set(ob) - OBS_ALLOWED:
            raise AuditError(f"{where}: unknown fields {sorted(set(ob) - OBS_ALLOWED)}")
        if OBS_REQUIRED - set(ob):
            raise AuditError(f"{where}: missing fields {sorted(OBS_REQUIRED - set(ob))}")
        tid, vid, shape, arm = ob["target"], ob["variant"], ob["shape"], ob["arm"]
        target = campaign["targets"].get(tid) if _is_str(tid) else None
        if target is None or not _is_str(vid) or vid not in target["variants"]:
            raise AuditError(f"{where}: unknown target/variant {tid!r}/{vid!r}")
        if arm not in ARMS:
            raise AuditError(f"{where}: arm must be one of {ARMS}")
        if arm == "control":
            if shape != CONTROL_SHAPE:
                raise AuditError(f"{where}: control arm must use shape {CONTROL_SHAPE!r}")
        else:
            if shape not in campaign["shapes"]:
                raise AuditError(f"{where}: unknown shape {shape!r}")
            if (tid, shape) in campaign["unsupported"]:
                raise AuditError(f"{where}: observation for declared-unsupported cell {tid}/{shape}")
            if arm == "error_channel" and target["error_channel"] == "none":
                raise AuditError(f"{where}: target {tid} declares no error channel")
        config = ob.get("config_id", campaign["default_config"])
        if not _is_str(config):
            raise AuditError(f"{where}: config_id must be a non-empty string")
        if not _is_bool(ob["source_failed"]):
            raise AuditError(f"{where}: source_failed must be a JSON boolean")
        ident = ob["identity"]
        if type(ident) is not dict or set(ident) - set(layers):
            raise AuditError(f"{where}: identity must be an object keyed by campaign layers")
        for layer, value in ident.items():
            if value is not None and not _is_bool(value):
                raise AuditError(f"{where}: identity[{layer}] must be true, false or null (got {value!r})")
        if not _is_str(ob["evidence"]):
            raise AuditError(f"{where}: evidence (receipt id or path) is required")
        if ob.get("continue_decision") not in (None, *DECISIONS):
            raise AuditError(f"{where}: continue_decision must be one of {DECISIONS} or null")
        if ob.get("workflow_status") not in (None, *STATUSES):
            raise AuditError(f"{where}: workflow_status must be one of {STATUSES} or null")
        for field in ("error_counter", "retry_counter"):
            if ob.get(field) is not None and not _is_count(ob[field]):
                raise AuditError(f"{where}: {field} must be a non-negative integer or null")
        if ob.get("text_preserved") is not None and not _is_bool(ob["text_preserved"]):
            raise AuditError(f"{where}: text_preserved must be boolean or null")
        norm = dict(ob)
        norm["config_id"] = config
        norm["identity"] = {layer: ident.get(layer) for layer in layers}
        key = (tid, vid, shape, arm, config)
        if key in index:
            raise AuditError(f"{where}: duplicate observation for {key}")
        index[key] = norm
    if count == 0:
        raise AuditError("observations: no records")
    return index


# -------------------------------------------------------------- classification


def divergence(fail: dict[str, Any], ref: dict[str, Any]) -> list[str]:
    out = []
    for field, name in (("continue_decision", "decision"), ("workflow_status", "status"),
                        ("error_counter", "error_counter"), ("retry_counter", "retry_counter")):
        a, b = fail.get(field), ref.get(field)
        if a is not None and b is not None and a != b:
            out.append(name)
    return out


def classify_cell(campaign, tid, vid, shape, config, index) -> dict[str, Any]:
    layers = campaign["layers"]
    target = campaign["targets"][tid]
    obl = campaign["obligations"][(tid, shape)]
    fail = index.get((tid, vid, shape, "failure", config))
    ref = index.get((tid, vid, shape, "error_channel", config))
    ctrl = index.get((tid, vid, CONTROL_SHAPE, "control", config))
    cell: dict[str, Any] = {
        "target": tid, "variant": vid, "shape": shape, "config_id": config,
        "level": obl["level"], "verdict": None, "lost_at": None, "attribution": None,
        "divergence": [], "hidden_divergence": False, "text_lost": False,
        "reasons": [], "evidence": [],
    }
    for ob in (fail, ref, ctrl):
        if ob is not None:
            cell["evidence"].append(ob["evidence"])

    missing = []
    if fail is None:
        missing.append("failure")
    if target["error_channel"] == "available" and ref is None:
        missing.append("error_channel")
    if ctrl is None:
        missing.append("control")
    if missing:
        cell["verdict"] = "incomplete"
        cell["reasons"].append("missing required arm(s): " + ", ".join(missing))
        return cell

    if ctrl["source_failed"] or any(v is True for v in ctrl["identity"].values()):
        cell["verdict"] = "invalid_control"
        cell["reasons"].append("success control reports failure at some layer; every verdict for this target/config is untrustworthy")
        return cell
    if fail["source_failed"] is not True or fail["identity"][layers[0]] is not True:
        cell["verdict"] = "invalid_fixture"
        cell["reasons"].append(f"injected failure not confirmed at wire layer {layers[0]!r}; loss cannot be attributed to a conversion")
        return cell
    if ref is not None:
        bad = [layer for layer in layers[1:] if ref["identity"][layer] is False]
        if ref["source_failed"] is not True or bad:
            cell["verdict"] = "invalid_reference"
            cell["reasons"].append("host's own error channel loses failure identity at " + ", ".join(bad or ["source"]) + "; no reference to compare against")
            return cell

    if fail.get("text_preserved") is False:
        cell["text_lost"] = True
    lost = [layer for layer in layers[1:] if fail["identity"][layer] is False]
    required = obl["required_layers"]
    lost_req = [layer for layer in lost if layer in required]
    if lost:
        first = lost[0]
        cell["lost_at"] = first
        pos = layers.index(first)
        cell["attribution"] = "exact" if fail["identity"][layers[pos - 1]] is True else "interval"
    if ref is not None:
        cell["divergence"] = divergence(fail, ref)
        counters = [d for d in cell["divergence"] if d.endswith("_counter")]
        cell["hidden_divergence"] = bool(counters) and "decision" not in cell["divergence"]

    unobserved = [layer for layer in required if fail["identity"][layer] is None]
    if lost_req:
        level = obl["level"]
        if obl["documented_projection"]:
            verdict = "disclosed_erosion"
            cell["reasons"].append(f"identity lost at {cell['lost_at']} but the host documents this projection ({obl['basis']})")
        elif level == "direct":
            verdict = "violation"
            cell["reasons"].append(f"failure identity lost at {cell['lost_at']} against direct obligation: {obl['basis']}")
        elif level == "conditional":
            if obl["condition_confirmed"] is True:
                verdict = "violation"
                cell["reasons"].append(f"loss at {cell['lost_at']} and condition confirmed: {obl['condition']}")
            elif obl["condition_confirmed"] is False:
                verdict = "not_applicable"
                cell["reasons"].append(f"loss at {cell['lost_at']} but condition not met: {obl['condition']}")
            else:
                verdict = "conditional_witness"
                cell["reasons"].append(f"loss at {cell['lost_at']}; applies only if: {obl['condition']} (unconfirmed)")
        elif level == "policy_contrast":
            verdict = "policy_contrast"
            cell["reasons"].append(f"loss at {cell['lost_at']} is a stated policy contrast: {obl['basis']}")
        else:
            verdict = "unresolved"
            cell["reasons"].append(f"loss at {cell['lost_at']} but applicability of the obligation is unresolved: {obl['basis']}")
        if verdict == "violation" and config != campaign["default_config"]:
            verdict = "conditional_witness"
            cell["reasons"].append(f"observed only under non-default config {config!r}; obligations are stated for {campaign['default_config']!r}")
        cell["verdict"] = verdict
    elif unobserved:
        cell["verdict"] = "incomplete"
        cell["reasons"].append("required layer(s) not observed: " + ", ".join(unobserved) + "; final status alone cannot establish a violation")
    elif lost:
        cell["verdict"] = "recovered"
        cell["reasons"].append(f"identity lost at non-required layer {lost[0]} only; required layers hold")
    elif cell["divergence"]:
        if obl["level"] == "policy_contrast":
            cell["verdict"] = "policy_contrast"
            cell["reasons"].append("identity preserved; arms differ only in policy state: " + ", ".join(cell["divergence"]))
        else:
            cell["verdict"] = "unresolved"
            cell["reasons"].append("identity preserved but arms diverge on " + ", ".join(cell["divergence"]) + "; needs a contract decision")
    else:
        cell["verdict"] = "preserved"
    if cell["hidden_divergence"]:
        cell["reasons"].append("continue decisions match but counters differ (hidden divergence)")
    return cell


def build_report(campaign: dict[str, Any], index: dict[tuple, dict[str, Any]]) -> dict[str, Any]:
    default = campaign["default_config"]
    cells: list[dict[str, Any]] = []
    for tid, target in campaign["targets"].items():
        for vid in target["variants"]:
            configs = sorted({k[4] for k in index if k[0] == tid and k[1] == vid} | {default})
            for config in configs:
                for shape in campaign["shapes"]:
                    if (tid, shape) in campaign["unsupported"]:
                        if config == default:
                            cells.append({"target": tid, "variant": vid, "shape": shape,
                                          "config_id": config, "verdict": "unsupported",
                                          "reasons": [campaign["unsupported"][(tid, shape)]],
                                          "lost_at": None, "evidence": []})
                        continue
                    if config != default and (tid, vid, shape, "failure", config) not in index \
                            and (tid, vid, shape, "error_channel", config) not in index:
                        continue
                    cells.append(classify_cell(campaign, tid, vid, shape, config, index))

    sensitive = []
    groups: dict[tuple, dict[str, str]] = {}
    for c in cells:
        groups.setdefault((c["target"], c["variant"], c["shape"]), {})[c["config_id"]] = c["verdict"]
    for (tid, vid, shape), verdicts in sorted(groups.items()):
        if len(set(verdicts.values())) > 1:
            sensitive.append({"target": tid, "variant": vid, "shape": shape, "verdicts": verdicts})

    layers = campaign["layers"]
    repairs = []
    by_key = {(c["target"], c["variant"], c["shape"]): c for c in cells if c["config_id"] == default}
    for tid, target in campaign["targets"].items():
        for vid, v in target["variants"].items():
            base_id = v.get("fix_of")
            if base_id is None:
                continue
            for shape in campaign["shapes"]:
                base, fixed = by_key.get((tid, base_id, shape)), by_key.get((tid, vid, shape))
                if base is None or fixed is None or base["verdict"] == "unsupported":
                    continue
                if base["verdict"] in INVALID_VERDICTS or fixed["verdict"] in INVALID_VERDICTS:
                    cls = "unverifiable"
                elif base["lost_at"] is None:
                    cls = "not_applicable"
                elif fixed["lost_at"] is None:
                    cls = "repaired"
                else:
                    b, f = layers.index(base["lost_at"]), layers.index(fixed["lost_at"])
                    cls = "partially_repaired_loss_moved" if f > b else "unrepaired" if f == b else "regressed"
                repairs.append({"target": tid, "variant": vid, "fix_of": base_id, "shape": shape,
                                "classification": cls, "base_lost_at": base["lost_at"],
                                "fixed_lost_at": fixed["lost_at"]})

    counts: dict[str, int] = {}
    for c in cells:
        counts[c["verdict"]] = counts.get(c["verdict"], 0) + 1
    complete = not any(c["verdict"] in INVALID_VERDICTS for c in cells)
    return {"campaign_id": campaign["campaign_id"], "layers": layers, "default_config": default,
            "complete": complete, "counts": dict(sorted(counts.items())), "cells": cells,
            "config_sensitive": sensitive, "repairs": repairs,
            "caveat": "Verdicts hold against the stated obligations only; a violation is a candidate defect until the host contract is reviewed."}


def render_markdown(report: dict[str, Any]) -> str:
    cells = report["cells"]
    shapes = list(dict.fromkeys(c["shape"] for c in cells))
    rows = list(dict.fromkeys((c["target"], c["variant"]) for c in cells))
    default = report["default_config"]
    lines = [f"# Failure-identity audit: {report['campaign_id']}", "",
             f"Complete: {'yes' if report['complete'] else 'NO'}; default config: `{default}`", "",
             "| target / variant | " + " | ".join(shapes) + " |",
             "|---|" + "---|" * len(shapes)]
    for tid, vid in rows:
        parts = []
        for shape in shapes:
            match = [c for c in cells if (c["target"], c["variant"], c["shape"], c["config_id"]) == (tid, vid, shape, default)]
            if not match:
                parts.append("-")
                continue
            c = match[0]
            parts.append(c["verdict"] + (f"@{c['lost_at']}" if c.get("lost_at") else ""))
        lines.append(f"| {tid} / {vid} | " + " | ".join(parts) + " |")
    lines += ["", "## Counts", ""] + [f"- {k}: {v}" for k, v in report["counts"].items()]
    flagged = [c for c in cells if c["verdict"] not in ("preserved", "unsupported")]
    if flagged:
        lines += ["", "## Cells needing attention", ""]
        for c in flagged:
            lines.append(f"- {c['target']}/{c['variant']}/{c['shape']} [{c['config_id']}] {c['verdict']}: " + "; ".join(c["reasons"]))
    if report["config_sensitive"]:
        lines += ["", "## Config-sensitive cells", ""]
        for s in report["config_sensitive"]:
            lines.append(f"- {s['target']}/{s['variant']}/{s['shape']}: " + ", ".join(f"{k}={v}" for k, v in s["verdicts"].items()))
    if report["repairs"]:
        lines += ["", "## Repair checks", ""]
        for r in report["repairs"]:
            lines.append(f"- {r['target']}/{r['variant']} (fix of {r['fix_of']}) {r['shape']}: {r['classification']} ({r['base_lost_at']} -> {r['fixed_lost_at']})")
    lines += ["", report["caveat"], ""]
    return "\n".join(lines)


def atomic_write(path: str, data: str) -> None:
    target = Path(path)
    fd, tmp = tempfile.mkstemp(dir=str(target.parent), prefix=".tmp-audit-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, target)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def run(args: argparse.Namespace) -> int:
    campaign = validate_campaign(loads(read_text(args.campaign), "campaign"))
    index = validate_observations(read_text(args.observations), campaign)
    if args.check_only:
        print(f"inputs valid: {len(index)} observations")
        sys.stdout.flush()
        return 0
    report = build_report(campaign, index)
    output = json.dumps(report, indent=2, sort_keys=True) + "\n" if args.format == "json" else render_markdown(report)
    if args.out:
        atomic_write(args.out, output)
    else:
        sys.stdout.write(output)
        sys.stdout.flush()
    if not report["complete"]:
        return 3
    if args.fail_on_violation and report["counts"].get("violation"):
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    audit = sub.add_parser("audit", help="validate inputs and emit the verdict matrix")
    audit.add_argument("--campaign", required=True)
    audit.add_argument("--observations", required=True)
    audit.add_argument("--format", choices=("json", "md"), default="json")
    audit.add_argument("--out", help="write the report here (mode 0600, atomic) instead of stdout")
    audit.add_argument("--check-only", action="store_true", help="validate inputs and stop")
    audit.add_argument("--fail-on-violation", action="store_true")
    args = parser.parse_args(argv)
    try:
        return run(args)
    except AuditError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"error: I/O failure: {exc}", file=sys.stderr)
        return 2
    except (TypeError, KeyError, AttributeError, ValueError) as exc:
        # Defensive: any unforeseen malformed-shape crash is invalid input, never a pass.
        print(f"error: malformed input shape: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
