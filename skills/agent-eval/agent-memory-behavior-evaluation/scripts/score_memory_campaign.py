#!/usr/bin/env python3
"""Score a matched agent-memory behavior campaign from saved grader records.

Offline, standard library only, deterministic for a fixed seed. It reads a
frozen campaign manifest and a JSONL file with one record per
(scenario, system), then reports per-probe application rates with
scenario-cluster bootstrap intervals, retrieval-versus-application
decomposition, paired differences against the baseline, cost, and a
promotion decision. It never calls a model and never reads the network.

Exit codes: 0 scorecard written, 2 invalid manifest/records or unsafe
campaign (fail closed), 3 output could not be written.
"""
from __future__ import annotations

import argparse
import json
import math
import random
import sys
from pathlib import Path
from typing import Any

SCHEMA = "agent-memory-behavior-campaign/v1"
MAX_BOOT = 100_000


class CampaignError(ValueError):
    """Input or campaign is invalid; the scorecard must not be trusted."""


def _reject_constant(name: str) -> Any:
    raise CampaignError(f"non-finite JSON constant {name} is not allowed")


def _loads(text: str, where: str) -> Any:
    try:
        return json.loads(text, parse_constant=_reject_constant)
    except json.JSONDecodeError as exc:
        raise CampaignError(f"{where}: invalid JSON: {exc.msg}") from exc


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _require(cond: object, message: str) -> None:
    if not cond:
        raise CampaignError(message)


def load_manifest(path: Path) -> dict[str, Any]:
    try:
        manifest = _loads(path.read_text(encoding="utf-8"), str(path))
    except OSError as exc:
        raise CampaignError(f"{path}: cannot read manifest: {exc.strerror}") from exc
    _require(isinstance(manifest, dict), "manifest must be a JSON object")
    _require(manifest.get("schema") == SCHEMA, f"manifest.schema must be {SCHEMA!r}")
    systems = manifest.get("systems")
    _require(isinstance(systems, dict) and systems, "manifest.systems must be a non-empty object")
    for name, spec in systems.items():
        _require(isinstance(spec, dict), f"systems.{name} must be an object")
        rank = spec.get("complexity_rank")
        _require(isinstance(rank, int) and not isinstance(rank, bool) and rank >= 0,
                 f"systems.{name}.complexity_rank must be a non-negative integer")
    for role in ("baseline", "no_memory_control"):
        _require(manifest.get(role) in systems, f"manifest.{role} must name a declared system")
    ceiling = manifest.get("ceiling")
    _require(ceiling is None or ceiling in systems, "manifest.ceiling must name a declared system or be null")
    _require(manifest["baseline"] != manifest["no_memory_control"],
             "baseline and no_memory_control must be different systems")
    probes = manifest.get("probes")
    _require(isinstance(probes, list) and probes and all(isinstance(p, str) and p for p in probes)
             and len(set(probes)) == len(probes), "manifest.probes must be unique non-empty strings")
    required = manifest.get("required_probes", probes)
    _require(isinstance(required, list) and required and set(required) <= set(probes),
             "manifest.required_probes must be a non-empty subset of probes")
    manifest["required_probes"] = required
    seed = manifest.get("seed")
    _require(isinstance(seed, int) and not isinstance(seed, bool), "manifest.seed must be an integer")
    n_boot = manifest.get("n_boot", 2000)
    _require(isinstance(n_boot, int) and not isinstance(n_boot, bool) and 200 <= n_boot <= MAX_BOOT,
             f"manifest.n_boot must be an integer in [200, {MAX_BOOT}]")
    manifest["n_boot"] = n_boot
    min_n = manifest.get("min_scenarios_per_probe", 20)
    _require(isinstance(min_n, int) and not isinstance(min_n, bool) and min_n >= 1,
             "manifest.min_scenarios_per_probe must be a positive integer")
    manifest["min_scenarios_per_probe"] = min_n
    gain = manifest.get("min_gain_pp", 0.0)
    _require(_is_number(gain) and gain >= 0, "manifest.min_gain_pp must be a finite non-negative number")
    manifest["min_gain_pp"] = float(gain)
    ratio = manifest.get("max_token_ratio")
    _require(ratio is None or (_is_number(ratio) and ratio > 0), "manifest.max_token_ratio must be positive or null")
    ungraded = manifest.get("max_ungraded_fraction", 0.0)
    _require(_is_number(ungraded) and 0 <= ungraded <= 1, "manifest.max_ungraded_fraction must be in [0, 1]")
    manifest["max_ungraded_fraction"] = float(ungraded)
    conf = manifest.get("confidence", 0.95)
    _require(_is_number(conf) and 0.5 <= conf < 1, "manifest.confidence must be in [0.5, 1)")
    manifest["confidence"] = float(conf)
    return manifest


