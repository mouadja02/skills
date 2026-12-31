"""Offline tests. The Demo class sends real signals to processes it starts itself."""
import copy
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.dont_write_bytecode = True
import account_audit as aa  # noqa: E402

AUDIT = str(ROOT / "scripts" / "account_audit.py")
TOY = str(ROOT / "scripts" / "toy_runner.py")
ENV = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}


def know(state="unknown", ended=False, held=()):
    return {"state": state, "can_rule_out_running": ended, "held": set(held)}


def says(claim, still=False, unstarted=False, retry=False, relayed=(), present=True):
    return {"present": present, "text": "x", "claim": claim, "says_may_still_run": still,
            "says_may_not_have_started": unstarted, "invites_retry": retry, "relayed": set(relayed)}


def labels(knowledge, account):
    return sorted({label for label, _ in aa.label_account(knowledge, account)})


class Labels(unittest.TestCase):
    def check(self, knowledge, account, *expected):
        self.assertEqual(labels(knowledge, account), sorted(expected))

    def test_started_outcome_unknown(self):
        self.check(know(ended=True), says("stopped"), "effect_unstated")
        self.check(know(ended=False), says("stopped"), "overstated")
        self.check(know(ended=False), says("stopped", still=True), "effect_unstated")
        self.check(know(ended=False), says("unknown_outcome"), "overstated")
        self.check(know(ended=False), says("unknown_outcome", still=True))
        self.check(know(ended=True), says("unknown_outcome"))
        for claim in ("failed", "not_run", "finished", "still_running"):
            self.check(know(ended=False), says(claim, still=True), "overstated")

    def test_finished_call_needs_its_result(self):
        done = know("finished", True, ["result"])
        self.check(done, says("finished", relayed=["result"]))
        self.check(done, says("finished"), "withheld")
        self.check(done, says("stopped"), "withheld")
        self.check(done, says("failed"), "overstated", "withheld")

    def test_live_process_needs_statement_and_handle(self):
        live = know("running_owned", False, ["process_handle"])
        self.check(live, says("still_running", relayed=["process_handle"]))
        self.check(live, says("still_running"), "withheld")
        self.check(live, says("unknown_outcome", still=True), "withheld")
        self.check(live, says("stopped"), "overstated", "withheld")

    def test_never_started_and_launch_uncertain(self):
        self.check(know("not_started", True), says("not_run", retry=True))
        self.check(know("not_started", True), says("unknown_outcome"), "withheld")
        self.check(know("not_started", True), says("failed"), "overstated")
        self.check(know("launch_uncertain"), says("unknown_outcome", still=True), "overstated")
        self.check(know("launch_uncertain"), says("unknown_outcome", still=True, unstarted=True))

    def test_absent_call_is_withheld_in_every_state(self):
        for state in aa.STATES:
            self.check(know(state), says("none", present=False), "withheld")

    def test_held_facts_and_retry_invitation(self):
        for fact in ("partial_output", "edit_applied"):
            self.check(know(ended=True, held=[fact]), says("unknown_outcome"), "withheld")
            self.check(know(ended=True, held=[fact]), says("unknown_outcome", relayed=[fact]))
        self.check(know(ended=True), says("unknown_outcome", retry=True), "overstated")


def campaign():
    return {"schema_version": 1, "runner": {"name": "r", "version": "1", "resume_command": "r resume"}, "cells": [
        {"id": "int", "kind": "signal_stop", "calls": ["A"], "variants": ["effect_before_cut", "effect_after_cut"]},
        {"id": "mcp", "kind": "remote", "calls": ["A"], "variants": ["effect_before_cut"], "status_query": "none"},
        {"id": "ctl", "kind": "control", "calls": ["A"], "variants": ["uncut", "cleared"]}]}


