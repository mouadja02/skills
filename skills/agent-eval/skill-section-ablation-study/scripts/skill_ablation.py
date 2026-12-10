#!/usr/bin/env python3
"""Section-level ablation helper for one SKILL.md.

Subcommands (standard library only; no network, no model calls, never executes
the commands found in a skill):

  variants         derive one-section-removed, single-section, length-matched
                   placebo and location-only variants from ONE canonical file
                   and write a hashed manifest
  verify-variants  prove the written variants still match the canonical file
                   and that each removal/placebo differs by exactly one section
  commands         list every shell command a skill prescribes; with --which,
                   check that executables and script arguments resolve
  analyze          validate campaign + JSONL run logs, test paired differences
                   at the task level, and emit a section-value report that
                   refuses to rank an incomplete or underpowered design

Exit codes: 0 ok, 2 invalid input or I/O failure, 3 incomplete design, drift,
unresolved commands, a location confound with --fail-on-confound, or
--require-rankable on a design that cannot be ranked.
"""
from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import math
import os
import random
import re
import shlex
import shutil
import sys
import tempfile
from fractions import Fraction
from pathlib import Path
from typing import Any

VERSION = "1.0.0"
EXACT_MAX_TASKS = 16
MONTE_CARLO_DRAWS = 20000
FILLER = ("neutral inert filler token carries no instruction and names no file "
          "command tool or step").split()
SHELL_LANGS = {"bash", "sh", "shell", "zsh", "console", "terminal", "shell-session"}
PROMPT_LANGS = {"console", "terminal", "shell-session"}
BUILTINS = {
    "cd", "echo", "export", "set", "unset", "source", ".", "test", "[", "[[", "true",
    "false", "exit", "return", "read", "printf", "pwd", "alias", "trap", "wait", "type",
    "umask", "eval", "exec", "shift", "ulimit", ":",
}
KEYWORD_THEN_CMD = {"if", "then", "elif", "else", "do", "while", "until", "!", "{", "(", "time",
                    "command", "env", "nohup"}
KEYWORD_SKIP = {"for", "case", "function", "select"}
KEYWORD_IGNORE = {"fi", "done", "esac", "}", ")", "in"}
SEPARATORS = {"&&", "||", ";", "|", "&", ";;", "|&"}
INTERPRETERS = {"python", "python3", "node", "bash", "sh", "zsh", "ruby", "perl"}
SCRIPT_SUFFIXES = (".py", ".js", ".mjs", ".sh", ".rb", ".pl")
FAILURE_CLASSES = ("never_edited", "edited_non_target", "edited_target_unchecked",
                   "checked_incorrect")


class AblationError(Exception):
    """Invalid input; reported on stderr with exit code 2."""


class IncompleteError(Exception):
    """The design cannot be analysed or verified; exit code 3."""


# ---------------------------------------------------------------- strict I/O


def _reject_constant(name: str) -> Any:
    raise AblationError(f"non-finite JSON constant {name!r} is not allowed")


def _unique_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise AblationError(f"duplicate JSON key {key!r}")
        out[key] = value
    return out


def loads_strict(text: str, where: str) -> Any:
    try:
        return json.loads(text, parse_constant=_reject_constant, object_pairs_hook=_unique_pairs)
    except json.JSONDecodeError as exc:
        raise AblationError(f"{where}: invalid JSON: {exc}") from exc


def read_text(path: str) -> str:
    raw = Path(path).read_bytes()
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise AblationError(f"{path}: not valid UTF-8: {exc}") from exc
    if "\r" in text:
        raise AblationError(f"{path}: carriage returns found; normalise line endings first")
    return text