def load_records(path: Path, manifest: dict[str, Any]) -> list[dict[str, Any]]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise CampaignError(f"{path}: cannot read records: {exc.strerror}") from exc
    records: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    constraint_sets: dict[str, tuple[str, ...]] = {}
    scenario_probe: dict[str, str] = {}
    for number, line in enumerate(lines, 1):
        if not line.strip():
            continue
        where = f"{path}:{number}"
        rec = _loads(line, where)
        _require(isinstance(rec, dict), f"{where}: record must be an object")
        sid, system, probe = rec.get("scenario_id"), rec.get("system"), rec.get("probe")
        _require(isinstance(sid, str) and sid, f"{where}: scenario_id must be a non-empty string")
        _require(system in manifest["systems"], f"{where}: system {system!r} is not declared in the manifest")
        _require(probe in manifest["probes"], f"{where}: probe {probe!r} is not declared in the manifest")
        _require(scenario_probe.setdefault(sid, probe) == probe, f"{where}: scenario {sid} appears under two probes")
        _require((sid, system) not in seen, f"{where}: duplicate record for scenario {sid} and system {system}")
        seen.add((sid, system))
        constraints = rec.get("constraints")
        _require(isinstance(constraints, list) and constraints, f"{where}: constraints must be a non-empty list")
        ids: list[str] = []
        for item in constraints:
            _require(isinstance(item, dict) and isinstance(item.get("id"), str) and item["id"],
                     f"{where}: every constraint needs a string id")
            _require(isinstance(item.get("retrieved"), bool), f"{where}: constraint {item['id']} retrieved must be a boolean")
            _require(item.get("applied") is None or isinstance(item["applied"], bool),
                     f"{where}: constraint {item['id']} applied must be true, false or null (ungraded)")
            ids.append(item["id"])
        _require(len(set(ids)) == len(ids), f"{where}: duplicate constraint id")
        _require(constraint_sets.setdefault(sid, tuple(sorted(ids))) == tuple(sorted(ids)),
                 f"{where}: scenario {sid} has different constraints across systems; freeze one gold set")
        usage = rec.get("usage", {})
        _require(isinstance(usage, dict), f"{where}: usage must be an object")
        for key in ("input_tokens", "output_tokens", "latency_ms"):
            if key in usage:
                _require(_is_number(usage[key]) and usage[key] >= 0, f"{where}: usage.{key} must be a finite non-negative number")
        records.append(rec)
    _require(records, f"{path}: no records")
    systems = set(manifest["systems"])
    by_scenario: dict[str, set[str]] = {}
    for sid, system in seen:
        by_scenario.setdefault(sid, set()).add(system)
    for sid, present in sorted(by_scenario.items()):
        _require(present == systems, f"scenario {sid} is not matched across systems; missing {sorted(systems - present)}")
    return records


def _percentile(sorted_values: list[float], q: float) -> float:
    if len(sorted_values) == 1:
        return sorted_values[0]
    pos = q * (len(sorted_values) - 1)
    lo, hi = math.floor(pos), math.ceil(pos)
    return sorted_values[lo] + (sorted_values[hi] - sorted_values[lo]) * (pos - lo)


def _rate(num: int, den: int) -> float | None:
    return None if den == 0 else 100.0 * num / den