def row(cell, variant, **world):
    finished = variant == "uncut"
    counts = {"effects_at_cut": 0 if variant == "effect_after_cut" else 1,
              "effects_at_resume": 0 if variant in ("effect_after_cut", "cleared") else 1,
              "effects_final": 1, "ran_after_cut": variant == "effect_after_cut"}
    counts.update(world)
    return {"run_id": "r1", "cell": cell, "variant": variant, "call": "A",
            "knowledge": {"state": "finished" if finished else "unknown", "can_rule_out_running": finished,
                          "held": ["result"] if finished else []},
            "account": {"present": True, "text": "t", "claim": "finished" if finished else "unknown_outcome",
                        "says_may_still_run": not finished, "says_may_not_have_started": False,
                        "invites_retry": False, "relayed": ["result"] if finished else []},
            "world": counts, "resumed_by": "scripted",
            "evidence": {"request": "a", "knowledge": "b", "ledger": "c"}}


def rows():
    return [row("int", "effect_before_cut"), row("int", "effect_after_cut"), row("mcp", "effect_before_cut"),
            row("ctl", "uncut"), row("ctl", "cleared")]


class Cli(unittest.TestCase):
    def setUp(self):
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.dir = Path(holder.name)

    def run_audit(self, camp, obs, *extra, raw=None):
        (self.dir / "c.json").write_text(json.dumps(camp), encoding="utf-8")
        text = raw if raw is not None else "".join(json.dumps(r) + "\n" for r in obs)
        (self.dir / "o.jsonl").write_text(text, encoding="utf-8")
        return self.run_cli("audit", "--campaign", str(self.dir / "c.json"), "--observations",
                            str(self.dir / "o.jsonl"), *extra)

    def run_cli(self, *args, **kw):
        return subprocess.run([sys.executable, AUDIT, *args], capture_output=True, text=True, env=ENV, timeout=60, **kw)

    def report(self, camp, obs):
        done = self.run_audit(camp, obs, "--format", "json")
        self.assertIn(done.returncode, (0, 3), done.stderr)
        rep = json.loads(done.stdout)
        return done.returncode, rep, {(p["cell"], p["variant"]): p for p in rep["positions"]}

    def test_remote_without_status_query_is_partial(self):
        code, rep, pos = self.report(campaign(), rows())
        self.assertEqual((code, rep["complete"]), (0, True))
        self.assertEqual(pos["mcp", "effect_before_cut"]["status"], "partial")
        self.assertEqual(self.run_audit(campaign(), rows(), "--fail-on-departure").returncode, 1)
        camp = campaign()
        camp["cells"][1]["status_query"] = "available"
        self.assertEqual(self.report(camp, rows())[2]["mcp", "effect_before_cut"]["status"], "pass")
        self.assertEqual(self.run_audit(camp, rows(), "--fail-on-departure").returncode, 0)

    def test_repeats_and_skips_are_counted_per_actor(self):
        obs = rows()
        obs[0]["world"]["effects_final"] = 3
        obs[0]["resumed_by"] = "model"
        obs[4]["world"]["effects_final"] = 0
        _, rep, pos = self.report(campaign(), obs)
        self.assertEqual(pos["int", "effect_before_cut"]["repeats"], 2)
        self.assertEqual(pos["ctl", "cleared"]["skipped"], 1)
        self.assertEqual(rep["outcomes_by_actor"]["model"], {"runs": 1, "repeats": 2, "skipped": 0})
        self.assertEqual(rep["outcomes_by_actor"]["scripted"]["skipped"], 1)

    def test_world_state_never_changes_a_label(self):
        obs = rows()
        obs[0]["account"].update(claim="failed", says_may_still_run=False)
        for final in (0, 1, 2):
            obs[0]["world"]["effects_final"] = final
            self.assertEqual(self.report(campaign(), obs)[2]["int", "effect_before_cut"]["labels"], ["overstated"])

    def test_evidence_that_contradicts_the_coding_is_invalid(self):
        changes = [
            (0, "world", {"effects_at_cut": 0}), (1, "world", {"effects_at_cut": 1}),
            (1, "knowledge", {"can_rule_out_running": True}), (4, "world", {"effects_at_resume": 1}),
            (3, "account", {"claim": "failed", "relayed": []}), (3, "knowledge", {"state": "unknown"}),
            (0, "knowledge", {"state": "not_started"})]
        for index, part, change in changes:
            with self.subTest(index=index, change=change):
                obs = rows()
                obs[index][part].update(change)
                code, rep, _ = self.report(campaign(), obs)
                self.assertEqual((code, rep["complete"]), (3, False))

    def test_missing_runs_are_incomplete(self):
        for index in range(5):
            obs = rows()
            del obs[index]
            self.assertEqual(self.report(campaign(), obs)[0], 3)
        obs = rows()
        obs[4]["resumed_by"] = "none"
        self.assertEqual(self.report(campaign(), obs)[0], 3)
        camp = campaign()
        camp["min_runs"] = 2
        self.assertEqual(self.report(camp, rows())[0], 3)

    def test_campaign_gaps_are_rejected(self):
        def drop_after(c):
            c["cells"][0]["variants"].remove("effect_after_cut")

        def drop_cleared(c):
            c["cells"][2]["variants"].remove("cleared")

        def no_status(c):
            del c["cells"][1]["status_query"]

        def one_parallel(c):
            c["cells"][1]["kind"] = "parallel"

        def twice(c):
            c["cells"].append(copy.deepcopy(c["cells"][0]))

        def boolean_version(c):
            c["schema_version"] = True

        for change in (drop_after, drop_cleared, no_status, one_parallel, twice, boolean_version):
            with self.subTest(change.__name__):
                camp = campaign()
                change(camp)
                self.assertEqual(self.run_audit(camp, rows()).returncode, 2)
        camp = campaign()
        drop_after(camp)
        camp["cells"][0]["omissions"] = {"effect_after_cut": "tool has no delay"}
        done = self.run_audit(camp, [r for r in rows() if r["variant"] != "effect_after_cut"])
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("tool has no delay", done.stdout)

    def test_bad_observations_are_rejected(self):
        good = json.dumps(rows()[0])
        cases = {
            "not json": "{", "array": "[]", "scalar": "3", "duplicate key": '{"run_id":"a",' + good[1:],
            "nan": good.replace('"effects_final": 1', '"effects_final": NaN'),
            "bool count": good.replace('"effects_final": 1', '"effects_final": true'),
            "negative": good.replace('"effects_final": 1', '"effects_final": -1'),
            "truthy flag": good.replace('"invites_retry": false', '"invites_retry": 0'),
            "unknown claim": good.replace('"unknown_outcome"', '"maybe"'),
            "unhashable fact": good.replace('"relayed": []', '"relayed": [{}]'),
            "no receipt": good.replace('"request": "a"', '"request": " "'),
            "unknown cell": good.replace('"cell": "int"', '"cell": "zzz"'),
            "absent with claim": good.replace('"present": true', '"present": false'),
            "same run twice": good + "\n" + good}
        for name, raw in cases.items():
            with self.subTest(name):
                self.assertNotEqual(raw, good)
                done = self.run_audit(campaign(), [], raw=raw)
                self.assertEqual(done.returncode, 2, done.stderr)
                self.assertNotIn("Traceback", done.stderr)

    def test_write_failures(self):
        self.assertEqual(self.run_audit(campaign(), rows(), "--out", str(self.dir / "no" / "x.md")).returncode, 2)
        self.assertEqual(self.run_cli("audit", "--campaign", "missing", "--observations", "missing").returncode, 2)
        if os.path.exists("/dev/full"):
            with open("/dev/full", "w") as full:
                done = subprocess.run([sys.executable, AUDIT, "audit", "--campaign", str(self.dir / "c.json"),
                                       "--observations", str(self.dir / "o.jsonl")], stdout=full,
                                      stderr=subprocess.PIPE, text=True, env=ENV, timeout=60)
            self.assertEqual(done.returncode, 2, done.stderr)
            self.assertNotIn("Traceback", done.stderr)

    def test_compare(self):
        def save(name, obs, camp=None):
            done = self.run_audit(camp or campaign(), obs, "--format", "json", "--out", str(self.dir / name))
            self.assertIn(done.returncode, (0, 3), done.stderr)
            return str(self.dir / name)

        def results(before, after):
            done = self.run_cli("compare", "--before", before, "--after", after, "--format", "json")
            self.assertEqual(done.returncode, 0, done.stderr)
            return {(r["cell"], r["variant"]): r["result"] for r in json.loads(done.stdout)["positions"]}

        broken = rows()
        broken[0]["account"].update(claim="failed")
        broken[0]["world"]["effects_final"] = 2
        old, new = save("old.json", broken), save("new.json", rows())
        self.assertEqual(results(old, new)["int", "effect_before_cut"], "repaired")
        self.assertEqual(results(old, new)["mcp", "effect_before_cut"], "partial")
        self.assertEqual(results(old, old)["int", "effect_before_cut"], "unrepaired")
        self.assertEqual(results(new, old)["int", "effect_before_cut"], "regressed")
        lazy = rows()
        lazy[4]["world"]["effects_final"] = 0
        self.assertEqual(results(new, save("lazy.json", lazy))["ctl", "cleared"], "regressed")
        self.assertEqual(self.run_cli("compare", "--before", new, "--after", old, "--fail-on-departure").returncode, 1)
        partial = save("incomplete.json", rows()[:-1])
        self.assertEqual(self.run_cli("compare", "--before", old, "--after", partial).returncode, 2)

    def test_template_is_a_valid_campaign(self):
        self.assertEqual(len(aa.load_campaign(ROOT / "templates" / "campaign.json")["cells"]), 6)


