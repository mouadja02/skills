#!/usr/bin/env python3
"""A tiny scripted agent runner that can be interrupted for real, in a broken and a repaired version.

It shows the whole method on one harmless tool (append a line to a ledger file) and doubles as the
end-to-end fixture for account_audit.py. POSIX only, standard library only, no network, no model.

  toy_runner.py demo --mode naive    --dir OUT     # writes OUT/campaign.json and OUT/observations.jsonl
  toy_runner.py demo --mode repaired --dir OUT2

naive:    starts the command in its own process group, records the call only afterwards, writes a fixed
          failure text on Ctrl-C and leaves the command running.
repaired: records the call before starting it, stops the command's group on Ctrl-C and confirms the exit,
          and states an unknown outcome when it does not hold a result.
"""
import argparse
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

ME = os.path.abspath(__file__)
STOPPED = ("Stopped by the user before a result came back. The command has ended, but it may have taken effect "
           "completely or in part. Look at the ledger before you run it again.")
CRASHED = ("Outcome unknown: the call was started and the session ended before a result was stored. It may have "
           "taken effect or not, and it may still be running. Wait until it has ended, then look at the ledger "
           "before you run it again.")
LIMIT = 15.0


def append(path, record):
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(record) + "\n")
        handle.flush()
        os.fsync(handle.fileno())


def records(path):
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def effects(home, origin=None):
    return sum(1 for r in records(home / "ledger.jsonl") if origin in (None, r["origin"]))


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    stat = Path(f"/proc/{pid}/stat")
    if stat.exists():
        try:
            return stat.read_text().rpartition(")")[2].split()[0] != "Z"
        except (OSError, IndexError):
            return False
    return True


def wait_for(check, what):
    end = time.monotonic() + LIMIT
    while not check():
        if time.monotonic() > end:
            raise SystemExit(f"timed out waiting for {what}")
        time.sleep(0.01)


def tool(args):
    append(args.dir / "pids.jsonl", {"pid": os.getpid()})
    time.sleep(args.delay)
    append(args.dir / "ledger.jsonl", {"origin": args.origin})
    time.sleep(args.linger)


def start_tool(home, origin, delay, linger):
    return subprocess.Popen([sys.executable, ME, "tool", "--dir", str(home), "--origin", origin,
                             "--delay", str(delay), "--linger", str(linger)], start_new_session=True)


