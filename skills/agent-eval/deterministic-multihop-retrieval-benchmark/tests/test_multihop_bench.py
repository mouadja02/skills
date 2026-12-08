#!/usr/bin/env python3
"""Offline tests for multihop_bench.py. Synthetic data only; no network, no models."""
from __future__ import annotations

import copy
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "multihop_bench.py"
FIX = ROOT / "tests" / "fixtures"
SPEC = importlib.util.spec_from_file_location("multihop_bench", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
mb = importlib.util.module_from_spec(SPEC)
sys.modules["multihop_bench"] = mb
SPEC.loader.exec_module(mb)


def write_jsonl(path: Path, rows) -> None:
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")


def run_row(system, qid, ids, latency=10.0, status="ok", **extra):
    row = {"system": system, "query_id": qid, "status": status, "abstained": False,
           "retrieved": [{"doc_id": d, "score": 1.0 / (i + 1), "path": [d], "via": []} for i, d in enumerate(ids)],
           "latency_ms": latency, "llm_calls": 0, "input_tokens": 0, "output_tokens": 0}
    row.update(extra)
    return row


class Env:
    """Synthetic corpus/queries/runs with controllable per-stratum hit rates."""

    def __init__(self, tmp: Path, n_multi=40, n_single=40, rates=None, latency=None):
        rates = rates or {"base": (0.25, 0.9), "cand": (0.85, 0.9)}   # (multi, single)
        latency = latency or {}
        self.tmp = tmp
        docs = [{"doc_id": f"f{i}", "title": f"Filler {i}", "text": "filler text"} for i in range(6)]
        queries, self.runs = [], {s: [] for s in rates}
        for i in range(n_multi + n_single):
            multi = i < n_multi
            gold = [f"g{i}a", f"g{i}b"] if multi else [f"g{i}a"]
            for g in gold:
                docs.append({"doc_id": g, "title": f"Gold {g}", "text": "gold text"})
            queries.append({"query_id": f"q{i}", "text": f"question {i}", "hops": 2 if multi else 1,
                            "answerable": True, "gold_chain": gold, "difficulty": "plain"})
            idx = i if multi else i - n_multi
            total = n_multi if multi else n_single
            for s, (rm, rs) in rates.items():
                hit = idx < int((rm if multi else rs) * total)
                ids = (gold + ["f0", "f1"]) if hit else ["f0", "f1", "f2"]
                self.runs[s].append(run_row(s, f"q{i}", ids, latency=latency.get(s, 10.0)))
        write_jsonl(tmp / "corpus.jsonl", docs)
        write_jsonl(tmp / "queries.jsonl", queries)
        self.paths = []
        for s, rows in self.runs.items():
            p = tmp / f"runs-{s}.jsonl"
            write_jsonl(p, rows)
            self.paths.append(str(p))
        self.corpus, self.queries = str(tmp / "corpus.jsonl"), str(tmp / "queries.jsonl")

    def campaign(self, **over):
        c = {
            "schema": mb.CAMPAIGN_SCHEMA, "campaign_id": "test", "k": 3, "seed": 5, "n_boot": 300, "confidence": 0.95,
            "min_queries": 20, "min_gain_pp": 0, "max_single_hop_regression_pp": 5, "max_latency_p95_ratio": 3.0,
            "baseline": "base",
            "systems": {"base": {"complexity_rank": 1}, "cand": {"complexity_rank": 2}},
            "frozen": {"corpus_sha256": mb.sha256_file(self.corpus), "queries_sha256": mb.sha256_file(self.queries)},
        }
        c.update(over)
        return c

    def score(self, campaign=None, paths=None, graph=None):
        return mb.score_campaign(campaign or self.campaign(), self.corpus, self.queries, paths or self.paths, graph)


class GraphTests(unittest.TestCase):
    def setUp(self):
        self.corpus = mb.load_corpus(FIX / "corpus.jsonl")
        self.aliases = json.loads((FIX / "aliases.json").read_text())

    def test_build_is_deterministic_and_zero_llm(self):
        a = mb.build_graph(self.corpus, self.aliases)
        b = mb.build_graph(self.corpus, self.aliases)
        self.assertEqual(a["content_sha256"], b["content_sha256"])
        self.assertEqual(a["build_stats"]["llm_calls"], 0)
        self.assertEqual(a["build_stats"]["network_calls"], 0)

    def test_ambiguity_hub_and_alias_ledger(self):
        g = mb.build_graph(self.corpus, self.aliases)["content"]
        self.assertEqual(g["ledger"]["ambiguous_primary_subjects"], [{"key": "atlas", "docs": ["atlas-deploy", "atlas-ui"]}])
        self.assertIn("platform team", g["ledger"]["hub_subjects"])
        self.assertFalse(g["subjects"]["atlas"]["bridge_eligible"])
        self.assertFalse(g["subjects"]["platform team"]["bridge_eligible"])
        pairs = {(e["a"], e["b"]) for e in g["edges"] if e["subject"] == "ledger service"}
        self.assertIn(("ledger-service", "payments-gateway"), {tuple(sorted(p)) for p in pairs})
        self.assertFalse(any("atlas-deploy" in (e["a"], e["b"]) for e in g["edges"]))

    def test_alias_ablation_removes_the_bridge(self):
        with_alias = mb.build_graph(self.corpus, self.aliases)["content"]["edges"]
        without = mb.build_graph(self.corpus, None)["content"]["edges"]
        def linked(edges):
            return any({e["a"], e["b"]} == {"payments-gateway", "ledger-service"} for e in edges)
        self.assertTrue(linked(with_alias))
        self.assertFalse(linked(without))

    def test_graph_tamper_is_detected(self):
        g = mb.build_graph(self.corpus, self.aliases)
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "g.json"
            p.write_text(json.dumps(g))
            self.assertEqual(mb.load_graph(p)["content_sha256"], g["content_sha256"])
            g2 = copy.deepcopy(g)
            g2["content"]["edges"] = []
            p.write_text(json.dumps(g2))
            with self.assertRaises(mb.InputError):
                mb.load_graph(p)

    def test_retriever_ignores_gold_fields(self):
        g = mb.build_graph(self.corpus, self.aliases)
        bm = mb.Bm25(self.corpus)
        q = "What backs the records kept by Ledger Service?"
        ids = [i["doc_id"] for i in mb.retrieve_graph(bm, g, self.corpus, q, 5)]
        self.assertEqual(ids[0], "ledger-service")
        self.assertIn("atlas-primary-store", ids)
        flat = [i["doc_id"] for i in mb.retrieve_flat(bm, q, 5)]
        self.assertNotIn("atlas-primary-store", flat)

    def test_provenance_paths_resolve(self):
        g = mb.build_graph(self.corpus, self.aliases)
        bm = mb.Bm25(self.corpus)
        items = mb.retrieve_graph(bm, g, self.corpus, "What backs the records kept by Ledger Service?", 8)
        for it in items:
            self.assertTrue(mb.provenance_ok(it, g["content"]), it)
        bad = {"doc_id": "atlas-primary-store", "path": ["ledger-service", "atlas-primary-store"], "via": ["vendor status page"]}
        self.assertFalse(mb.provenance_ok(bad, g["content"]))


class MetricTests(unittest.TestCase):
    def test_exact_values(self):
        m = mb.metrics_for(["a", "b"], ["x", "a", "y", "b"], 3)
        self.assertAlmostEqual(m["recall"], 0.5)
        self.assertEqual(m["all_gold"], 0.0)
        self.assertAlmostEqual(m["mrr"], 0.5)
        self.assertEqual(mb.metrics_for(["a", "b"], ["x", "a", "y", "b"], 4)["all_gold"], 1.0)
        self.assertAlmostEqual(mb.metrics_for(["a"], ["a"], 3)["ndcg"], 1.0)

    def test_boundary_rank_k(self):
        self.assertEqual(mb.metrics_for(["a"], ["x", "y", "a"], 3)["all_gold"], 1.0)
        self.assertEqual(mb.metrics_for(["a"], ["x", "y", "z", "a"], 3)["all_gold"], 0.0)


class ScoreTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_candidate_adopted_when_gain_clears_and_gates_hold(self):
        rep = Env(self.tmp).score()
        self.assertEqual(rep["verdicts"]["cand"]["verdict"], "adopt")
        self.assertEqual(rep["decision"], {"adopt": "cand"})
        self.assertGreater(rep["paired"]["cand"]["multi_hop"]["ci_pp"][0], 0)

    def test_single_hop_regression_fails_a_gate(self):
        env = Env(self.tmp, rates={"base": (0.25, 0.9), "cand": (0.85, 0.5)})
        rep = env.score()
        self.assertEqual(rep["verdicts"]["cand"]["verdict"], "gate_failed")
        self.assertFalse(rep["verdicts"]["cand"]["gates"]["single_hop_no_regression"])
        self.assertEqual(rep["decision"], {"keep_baseline": "base"})

    def test_worse_candidate_keeps_baseline(self):
        rep = Env(self.tmp, rates={"base": (0.8, 0.9), "cand": (0.2, 0.9)}).score()
        self.assertEqual(rep["verdicts"]["cand"]["verdict"], "keep_baseline")

    def test_tie_is_inconclusive(self):
        rep = Env(self.tmp, rates={"base": (0.5, 0.9), "cand": (0.5, 0.9)}).score()
        self.assertEqual(rep["verdicts"]["cand"]["verdict"], "inconclusive")

    def test_small_sample_is_not_decision_grade(self):
        rep = Env(self.tmp, n_multi=6, n_single=6).score()
        self.assertEqual(rep["verdicts"]["cand"]["verdict"], "not_decision_grade")
        self.assertEqual(rep["decision"], {"keep_baseline": "base"})

    def test_latency_gate(self):
        env = Env(self.tmp, latency={"base": 10.0, "cand": 100.0})
        rep = env.score()
        self.assertEqual(rep["verdicts"]["cand"]["verdict"], "gate_failed")
        self.assertFalse(rep["verdicts"]["cand"]["gates"]["latency_p95_ratio"])

    def test_lowest_complexity_qualified_candidate_wins(self):
        env = Env(self.tmp, rates={"base": (0.25, 0.9), "cand": (0.85, 0.9), "cheap": (0.85, 0.9)})
        c = env.campaign(systems={"base": {"complexity_rank": 1}, "cand": {"complexity_rank": 3}, "cheap": {"complexity_rank": 2}})
        self.assertEqual(env.score(c)["decision"], {"adopt": "cheap"})

    def test_zero_llm_claim_checked_against_ledger(self):
        env = Env(self.tmp)
        c = env.campaign()
        c["systems"]["cand"].update({"claims_zero_offline_llm": True, "index_ledger": {"llm_calls": 120, "input_tokens": 9000, "output_tokens": 800}})
        rep = env.score(c)
        self.assertEqual(rep["verdicts"]["cand"]["verdict"], "gate_failed")
        self.assertIn("cand", rep["claim_violations"])
        c["systems"]["cand"]["index_ledger"] = {"llm_calls": 0, "input_tokens": 0, "output_tokens": 0}
        self.assertEqual(env.score(c)["verdicts"]["cand"]["verdict"], "adopt")

    def test_zero_llm_claim_without_ledger_is_invalid(self):
        env = Env(self.tmp)
        c = env.campaign()
        c["systems"]["cand"]["claims_zero_offline_llm"] = True
        with self.assertRaises(mb.InputError):
            env.score(c)

    def test_query_time_llm_claim_checked_against_records(self):
        env = Env(self.tmp)
        rows = env.runs["cand"]
        rows[0]["llm_calls"] = 1
        write_jsonl(self.tmp / "runs-cand.jsonl", rows)
        c = env.campaign()
        c["systems"]["cand"]["claims_zero_query_llm"] = True
        self.assertIn("cand", env.score(c)["claim_violations"])

    def test_digest_mismatch_is_invalid(self):
        env = Env(self.tmp)
        c = env.campaign()
        c["frozen"]["queries_sha256"] = "0" * 64
        with self.assertRaises(mb.InputError):
            env.score(c)

    def test_missing_records_are_invalid_not_dropped(self):
        env = Env(self.tmp)
        write_jsonl(self.tmp / "runs-cand.jsonl", env.runs["cand"][:-1])
        with self.assertRaisesRegex(mb.InputError, "missing records"):
            env.score()

    def test_timeouts_count_against_the_system(self):
        env = Env(self.tmp)
        rows = env.runs["cand"]
        for r in rows[:10]:
            r.update({"status": "timeout", "retrieved": []})
        write_jsonl(self.tmp / "runs-cand.jsonl", rows)
        rep = env.score()
        self.assertEqual(rep["systems"]["cand"]["statuses"]["timeout"], 10)
        self.assertFalse(rep["verdicts"]["cand"]["gates"]["no_failed_queries"])
        self.assertNotEqual(rep["verdicts"]["cand"]["verdict"], "adopt")

    def test_malformed_runs_are_invalid(self):
        cases = {
            "duplicate": lambda rows: rows + [rows[0]],
            "hallucinated doc": lambda rows: [dict(rows[0], retrieved=[{"doc_id": "nope"}])] + rows[1:],
            "repeated doc": lambda rows: [dict(rows[0], retrieved=rows[0]["retrieved"][:1] * 2)] + rows[1:],
            "ok-with-bad-status": lambda rows: [dict(rows[0], status="weird")] + rows[1:],
            "timeout with items": lambda rows: [dict(rows[0], status="timeout")] + rows[1:],
            "bool latency": lambda rows: [dict(rows[0], latency_ms=True)] + rows[1:],
            "negative tokens": lambda rows: [dict(rows[0], input_tokens=-1)] + rows[1:],
            "unknown query": lambda rows: rows + [dict(rows[0], query_id="zzz")],
        }
        for label, mutate in cases.items():
            with self.subTest(label), tempfile.TemporaryDirectory() as d:
                env = Env(Path(d))
                write_jsonl(Path(d) / "runs-cand.jsonl", mutate(copy.deepcopy(env.runs["cand"])))
                with self.assertRaises(mb.InputError):
                    env.score()

    def test_non_finite_json_constants_rejected(self):
        env = Env(self.tmp)
        text = (self.tmp / "runs-cand.jsonl").read_text().replace('"latency_ms": 10.0', '"latency_ms": NaN', 1)
        (self.tmp / "runs-cand.jsonl").write_text(text)
        with self.assertRaisesRegex(mb.InputError, "non-finite"):
            env.score()

    def test_undeclared_and_missing_systems(self):
        env = Env(self.tmp, rates={"base": (0.2, 0.9), "cand": (0.8, 0.9), "extra": (0.8, 0.9)})
        with self.assertRaisesRegex(mb.InputError, "undeclared"):
            env.score()
        env2_dir = self.tmp / "e2"
        env2_dir.mkdir()
        env2 = Env(env2_dir)
        with self.assertRaisesRegex(mb.InputError, "no run records"):
            env2.score(paths=[env2.paths[0]])

    def test_gold_validation(self):
        env = Env(self.tmp)
        qs = mb.load_queries(env.queries)
        corpus = mb.load_corpus(env.corpus)
        bad = copy.deepcopy(qs)
        bad[0]["gold_chain"] = ["not-in-corpus"]
        with self.assertRaises(mb.InputError):
            mb.validate_gold(bad, corpus)
        bad = copy.deepcopy(qs)
        bad[0]["answerable"] = False
        with self.assertRaises(mb.InputError):
            mb.validate_gold(bad, corpus)
        bad = copy.deepcopy(qs)
        bad[0]["gold_chain"] = ["g0a", "g0a"]
        with self.assertRaises(mb.InputError):
            mb.validate_gold(bad, corpus)

    def test_campaign_schema_rejects_bad_values(self):
        env = Env(self.tmp)
        for key, value in (("k", 0), ("n_boot", True), ("confidence", 1.0), ("min_gain_pp", float("nan")), ("baseline", "ghost")):
            with self.subTest(key):
                with self.assertRaises(mb.InputError):
                    env.score(env.campaign(**{key: value}))

    def test_bad_provenance_blocks_adoption(self):
        corpus = mb.load_corpus(FIX / "corpus.jsonl")
        g = mb.build_graph(corpus, json.loads((FIX / "aliases.json").read_text()))
        gp = self.tmp / "graph.json"
        gp.write_text(json.dumps(g))
        docs = list(corpus)
        queries = [{"query_id": f"q{i}", "text": "x", "hops": 2, "answerable": True,
                    "gold_chain": ["ledger-service", "atlas-primary-store"]} for i in range(25)]
        queries += [{"query_id": f"s{i}", "text": "x", "hops": 1, "answerable": True, "gold_chain": ["edge-cache"]} for i in range(25)]
        write_jsonl(self.tmp / "corpus.jsonl", [corpus[d] for d in docs])
        write_jsonl(self.tmp / "queries.jsonl", queries)
        base_rows, cand_rows = [], []
        for q in queries:
            gold = q["gold_chain"]
            base_rows.append(run_row("base", q["query_id"], ["vendor-status-page"]))
            items = [{"doc_id": d, "score": 1.0, "path": [d], "via": []} for d in gold[:1]]
            if len(gold) == 2:
                items.append({"doc_id": gold[1], "score": 0.5, "path": gold, "via": ["vendor status page"]})  # forged bridge
            else:
                items = [{"doc_id": gold[0], "score": 1.0, "path": gold, "via": []}]
            cand_rows.append(dict(run_row("cand", q["query_id"], []), retrieved=items))
        write_jsonl(self.tmp / "runs-base.jsonl", base_rows)
        write_jsonl(self.tmp / "runs-cand.jsonl", cand_rows)
        c = {
            "schema": mb.CAMPAIGN_SCHEMA, "k": 3, "seed": 1, "n_boot": 200, "confidence": 0.95, "min_queries": 20,
            "min_gain_pp": 0, "max_single_hop_regression_pp": 100, "max_latency_p95_ratio": 3.0, "baseline": "base",
            "systems": {"base": {"complexity_rank": 1}, "cand": {"complexity_rank": 2}},
            "frozen": {"corpus_sha256": mb.sha256_file(self.tmp / "corpus.jsonl"), "queries_sha256": mb.sha256_file(self.tmp / "queries.jsonl")},
        }
        rep = mb.score_campaign(c, self.tmp / "corpus.jsonl", self.tmp / "queries.jsonl",
                                [str(self.tmp / "runs-base.jsonl"), str(self.tmp / "runs-cand.jsonl")], gp)
        self.assertEqual(rep["systems"]["cand"]["provenance"]["valid_rate"], 0.0)
        self.assertFalse(rep["verdicts"]["cand"]["gates"]["provenance_valid"])
        self.assertEqual(rep["verdicts"]["cand"]["verdict"], "gate_failed")

    def test_unanswerable_queries_report_abstention_only(self):
        env = Env(self.tmp, n_multi=24, n_single=24)
        qs = mb.load_queries(env.queries)
        qs.append({"query_id": "u1", "text": "unknown", "hops": 0, "answerable": False, "gold_chain": []})
        write_jsonl(self.tmp / "queries.jsonl", qs)
        for s in ("base", "cand"):
            rows = env.runs[s] + [run_row(s, "u1", [], abstained=(s == "cand"))]
            write_jsonl(self.tmp / f"runs-{s}.jsonl", rows)
        rep = env.score()
        self.assertEqual(rep["systems"]["cand"]["strata"]["unanswerable"], {"n": 1, "abstention_rate": 1.0})
        self.assertEqual(rep["systems"]["base"]["strata"]["unanswerable"]["abstention_rate"], 0.0)
        self.assertEqual(rep["systems"]["cand"]["strata"]["answerable"]["n"], 48)

    def test_failed_baseline_queries_are_not_decision_grade(self):
        env = Env(self.tmp)
        env.runs["base"][0].update(status="error", retrieved=[])
        write_jsonl(self.tmp / "runs-base.jsonl", env.runs["base"])
        rep = env.score()
        self.assertEqual(rep["verdicts"]["cand"]["verdict"], "not_decision_grade")
        self.assertIn("baseline has 1 non-ok queries", rep["verdicts"]["cand"]["reasons"][0])
        self.assertEqual(rep["decision"], {"keep_baseline": "base"})

    def test_scoring_is_deterministic(self):
        env = Env(self.tmp)
        a = json.dumps(env.score(), sort_keys=True)
        b = json.dumps(env.score(), sort_keys=True)
        self.assertEqual(a, b)

    def test_markdown_renders_decision_and_examples(self):
        env = Env(self.tmp)
        text = mb.render_markdown(env.score())
        self.assertIn("**Decision:**", text)
        self.assertIn("Paired all-gold difference", text)


class CliTests(unittest.TestCase):
    def run_cli(self, *args):
        return subprocess.run([sys.executable, "-B", str(SCRIPT), *args], capture_output=True, text=True, timeout=60)

    def test_end_to_end_on_fixture(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            corpus, queries, aliases = FIX / "corpus.jsonl", FIX / "queries.jsonl", FIX / "aliases.json"
            self.assertEqual(self.run_cli("build-graph", "--corpus", str(corpus), "--aliases", str(aliases), "--out", str(d / "g.json")).returncode, 0)
            self.assertEqual(self.run_cli("run", "--corpus", str(corpus), "--queries", str(queries), "--system", "flat_bm25", "--name", "flat", "--k", "5", "--out", str(d / "f.jsonl")).returncode, 0)
            self.assertEqual(self.run_cli("run", "--corpus", str(corpus), "--queries", str(queries), "--system", "subject_graph", "--name", "graph", "--graph", str(d / "g.json"), "--k", "5", "--out", str(d / "s.jsonl")).returncode, 0)
            graph = json.loads((d / "g.json").read_text())
            campaign = {
                "schema": mb.CAMPAIGN_SCHEMA, "campaign_id": "fixture", "k": 5, "seed": 3, "n_boot": 300, "confidence": 0.95,
                "min_queries": 5, "min_gain_pp": 0, "max_single_hop_regression_pp": 15, "max_latency_p95_ratio": 50.0,
                "baseline": "flat",
                "systems": {"flat": {"complexity_rank": 1},
                            "graph": {"complexity_rank": 2, "claims_zero_offline_llm": True, "claims_zero_query_llm": True,
                                      "index_ledger": graph["build_stats"]}},
                "frozen": {"corpus_sha256": mb.sha256_file(corpus), "queries_sha256": mb.sha256_file(queries),
                           "graph_sha256": graph["content_sha256"]},
            }
            (d / "campaign.json").write_text(json.dumps(campaign))
            res = self.run_cli("score", "--campaign", str(d / "campaign.json"), "--corpus", str(corpus), "--queries", str(queries),
                               "--runs", str(d / "f.jsonl"), str(d / "s.jsonl"), "--graph", str(d / "g.json"))
            self.assertEqual(res.returncode, 0, res.stderr)
            rep = json.loads(res.stdout)
            self.assertEqual(rep["n_queries"], 17)
            self.assertEqual(rep["systems"]["graph"]["provenance"]["valid_rate"], 1.0)
            self.assertEqual(rep["claim_violations"], {})
            multi = rep["paired"]["graph"]["multi_hop"]
            self.assertEqual(multi["n"], 8)
            self.assertGreaterEqual(multi["mean_pp"], 0)
            self.assertEqual(rep["systems"]["graph"]["strata"]["unanswerable"]["n"], 2)
            # The rescue the fixture was written to show: the datastore behind Ledger Service.
            rescued = [e["query_id"] for e in rep["examples"]["graph"]["rescues"]]
            self.assertIn("m1", rescued)
            # Every multi-hop gold chain in the fixture is connected in the compiled graph.
            self.assertEqual(rep["graph_reachability"]["reachable"], rep["graph_reachability"]["multi_hop_n"])
            self.assertEqual(rep["systems"]["flat"]["multi_hop_misses"]["graph_reaches_but_run_missed"],
                             rep["systems"]["flat"]["multi_hop_misses"]["total"])

    def test_reachability_separates_construction_gaps_from_ranking_gaps(self):
        corpus = mb.load_corpus(FIX / "corpus.jsonl")
        g = mb.build_graph(corpus, None)  # no alias file: Payments Gateway is cut off from Ledger Service
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "g.json").write_text(json.dumps(g))
            queries = [
                {"query_id": f"a{i}", "text": "x", "hops": 2, "answerable": True,
                 "gold_chain": ["payments-gateway", "ledger-service"]} for i in range(3)
            ] + [
                {"query_id": f"b{i}", "text": "x", "hops": 2, "answerable": True,
                 "gold_chain": ["ledger-service", "atlas-primary-store"]} for i in range(3)
            ]
            write_jsonl(d / "queries.jsonl", queries)
            write_jsonl(d / "corpus.jsonl", [corpus[x] for x in corpus])
            write_jsonl(d / "runs-base.jsonl", [run_row("base", q["query_id"], ["vendor-status-page"]) for q in queries])
            write_jsonl(d / "runs-cand.jsonl", [run_row("cand", q["query_id"], ["vendor-status-page"]) for q in queries])
            c = {"schema": mb.CAMPAIGN_SCHEMA, "k": 3, "seed": 1, "n_boot": 100, "confidence": 0.9, "min_queries": 2,
                 "min_gain_pp": 0, "max_single_hop_regression_pp": 5, "max_latency_p95_ratio": 3.0, "baseline": "base",
                 "systems": {"base": {"complexity_rank": 1}, "cand": {"complexity_rank": 2}},
                 "frozen": {"corpus_sha256": mb.sha256_file(d / "corpus.jsonl"), "queries_sha256": mb.sha256_file(d / "queries.jsonl")}}
            rep = mb.score_campaign(c, d / "corpus.jsonl", d / "queries.jsonl",
                                    [str(d / "runs-base.jsonl"), str(d / "runs-cand.jsonl")], d / "g.json")
            self.assertEqual(rep["graph_reachability"]["reachable"], 3)
            self.assertEqual(rep["graph_reachability"]["unreachable_queries"], ["a0", "a1", "a2"])
            self.assertEqual(rep["systems"]["cand"]["multi_hop_misses"],
                             {"total": 6, "graph_cannot_reach": 3, "graph_reaches_but_run_missed": 3})

    def test_shipped_fixture_campaign_matches_documented_result(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            corpus, queries, aliases = FIX / "corpus.jsonl", FIX / "queries.jsonl", FIX / "aliases.json"
            self.assertEqual(self.run_cli("build-graph", "--corpus", str(corpus), "--aliases", str(aliases), "--out", str(d / "g.json")).returncode, 0)
            for system, name, out in (("flat_bm25", "flat", "f.jsonl"), ("subject_graph", "graph", "s.jsonl")):
                args = ["run", "--corpus", str(corpus), "--queries", str(queries), "--system", system, "--name", name, "--k", "5", "--out", str(d / out)]
                if system == "subject_graph":
                    args += ["--graph", str(d / "g.json")]
                self.assertEqual(self.run_cli(*args).returncode, 0)
            res = self.run_cli("score", "--campaign", str(FIX / "campaign.json"), "--corpus", str(corpus), "--queries", str(queries),
                               "--runs", str(d / "f.jsonl"), str(d / "s.jsonl"), "--graph", str(d / "g.json"))
            self.assertEqual(res.returncode, 0, res.stderr)
            rep = json.loads(res.stdout)
            self.assertEqual(rep["systems"]["flat"]["strata"]["multi_hop"]["all_gold"]["mean"], 0.625)
            self.assertEqual(rep["systems"]["graph"]["strata"]["multi_hop"]["all_gold"]["mean"], 1.0)
            self.assertEqual(rep["systems"]["graph"]["provenance"], {"expanded_items": 51, "valid": 51, "valid_rate": 1.0})
            self.assertEqual(rep["paired"]["graph"]["multi_hop"]["ci_pp"][0], 0.0)
            self.assertEqual(rep["verdicts"]["graph"]["verdict"], "inconclusive")
            self.assertEqual(rep["decision"], {"keep_baseline": "flat"})

    def test_invalid_input_exits_2(self):
        with tempfile.TemporaryDirectory() as d:
            res = self.run_cli("score", "--campaign", str(Path(d) / "missing.json"), "--corpus", "x", "--queries", "y", "--runs", "z")
            self.assertEqual(res.returncode, 2)
            self.assertIn("invalid:", res.stderr)

    def test_subject_graph_run_without_graph_exits_2(self):
        with tempfile.TemporaryDirectory() as d:
            res = self.run_cli("run", "--corpus", str(FIX / "corpus.jsonl"), "--queries", str(FIX / "queries.jsonl"),
                               "--system", "subject_graph", "--out", str(Path(d) / "s.jsonl"))
            self.assertEqual(res.returncode, 2, res.stderr)
            self.assertIn("subject_graph needs --graph", res.stderr)

    def test_unwritable_output_exits_2(self):
        with tempfile.TemporaryDirectory() as d:
            res = self.run_cli("build-graph", "--corpus", str(FIX / "corpus.jsonl"), "--out", str(Path(d) / "no" / "dir" / "g.json"))
            self.assertEqual(res.returncode, 2)

    def test_script_has_no_network_or_process_imports(self):
        src = SCRIPT.read_text()
        for banned in ("import socket", "import urllib", "import requests", "import subprocess", "import http", "os.system", "ev" + "al(", "ex" + "ec("):
            self.assertNotIn(banned, src)


if __name__ == "__main__":
    unittest.main()
