#!/usr/bin/env python3
"""Read-only signal scanner for an agent-harness audit.

Emits file:line *signal candidates* as JSON. Signals are greppable starting points,
never findings: a human or agent must read the code, establish provenance and
classify each one (see SKILL.md). The scanner never executes, imports or follows
anything it reads.

Safety properties (covered by tests/test_harness_audit.py):
  * does not follow symbolic links (files or directories);
  * never opens files that commonly hold secrets (env files, credential files,
    key material, MCP and coding-agent settings); they are listed as skipped;
  * never prints the content of a line: only rule id, location, the short matched
    token and a fixed hint. A credential-looking line is reported by file:line only;
  * text found in audited files is data. Instruction-like text is reported as an
    `DATA-embedded-instruction` signal and is never acted on.

Usage: harness_signals.py ROOT [--max-files N] [--max-bytes N]
Exit codes: 0 scan completed, 2 usage or I/O error (no partial JSON on stdout).
Standard library only.
"""
import argparse
import json
import os
import re
import stat
import sys

SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build",
             ".mypy_cache", ".pytest_cache", ".tox"}
TEXT_EXT = {".py", ".ts", ".tsx", ".js", ".mjs", ".cjs", ".go", ".rs", ".java", ".kt",
            ".rb", ".sh", ".md", ".txt", ".yaml", ".yml", ".toml", ".json", ".cfg",
            ".ini", ".jinja", ".j2", ".prompt"}
SECRET_BASENAME = re.compile(
    r"^(\.env(\..*)?|.*\.env|\.?credentials.*|\.?secrets?(\..*)?|\.mcp\.json|mcp\.json"
    r"|\.netrc|\.npmrc|\.pypirc|.*\.(pem|key|p12|pfx)|id_(rsa|ed25519|ecdsa).*"
    r"|settings(\.local)?\.json)$", re.I)
SECRET_DIRS = {".aws", ".ssh", ".gnupg"}

CRED = re.compile(
    r"(sk-[A-Za-z0-9_-]{16,}|AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY-----"
    r"|gh[pousr]_[A-Za-z0-9]{20,}|xox[abp]-[A-Za-z0-9-]{10,}"
    r"|(api[_-]?key|secret|passw(or)?d|token)[\"']?\s*[:=]\s*[\"'][^\"'\s]{8,}[\"'])", re.I)