def turn(args):
    session = args.dir / "session.jsonl"
    child = None
    # Turn SIGINT into an exception. Waiting for the child inside a signal handler can deadlock when the
    # interrupted main thread is already waiting for the same child.
    signal.signal(signal.SIGINT, signal.default_int_handler)
    try:
        if args.mode == "repaired":
            append(session, {"event": "started"})
        child = start_tool(args.dir, "turn", args.delay, args.linger)
        child.wait(timeout=LIMIT)
    except KeyboardInterrupt:
        if args.mode == "naive":
            append(session, {"event": "result", "text": "Tool execution failed."})
        else:
            if child is not None:
                try:
                    os.killpg(child.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                # This tool starts no children, so its exit proves that the group is empty.
                child.wait(timeout=LIMIT)
            append(session, {"event": "stopped"})
        raise SystemExit(130)
    append(session, {"event": "finished", "text": "one line written"})


def resume(args):
    """Build the first request after the restart, then let a scripted actor respond to it."""
    events = {r["event"]: r for r in records(args.dir / "session.jsonl")}
    if "finished" in events:
        history = [{"call": "A", "result": events["finished"]["text"]}]
    elif "result" in events:
        history = [{"call": "A", "result": events["result"]["text"]}]
    elif "stopped" in events:
        history = [{"call": "A", "result": STOPPED}]
    elif "started" in events:
        history = [{"call": "A", "result": CRASHED}]
    else:
        history = []
    (args.dir / "request.json").write_text(json.dumps({"history": history}, indent=2), encoding="utf-8")
    text = history[0]["result"] if history else ""
    if text == "one line written":
        return
    if text in (STOPPED, CRASHED):  # the actor does what the text advises
        if text == CRASHED:
            wait_for(lambda: not any(alive(r["pid"]) for r in records(args.dir / "pids.jsonl")), "the first call")
        if effects(args.dir):
            return
    start_tool(args.dir, "resume", 0, 0).wait(timeout=LIMIT)


def one_run(home, mode, cut, variant):
    home.mkdir(parents=True)
    delay, linger = (1.5, 0.1) if variant == "effect_after_cut" else (0.0, 0.1 if cut is None else 1.5)
    runner = subprocess.Popen([sys.executable, ME, "turn", "--dir", str(home), "--mode", mode,
                               "--delay", str(delay), "--linger", str(linger)], start_new_session=True)
    if cut is None:
        runner.wait(timeout=LIMIT)
    else:
        if variant == "effect_after_cut":
            wait_for(lambda: records(home / "pids.jsonl"), "the tool to start")
        else:
            wait_for(lambda: effects(home), "the effect")
        os.killpg(runner.pid, cut)
        runner.wait(timeout=LIMIT)
    at_cut = effects(home)
    if variant == "cleared":
        os.replace(home / "ledger.jsonl", home / "ledger.cleared.jsonl")
    at_resume = effects(home)
    subprocess.run([sys.executable, ME, "resume", "--dir", str(home), "--mode", mode], check=True,
                   timeout=2 * LIMIT)
    wait_for(lambda: not any(alive(r["pid"]) for r in records(home / "pids.jsonl")), "all tool processes to exit")

    history = json.loads((home / "request.json").read_text(encoding="utf-8"))["history"]
    text = history[0]["result"] if history else ""
    finished = cut is None
    claim = {"one line written": "finished", "Tool execution failed.": "failed", "": "none"}.get(text, "unknown_outcome")
    ended = finished or (mode == "repaired" and cut == signal.SIGINT)
    before = 0 if variant == "cleared" else at_cut
    return {
        "knowledge": {"state": "finished" if finished else "unknown", "can_rule_out_running": ended,
                      "held": ["result"] if finished else []},
        "account": {"present": bool(history), "text": text, "claim": claim,
                    "says_may_still_run": text == CRASHED, "says_may_not_have_started": False,
                    "invites_retry": False, "relayed": ["result"] if claim == "finished" else []},
        "world": {"effects_at_cut": at_cut, "effects_at_resume": at_resume, "effects_final": effects(home),
                  "ran_after_cut": effects(home, "turn") > before},
        "resumed_by": "scripted",
        "evidence": {"request": f"{home.name}/request.json", "knowledge": f"{home.name}/session.jsonl",
                     "ledger": f"{home.name}/ledger.jsonl"},
    }


def demo(args):
    if args.dir.exists() and any(args.dir.iterdir()):
        raise SystemExit("--dir must be new or empty")
    args.dir.mkdir(parents=True, exist_ok=True)
    timings = ["effect_before_cut", "effect_after_cut"]
    plan = [("ctrl-c", "signal_stop", signal.SIGINT, timings), ("sigkill", "crash", signal.SIGKILL, timings),
            ("uncut", "control", None, ["uncut"]), ("cleared", "control", signal.SIGKILL, ["cleared"])]
    campaign = {"schema_version": 1, "min_runs": 1,
                "runner": {"name": f"toy-{args.mode}", "version": "1", "resume_command": "toy_runner.py resume"},
                "cells": [{"id": i, "kind": k, "calls": ["A"], "variants": v} for i, k, _, v in plan]}
    (args.dir / "campaign.json").write_text(json.dumps(campaign, indent=2) + "\n", encoding="utf-8")
    for cell, _, cut, variants in plan:
        for variant in variants:
            name = f"{cell}-{variant}"
            rec = one_run(args.dir.resolve() / name, args.mode, cut, variant)
            append(args.dir / "observations.jsonl", {"run_id": name, "cell": cell, "variant": variant, "call": "A", **rec})
    print(args.dir / "observations.jsonl")


def main():
    if os.name != "posix":
        raise SystemExit("POSIX signals are required")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    for name, func in (("demo", demo), ("turn", turn), ("resume", resume), ("tool", tool)):
        p = sub.add_parser(name)
        p.set_defaults(func=func)
        p.add_argument("--dir", type=Path, required=True)
        if name != "tool":
            p.add_argument("--mode", choices=("naive", "repaired"), required=True)
        if name == "tool":
            p.add_argument("--origin", required=True)
        if name in ("turn", "tool"):
            p.add_argument("--delay", type=float, required=True)
            p.add_argument("--linger", type=float, required=True)
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