def atomic_write(path: Path, data: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp-")
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# --------------------------------------------------------- skill structure

FENCE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
H2_RE = re.compile(r"^## +(\S.*?)\s*$")
H1_RE = re.compile(r"^# +\S")


def slugify(heading: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", heading.lower()).strip("_")


def split_frontmatter(text: str) -> tuple[str, str]:
    if not text.startswith("---\n"):
        raise AblationError("skill file has no YAML frontmatter")
    end = text.find("\n---\n", 3)
    if end == -1:
        raise AblationError("frontmatter is not closed by a '---' line")
    cut = end + len("\n---\n")
    return text[:cut], text[cut:]


def _fence_closes(fence: tuple[str, int], match: re.Match[str]) -> bool:
    marker = match.group(1)
    return marker[0] == fence[0] and len(marker) >= fence[1] and match.group(2).strip() == ""


def parse_skill(text: str) -> dict[str, Any]:
    """Split a skill into frontmatter, preamble and level-2 sections (fence-aware)."""
    frontmatter, body = split_frontmatter(text)
    preamble: list[str] = []
    sections: list[dict[str, Any]] = []
    fence: tuple[str, int] | None = None
    for raw in body.splitlines(keepends=True):
        line = raw.rstrip("\n")
        match = FENCE_RE.match(line)
        if fence is None:
            if match:
                fence = (match.group(1)[0], len(match.group(1)))
            else:
                head = H2_RE.match(line)
                if head:
                    heading = head.group(1)
                    sections.append({"heading": heading, "id": slugify(heading), "lines": []})
                elif H1_RE.match(line) and sections:
                    raise AblationError(
                        f"level-1 heading after the first section ({line!r}): ambiguous structure")
        elif match and _fence_closes(fence, match):
            fence = None
        (sections[-1]["lines"] if sections else preamble).append(raw)
    if fence is not None:
        raise AblationError("unterminated code fence")
    if len(sections) < 2:
        raise AblationError(
            f"found {len(sections)} level-2 section(s); need at least 2 labelled sections to ablate")
    seen: set[str] = set()
    out_sections = []
    for sec in sections:
        if not sec["id"]:
            raise AblationError(f"heading {sec['heading']!r} has no usable identifier")
        if sec["id"] in seen:
            raise AblationError(f"duplicate section identifier {sec['id']!r}")
        seen.add(sec["id"])
        text_sec = "".join(sec["lines"])
        body_words = len("".join(sec["lines"][1:]).split())
        if body_words == 0:
            raise AblationError(f"section {sec['id']!r} is empty; nothing to ablate")
        out_sections.append({"id": sec["id"], "heading": sec["heading"], "text": text_sec,
                             "words": body_words, "sha256": sha(text_sec)})
    parsed = {"frontmatter": frontmatter, "preamble": "".join(preamble), "sections": out_sections}
    rebuilt = parsed["frontmatter"] + parsed["preamble"] + "".join(s["text"] for s in out_sections)
    if rebuilt != text:
        raise AblationError("round-trip check failed: sections do not reassemble the file")
    return parsed


def placebo_text(section: dict[str, Any]) -> str:
    heading_line = section["text"].split("\n", 1)[0]
    words = [FILLER[i % len(FILLER)] for i in range(section["words"])]
    lines = [" ".join(words[i:i + 12]) for i in range(0, len(words), 12)]
    return heading_line + "\n\n" + "\n".join(lines) + "\n\n"


def build_variants(parsed: dict[str, Any], single: bool, placebo: bool,
                   location: str | None) -> list[dict[str, Any]]:
    head = parsed["frontmatter"] + parsed["preamble"]
    secs = parsed["sections"]
    full = head + "".join(s["text"] for s in secs)
    variants: list[dict[str, Any]] = [
        {"id": "full", "kind": "full", "text": full, "removed": [], "replaced": []}]
    for s in secs:
        text = head + "".join(o["text"] for o in secs if o["id"] != s["id"])
        variants.append({"id": f"minus_{s['id']}", "kind": "minus", "text": text,
                         "removed": [s["id"]], "replaced": []})
    if single:
        for s in secs:
            variants.append({"id": f"only_{s['id']}", "kind": "only", "text": head + s["text"],
                             "removed": [o["id"] for o in secs if o["id"] != s["id"]],
                             "replaced": []})
    if placebo:
        for s in secs:
            text = head + "".join(placebo_text(o) if o["id"] == s["id"] else o["text"]
                                  for o in secs)
            variants.append({"id": f"placebo_{s['id']}", "kind": "placebo", "text": text,
                             "removed": [], "replaced": [s["id"]]})
    if location:
        text = head + f"## Location\n\n{location.strip()}\n"
        variants.append({"id": "location_only", "kind": "location_only", "text": text,
                         "removed": [s["id"] for s in secs], "replaced": []})
    variants.append({"id": "no_skill", "kind": "no_skill", "text": None,
                     "removed": [s["id"] for s in secs], "replaced": []})
    return variants


def location_report(parsed: dict[str, Any], locations: list[str]) -> dict[str, Any]:
    in_preamble = {loc: loc in parsed["preamble"] for loc in locations}
    presence = {s["id"]: [loc for loc in locations if loc in s["text"]] for s in parsed["sections"]}
    confounded = []
    for s in parsed["sections"]:
        for loc in presence[s["id"]]:
            others = any(loc in o["text"] for o in parsed["sections"] if o["id"] != s["id"])
            if not others and not in_preamble[loc]:
                confounded.append({"section": s["id"], "location": loc})
    missing = [loc for loc in locations
               if not in_preamble[loc] and not any(loc in s["text"] for s in parsed["sections"])]
    return {"locations": locations, "in_preamble": in_preamble, "presence": presence,
            "confounded_removals": confounded, "absent_everywhere": missing}


def manifest_for(skill_text: str, parsed: dict[str, Any], variants: list[dict[str, Any]],
                 options: dict[str, Any], skill_name: str) -> dict[str, Any]:
    sections = [{k: s[k] for k in ("id", "heading", "words", "sha256")}
                for s in parsed["sections"]]
    entries = []
    for v in variants:
        entries.append({"id": v["id"], "kind": v["kind"], "removed": v["removed"],
                        "replaced": v["replaced"],
                        "file": None if v["text"] is None else f"{v['id']}/SKILL.md",
                        "sha256": None if v["text"] is None else sha(v["text"])})
    manifest: dict[str, Any] = {
        "tool": "skill_ablation.py", "version": VERSION, "source_name": skill_name,
        "source_sha256": sha(skill_text), "frontmatter_sha256": sha(parsed["frontmatter"]),
        "preamble_sha256": sha(parsed["preamble"]), "options": options, "sections": sections,
        "variants": entries}
    if options["location"]:
        manifest["location_check"] = location_report(parsed, options["locations"])
    return manifest


def cmd_variants(args: argparse.Namespace) -> int:
    text = read_text(args.skill)
    parsed = parse_skill(text)
    locations = list(args.location or [])
    options = {"single": bool(args.single), "placebo": bool(args.placebo),
               "location": locations[0] if len(locations) == 1 else None,
               "locations": locations}
    if len(locations) > 1:
        raise AblationError("pass --location at most once; put several anchors in one string")
    variants = build_variants(parsed, options["single"], options["placebo"], options["location"])
    manifest = manifest_for(text, parsed, variants, options, Path(args.skill).parent.name or "skill")
    out = Path(args.out_dir)
    if (out / "manifest.json").exists() and not args.force:
        raise AblationError(f"{out / 'manifest.json'} exists; pass --force to replace it")
    for v in variants:
        if v["text"] is not None:
            atomic_write(out / v["id"] / "SKILL.md", v["text"])
    atomic_write(out / "manifest.json", json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    summary = {"variants": [v["id"] for v in variants], "manifest": str(out / "manifest.json")}
    confounds = manifest.get("location_check", {}).get("confounded_removals", [])
    summary["location_confounds"] = confounds
    print(json.dumps(summary, indent=2))
    if confounds and args.fail_on_confound:
        print("location confound: removing a section also removes the only mention of the "
              "location; restate it in every section or add a location_only arm", file=sys.stderr)
        return 3
    return 0


def section_hashes(text: str) -> dict[str, str]:
    return {s["id"]: s["sha256"] for s in parse_skill(text)["sections"]}


def cmd_verify(args: argparse.Namespace) -> int:
    text = read_text(args.skill)
    parsed = parse_skill(text)
    out = Path(args.dir)
    manifest = loads_strict((out / "manifest.json").read_text(encoding="utf-8"), "manifest.json")
    if not isinstance(manifest, dict) or not isinstance(manifest.get("options"), dict):
        raise AblationError("manifest.json: malformed")
    problems: list[str] = []
    if manifest.get("source_sha256") != sha(text):
        problems.append("canonical skill changed since the variants were generated")
    opts = manifest["options"]
    fresh = build_variants(parsed, bool(opts.get("single")), bool(opts.get("placebo")),
                           opts.get("location"))
    listed = {e.get("id"): e for e in manifest.get("variants", []) if isinstance(e, dict)}
    if set(listed) != {v["id"] for v in fresh}:
        problems.append("manifest variant set differs from the regenerated set")
    full_hashes = section_hashes(fresh[0]["text"])
    for v in fresh:
        path = out / v["id"] / "SKILL.md"
        if v["text"] is None:
            if (out / v["id"]).exists():
                problems.append(f"{v['id']}: no_skill must not ship a skill directory")
            continue
        if not path.is_file():
            problems.append(f"{v['id']}: variant file missing")
            continue
        disk = path.read_text(encoding="utf-8")
        if disk != v["text"]:
            problems.append(f"{v['id']}: bytes differ from the variant regenerated from the canonical file")
            continue
        entry = listed.get(v["id"], {})
        if entry.get("sha256") != sha(disk):
            problems.append(f"{v['id']}: manifest hash does not match the file")
        if v["kind"] in ("minus", "placebo"):
            try:
                present = {s["id"]: s["sha256"] for s in parse_skill_loose(disk)}
            except AblationError as exc:
                problems.append(f"{v['id']}: variant no longer parses: {exc}")
                continue
            diff = [k for k in full_hashes if present.get(k) != full_hashes[k]]
            if len(diff) != 1:
                problems.append(f"{v['id']}: differs from full in {len(diff)} sections, expected exactly 1")
    result = {"ok": not problems, "problems": problems}
    print(json.dumps(result, indent=2))
    return 0 if not problems else 3


def parse_skill_loose(text: str) -> list[dict[str, Any]]:
    """Parse a variant that may legitimately hold a single section."""
    frontmatter, body = split_frontmatter(text)
    glue = "" if body.endswith("\n") or not body else "\n"
    pseudo = frontmatter + body + glue + "## __sentinel_a\n\nx\n\n## __sentinel_b\n\nx\n"
    parsed = parse_skill(pseudo)
    return [s for s in parsed["sections"] if not s["id"].startswith("__sentinel")]


# ------------------------------------------------------- command extraction


def _command_heads(line: str) -> tuple[list[str], str | None]:
    """Return executable names of the simple commands on one logical line."""
    try:
        lexer = shlex.shlex(line, posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        tokens = list(lexer)
    except ValueError as exc:
        return [], str(exc)
    heads: list[str] = []
    expect = True
    skipping = False
    for tok in tokens:
        if tok in SEPARATORS:
            expect, skipping = True, False
            continue
        if skipping or not expect:
            continue
        if tok in KEYWORD_THEN_CMD:
            continue
        if tok in KEYWORD_SKIP:
            skipping = True
            continue
        if tok in KEYWORD_IGNORE:
            continue
        if re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", tok):
            continue
        heads.append(tok)
        expect = False
    return heads, None


def extract_commands(text: str) -> list[dict[str, Any]]:
    commands: list[dict[str, Any]] = []
    fence: tuple[str, int, str] | None = None
    section = "_preamble"
    pending = ""
    pending_line = 0
    heredoc: str | None = None
    in_frontmatter_body = text.startswith("---\n")
    lines = text.split("\n")
    start = 0
    if in_frontmatter_body:
        end = text.find("\n---\n", 3)
        if end == -1:
            raise AblationError("frontmatter is not closed by a '---' line")
        start = text[: end + 5].count("\n")
    for number in range(start, len(lines)):
        line = lines[number]
        match = FENCE_RE.match(line)
        if fence is None:
            if match:
                info = match.group(2).strip().split()
                lang = info[0].lower() if info else ""
                fence = (match.group(1)[0], len(match.group(1)), lang)
                pending, heredoc = "", None
            else:
                head = H2_RE.match(line)
                if head:
                    section = slugify(head.group(1))
            continue
        if match and _fence_closes((fence[0], fence[1]), match):
            fence = None
            continue
        if fence[2] not in SHELL_LANGS:
            continue
        stripped = line.strip()
        if heredoc is not None:
            if stripped == heredoc:
                heredoc = None
            continue
        if fence[2] in PROMPT_LANGS:
            if not stripped.startswith("$ "):
                continue
        if stripped.startswith("$ "):
            stripped = stripped[2:].strip()
        if not stripped or stripped.startswith("#"):
            continue
        if not pending:
            pending_line = number + 1
        if stripped.endswith("\\"):
            pending += stripped[:-1].rstrip() + " "
            continue
        logical = (pending + stripped).strip()
        pending = ""
        hd = re.search(r"<<-?\s*['\"]?([A-Za-z_][A-Za-z0-9_]*)['\"]?", logical)
        if hd:
            heredoc = hd.group(1)
        heads, error = _command_heads(logical)
        if error:
            commands.append({"section": section, "line": pending_line, "command": logical,
                             "executable": None, "args": [], "parse_error": error})
            continue
        try:
            argv_all = shlex.split(logical, posix=True)
        except ValueError:
            argv_all = []
        for exe in heads:
            args: list[str] = []
            if exe in argv_all:
                args = argv_all[argv_all.index(exe) + 1:]
            commands.append({"section": section, "line": pending_line, "command": logical,
                             "executable": exe, "args": args, "parse_error": None})
    if fence is not None:
        raise AblationError("unterminated code fence")
    for idx, cmd in enumerate(commands, 1):
        cmd["id"] = f"c{idx:03d}"
    return commands


def resolve_command(cmd: dict[str, Any], root: Path) -> dict[str, Any]:
    exe = cmd["executable"]
    if cmd["parse_error"]:
        return {"status": "unparseable", "detail": cmd["parse_error"]}
    if exe is None:
        return {"status": "unparseable", "detail": "no executable"}
    if exe.startswith("$") or "`" in exe:
        return {"status": "unverifiable", "detail": "dynamic command name"}
    if exe in BUILTINS:
        return {"status": "builtin", "detail": exe}
    if "/" in exe:
        path = Path(exe) if exe.startswith("/") else root / exe
        if not path.is_file():
            return {"status": "unresolved", "detail": f"{exe}: no such file under {root}"}
        if not os.access(path, os.X_OK):
            return {"status": "unresolved", "detail": f"{exe}: not executable"}
        return {"status": "resolved", "detail": str(path)}
    found = shutil.which(exe)
    if not found:
        return {"status": "unresolved", "detail": f"{exe}: not on PATH"}
    base = os.path.basename(exe)
    if base in INTERPRETERS or re.match(r"^python3?\.\d+$", base):
        for arg in cmd["args"]:
            if arg.startswith("-"):
                continue
            if arg.endswith(SCRIPT_SUFFIXES) and not arg.startswith("$"):
                target = Path(arg) if arg.startswith("/") else root / arg
                if not target.is_file():
                    return {"status": "unresolved",
                            "detail": f"{exe} script argument {arg}: no such file under {root}"}
            break
    return {"status": "resolved", "detail": found}


def cmd_commands(args: argparse.Namespace) -> int:
    commands = extract_commands(read_text(args.skill))
    bad = 0
    for cmd in commands:
        if args.which:
            cmd["check"] = resolve_command(cmd, Path(args.root))
            if cmd["check"]["status"] in ("unresolved", "unparseable"):
                bad += 1
    summary = {"count": len(commands), "checked": bool(args.which), "problems": bad,
               "note": ("PATH lookup runs on this machine; run it inside the evaluation sandbox "
                        "image, and still execute each command there once.") if args.which else
                       "extraction only; pass --which inside the sandbox to resolve executables",
               "commands": commands}
    print(json.dumps(summary, indent=2))
    return 3 if bad else 0


# --------------------------------------------------------------- campaign

CAMPAIGN_ALLOWED = {
    "campaign_id", "skill_id", "baseline_condition", "no_skill_condition", "conditions", "tasks",
    "trials", "step_budget", "tool_allowlist", "alpha", "min_tasks", "min_trials", "ceiling",
    "primary_metrics", "margins", "dead_end_alert", "bootstrap", "notes"}
CONDITION_KINDS = ("full", "minus", "only", "placebo", "location_only", "no_skill", "other")
METRICS = ("pass", "first_edit_share", "steps_share", "stuck", "dead_end_calls", "tokens")
HIGH_IS_WORSE = {"first_edit_share", "steps_share", "stuck", "dead_end_calls", "tokens"}
RUN_ALLOWED = {"task", "condition", "trial", "passed", "steps", "first_target_edit_step", "stuck",
               "dead_end_calls", "tokens", "tools", "failure_class", "log"}
RUN_REQUIRED = {"task", "condition", "trial", "passed", "steps", "first_target_edit_step", "stuck",
                "dead_end_calls"}


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_num(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _need(cond: bool, message: str) -> None:
    if not cond:
        raise AblationError(message)


def validate_campaign(raw: Any) -> dict[str, Any]:
    _need(isinstance(raw, dict), "campaign must be a JSON object")
    unknown = set(raw) - CAMPAIGN_ALLOWED
    _need(not unknown, f"campaign: unknown keys {sorted(unknown)}")
    for key in ("campaign_id", "skill_id", "baseline_condition", "conditions", "tasks", "trials",
                "step_budget"):
        _need(key in raw, f"campaign: missing {key!r}")
    c = dict(raw)
    for key in ("campaign_id", "skill_id", "baseline_condition"):
        _need(isinstance(c[key], str) and c[key] != "", f"campaign.{key} must be a non-empty string")
    _need(isinstance(c["conditions"], list) and c["conditions"], "campaign.conditions must be a list")
    kinds: dict[str, str] = {}
    for entry in c["conditions"]:
        _need(isinstance(entry, dict) and set(entry) == {"id", "kind"},
              "campaign.conditions entries need exactly 'id' and 'kind'")
        _need(isinstance(entry["id"], str) and entry["id"], "condition id must be a string")
        _need(entry["kind"] in CONDITION_KINDS, f"condition kind must be one of {CONDITION_KINDS}")
        _need(entry["id"] not in kinds, f"duplicate condition {entry['id']!r}")
        kinds[entry["id"]] = entry["kind"]
    c["kinds"] = kinds
    _need(c["baseline_condition"] in kinds and kinds[c["baseline_condition"]] == "full",
          "baseline_condition must name a condition of kind 'full'")
    nos = c.get("no_skill_condition")
    _need(nos is None or (nos in kinds and kinds[nos] == "no_skill"),
          "no_skill_condition must be null or a condition of kind 'no_skill'")
    c["no_skill_condition"] = nos
    _need(isinstance(c["tasks"], list) and c["tasks"] and
          all(isinstance(t, str) and t for t in c["tasks"]) and len(set(c["tasks"])) == len(c["tasks"]),
          "campaign.tasks must be a non-empty list of unique strings")
    _need(_is_int(c["trials"]) and c["trials"] >= 1, "campaign.trials must be a positive integer")
    _need(_is_int(c["step_budget"]) and c["step_budget"] >= 1, "campaign.step_budget must be a positive integer")
    allow = c.get("tool_allowlist")
    _need(allow is None or (isinstance(allow, list) and all(isinstance(t, str) for t in allow)),
          "campaign.tool_allowlist must be null or a list of strings")
    c["tool_allowlist"] = allow
    c["alpha"] = c.get("alpha", 0.05)
    _need(_is_num(c["alpha"]) and 0 < c["alpha"] < 1, "campaign.alpha must be in (0, 1)")
    c["min_tasks"] = c.get("min_tasks", 12)
    c["min_trials"] = c.get("min_trials", 6)
    _need(_is_int(c["min_tasks"]) and c["min_tasks"] >= 1, "campaign.min_tasks must be a positive integer")
    _need(_is_int(c["min_trials"]) and c["min_trials"] >= 1, "campaign.min_trials must be a positive integer")
    c["ceiling"] = c.get("ceiling", 0.95)
    _need(_is_num(c["ceiling"]) and 0.5 < c["ceiling"] <= 1, "campaign.ceiling must be in (0.5, 1]")
    c["primary_metrics"] = c.get("primary_metrics", ["pass", "first_edit_share"])
    _need(isinstance(c["primary_metrics"], list) and c["primary_metrics"] and
          all(m in METRICS for m in c["primary_metrics"]),
          f"campaign.primary_metrics must be a non-empty subset of {METRICS}")
    c["margins"] = c.get("margins", {"pass": 0.05, "first_edit_share": 0.03})
    _need(isinstance(c["margins"], dict) and all(k in METRICS and _is_num(v) and v > 0
                                                 for k, v in c["margins"].items()),
          "campaign.margins must map metric names to positive numbers")
    _need(all(m in c["margins"] for m in c["primary_metrics"]),
          "every primary metric needs an equivalence margin")
    c["dead_end_alert"] = c.get("dead_end_alert", 1.0)
    _need(c["dead_end_alert"] is None or (_is_num(c["dead_end_alert"]) and c["dead_end_alert"] > 0),
          "campaign.dead_end_alert must be null or a positive number")
    boot = c.get("bootstrap", {"resamples": 2000, "seed": 7})
    _need(isinstance(boot, dict) and set(boot) == {"resamples", "seed"} and _is_int(boot["resamples"])
          and boot["resamples"] >= 100 and _is_int(boot["seed"]), "campaign.bootstrap needs resamples>=100 and seed")
    c["bootstrap"] = boot
    return c


def validate_runs(text: str, camp: dict[str, Any]) -> list[dict[str, Any]]:
    runs: list[dict[str, Any]] = []
    seen: set[tuple[str, str, int]] = set()
    budget = camp["step_budget"]
    for number, line in enumerate(text.split("\n"), 1):
        if not line.strip():
            continue
        where = f"runs line {number}"
        rec = loads_strict(line, where)
        _need(isinstance(rec, dict), f"{where}: not an object")
        _need(not (set(rec) - RUN_ALLOWED), f"{where}: unknown keys {sorted(set(rec) - RUN_ALLOWED)}")
        _need(RUN_REQUIRED <= set(rec), f"{where}: missing {sorted(RUN_REQUIRED - set(rec))}")
        _need(rec["task"] in camp["tasks"], f"{where}: unknown task {rec['task']!r}")
        _need(isinstance(rec["condition"], str) and rec["condition"] in camp["kinds"],
              f"{where}: unknown condition {rec['condition']!r}")
        _need(_is_int(rec["trial"]) and 1 <= rec["trial"] <= camp["trials"],
              f"{where}: trial must be an integer in 1..{camp['trials']}")
        key = (rec["task"], rec["condition"], rec["trial"])
        _need(key not in seen, f"{where}: duplicate run {key}")
        seen.add(key)
        _need(isinstance(rec["passed"], bool), f"{where}: passed must be a JSON boolean")
        _need(isinstance(rec["stuck"], bool), f"{where}: stuck must be a JSON boolean")
        _need(_is_int(rec["steps"]) and 0 <= rec["steps"] <= budget,
              f"{where}: steps must be an integer in 0..{budget}")
        fe = rec["first_target_edit_step"]
        _need(fe is None or (_is_int(fe) and 1 <= fe <= rec["steps"]),
              f"{where}: first_target_edit_step must be null or an integer in 1..steps")
        _need(_is_int(rec["dead_end_calls"]) and rec["dead_end_calls"] >= 0,
              f"{where}: dead_end_calls must be a non-negative integer")
        tok = rec.get("tokens")
        _need(tok is None or (_is_int(tok) and tok >= 0), f"{where}: tokens must be null or a non-negative integer")
        tools = rec.get("tools")
        _need(tools is None or (isinstance(tools, list) and all(isinstance(t, str) for t in tools)),
              f"{where}: tools must be null or a list of strings")
        fc = rec.get("failure_class")
        _need(fc is None or fc in FAILURE_CLASSES, f"{where}: failure_class must be null or one of {FAILURE_CLASSES}")
        _need(fc is None or not rec["passed"], f"{where}: failure_class is only valid on failed runs")
        runs.append(rec)
    return runs


def check_complete(runs: list[dict[str, Any]], camp: dict[str, Any]) -> None:
    have = {(r["task"], r["condition"]): 0 for r in runs}
    for r in runs:
        have[(r["task"], r["condition"])] += 1
    missing = []
    for task in camp["tasks"]:
        for cond in camp["kinds"]:
            n = have.get((task, cond), 0)
            if n != camp["trials"]:
                missing.append(f"{task}/{cond}: {n}/{camp['trials']} trials")
    if missing:
        shown = "; ".join(missing[:15]) + (f"; ... {len(missing) - 15} more" if len(missing) > 15 else "")
        raise IncompleteError(f"incomplete design, refusing to analyse: {shown}")


# ------------------------------------------------------------- statistics


def run_values(rec: dict[str, Any], budget: int, with_tokens: bool = False) -> dict[str, Fraction]:
    first = rec["first_target_edit_step"]
    vals = {
        "pass": Fraction(1 if rec["passed"] else 0),
        "first_edit_share": Fraction(first if first is not None else budget, budget),
        "steps_share": Fraction(rec["steps"], budget),
        "stuck": Fraction(1 if rec["stuck"] else 0),
        "dead_end_calls": Fraction(rec["dead_end_calls"]),
    }
    if with_tokens:
        vals["tokens"] = Fraction(rec["tokens"])
    return vals


def task_means(runs: list[dict[str, Any]], camp: dict[str, Any]) -> dict[str, dict[tuple[str, str], Fraction]]:
    """Per (task, condition) mean of every metric; tokens only when every run reports them."""
    with_tokens = all(rec.get("tokens") is not None for rec in runs)
    acc: dict[str, dict[tuple[str, str], list[Fraction]]] = {}
    for rec in runs:
        for metric, val in run_values(rec, camp["step_budget"], with_tokens).items():
            acc.setdefault(metric, {}).setdefault((rec["task"], rec["condition"]), []).append(val)
    return {metric: {k: sum(v, Fraction(0)) / len(v) for k, v in cells.items()}
            for metric, cells in acc.items()}


def sign_flip_p(diffs: list[Fraction], seed: int) -> tuple[float, str, int]:
    """Two-sided paired sign-flip permutation test over tasks. Returns (p, method, n_informative)."""
    nonzero = [d for d in diffs if d != 0]
    n = len(nonzero)
    if n == 0:
        return 1.0, "exact", 0
    scale = 1
    for d in nonzero:
        scale = scale * d.denominator // math.gcd(scale, d.denominator)
    ints = [int(d * scale) for d in nonzero]
    observed = abs(sum(ints))
    if n <= EXACT_MAX_TASKS:
        hits = 0
        for signs in itertools.product((1, -1), repeat=n):
            if abs(sum(s * v for s, v in zip(signs, ints))) >= observed:
                hits += 1
        return hits / (2 ** n), "exact", n
    rng = random.Random(seed)
    hits = 0
    for _ in range(MONTE_CARLO_DRAWS):
        total = sum(v if rng.getrandbits(1) else -v for v in ints)
        if abs(total) >= observed:
            hits += 1
    return (hits + 1) / (MONTE_CARLO_DRAWS + 1), "monte_carlo", n


def bootstrap_ci(diffs: list[Fraction], resamples: int, seed: int) -> tuple[float, float]:
    vals = [float(d) for d in diffs]
    rng = random.Random(seed)
    n = len(vals)
    means = sorted(sum(vals[rng.randrange(n)] for _ in range(n)) / n for _ in range(resamples))
    lo = means[int(0.025 * (resamples - 1))]
    hi = means[int(math.ceil(0.975 * (resamples - 1)))]
    return lo, hi


def holm(pvals: dict[str, float]) -> dict[str, float]:
    order = sorted(pvals, key=lambda k: (pvals[k], k))
    adjusted: dict[str, float] = {}
    running = 0.0
    m = len(order)
    for rank, key in enumerate(order):
        running = max(running, min(1.0, (m - rank) * pvals[key]))
        adjusted[key] = running
    return adjusted


def min_attainable_p(n_informative: int) -> float:
    return 1.0 if n_informative <= 1 else 2.0 / (2 ** n_informative)


def analyse(camp: dict[str, Any], runs: list[dict[str, Any]]) -> dict[str, Any]:
    check_complete(runs, camp)
    budget = camp["step_budget"]
    base = camp["baseline_condition"]
    nos = camp["no_skill_condition"]
    means = task_means(runs, camp)
    metrics = [m for m in METRICS if m in means]
    tasks = camp["tasks"]
    conds = list(camp["kinds"])
    seed = camp["bootstrap"]["seed"]
    resamples = camp["bootstrap"]["resamples"]
    alpha = camp["alpha"]
    compare = [c for c in conds if c not in (base, nos)]

    conditions: dict[str, Any] = {}
    for cond in conds:
        crow: dict[str, Any] = {"kind": camp["kinds"][cond]}
        for metric in metrics:
            crow[metric] = float(sum(means[metric][(t, cond)] for t in tasks) / len(tasks))
        cruns = [r for r in runs if r["condition"] == cond]
        crow["never_edited_rate"] = sum(r["first_target_edit_step"] is None for r in cruns) / len(cruns)
        crow["failure_classes"] = {fc: sum(r.get("failure_class") == fc for r in cruns)
                                   for fc in FAILURE_CLASSES}
        conditions[cond] = crow

    comparisons: dict[str, dict[str, Any]] = {}
    for metric in metrics:
        family: dict[str, float] = {}
        rows: dict[str, dict[str, Any]] = {}
        for cond in compare:
            diffs = [means[metric][(t, cond)] - means[metric][(t, base)] for t in tasks]
            p, method, n_inf = sign_flip_p(diffs, seed)
            lo, hi = bootstrap_ci(diffs, resamples, seed)
            sign = 1 if metric in HIGH_IS_WORSE else -1
            mean_d = float(sum(diffs) / len(diffs))
            rows[cond] = {
                "mean_difference": mean_d, "harm": sign * mean_d,
                "ci95": [lo, hi], "harm_ci95": sorted([sign * lo, sign * hi]),
                "p": p, "p_method": method, "informative_tasks": n_inf,
                "later_same_earlier": [sum(d > 0 for d in diffs), sum(d == 0 for d in diffs),
                                       sum(d < 0 for d in diffs)] if metric in HIGH_IS_WORSE else None,
                "improved_same_worse": [sum(d > 0 for d in diffs), sum(d == 0 for d in diffs),
                                        sum(d < 0 for d in diffs)] if metric == "pass" else None,
                "min_attainable_p": min_attainable_p(n_inf)}
            family[cond] = p
        if family:
            adj = holm(family)
            for cond in rows:
                rows[cond]["p_holm"] = adj[cond]
        comparisons[metric] = rows

    gains = {}
    if nos:
        base_pass = conditions[nos]["pass"]
        for cond in conds:
            gains[cond] = None if base_pass >= 1 else (conditions[cond]["pass"] - base_pass) / (1 - base_pass)

    # ---- design gates
    blockers: list[str] = []
    warnings: list[str] = []
    if camp["trials"] < camp["min_trials"]:
        blockers.append(f"trials_below_minimum: {camp['trials']} < {camp['min_trials']}")
    if len(tasks) < camp["min_tasks"]:
        blockers.append(f"tasks_below_minimum: {len(tasks)} < {camp['min_tasks']}")
    ceiling_hit = conditions[base]["pass"] >= camp["ceiling"] or conditions[base]["pass"] <= 1 - camp["ceiling"]
    primary = list(camp["primary_metrics"])
    pass_informative = any(r["informative_tasks"] > 0 for r in comparisons.get("pass", {}).values())
    if "pass" in primary and (ceiling_hit or not pass_informative):
        warnings.append("pass_rate_uninformative: baseline pass rate is at ceiling/floor or no task "
                        "differs; pass rate is excluded from equivalence and ranking")
        primary = [m for m in primary if m != "pass"]
    if not primary:
        blockers.append("no_informative_primary_metric: add a trajectory metric such as first_edit_share")
    primary = [m for m in primary if m in means]
    m_family = max(len(compare), 1)
    ranking_metric = "first_edit_share" if "first_edit_share" in primary else (primary[0] if primary else None)
    power: dict[str, Any] = {"alpha": alpha, "family_size": m_family}
    if ranking_metric and compare:
        best_n = max(r["informative_tasks"] for r in comparisons[ranking_metric].values())
        best_p = min_attainable_p(best_n)
        power.update({"ranking_metric": ranking_metric, "max_informative_tasks": best_n,
                      "smallest_attainable_p": best_p,
                      "smallest_attainable_p_after_holm": min(1.0, best_p * m_family)})
        if best_p * m_family > alpha:
            blockers.append(
                f"underpowered_for_ranking: with {best_n} informative task(s) and {m_family} comparisons the "
                f"smallest attainable Holm-adjusted p is {min(1.0, best_p * m_family):.4f} > alpha {alpha}")
    elif not compare:
        blockers.append("no_comparisons: define at least one minus/only/placebo condition")
    base_dead = conditions[base].get("dead_end_calls", 0.0)
    if camp["dead_end_alert"] is not None and base_dead >= camp["dead_end_alert"]:
        blockers.append(f"environment_suspect: full skill makes {base_dead:.2f} dead-end calls per run "
                        f"(alert {camp['dead_end_alert']}); fix the sandbox before attributing effects to sections")
    latest = max((r["first_target_edit_step"] for r in runs if r["first_target_edit_step"] is not None), default=None)
    if latest is not None and latest >= budget:
        warnings.append(f"step_budget_binding: some runs first edit the target at step {latest} of {budget}; "
                        "raise the budget above the latest first edit or treat delays as censored")
    allow = camp["tool_allowlist"]
    leaks = 0
    if allow is not None:
        leaks = sum(1 for r in runs for t in (r.get("tools") or []) if t not in allow)
        if leaks:
            warnings.append(f"allowlist_violations: {leaks} tool call(s) outside the allow-list; report them, "
                            "do not describe the tool set as restricted")

    rankable = not blockers
    decisions: dict[str, Any] = {}
    margins = camp["margins"]
    for cond in compare:
        if not rankable:
            decisions[cond] = {"decision": "not_rankable", "evidence": []}
            continue
        evidence: list[str] = []
        load = harm = False
        equiv = True
        for metric in primary:
            row = comparisons[metric][cond]
            if row["p_holm"] < alpha and row["harm"] > 0:
                load = True
                evidence.append(f"{metric}: removal is worse, Holm p={row['p_holm']:.4f}")
            elif row["p_holm"] < alpha and row["harm"] < 0:
                harm = True
                evidence.append(f"{metric}: removal is better, Holm p={row['p_holm']:.4f}")
            lo, hi = row["ci95"]
            if not (-margins[metric] <= lo and hi <= margins[metric]):
                equiv = False
        if load and harm:
            label = "mixed"
        elif load:
            label = "keep"
        elif harm:
            label = "rewrite_or_remove_candidate"
        elif equiv:
            label = "trim_candidate"
            evidence.append("every primary-metric CI lies inside its equivalence margin")
        else:
            label = "inconclusive"
        decisions[cond] = {"decision": label, "evidence": evidence}

    ranking = None
    if rankable and ranking_metric:
        ranked = sorted(compare, key=lambda c: (-comparisons[ranking_metric][c]["harm"], c))
        ranking = [{"condition": c, "metric": ranking_metric,
                    "harm": comparisons[ranking_metric][c]["harm"],
                    "p_holm": comparisons[ranking_metric][c]["p_holm"]} for c in ranked]

    return {
        "tool": "skill_ablation.py", "version": VERSION, "campaign_id": camp["campaign_id"],
        "skill_id": camp["skill_id"],
        "design": {"tasks": len(tasks), "trials": camp["trials"], "runs": len(runs),
                   "step_budget": budget, "conditions": conds, "primary_metrics": primary,
                   "ceiling_flagged": bool(ceiling_hit), "allowlist_violations": leaks},
        "conditions": conditions, "normalised_gain_vs_no_skill": gains,
        "comparisons": comparisons, "decisions": decisions, "ranking": ranking,
        "rankable": rankable, "blockers": blockers, "warnings": warnings, "power": power,
        "power_statement": power_statement(power, len(tasks), camp),
    }


def power_statement(power: dict[str, Any], n_tasks: int, camp: dict[str, Any]) -> str:
    base = (f"Task is the unit of analysis: {n_tasks} tasks x {camp['trials']} trials. Tests are exact "
            f"two-sided sign-flip permutations paired over tasks (Monte Carlo above {EXACT_MAX_TASKS} "
            "informative tasks), Holm-adjusted within the section family; intervals are bootstrap over tasks.")
    if "smallest_attainable_p" in power:
        base += (f" On the ranking metric {power['ranking_metric']}, at most "
                 f"{power['max_informative_tasks']} task(s) differ, so the smallest attainable p is "
                 f"{power['smallest_attainable_p']:.4f} ({power['smallest_attainable_p_after_holm']:.4f} after Holm).")
    return base + (" A null result at this size is 'not resolved', not 'no effect'. The published study that "
                   "motivated this protocol reported needing about 37 instances to resolve a 6.9-point pass-rate "
                   "drop at 80% power; that figure belongs to that study, not to your skill.")


def render_markdown(rep: dict[str, Any]) -> str:
    lines = [f"# Skill section ablation: {rep['skill_id']} ({rep['campaign_id']})", ""]
    d = rep["design"]
    lines += [f"- Tasks: {d['tasks']}; trials per cell: {d['trials']}; runs: {d['runs']}; step budget: {d['step_budget']}",
              f"- Rankable: {'yes' if rep['rankable'] else 'NO'}",
              f"- Primary metrics: {', '.join(d['primary_metrics']) or 'none'}", ""]
    if rep["blockers"]:
        lines += ["## Blockers (no ranking is given)", ""] + [f"- {b}" for b in rep["blockers"]] + [""]
    if rep["warnings"]:
        lines += ["## Warnings", ""] + [f"- {w}" for w in rep["warnings"]] + [""]
    lines += ["## Decisions", ""]
    for cond, dec in rep["decisions"].items():
        extra = "; ".join(dec["evidence"]) if dec["evidence"] else "no evidence either way"
        lines.append(f"- `{cond}`: **{dec['decision']}** ({extra})")
    if rep["ranking"]:
        lines += ["", "## Ranking by harm of removal", ""]
        for i, r in enumerate(rep["ranking"], 1):
            lines.append(f"{i}. `{r['condition']}` on {r['metric']}: harm {r['harm']:+.4f}, Holm p={r['p_holm']:.4f}")
    lines += ["", "## Paired differences vs full (mean over tasks, 95% bootstrap CI)", ""]
    for metric, rows in rep["comparisons"].items():
        for cond, row in rows.items():
            lines.append(f"- {metric} `{cond}`: {row['mean_difference']:+.4f} "
                         f"[{row['ci95'][0]:+.4f}, {row['ci95'][1]:+.4f}], p={row['p']:.4f}, "
                         f"Holm p={row['p_holm']:.4f}, informative tasks={row['informative_tasks']}")
    lines += ["", "## Condition summary", ""]
    for cond, row in rep["conditions"].items():
        lines.append(f"- `{cond}` ({row['kind']}): pass {row['pass']:.3f}, first-edit share "
                     f"{row['first_edit_share']:.3f}, stuck {row['stuck']:.3f}, dead-end calls "
                     f"{row['dead_end_calls']:.2f}, never edited {row['never_edited_rate']:.3f}")
    lines += ["", "## Power statement", "", rep["power_statement"], ""]
    return "\n".join(lines)


def cmd_analyze(args: argparse.Namespace) -> int:
    camp = validate_campaign(loads_strict(read_text(args.campaign), "campaign"))
    runs = validate_runs(read_text(args.runs), camp)
    rep = analyse(camp, runs)
    rendered = json.dumps(rep, indent=2, sort_keys=True) + "\n" if args.format == "json" else render_markdown(rep)
    if args.out:
        atomic_write(Path(args.out), rendered)
    else:
        sys.stdout.write(rendered)
        sys.stdout.flush()
    if args.require_rankable and not rep["rankable"]:
        print("design is not rankable: " + "; ".join(rep["blockers"]), file=sys.stderr)
        return 3
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("variants", help="derive ablation variants from one canonical SKILL.md")
    v.add_argument("--skill", required=True)
    v.add_argument("--out-dir", required=True)
    v.add_argument("--single", action="store_true", help="also write only_<section> variants")
    v.add_argument("--placebo", action="store_true", help="also write length-matched placebo variants")
    v.add_argument("--location", action="append", help="exact location string to audit; adds a location_only arm")
    v.add_argument("--fail-on-confound", action="store_true")
    v.add_argument("--force", action="store_true")
    ver = sub.add_parser("verify-variants", help="check written variants against the canonical file")
    ver.add_argument("--skill", required=True)
    ver.add_argument("--dir", required=True)
    c = sub.add_parser("commands", help="list shell commands a skill prescribes")
    c.add_argument("--skill", required=True)
    c.add_argument("--which", action="store_true", help="resolve executables and script arguments")
    c.add_argument("--root", default=".", help="directory that relative script paths resolve against")
    a = sub.add_parser("analyze", help="paired task-level analysis of run logs")
    a.add_argument("--campaign", required=True)
    a.add_argument("--runs", required=True)
    a.add_argument("--format", choices=("json", "md"), default="md")
    a.add_argument("--out")
    a.add_argument("--require-rankable", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    handler = {"variants": cmd_variants, "verify-variants": cmd_verify, "commands": cmd_commands,
               "analyze": cmd_analyze}[args.cmd]
    try:
        return handler(args)
    except IncompleteError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 3
    except AblationError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"error: I/O failure: {exc}", file=sys.stderr)
        return 2
    except (TypeError, KeyError, AttributeError, ValueError, IndexError) as exc:
        print(f"error: malformed input shape: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
