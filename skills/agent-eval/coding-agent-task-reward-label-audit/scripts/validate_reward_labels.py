#!/usr/bin/env python3
"""Validate an execution-linked coding-task reward-label release manifest."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sys
from pathlib import Path, PurePosixPath
from typing import Any

SHA = re.compile(r"^[0-9a-f]{64}$")
KINDS = {"empty", "gold", "correct_alternative", "wrong_candidate"}
EXPECTED_BY_KIND = {"empty": "fail", "gold": "pass", "correct_alternative": "pass", "wrong_candidate": "fail"}
OUTCOMES = {"pass", "fail", "unresolved", "infra_error"}
DECISIONS = {"keep", "repair", "quarantine"}
FINDING_KINDS = {"false_negative", "false_positive", "infrastructure", "leakage", "other"}
FINDING_STATUSES = {"resolved", "open", "contested"}


def parse_strict(raw: bytes) -> Any:
    def reject_constant(value: str) -> None:
        raise ValueError(f"non-standard numeric constant: {value}")

    def reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"duplicate JSON key: {key}")
            result[key] = value
        return result

    return json.loads(
        raw.decode("utf-8"),
        parse_constant=reject_constant,
        object_pairs_hook=reject_duplicate_keys,
    )


def load_strict(path: Path) -> Any:
    return parse_strict(path.read_bytes())


def nonempty(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def safe_relative(value: Any) -> bool:
    if not nonempty(value):
        return False
    if "\\" in value or ":" in value or not re.fullmatch(r"[A-Za-z0-9._/-]+", value):
        return False
    p = PurePosixPath(value)
    return value != "." and not p.is_absolute() and ".." not in p.parts and "" not in p.parts and str(p) == value


def validate(data: Any, campaign: Any = None, campaign_digest: str | None = None) -> list[str]:
    errors: list[str] = []
    if not isinstance(data, dict):
        return ["manifest must be a JSON object"]
    if not isinstance(campaign, dict):
        return ["campaign must be a JSON object"]
    if not isinstance(campaign_digest, str) or not SHA.fullmatch(campaign_digest):
        errors.append("campaign digest must be lowercase SHA-256")
    if data.get("campaign_sha256") != campaign_digest:
        errors.append("campaign_sha256 differs from supplied campaign bytes")
    if type(campaign.get("schema_version")) is not int or campaign.get("schema_version") != 1:
        errors.append("campaign schema_version must equal 1")
    if not nonempty(campaign.get("campaign_id")):
        errors.append("campaign_id must be a non-empty string")
    for key in ("collection", "collection_revision"):
        if not nonempty(campaign.get(key)):
            errors.append(f"campaign {key} must be a non-empty string")
        if data.get(key) != campaign.get(key):
            errors.append(f"{key} differs from frozen campaign")
    campaign_licenses = campaign.get("licenses")
    if not isinstance(campaign_licenses, list) or not campaign_licenses or not all(nonempty(x) for x in campaign_licenses):
        errors.append("campaign licenses must be a non-empty list of non-empty strings")
    if data.get("licenses") != campaign_licenses:
        errors.append("licenses differ from frozen campaign")
    campaign_tasks_raw = campaign.get("tasks")
    if not isinstance(campaign_tasks_raw, list) or not campaign_tasks_raw:
        errors.append("campaign tasks must be a non-empty list")
        campaign_tasks_raw = []
    campaign_tasks: dict[str, dict[str, Any]] = {}
    campaign_plans: dict[str, dict[str, dict[str, Any]]] = {}
    for index, item in enumerate(campaign_tasks_raw):
        if not isinstance(item, dict) or not nonempty(item.get("task_id")):
            errors.append(f"campaign tasks[{index}] must have a non-empty task_id")
            continue
        campaign_id = item["task_id"]
        if campaign_id in campaign_tasks:
            errors.append(f"duplicate campaign task_id: {campaign_id}")
        campaign_tasks[campaign_id] = item
        if not nonempty(item.get("base_commit")):
            errors.append(f"campaign task {campaign_id}: base_commit must be non-empty")
        for digest_key in ("statement_sha256", "gold_patch_sha256", "empty_patch_sha256", "grader_sha256"):
            digest_value = item.get(digest_key)
            if not isinstance(digest_value, str) or not SHA.fullmatch(digest_value):
                errors.append(f"campaign task {campaign_id}: {digest_key} must be lowercase SHA-256")
        campaign_image = item.get("image_digest")
        if not isinstance(campaign_image, str) or not campaign_image.startswith("sha256:") or not SHA.fullmatch(campaign_image[7:]):
            errors.append(f"campaign task {campaign_id}: image_digest must be sha256:<64 lowercase hex>")
        planned_trials = item.get("planned_trials")
        plan: dict[str, dict[str, Any]] = {}
        if not isinstance(planned_trials, list) or not planned_trials:
            errors.append(f"campaign task {campaign_id}: planned_trials must be a non-empty list")
            planned_trials = []
        for trial_index, trial in enumerate(planned_trials):
            if not isinstance(trial, dict) or not nonempty(trial.get("trial_id")):
                errors.append(f"campaign task {campaign_id}: planned_trials[{trial_index}] needs a non-empty trial_id")
                continue
            trial_id = trial["trial_id"]
            if trial_id in plan:
                errors.append(f"campaign task {campaign_id}: duplicate planned trial ID {trial_id}")
            kind = trial.get("kind")
            expected = trial.get("expected")
            patch_digest = trial.get("patch_sha256")
            if not isinstance(kind, str) or kind not in KINDS:
                errors.append(f"campaign task {campaign_id} trial {trial_id}: invalid kind")
            if not isinstance(expected, str) or expected not in {"pass", "fail"}:
                errors.append(f"campaign task {campaign_id} trial {trial_id}: expected must be pass or fail")
            elif isinstance(kind, str) and kind in EXPECTED_BY_KIND and expected != EXPECTED_BY_KIND[kind]:
                errors.append(f"campaign task {campaign_id} trial {trial_id}: expected must be {EXPECTED_BY_KIND[kind]}")
            if not isinstance(patch_digest, str) or not SHA.fullmatch(patch_digest):
                errors.append(f"campaign task {campaign_id} trial {trial_id}: patch_sha256 must be lowercase SHA-256")
            plan[trial_id] = trial
        campaign_plans[campaign_id] = plan
    if type(data.get("schema_version")) is not int or data.get("schema_version") != 1:
        errors.append("schema_version must equal 1")
    for key in ("collection", "collection_revision"):
        if not nonempty(data.get(key)):
            errors.append(f"{key} must be a non-empty string")
    licenses = data.get("licenses")
    if not isinstance(licenses, list) or not licenses or not all(nonempty(x) for x in licenses):
        errors.append("licenses must be a non-empty list of non-empty strings")
    tasks = data.get("tasks")
    if not isinstance(tasks, list) or not tasks:
        errors.append("tasks must be a non-empty list")
        return errors

    seen_tasks: set[str] = set()
    evidence_paths: set[str] = set()
    evidence_logs: set[str] = set()
    for i, task in enumerate(tasks):
        label = f"tasks[{i}]"
        if not isinstance(task, dict):
            errors.append(f"{label} must be an object")
            continue
        task_id = task.get("task_id")
        if not nonempty(task_id):
            errors.append(f"{label}.task_id must be non-empty")
            task_id = label
        elif task_id in seen_tasks:
            errors.append(f"duplicate task_id: {task_id}")
        seen_tasks.add(str(task_id))
        label = f"task {task_id}"
        frozen = campaign_tasks.get(task_id) if isinstance(task_id, str) else None
        if not isinstance(frozen, dict):
            errors.append(f"{label}: task is absent from frozen campaign")
            frozen = {}

        for key in ("base_commit", "statement_sha256", "gold_patch_sha256", "empty_patch_sha256"):
            value = task.get(key)
            if key == "base_commit":
                if not nonempty(value):
                    errors.append(f"{label}: {key} must be non-empty")
            elif not isinstance(value, str) or not SHA.fullmatch(value):
                errors.append(f"{label}: {key} must be lowercase SHA-256")
        image = task.get("image_digest")
        if not isinstance(image, str) or not image.startswith("sha256:") or not SHA.fullmatch(image[7:]):
            errors.append(f"{label}: image_digest must be sha256:<64 lowercase hex>")
        decision = task.get("decision")
        valid_decision = isinstance(decision, str) and decision in DECISIONS
        if not valid_decision:
            errors.append(f"{label}: invalid decision")
        post_repair_verified = task.get("post_repair_verified")
        if type(post_repair_verified) is not bool:
            errors.append(f"{label}: post_repair_verified must be boolean")
        grader_digest = task.get("grader_sha256")
        if not isinstance(grader_digest, str) or not SHA.fullmatch(grader_digest):
            errors.append(f"{label}: grader_sha256 must be lowercase SHA-256")
        pre_repair_digest = task.get("pre_repair_grader_sha256")
        pre_repair_statement = task.get("pre_repair_statement_sha256")
        pre_grader_supplied = "pre_repair_grader_sha256" in task
        pre_statement_supplied = "pre_repair_statement_sha256" in task
        valid_pre_grader = isinstance(pre_repair_digest, str) and bool(SHA.fullmatch(pre_repair_digest))
        valid_pre_statement = isinstance(pre_repair_statement, str) and bool(SHA.fullmatch(pre_repair_statement))
        if pre_grader_supplied and not valid_pre_grader:
            errors.append(f"{label}: pre_repair_grader_sha256 must be lowercase SHA-256")
        if pre_statement_supplied and not valid_pre_statement:
            errors.append(f"{label}: pre_repair_statement_sha256 must be lowercase SHA-256")
        if decision == "repair":
            if not valid_pre_grader or not valid_pre_statement:
                errors.append(f"{label}: repair requires valid pre-repair grader and statement digests")
            if valid_pre_grader and pre_repair_digest != frozen.get("grader_sha256"):
                errors.append(f"{label}: pre_repair_grader_sha256 differs from frozen campaign")
            if valid_pre_statement and pre_repair_statement != frozen.get("statement_sha256"):
                errors.append(f"{label}: pre_repair_statement_sha256 differs from frozen campaign")
            grader_changed = valid_pre_grader and pre_repair_digest != grader_digest
            statement_changed = valid_pre_statement and pre_repair_statement != task.get("statement_sha256")
            if not grader_changed and not statement_changed:
                errors.append(f"{label}: repair must change the grader or statement digest")
        elif pre_grader_supplied or pre_statement_supplied:
            errors.append(f"{label}: pre-repair digests are only valid for repair")

        planned = task.get("planned_trial_ids")
        if not isinstance(planned, list) or not planned or not all(nonempty(x) for x in planned):
            errors.append(f"{label}: planned_trial_ids must be a non-empty string list")
            planned = []
        if len(planned) != len(set(planned)):
            errors.append(f"{label}: duplicate planned trial IDs")
        for key in ("base_commit", "gold_patch_sha256", "empty_patch_sha256", "image_digest"):
            if task.get(key) != frozen.get(key):
                errors.append(f"{label}: {key} differs from frozen campaign")
        frozen_plan = campaign_plans.get(task_id, {}) if isinstance(task_id, str) else {}
        if planned != list(frozen_plan):
            errors.append(f"{label}: planned_trial_ids differ from frozen campaign")
        if decision == "keep":
            for key in ("statement_sha256", "grader_sha256"):
                if task.get(key) != frozen.get(key):
                    errors.append(f"{label}: {key} differs from frozen campaign")

        findings = task.get("findings")
        open_findings = False
        if not isinstance(findings, list):
            errors.append(f"{label}: findings must be a list")
            findings = []
        finding_ids: set[str] = set()
        for j, finding in enumerate(findings):
            if not isinstance(finding, dict):
                errors.append(f"{label}: findings[{j}] must be an object")
                continue
            fid = finding.get("finding_id")
            if not nonempty(fid) or (isinstance(fid, str) and fid in finding_ids):
                errors.append(f"{label}: finding IDs must be non-empty and unique")
            finding_ids.add(str(fid))
            finding_kind = finding.get("kind")
            finding_status = finding.get("status")
            if not isinstance(finding_kind, str) or finding_kind not in FINDING_KINDS:
                errors.append(f"{label}: finding {fid} has invalid kind")
            if not isinstance(finding_status, str) or finding_status not in FINDING_STATUSES:
                errors.append(f"{label}: finding {fid} has invalid status")
            if finding_status != "resolved":
                open_findings = True

        trials = task.get("trials")
        if not isinstance(trials, list):
            errors.append(f"{label}: trials must be a list")
            trials = []
        observed: list[str] = []
        stable_kinds: set[str] = set()
        has_unresolved = False
        every_trial_stable = True
        kind_patch_digests: dict[str, set[str]] = {kind: set() for kind in KINDS}

        for j, trial in enumerate(trials):
            tlabel = f"{label} trial[{j}]"
            if not isinstance(trial, dict):
                errors.append(f"{tlabel} must be an object")
                continue
            trial_id = trial.get("trial_id")
            if not nonempty(trial_id):
                errors.append(f"{tlabel}.trial_id must be non-empty")
            else:
                observed.append(str(trial_id))
                tlabel = f"{label} trial {trial_id}"
            kind = trial.get("kind")
            expected = trial.get("expected")
            if not isinstance(kind, str) or kind not in KINDS:
                errors.append(f"{tlabel}: invalid kind")
            if not isinstance(expected, str) or expected not in {"pass", "fail"}:
                errors.append(f"{tlabel}: expected must be pass or fail")
            elif isinstance(kind, str) and kind in EXPECTED_BY_KIND and expected != EXPECTED_BY_KIND[kind]:
                errors.append(f"{tlabel}: expected must be {EXPECTED_BY_KIND[kind]} for kind {kind}")
            frozen_trial = frozen_plan.get(trial_id) if isinstance(trial_id, str) else None
            if not isinstance(frozen_trial, dict):
                errors.append(f"{tlabel}: trial is absent from frozen campaign")
            else:
                if kind != frozen_trial.get("kind"):
                    errors.append(f"{tlabel}: kind differs from frozen campaign")
                if expected != frozen_trial.get("expected"):
                    errors.append(f"{tlabel}: expected differs from frozen campaign")
            attempts = trial.get("attempts")
            if not isinstance(attempts, list):
                errors.append(f"{tlabel}: attempts must be a list")
                attempts = []
            elif valid_decision and decision in {"keep", "repair"} and len(attempts) < 3:
                errors.append(f"{tlabel}: at least three attempts required")
                attempts = []
            stable = bool(attempts)
            trial_patch_digests: set[str] = set()

            for k, attempt in enumerate(attempts):
                alabel = f"{tlabel} attempt[{k}]"
                if not isinstance(attempt, dict):
                    errors.append(f"{alabel} must be an object")
                    stable = False
                    continue
                outcome = attempt.get("outcome")
                if not isinstance(outcome, str) or outcome not in OUTCOMES:
                    errors.append(f"{alabel}: invalid outcome")
                    stable = False
                if isinstance(outcome, str) and outcome in {"unresolved", "infra_error"}:
                    has_unresolved = True
                    stable = False
                if outcome != expected:
                    stable = False
                for key in ("patch_sha256", "command_sha256", "log_sha256"):
                    value = attempt.get(key)
                    if not isinstance(value, str) or not SHA.fullmatch(value):
                        errors.append(f"{alabel}: {key} must be lowercase SHA-256")
                patch_digest = attempt.get("patch_sha256")
                if isinstance(patch_digest, str) and SHA.fullmatch(patch_digest):
                    trial_patch_digests.add(patch_digest)
                attempt_image = attempt.get("image_digest")
                if attempt_image != image:
                    errors.append(f"{alabel}: image_digest differs from task pin")
                if attempt.get("statement_sha256") != task.get("statement_sha256"):
                    errors.append(f"{alabel}: statement_sha256 differs from task pin")
                    stable = False
                attempt_grader = attempt.get("grader_sha256")
                if not isinstance(attempt_grader, str) or not SHA.fullmatch(attempt_grader):
                    errors.append(f"{alabel}: grader_sha256 must be lowercase SHA-256")
                    stable = False
                elif valid_decision and decision in {"keep", "repair"} and attempt_grader != grader_digest:
                    errors.append(f"{alabel}: grader_sha256 differs from task pin")
                    stable = False
                if not safe_relative(attempt.get("evidence_path")):
                    errors.append(f"{alabel}: evidence_path must be safe and relative")
                log_digest = attempt.get("log_sha256")
                evidence_path = attempt.get("evidence_path")
                if isinstance(log_digest, str) and SHA.fullmatch(log_digest):
                    if log_digest in evidence_logs:
                        errors.append(f"{alabel}: log_sha256 must identify unique execution evidence")
                        stable = False
                    evidence_logs.add(log_digest)
                if isinstance(evidence_path, str) and safe_relative(evidence_path):
                    if evidence_path in evidence_paths:
                        errors.append(f"{alabel}: evidence_path must identify unique execution evidence")
                        stable = False
                    evidence_paths.add(evidence_path)
                duration = attempt.get("duration_ms")
                invalid_duration = isinstance(duration, bool) or not isinstance(duration, (int, float)) or duration < 0
                if isinstance(duration, float) and not math.isfinite(duration):
                    invalid_duration = True
                if invalid_duration:
                    errors.append(f"{alabel}: duration_ms must be finite and non-negative")
            if stable and isinstance(kind, str) and kind in KINDS:
                stable_kinds.add(kind)
            else:
                every_trial_stable = False
            if len(trial_patch_digests) > 1:
                errors.append(f"{tlabel}: attempts must use one patch digest")
                every_trial_stable = False
            frozen_patch = frozen_trial.get("patch_sha256") if isinstance(frozen_trial, dict) else None
            if trial_patch_digests and (not isinstance(frozen_patch, str) or trial_patch_digests != {frozen_patch}):
                errors.append(f"{tlabel}: patch digest differs from frozen campaign")
                every_trial_stable = False
            gold_digest = task.get("gold_patch_sha256")
            if kind == "gold" and trial_patch_digests and (not isinstance(gold_digest, str) or trial_patch_digests != {gold_digest}):
                errors.append(f"{tlabel}: gold attempts must use gold_patch_sha256")
                every_trial_stable = False
            empty_digest = task.get("empty_patch_sha256")
            if kind == "empty" and trial_patch_digests and (not isinstance(empty_digest, str) or trial_patch_digests != {empty_digest}):
                errors.append(f"{tlabel}: empty attempts must use empty_patch_sha256")
                every_trial_stable = False
            if isinstance(kind, str) and kind in KINDS:
                kind_patch_digests[kind].update(trial_patch_digests)

        if len(observed) != len(set(observed)):
            errors.append(f"{label}: duplicate observed trial IDs")
        if set(planned) != set(observed) or len(planned) != len(observed):
            errors.append(f"{label}: planned and observed trial IDs must match exactly")
        if valid_decision and decision in {"keep", "repair"}:
            required = KINDS - stable_kinds
            if required:
                errors.append(f"{label}: releasable decision lacks stable trial kinds: {sorted(required)}")
            if not every_trial_stable:
                errors.append(f"{label}: every releasable trial must have stable expected outcomes")
            if has_unresolved:
                errors.append(f"{label}: releasable decision contains unresolved infrastructure")
            if open_findings:
                errors.append(f"{label}: releasable decision has open or contested findings")
            if isinstance(task.get("gold_patch_sha256"), str) and task.get("gold_patch_sha256") in kind_patch_digests["correct_alternative"]:
                errors.append(f"{label}: correct alternative must differ from gold patch")
            populated = {kind: digests for kind, digests in kind_patch_digests.items() if digests}
            kinds = list(populated)
            for left_index, left in enumerate(kinds):
                for right in kinds[left_index + 1:]:
                    if populated[left] & populated[right]:
                        errors.append(f"{label}: patch digests must be disjoint across {left} and {right}")
        if decision == "repair" and post_repair_verified is not True:
            errors.append(f"{label}: repair requires post_repair_verified true")
    if set(campaign_tasks) != seen_tasks:
        errors.append("release task IDs must exactly match frozen campaign task IDs")
    return errors


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("manifest", type=Path)
    parser.add_argument("campaign", type=Path)
    parser.add_argument("--json", action="store_true", dest="as_json")
    args = parser.parse_args()
    try:
        manifest_bytes = args.manifest.read_bytes()
        campaign_bytes = args.campaign.read_bytes()
        errors = validate(parse_strict(manifest_bytes), parse_strict(campaign_bytes), hashlib.sha256(campaign_bytes).hexdigest())
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError, RecursionError) as exc:
        errors = [f"cannot load manifest: {type(exc).__name__}: {exc}"]
    result = {"valid": not errors, "error_count": len(errors), "errors": errors}
    if args.as_json:
        output = json.dumps(result, sort_keys=True, allow_nan=False, ensure_ascii=True) + "\n"
    elif errors:
        output = "INVALID\n" + "".join(f"- {error}\n" for error in errors)
    else:
        output = "VALID\n"
    sys.stdout.buffer.write(output.encode("utf-8", errors="backslashreplace"))
    sys.stdout.buffer.flush()
    return 0 if not errors else 2


if __name__ == "__main__":
    raise SystemExit(main())
