#!/usr/bin/env python3
"""Offline tests for skill_ablation.py. Synthetic data only; no network, no models."""
from __future__ import annotations

import contextlib
import copy
import importlib.util
import io
import itertools
import json
import os
import stat
import sys
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "skill_ablation.py"
FIX = ROOT / "tests" / "fixtures"
SPEC = importlib.util.spec_from_file_location("skill_ablation", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
sa = importlib.util.module_from_spec(SPEC)
sys.modules["skill_ablation"] = sa
SPEC.loader.exec_module(sa)

SKILL = (FIX / "sample_skill.md").read_text(encoding="utf-8")
CAMPAIGN = json.loads((ROOT / "templates" / "campaign.json").read_text(encoding="utf-8"))
PROCEDURE_DELAY = 4


def run_cli(*argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = sa.main(list(argv))
    return code, out.getvalue(), err.getvalue()


def make_runs(campaign: dict, overrides: dict | None = None) -> list[dict]:
    """Deterministic synthetic logs: removing procedure delays the first edit on every task."""
    rows = []
    for i, task in enumerate(campaign["tasks"]):
        for cond in (c["id"] for c in campaign["conditions"]):
            for trial in range(1, campaign["trials"] + 1):
                first = 3 + (i % 3) + (trial % 2)
                if cond == "minus_procedure":
                    first += PROCEDURE_DELAY
                elif cond == "minus_recovery_advice" and i % 2 == 0:
                    first += 1
                elif cond == "minus_validation":
                    first += 3 if i % 4 == 0 else (-3 if i % 4 == 1 else 0)
                elif cond == "no_skill":
                    first += 6
                first = max(1, min(first, campaign["step_budget"] - 6))
                passed = not (cond == "no_skill" and i % 3 == 0 and trial % 2 == 0)
                row = {"task": task, "condition": cond, "trial": trial, "passed": passed,
                       "steps": first + 5, "first_target_edit_step": first, "stuck": False,
                       "dead_end_calls": 0, "tools": ["Read", "Edit", "Bash"]}
                if not passed:
                    row["failure_class"] = "never_edited"
                    row["first_target_edit_step"] = None
                rows.append(row)
    for key, patch in (overrides or {}).items():
        for row in rows:
            if key(row):
                row.update(patch)
    return rows


def jsonl(rows: list[dict]) -> str:
    return "".join(json.dumps(r) + "\n" for r in rows)


def analyse(campaign: dict, rows: list[dict]) -> dict:
    camp = sa.validate_campaign(copy.deepcopy(campaign))
    return sa.analyse(camp, sa.validate_runs(jsonl(rows), camp))


class StructureTests(unittest.TestCase):
    def test_sections_and_round_trip(self):
        parsed = sa.parse_skill(SKILL)
        self.assertEqual([s["id"] for s in parsed["sections"]],
                         ["procedure", "examples", "validation", "recovery_advice"])
        rebuilt = parsed["frontmatter"] + parsed["preamble"] + "".join(s["text"] for s in parsed["sections"])
        self.assertEqual(rebuilt, SKILL)

    def test_headings_inside_fences_are_not_sections(self):
        text = SKILL.replace("Keep the change to that one function.",
                             "Keep the change to that one function.\n\n```md\n## Not a section\n```")
        ids = [s["id"] for s in sa.parse_skill(text)["sections"]]
        self.assertNotIn("not_a_section", ids)
        self.assertEqual(len(ids), 4)

    def test_fail_closed_structures(self):
        bad = {
            "no frontmatter": SKILL.split("---\n", 2)[2],
            "single section": SKILL.split("## Examples")[0],
            "duplicate": SKILL.replace("## Examples", "## Procedure"),
            "empty section": SKILL.replace("## Examples\n", "## Examples\n\n## Extra\n\n").replace(
                "Before: `build_tree([])` raises `IndexError` in `src/parser.py`.\nAfter: `build_tree([])` returns `Tree(children=[])`.\n", ""),
            "level one inside": SKILL.replace("## Validation", "# Stray\n\n## Validation"),
            "open fence": SKILL + "\n```bash\nls\n",
        }
        for label, text in bad.items():
            with self.subTest(label), self.assertRaises(sa.AblationError):
                sa.parse_skill(text)

    def test_crlf_and_invalid_utf8_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            crlf = Path(tmp) / "crlf.md"
            crlf.write_bytes(SKILL.replace("\n", "\r\n").encode())
            code, _, err = run_cli("variants", "--skill", str(crlf), "--out-dir", str(Path(tmp) / "o"))
            self.assertEqual(code, 2)
            self.assertIn("carriage", err)
            bad = Path(tmp) / "bad.md"
            bad.write_bytes(b"---\nname: x\n---\n\xff\xfe\n")
            code, _, err = run_cli("variants", "--skill", str(bad), "--out-dir", str(Path(tmp) / "o2"))
            self.assertEqual(code, 2)
            self.assertIn("UTF-8", err)


class VariantTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.skill = self.dir / "SKILL.md"
        self.skill.write_text(SKILL, encoding="utf-8")
        self.out = self.dir / "variants"

    def tearDown(self):
        self.tmp.cleanup()

    def generate(self, *extra: str):
        return run_cli("variants", "--skill", str(self.skill), "--out-dir", str(self.out), *extra)

    def test_variant_set_and_exactly_one_section_differs(self):
        code, out, _ = self.generate("--single", "--placebo", "--location", "src/parser.py")
        self.assertEqual(code, 0)
        ids = json.loads(out)["variants"]
        self.assertEqual(ids[0], "full")
        self.assertEqual(ids[-1], "no_skill")
        for sec in ("procedure", "examples", "validation", "recovery_advice"):
            for prefix in ("minus_", "only_", "placebo_"):
                self.assertIn(prefix + sec, ids)
        self.assertIn("location_only", ids)
        self.assertFalse((self.out / "no_skill").exists())
        code, out, _ = run_cli("verify-variants", "--skill", str(self.skill), "--dir", str(self.out))
        self.assertEqual(code, 0, out)
        self.assertEqual(json.loads(out)["problems"], [])
        full = sa.section_hashes((self.out / "full" / "SKILL.md").read_text())
        for sec in full:
            variant = (self.out / f"minus_{sec}" / "SKILL.md").read_text()
            present = {s["id"]: s["sha256"] for s in sa.parse_skill_loose(variant)}
            differing = [k for k in full if present.get(k) != full[k]]
            self.assertEqual(differing, [sec])

    def test_placebo_matches_word_count_and_changes_nothing_else(self):
        self.generate("--placebo")
        parsed = sa.parse_skill(SKILL)
        for sec in parsed["sections"]:
            text = (self.out / f"placebo_{sec['id']}" / "SKILL.md").read_text()
            got = {s["id"]: s for s in sa.parse_skill_loose(text)}
            self.assertEqual(got[sec["id"]]["words"], sec["words"])
            self.assertNotEqual(got[sec["id"]]["sha256"], sec["sha256"])
            self.assertEqual(got[sec["id"]]["heading"], sec["heading"])
            for other in parsed["sections"]:
                if other["id"] != sec["id"]:
                    self.assertEqual(got[other["id"]]["sha256"], other["sha256"])

    def test_verify_detects_tamper_drift_and_stray_no_skill_dir(self):
        self.generate()
        victim = self.out / "minus_examples" / "SKILL.md"
        victim.write_text(victim.read_text() + "\nExtra instruction.\n")
        code, out, _ = run_cli("verify-variants", "--skill", str(self.skill), "--dir", str(self.out))
        self.assertEqual(code, 3)
        self.assertTrue(any("minus_examples" in p for p in json.loads(out)["problems"]))
        self.generate("--force")
        self.skill.write_text(SKILL.replace("one function", "one function only"), encoding="utf-8")
        code, out, _ = run_cli("verify-variants", "--skill", str(self.skill), "--dir", str(self.out))
        self.assertEqual(code, 3)
        self.assertTrue(any("canonical skill changed" in p for p in json.loads(out)["problems"]))
        self.skill.write_text(SKILL, encoding="utf-8")
        (self.out / "no_skill").mkdir()
        code, out, _ = run_cli("verify-variants", "--skill", str(self.skill), "--dir", str(self.out))
        self.assertEqual(code, 3)

    def test_refuses_to_overwrite_without_force_and_files_are_private(self):
        self.assertEqual(self.generate()[0], 0)
        code, _, err = self.generate()
        self.assertEqual(code, 2)
        self.assertIn("--force", err)
        mode = stat.S_IMODE(os.stat(self.out / "manifest.json").st_mode)
        self.assertEqual(mode, 0o600)

    def test_location_confound_is_reported(self):
        only_procedure = SKILL.replace("Fix the defect in `src/parser.py` where", "Fix the defect where") \
            .replace(" The change belongs in `src/parser.py`.", "") \
            .replace("check whether `src/parser.py` is the file", "check whether the named file is the file") \
            .replace("raises `IndexError` in `src/parser.py`.", "raises `IndexError`.")
        self.assertEqual(only_procedure.count("src/parser.py"), 1)
        self.skill.write_text(only_procedure, encoding="utf-8")
        code, out, err = self.generate("--location", "src/parser.py", "--fail-on-confound")
        self.assertEqual(code, 3)
        confounds = json.loads(out)["location_confounds"]
        self.assertEqual([c["section"] for c in confounds], ["procedure"])
        self.assertIn("confound", err)
        self.skill.write_text(SKILL, encoding="utf-8")
        code, out, _ = self.generate("--location", "src/parser.py", "--fail-on-confound", "--force")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["location_confounds"], [])

    def test_two_location_flags_rejected(self):
        code, _, err = self.generate("--location", "a.py", "--location", "b.py")
        self.assertEqual(code, 2)
        self.assertIn("at most once", err)


class CommandTests(unittest.TestCase):
    def test_extraction_handles_compound_continuation_heredoc_and_prompts(self):
        text = ("---\nname: x\n---\n\n## Procedure\n\n```bash\n# comment\nFOO=1 python3 a.py && ls -la | grep x\n"
                "make \\\n  build\ncat <<'EOF'\nnot-a-command arg\nEOF\nif true; then run-thing; fi\n```\n\n"
                "## Other\n\n```console\n$ echo hi\noutput line\n```\n\n```text\nnot shell\n```\n")
        cmds = sa.extract_commands(text)
        exes = [c["executable"] for c in cmds]
        self.assertEqual(exes, ["python3", "ls", "grep", "make", "cat", "true", "run-thing", "echo"])
        self.assertEqual({c["section"] for c in cmds}, {"procedure", "other"})
        self.assertNotIn("not-a-command", exes)
        make = next(c for c in cmds if c["executable"] == "make")
        self.assertEqual(make["command"], "make   build".replace("   ", " ").replace("make build", "make build"))
        self.assertEqual(next(c for c in cmds if c["executable"] == "python3")["line"], 9)

    def test_which_flags_unresolved_and_missing_script_arguments(self):
        with tempfile.TemporaryDirectory() as tmp:
            skill = Path(tmp) / "SKILL.md"
            skill.write_text("---\nname: x\n---\n\n## A\n\n```bash\npython3 scripts/present.py\n"
                             "python3 scripts/absent.py\nno-such-binary-xyz --flag\ncd /tmp\n$TOOL run\n```\n\n"
                             "## B\n\nplain\n", encoding="utf-8")
            (Path(tmp) / "scripts").mkdir()
            (Path(tmp) / "scripts" / "present.py").write_text("print(1)\n")
            code, out, _ = run_cli("commands", "--skill", str(skill), "--which", "--root", tmp)
            self.assertEqual(code, 3)
            report = json.loads(out)
            status = {c["command"]: c["check"]["status"] for c in report["commands"]}
            self.assertEqual(status["python3 scripts/present.py"], "resolved")
            self.assertEqual(status["python3 scripts/absent.py"], "unresolved")
            self.assertEqual(status["no-such-binary-xyz --flag"], "unresolved")
            self.assertEqual(status["cd /tmp"], "builtin")
            self.assertEqual(status["$TOOL run"], "unverifiable")
            self.assertEqual(report["problems"], 2)
            code, out, _ = run_cli("commands", "--skill", str(skill))
            self.assertEqual(code, 0)
            self.assertFalse(json.loads(out)["checked"])

    def test_unterminated_fence_and_unparseable_quote(self):
        with self.assertRaises(sa.AblationError):
            sa.extract_commands("---\nname: x\n---\n\n## A\n\n```bash\nls\n")
        cmds = sa.extract_commands("---\nname: x\n---\n\n## A\n\n```bash\necho 'oops\n```\n")
        self.assertEqual(cmds[0]["executable"], None)
        self.assertTrue(cmds[0]["parse_error"])


class StatisticsTests(unittest.TestCase):
    def test_sign_flip_matches_independent_enumeration(self):
        diffs = [Fraction(1, 6), Fraction(-1, 3), Fraction(1, 2), Fraction(0), Fraction(1, 6),
                 Fraction(5, 6), Fraction(-1, 6), Fraction(1, 3)]
        nonzero = [float(d) for d in diffs if d != 0]
        observed = abs(sum(nonzero))
        hits = sum(1 for signs in itertools.product((1, -1), repeat=len(nonzero))
                   if abs(sum(s * v for s, v in zip(signs, nonzero))) >= observed - 1e-12)
        p, method, n = sa.sign_flip_p(diffs, seed=1)
        self.assertEqual(method, "exact")
        self.assertEqual(n, 7)
        self.assertAlmostEqual(p, hits / 2 ** 7, places=12)

    def test_all_same_sign_and_all_zero(self):
        p, _, n = sa.sign_flip_p([Fraction(1, 10)] * 12, seed=1)
        self.assertEqual((p, n), (2 / 4096, 12))
        self.assertEqual(sa.sign_flip_p([Fraction(0)] * 5, seed=1), (1.0, "exact", 0))

    def test_monte_carlo_above_exact_limit_is_seeded(self):
        diffs = [Fraction(1, 10)] * 20
        first = sa.sign_flip_p(diffs, seed=3)
        self.assertEqual(first[1], "monte_carlo")
        self.assertLess(first[0], 0.001)
        self.assertEqual(first, sa.sign_flip_p(diffs, seed=3))

    def test_bootstrap_resamples_tasks_not_runs(self):
        lo, hi = sa.bootstrap_ci([Fraction(0), Fraction(1, 5)], resamples=2000, seed=11)
        self.assertEqual((lo, hi), (0.0, 0.2))
        lo, hi = sa.bootstrap_ci([Fraction(1, 10)] * 12, resamples=500, seed=11)
        self.assertAlmostEqual(lo, 0.1)
        self.assertAlmostEqual(hi, 0.1)

    def test_holm_and_min_attainable_p(self):
        adj = sa.holm({"a": 0.01, "b": 0.04, "c": 0.03})
        self.assertAlmostEqual(adj["a"], 0.03)
        self.assertAlmostEqual(adj["c"], 0.06)
        self.assertAlmostEqual(adj["b"], 0.06)
        self.assertEqual(sa.min_attainable_p(5), 0.0625)
        self.assertEqual(sa.min_attainable_p(1), 1.0)
        self.assertEqual(sa.min_attainable_p(12), 2 / 4096)


class AnalysisTests(unittest.TestCase):
    def test_procedure_ranks_first_and_decisions(self):
        rep = analyse(CAMPAIGN, make_runs(CAMPAIGN))
        self.assertTrue(rep["rankable"], rep["blockers"])
        self.assertEqual(rep["ranking"][0]["condition"], "minus_procedure")
        row = rep["comparisons"]["first_edit_share"]["minus_procedure"]
        self.assertAlmostEqual(row["mean_difference"], PROCEDURE_DELAY / 30, places=9)
        self.assertEqual(row["p"], 2 / 4096)
        self.assertEqual(row["later_same_earlier"], [12, 0, 0])
        self.assertLess(row["p_holm"], 0.05)
        self.assertEqual(rep["decisions"]["minus_procedure"]["decision"], "keep")
        self.assertEqual(rep["decisions"]["minus_examples"]["decision"], "trim_candidate")
        self.assertEqual(rep["decisions"]["minus_validation"]["decision"], "inconclusive")
        self.assertEqual(rep["design"]["primary_metrics"], ["first_edit_share"])
        self.assertTrue(any(w.startswith("pass_rate_uninformative") for w in rep["warnings"]))
        self.assertIn("not 'no effect'", rep["power_statement"])
        self.assertIn("37 instances", rep["power_statement"])

    def test_normalised_gain_and_never_edited_rate(self):
        rep = analyse(CAMPAIGN, make_runs(CAMPAIGN))
        no_skill_pass = rep["conditions"]["no_skill"]["pass"]
        self.assertLess(no_skill_pass, 1)
        self.assertAlmostEqual(rep["normalised_gain_vs_no_skill"]["full"], (1 - no_skill_pass) / (1 - no_skill_pass))
        self.assertGreater(rep["conditions"]["no_skill"]["never_edited_rate"], 0)
        self.assertEqual(rep["conditions"]["no_skill"]["failure_classes"]["never_edited"],
                         sum(1 for r in make_runs(CAMPAIGN) if r["condition"] == "no_skill" and not r["passed"]))
        flat = make_runs(CAMPAIGN, {lambda r: r["condition"] == "no_skill": {"passed": True, "failure_class": None}})
        for row in flat:
            if row["condition"] == "no_skill" and row["first_target_edit_step"] is None:
                row["first_target_edit_step"] = 5
        self.assertIsNone(analyse(CAMPAIGN, flat)["normalised_gain_vs_no_skill"]["full"])

    def test_underpowered_design_refuses_to_rank(self):
        camp = copy.deepcopy(CAMPAIGN)
        camp["tasks"] = camp["tasks"][:5]
        camp["min_tasks"] = 5
        rep = analyse(camp, make_runs(camp))
        self.assertFalse(rep["rankable"])
        self.assertIsNone(rep["ranking"])
        self.assertTrue(any(b.startswith("underpowered_for_ranking") for b in rep["blockers"]))
        self.assertEqual({d["decision"] for d in rep["decisions"].values()}, {"not_rankable"})
        self.assertEqual(rep["power"]["smallest_attainable_p"], 0.0625)

    def test_small_task_set_and_few_trials_are_blockers(self):
        camp = copy.deepcopy(CAMPAIGN)
        camp["tasks"] = camp["tasks"][:8]
        camp["trials"] = 3
        rep = analyse(camp, make_runs(camp))
        blockers = " ".join(rep["blockers"])
        self.assertIn("tasks_below_minimum: 8 < 12", blockers)
        self.assertIn("trials_below_minimum: 3 < 6", blockers)
        self.assertFalse(rep["rankable"])

    def test_ceiling_everywhere_cannot_rank(self):
        rows = make_runs(CAMPAIGN)
        for r in rows:
            r.update(passed=True, first_target_edit_step=4, steps=9)
            r.pop("failure_class", None)
        rep = analyse(CAMPAIGN, rows)
        self.assertFalse(rep["rankable"])
        self.assertTrue(any("underpowered_for_ranking" in b for b in rep["blockers"]))

    def test_dead_end_environment_is_a_blocker(self):
        rows = make_runs(CAMPAIGN, {lambda r: r["condition"] == "full": {"dead_end_calls": 2}})
        rep = analyse(CAMPAIGN, rows)
        self.assertTrue(any(b.startswith("environment_suspect") for b in rep["blockers"]))
        self.assertFalse(rep["rankable"])

    def test_allowlist_and_budget_warnings(self):
        rows = make_runs(CAMPAIGN, {lambda r: r["task"] == "t01" and r["trial"] == 1 and r["condition"] == "full":
                                    {"tools": ["Read", "Connector"]}})
        for r in rows:
            if r["task"] == "t02" and r["condition"] == "minus_examples" and r["trial"] == 1:
                r.update(first_target_edit_step=30, steps=30)
        rep = analyse(CAMPAIGN, rows)
        text = " ".join(rep["warnings"])
        self.assertIn("allowlist_violations: 1", text)
        self.assertIn("step_budget_binding", text)
        self.assertEqual(rep["design"]["allowlist_violations"], 1)

    def test_tokens_metric_only_when_every_run_reports_it(self):
        rows = make_runs(CAMPAIGN)
        self.assertNotIn("tokens", analyse(CAMPAIGN, rows)["comparisons"])
        for r in rows:
            r["tokens"] = 1000 + 10 * r["steps"]
        self.assertIn("tokens", analyse(CAMPAIGN, rows)["comparisons"])
        rows[0]["tokens"] = None
        self.assertNotIn("tokens", analyse(CAMPAIGN, rows)["comparisons"])

    def test_harm_direction_flags_removals_that_help(self):
        rows = make_runs(CAMPAIGN)
        for r in rows:
            if r["condition"] == "minus_examples":
                r["first_target_edit_step"] = max(1, r["first_target_edit_step"] - 2)
        rep = analyse(CAMPAIGN, rows)
        self.assertEqual(rep["decisions"]["minus_examples"]["decision"], "rewrite_or_remove_candidate")

    def test_markdown_report_lists_blockers_and_decisions(self):
        rep = analyse(CAMPAIGN, make_runs(CAMPAIGN))
        md = sa.render_markdown(rep)
        self.assertIn("`minus_procedure`: **keep**", md)
        self.assertIn("## Power statement", md)
        camp = copy.deepcopy(CAMPAIGN)
        camp["tasks"] = camp["tasks"][:5]
        camp["min_tasks"] = 5
        md = sa.render_markdown(analyse(camp, make_runs(camp)))
        self.assertIn("## Blockers (no ranking is given)", md)
        self.assertNotIn("## Ranking", md)


class CliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.campaign = self.dir / "campaign.json"
        self.campaign.write_text(json.dumps(CAMPAIGN), encoding="utf-8")
        self.runs = self.dir / "runs.jsonl"

    def tearDown(self):
        self.tmp.cleanup()

    def analyze(self, rows_text: str, *extra: str):
        self.runs.write_text(rows_text, encoding="utf-8")
        return run_cli("analyze", "--campaign", str(self.campaign), "--runs", str(self.runs), *extra)

    def test_json_output_and_private_report_file(self):
        code, out, _ = self.analyze(jsonl(make_runs(CAMPAIGN)), "--format", "json")
        self.assertEqual(code, 0)
        self.assertTrue(json.loads(out)["rankable"])
        report = self.dir / "sub" / "report.md"
        code, out, _ = self.analyze(jsonl(make_runs(CAMPAIGN)), "--out", str(report))
        self.assertEqual(code, 0)
        self.assertEqual(out, "")
        self.assertEqual(stat.S_IMODE(os.stat(report).st_mode), 0o600)
        self.assertIn("minus_procedure", report.read_text())

    def test_require_rankable_exit_code(self):
        camp = copy.deepcopy(CAMPAIGN)
        camp["tasks"] = camp["tasks"][:5]
        camp["min_tasks"] = 5
        self.campaign.write_text(json.dumps(camp), encoding="utf-8")
        text = jsonl(make_runs(camp))
        self.assertEqual(self.analyze(text)[0], 0)
        code, _, err = self.analyze(text, "--require-rankable")
        self.assertEqual(code, 3)
        self.assertIn("not rankable", err)

    def test_missing_trial_is_incomplete_not_analysed(self):
        rows = make_runs(CAMPAIGN)
        dropped = rows.pop(10)
        code, out, err = self.analyze(jsonl(rows))
        self.assertEqual(code, 3)
        self.assertEqual(out, "")
        self.assertIn(f"{dropped['task']}/{dropped['condition']}: 5/6", err)

    def test_malformed_logs_exit_2(self):
        good = make_runs(CAMPAIGN)
        cases = {
            "unknown condition": lambda r: r.update(condition="minus_bogus"),
            "unknown task": lambda r: r.update(task="zzz"),
            "int for bool": lambda r: r.update(passed=1),
            "edit after end": lambda r: r.update(first_target_edit_step=r["steps"] + 1),
            "steps over budget": lambda r: r.update(steps=31),
            "negative dead ends": lambda r: r.update(dead_end_calls=-1),
            "unknown key": lambda r: r.update(extra=1),
            "bad failure class": lambda r: r.update(passed=False, failure_class="oops"),
            "failure class on pass": lambda r: r.update(passed=True, failure_class="never_edited"),
            "trial out of range": lambda r: r.update(trial=7),
            "bool steps": lambda r: r.update(steps=True),
        }
        for label, mutate in cases.items():
            rows = copy.deepcopy(good)
            mutate(rows[1])
            with self.subTest(label):
                code, _, err = self.analyze(jsonl(rows))
                self.assertEqual(code, 2, err)

    def test_duplicate_run_nan_and_duplicate_keys_exit_2(self):
        rows = make_runs(CAMPAIGN)
        self.assertEqual(self.analyze(jsonl(rows + [rows[0]]))[0], 2)
        nan_line = json.dumps(rows[0]).replace('"steps": 9', '"steps": NaN')
        self.assertNotEqual(nan_line, json.dumps(rows[0]))
        self.assertEqual(self.analyze(nan_line + "\n")[0], 2)
        dup = '{"task": "t01", "task": "t02"}\n'
        code, _, err = self.analyze(dup)
        self.assertEqual(code, 2)
        self.assertIn("duplicate JSON key", err)
        self.assertEqual(self.analyze("not json\n")[0], 2)
        self.assertEqual(self.analyze("[1, 2]\n")[0], 2)

    def test_campaign_validation(self):
        bad = {
            "unknown key": {"bogus": 1},
            "baseline not full": {"baseline_condition": "no_skill"},
            "duplicate task": {"tasks": ["a", "a"]},
            "bool trials": {"trials": True},
            "alpha out of range": {"alpha": 1.5},
            "margin missing for primary": {"margins": {"pass": 0.05}},
            "bad kind": {"conditions": [{"id": "full", "kind": "weird"}]},
        }
        for label, patch in bad.items():
            camp = {**copy.deepcopy(CAMPAIGN), **patch}
            self.campaign.write_text(json.dumps(camp), encoding="utf-8")
            with self.subTest(label):
                code, _, _ = self.analyze(jsonl(make_runs(CAMPAIGN)))
                self.assertEqual(code, 2)

    def test_unwritable_output_and_missing_inputs_exit_2(self):
        blocker = self.dir / "file"
        blocker.write_text("x")
        code, _, err = self.analyze(jsonl(make_runs(CAMPAIGN)), "--out", str(blocker / "r.md"))
        self.assertEqual(code, 2)
        self.assertIn("I/O failure", err)
        code, _, err = run_cli("analyze", "--campaign", str(self.dir / "nope.json"), "--runs", str(self.runs))
        self.assertEqual(code, 2)

    def test_template_campaign_is_valid(self):
        camp = sa.validate_campaign(copy.deepcopy(CAMPAIGN))
        self.assertEqual(camp["baseline_condition"], "full")
        self.assertEqual(len(camp["tasks"]), 12)


if __name__ == "__main__":
    unittest.main(verbosity=2)