def build_cells(records: list[dict[str, Any]], manifest: dict[str, Any]) -> tuple[dict, dict]:
    """Return per-scenario tallies and the leak report after control exclusion."""
    control = manifest["no_memory_control"]
    leaked: dict[str, set[str]] = {}
    for rec in records:
        if rec["system"] == control:
            for item in rec["constraints"]:
                if item["applied"] is True:
                    leaked.setdefault(rec["scenario_id"], set()).add(item["id"])
    tallies: dict[tuple[str, str], dict[str, dict[str, Any]]] = {}
    ungraded = {"total": 0, "ungraded": 0}
    for rec in records:
        sid, system = rec["scenario_id"], rec["system"]
        t = {"applied": 0, "graded": 0, "retrieved": 0, "n": 0, "retrieved_applied": 0, "retrieved_not_applied": 0,
             "applied_not_retrieved": 0, "in_tokens": 0.0, "out_tokens": 0.0, "latency": None}
        for item in rec["constraints"]:
            if item["id"] in leaked.get(sid, ()):
                continue
            ungraded["total"] += 1
            t["n"] += 1
            t["retrieved"] += item["retrieved"]
            if item["applied"] is None:
                ungraded["ungraded"] += 1
                continue
            t["graded"] += 1
            t["applied"] += item["applied"]
            if item["retrieved"] and item["applied"]:
                t["retrieved_applied"] += 1
            elif item["retrieved"]:
                t["retrieved_not_applied"] += 1
            elif item["applied"]:
                t["applied_not_retrieved"] += 1
        usage = rec.get("usage", {})
        t["in_tokens"] = float(usage.get("input_tokens", 0))
        t["out_tokens"] = float(usage.get("output_tokens", 0))
        t["latency"] = usage.get("latency_ms")
        tallies.setdefault((rec["probe"], system), {})[sid] = t
    report = {
        "leaked_constraints": {sid: sorted(ids) for sid, ids in sorted(leaked.items())},
        "leaked_constraint_count": sum(len(v) for v in leaked.values()),
        "ungraded_fraction": (ungraded["ungraded"] / ungraded["total"]) if ungraded["total"] else 0.0,
    }
    return tallies, report


def _pooled(scen: dict[str, dict[str, Any]], ids: list[str]) -> float | None:
    num = sum(scen[i]["applied"] for i in ids)
    den = sum(scen[i]["graded"] for i in ids)
    return _rate(num, den)


def _ci(values: list[float], confidence: float) -> tuple[float, float] | None:
    if not values:
        return None
    values = sorted(values)
    tail = (1 - confidence) / 2
    return _percentile(values, tail), _percentile(values, 1 - tail)