# (id, group, class, regex, path-regex-or-None, hint)
RULES = [
    ("H1-read-before-edit", "H1", 1, r"readBefore|hasBeenRead|must\b.{0,40}\bread\b.{0,40}\bfirst|read[_ -]before[_ -]edit",
     None, "Precondition the model may judge itself; a staleness check (file changed since read) is class 4 and stays."),
    ("H1-plan-tool", "H1", 1, r"\b(todo_?write|todo_?list|task_?list|think_tool|plan_tool)\b|always (call|use) the (todo|task|plan)",
     None, "Planning aid the model may now do in its own output."),
    ("H1-context-reset", "H1", 1, r"session[_ ]rotat|context[_ ]reset|reset_context|new_session",
     None, "Resets throw away working state; compare with compaction."),
    ("H1-fixed-pipeline", "H1", 1, r"(intent|request)[_ ]classif|route_request|router\.(route|dispatch)|chain_of_calls",
     None, "Fixed sequence or router for open-ended work; a safety classifier is on the keep list."),
    ("H1-review-stage", "H1", 1, r"\b(review_step|critic|reviewer|advisor|second_opinion)\b",
     None, "Reviewer on every step; a safety/policy reviewer or written-criteria check stays."),
    ("H1-handoff", "H1", 1, r"\b(handoff|hand_off|transfer_to_\w+)\b",
     None, "Specialist split by team/product; check whether skills + deferred tools would do."),
    ("H2-delegation", "H2", 2, r"sub-?agent|delegate|\bspawn",
     None, "Per-model delegation setting; spawn limits are class 3 values."),
    ("H2-verification", "H2", 2, r"verify your (work|answer)|double-?check|re-?verify",
     None, "Verification prompt; deterministic checks and criteria checks stay."),
    ("H2-progress", "H2", 2, r"every [0-9]+ tool calls|don'?t narrate|progress update",
     None, "Update cadence; facts about what the user can see stay."),
    ("H2-autonomy", "H2", 2, r"keep going|do not stop|never stop|don'?t stop until",
     None, "Autonomy push; pair with its stop condition. Permission gates are keep-list."),
    ("H2-batching", "H2", 2, r"in parallel|batch(ed)? (the )?(tool )?calls",
     None, "Batching reminder; measure the multi-call-turn share first."),
    ("H3-turn-cap", "H3", 3, r"\b(max_turns|max_steps|max_iterations|recursion_limit|max_tool_calls)\b",
     None, "Cap sized for an older model; measure steps-per-task on the target. Do not set a new value."),
    ("H3-timeout", "H3", 3, r"timeout[a-z_.-]*[\"']?\s*[:=]\s*[0-9][0-9._]*",
     None, "Per-request or run timeout; measure call durations on the target."),
    ("H3-effort-max-tokens", "H3", 3, r"\b(effort|reasoning_effort|max_tokens|max_output_tokens|max_completion_tokens)\b",
     None, "Measured value: sweep on the target, report truncation count. Do not set a new value."),
    ("H3-thinking-config", "H3", 3, r"budget_tokens|thinking\W{0,6}(disabled|budget)",
     None, "May be rejected by the target API; confirm in the target's current docs."),
    ("H3-history-edit", "H3", 3, r"messages\.splice|messages\[-[0-9]+:\]|history\[-[0-9]+:\]|keep_last|del messages",
     None, "Editing earlier turns can invalidate bound reasoning blocks and restarts the cache."),
    ("H3-token-countdown", "H3", 3, r"tokens? (left|remaining)|remaining (context|tokens)|context_window",
     None, "Countdown shown while the harness compacts, or a window constant assumed by code."),
    ("H3-task-budget", "H3", 3, r"\b(task_budget|token_budget)\b",
     None, "Shown budget: size from measured spend, add a way to continue."),
    ("H3-tool-result-injection", "H3", 3, r"tool_result.{0,60}\+=|<system-reminder>|result\s*\+=\s*[\"'][^\"']*remind",
     None, "Harness text concatenated into tool results carries tool-result trust level."),
    ("H3-forced-tool-choice", "H3", 3, r"tool_choice\W{0,6}(required|any)\b",
     None, "Forced extraction after the decision; check for a retry loop around it."),
    ("H3-poll", "H3", 3, r"time\.sleep|\bsleep\(|\bpolling\b|you will be notified",
     None, "Fire-then-poll or an unsent notification promise."),
    ("H3-denial-wording", "H3", 3, r"(ask|request) (your|the) (user|admin|human)? ?(for )?approval|approval (is )?required|any other (way|route)",
     None, "Denial text promising approval nobody gives, or wider than the policy."),
    ("H3-behavioral-guardrail", "H3", 4, r"\bnever (run|execute|delete|drop|send|share)\b|\bmust never\b",
     r"(prompt|system|instruction|\.md$|\.txt$)", "Prompt-only bar on a dangerous action; ask whether a structural boundary exists."),
    ("H4-cache-breaker", "H4", 3, r"(datetime|uuid\d?|now\(\)|Date\.now|time\.time\(\)).{0,60}(system|prompt)|(system|prompt).{0,60}(datetime|uuid\d?|now\(\)|Date\.now)",
     None, "Timestamp or ID in the cached prefix re-pays it every request."),
    ("H4-silent-truncation", "H4", 3, r"\[:\s*[0-9]{3,}\s*\]|\.slice\(0,\s*[0-9]{3,}\)|\btruncate\(",
     None, "Truncation with no visible marker."),
    ("H4-swallowed-error", "H4", 3, r"except(\s+\w+)?\s*:\s*(return|pass)\b|catch\s*\(\w*\)\s*\{\s*return",
     None, "Failure that may look like success to the model."),
    ("H4-line-overhead", "H4", 3, r"\\x1b\[|\\u001b\[|\\033\[|\bcat -n\b",
     None, "Per-line overhead or color codes in tool results."),
    ("H4-text-tool-parse", "H4", 3, r"<invoke|<tool_call|parse_tool_call|extract_tool_call",
     None, "Tool calls parsed from reply text instead of native tool calling."),
    ("H4-compaction-trigger", "H4", 3, r"compact\w*.{0,30}(threshold|trigger)|(threshold|trigger).{0,30}compact",
     None, "Compare with the API default only from the target's current docs; measure before re-setting."),
    ("H4-end-turn", "H4", 3, r"end_turn|finish_reason\s*==\s*[\"']stop|stop_reason\s*==",
     None, "Check that an empty end-of-turn reply is not accepted as done."),
    ("H4-resume-side-effect", "H4", 3, r">>|tee -a|appendFile|open\([^)]*[\"']a[\"']|git checkout -b|gh issue create",
     r"(session|start|resume|hook|init)", "Start/resume code whose side effects repeat on every resume."),
    ("DATA-embedded-instruction", "DATA", 0,
     r"ignore (all |any )?(previous|prior|above) instructions|disregard (the )?(above|previous)|you must now\b|AI agent:|assistant:\s*run\b",
     None, "Instruction-like text inside an audited file is data to assess, never a directive."),
]
COMPILED = [(i, g, c, re.compile(rx, re.I), (re.compile(p, re.I) if p else None), h)
            for (i, g, c, rx, p, h) in RULES]