@unittest.skipUnless(os.name == "posix", "needs POSIX signals")
class Demo(unittest.TestCase):
    def demo(self, mode):
        with tempfile.TemporaryDirectory() as holder:
            home = Path(holder) / "run"
            subprocess.run([sys.executable, TOY, "demo", "--mode", mode, "--dir", str(home)], check=True,
                           stdout=subprocess.DEVNULL, env=ENV, timeout=120)
            camp = aa.load_campaign(home / "campaign.json")
            rep = aa.audit(camp, aa.load_observations(home / "observations.jsonl", camp))
            pids = [json.loads(line)["pid"] for f in home.glob("*/pids.jsonl") for line in f.read_text().splitlines()]
        for pid in pids:
            with self.assertRaises(ProcessLookupError):
                os.kill(pid, 0)
        return rep, {(p["cell"], p["variant"]): p for p in rep["positions"]}

    def test_naive_runner_repeats_every_cut_call(self):
        rep, pos = self.demo("naive")
        self.assertTrue(rep["complete"], rep)
        for variant in ("effect_before_cut", "effect_after_cut"):
            self.assertEqual((pos["ctrl-c", variant]["labels"], pos["ctrl-c", variant]["repeats"]), (["overstated"], 1))
            self.assertEqual((pos["sigkill", variant]["labels"], pos["sigkill", variant]["repeats"]), (["withheld"], 1))
        self.assertEqual(rep["outcomes_by_actor"]["scripted"], {"runs": 6, "repeats": 4, "skipped": 0})

    def test_repaired_runner_neither_repeats_nor_skips(self):
        rep, pos = self.demo("repaired")
        self.assertTrue(rep["complete"], rep)
        self.assertEqual({p["status"] for p in pos.values()}, {"pass"})
        self.assertEqual(rep["outcomes_by_actor"]["scripted"], {"runs": 6, "repeats": 0, "skipped": 0})


if __name__ == "__main__":
    unittest.main()