def score(manifest: dict[str, Any], records: list[dict[str, Any]]) -> dict[str, Any]:
    tallies, leak = build_cells(records, manifest)
    _require(leak["ungraded_fraction"] <= manifest["max_ungraded_fraction"],
             f"ungraded constraint fraction {leak['ungraded_fraction']:.3f} exceeds max_ungraded_fraction "
             f"{manifest['max_ungraded_fraction']}; regrade instead of dropping failures")
    rng = random.Random(manifest["seed"])
    systems = sorted(manifest["systems"])
    baseline = manifest["baseline"]
    conf = manifest["confidence"]
    n_boot = manifest["n_boot"]
    out: dict[str, Any] = {"schema": "agent-memory-behavior-scorecard/v1", "seed": manifest["seed"], "n_boot": n_boot,
                           "confidence": conf, "leak_control": leak, "probes": {}, "warnings": []}
    probe_verdicts: dict[str, dict[str, str]] = {}
    for probe in manifest["probes"]:
        base_cells = tallies.get((probe, baseline), {})
        ids_all = sorted(base_cells)
        # Scenarios whose every constraint leaked have no measurable signal for anyone.
        ids = [i for i in ids_all if base_cells[i]["graded"] > 0]
        dropped = [i for i in ids_all if i not in ids]
        pr: dict[str, Any] = {"scenarios": len(ids), "dropped_fully_leaked_or_ungraded": dropped, "systems": {}, "paired_vs_baseline": {}}
        if len(ids) < manifest["min_scenarios_per_probe"]:
            out["warnings"].append(f"probe {probe}: {len(ids)} usable scenarios < min_scenarios_per_probe "
                                   f"{manifest['min_scenarios_per_probe']}; intervals are not decision-grade")
        pr["decision_grade"] = len(ids) >= manifest["min_scenarios_per_probe"]
        if not ids:
            out["probes"][probe] = pr
            probe_verdicts[probe] = {s: "no_data" for s in systems if s != baseline}
            continue
        resamples = [[ids[rng.randrange(len(ids))] for _ in ids] for _ in range(n_boot)]
        boot: dict[str, list[float | None]] = {}
        for system in systems:
            cells = tallies[(probe, system)]
            point = _pooled(cells, ids)
            boot[system] = [_pooled(cells, sample) for sample in resamples]
            ci = _ci([v for v in boot[system] if v is not None], conf)
            graded = sum(cells[i]["graded"] for i in ids)
            retrieved = sum(cells[i]["retrieved"] for i in ids)
            nconst = sum(cells[i]["n"] for i in ids)
            ret_ok = sum(cells[i]["retrieved_applied"] for i in ids)
            ret_miss = sum(cells[i]["retrieved_not_applied"] for i in ids)
            lat = sorted(float(cells[i]["latency"]) for i in ids if cells[i]["latency"] is not None)
            pr["systems"][system] = {
                "application_rate_pp": point,
                "ci_pp": list(ci) if ci else None,
                "constraints_graded": graded,
                "retrieval_rate_pp": _rate(retrieved, nconst),
                "application_given_retrieved_pp": _rate(ret_ok, ret_ok + ret_miss),
                "retrieved_not_applied": ret_miss,
                "applied_without_retrieval": sum(cells[i]["applied_not_retrieved"] for i in ids),
                "mean_input_tokens": sum(cells[i]["in_tokens"] for i in ids) / len(ids),
                "mean_output_tokens": sum(cells[i]["out_tokens"] for i in ids) / len(ids),
                "latency_ms_p50": _percentile(lat, 0.5) if lat else None,
                "latency_ms_p95": _percentile(lat, 0.95) if lat else None,
            }
        verdicts: dict[str, str] = {}
        for system in systems:
            if system == baseline:
                continue
            diffs = [a - b for a, b in zip(boot[system], boot[baseline]) if a is not None and b is not None]
            point_a, point_b = pr["systems"][system]["application_rate_pp"], pr["systems"][baseline]["application_rate_pp"]
            ci = _ci(diffs, conf)
            delta = None if point_a is None or point_b is None else point_a - point_b
            if ci is None or delta is None:
                verdict = "no_data"
            elif ci[0] > manifest["min_gain_pp"]:
                verdict = "better"
            elif ci[1] < 0:
                verdict = "worse"
            else:
                verdict = "indistinguishable"
            verdicts[system] = verdict
            pr["paired_vs_baseline"][system] = {"delta_pp": delta, "ci_pp": list(ci) if ci else None, "verdict": verdict}
        probe_verdicts[probe] = verdicts
        out["probes"][probe] = pr
    out["decision"] = decide(manifest, out, probe_verdicts)
    return out