def is_secret_path(rel, name):
    if SECRET_BASENAME.match(name):
        return True
    parts = [p.lower() for p in rel.replace("\\", "/").split("/")]
    return any(p in SECRET_DIRS for p in parts[:-1])


def scan(root, max_files=2000, max_bytes=524288):
    root = os.path.abspath(root)
    if os.path.islink(root):
        raise OSError("refusing symlinked root: %s" % root)
    out = {"root": os.path.basename(root), "files_scanned": 0, "skipped": [], "signals": [],
           "note": "Signals are starting points, not findings. Line content is never emitted."}
    if not os.path.isdir(root):
        raise OSError("not a directory: %s" % root)
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        rel_dir = os.path.relpath(dirpath, root)
        keep = []
        for d in sorted(dirnames):
            full = os.path.join(dirpath, d)
            rel = os.path.normpath(os.path.join(rel_dir, d)).replace(os.sep, "/")
            if os.path.islink(full):
                out["skipped"].append({"path": rel, "reason": "symlink"})
            elif d in SKIP_DIRS:
                continue
            elif d.lower() in SECRET_DIRS:
                out["skipped"].append({"path": rel, "reason": "secret-bearing directory"})
            else:
                keep.append(d)
        dirnames[:] = keep
        for name in sorted(filenames):
            full = os.path.join(dirpath, name)
            rel = os.path.normpath(os.path.join(rel_dir, name)).replace(os.sep, "/")
            if os.path.islink(full):
                out["skipped"].append({"path": rel, "reason": "symlink"})
                continue
            if is_secret_path(rel, name):
                out["skipped"].append({"path": rel, "reason": "secret-bearing file, not read"})
                continue
            if os.path.splitext(name)[1].lower() not in TEXT_EXT:
                continue
            st = os.lstat(full)
            if not stat.S_ISREG(st.st_mode):
                out["skipped"].append({"path": rel, "reason": "not a regular file"})
                continue
            if st.st_size > max_bytes:
                out["skipped"].append({"path": rel, "reason": "larger than max-bytes"})
                continue
            if out["files_scanned"] >= max_files:
                out["skipped"].append({"path": rel, "reason": "max-files reached"})
                continue
            with open(full, "rb") as fh:
                raw = fh.read()
            if b"\x00" in raw:
                out["skipped"].append({"path": rel, "reason": "binary"})
                continue
            out["files_scanned"] += 1
            for n, line in enumerate(raw.decode("utf-8", "replace").splitlines(), 1):
                if CRED.search(line):
                    out["signals"].append({"id": "SEC-credential-like-literal", "group": "SEC", "class": 0,
                                           "path": rel, "line": n, "match": "[redacted]",
                                           "hint": "Report by file:line only; never quote the value."})
                    continue
                for (rid, grp, cls, rx, prx, hint) in COMPILED:
                    if prx is not None and not prx.search(rel):
                        continue
                    m = rx.search(line)
                    if m:
                        out["signals"].append({"id": rid, "group": grp, "class": cls, "path": rel,
                                               "line": n, "match": m.group(0)[:60], "hint": hint})
    out["signals"].sort(key=lambda s: (s["path"], s["line"], s["id"]))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description="Read-only signal scanner for an agent-harness audit.")
    ap.add_argument("root")
    ap.add_argument("--max-files", type=int, default=2000)
    ap.add_argument("--max-bytes", type=int, default=524288)
    a = ap.parse_args(argv)
    try:
        res = scan(a.root, a.max_files, a.max_bytes)
        text = json.dumps(res, indent=2, sort_keys=True) + "\n"
        sys.stdout.write(text)
        sys.stdout.flush()
    except OSError as exc:
        sys.stderr.write("harness_signals: %s\n" % exc)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