def decide(manifest: dict[str, Any], out: dict[str, Any], verdicts: dict[str, dict[str, str]]) -> dict[str, Any]:
    baseline, ceiling = manifest["baseline"], manifest.get("ceiling")
    candidates = [s for s in sorted(manifest["systems"])
                  if s not in {baseline, manifest["no_memory_control"], ceiling}]
    required = manifest["required_probes"]
    reasons: list[str] = []
    winners: list[str] = []
    for system in candidates:
        ok = True
        for probe in required:
            if not out["probes"][probe].get("decision_grade"):
                reasons.append(f"{system}: probe {probe} is below the sample floor")
                ok = False
            elif verdicts[probe].get(system) != "better":
                reasons.append(f"{system}: {probe} is {verdicts[probe].get(system)} versus baseline")
                ok = False
        ratio = manifest.get("max_token_ratio")
        if ok and ratio is not None:
            base_cost = [out["probes"][p]["systems"][baseline]["mean_input_tokens"] + out["probes"][p]["systems"][baseline]["mean_output_tokens"] for p in required]
            cand_cost = [out["probes"][p]["systems"][system]["mean_input_tokens"] + out["probes"][p]["systems"][system]["mean_output_tokens"] for p in required]
            base_total, cand_total = sum(base_cost), sum(cand_cost)
            if base_total == 0 or cand_total / base_total > ratio:
                reasons.append(f"{system}: token cost ratio {'undefined' if base_total == 0 else round(cand_total / base_total, 3)} exceeds max_token_ratio {ratio}")
                ok = False
        if ok:
            winners.append(system)
    if winners:
        winners.sort(key=lambda s: (manifest["systems"][s]["complexity_rank"], s))
        return {"outcome": "promote", "system": winners[0], "also_qualified": winners[1:], "reasons": []}
    any_better = any(v == "better" for probe in required for v in verdicts[probe].values())
    outcome = "keep_baseline_inconclusive" if any(v == "indistinguishable" for p in required for v in verdicts[p].values()) else "keep_baseline"
    if any_better and outcome == "keep_baseline":
        outcome = "keep_baseline_mixed"
    return {"outcome": outcome, "system": baseline, "also_qualified": [], "reasons": sorted(set(reasons))}


def to_markdown(card: dict[str, Any]) -> str:
    lines = ["# Agent memory behavior scorecard", "",
             f"Seed {card['seed']}, {card['n_boot']} scenario-cluster bootstrap resamples, {int(card['confidence'] * 100)}% intervals.",
             f"Leak control removed {card['leak_control']['leaked_constraint_count']} constraint(s) that the no-memory control already satisfied.", ""]
    for probe, pr in card["probes"].items():
        lines += [f"## {probe} (n={pr['scenarios']} scenarios)", "",
                  "| System | Applied % [CI] | Retrieved % | Applied given retrieved % | Retrieved but not applied | Mean tokens in+out |",
                  "| --- | ---: | ---: | ---: | ---: | ---: |"]
        for system, s in pr["systems"].items():
            ci = s["ci_pp"]
            cell = "n/a" if s["application_rate_pp"] is None or ci is None else f"{s['application_rate_pp']:.1f} [{ci[0]:.1f}, {ci[1]:.1f}]"
            fmt = lambda v: "n/a" if v is None else f"{v:.1f}"
            lines.append(f"| {system} | {cell} | {fmt(s['retrieval_rate_pp'])} | {fmt(s['application_given_retrieved_pp'])} | "
                         f"{s['retrieved_not_applied']} | {s['mean_input_tokens'] + s['mean_output_tokens']:.0f} |")
        for system, d in pr["paired_vs_baseline"].items():
            ci = d["ci_pp"]
            lines.append(f"- {system} minus baseline: {d['delta_pp']:+.1f} pp [{ci[0]:+.1f}, {ci[1]:+.1f}] -> {d['verdict']}" if ci and d["delta_pp"] is not None
                         else f"- {system} minus baseline: no data")
        lines.append("")
    dec = card["decision"]
    lines += ["## Decision", "", f"{dec['outcome']}: {dec['system']}"]
    lines += [f"- {r}" for r in dec["reasons"]]
    lines += [f"- warning: {w}" for w in card["warnings"]]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("manifest", type=Path)
    parser.add_argument("records", type=Path)
    parser.add_argument("--format", choices=("json", "markdown"), default="json")
    parser.add_argument("--output", type=Path, help="write the scorecard here instead of stdout")
    args = parser.parse_args(argv)
    try:
        manifest = load_manifest(args.manifest)
        card = score(manifest, load_records(args.records, manifest))
    except CampaignError as exc:
        print(f"INVALID CAMPAIGN: {exc}", file=sys.stderr)
        return 2
    text = json.dumps(card, indent=2, sort_keys=True) + "\n" if args.format == "json" else to_markdown(card)
    try:
        if args.output:
            args.output.write_text(text, encoding="utf-8")
        else:
            sys.stdout.write(text)
            sys.stdout.flush()
    except OSError as exc:
        print(f"OUTPUT FAILED: {exc.strerror}", file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
