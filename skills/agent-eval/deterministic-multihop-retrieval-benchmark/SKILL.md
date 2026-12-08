---
name: deterministic-multihop-retrieval-benchmark
description: >-
  Use when deciding whether a deterministic subject-document graph retriever should replace flat lexical/vector retrieval (or an LLM-built GraphRAG index) for multi-hop questions and you need matched baselines, digest-frozen gold chains, a call-ledger check for zero offline LLM use, bridge-path provenance, and a bootstrap-backed adopt-or-keep-flat decision. Not for ordinary single-hop RAG tuning or architecture advice.
version: "1.0.0"
license: MIT
source: "https://github.com/WillCaptain/Ontology-RAG; https://arxiv.org/abs/2612.05414"
attribution: "Original workflow informed by Ontology-RAG v1.1.0 (Apache-2.0, commit 337c59243abef0ed6e5bc5a147930df37d42998f); its reported numbers are self-reported and used only as framing. No upstream code, prompts, or benchmark data are copied. The bundled graph builder and retrievers are independent, simplified reference implementations."
---

# Deterministic Multi-Hop Retrieval Benchmark

Decide whether a graph that is built without any offline LLM call earns its place over a flat retriever on questions that need a bridge document. The output is a frozen campaign, a digest-bound run ledger, and a scorecard that says **adopt a candidate** or **keep the baseline**, with the reason.

Use `rag-evaluation-matrix` to choose between basic, enhanced, and agentic RAG; `rag-stage-fault-localization` to find where one failed trace broke; `bounded-rag-optimization-experiment` to tune a chosen pipeline under a budget. This skill answers one narrower question: does a deterministic multi-hop structure beat the flat baseline on gold evidence chains, at what cost, and can its paths be audited?

## When to Use

- A corpus has questions whose answer needs two or three linked documents, and flat top-k misses the bridge document.
- Someone proposes subject/entity-document graph retrieval (for example the Ontology-RAG family) or an LLM-built graph index (GraphRAG, LightRAG, HippoRAG style), and you must compare cost and quality before building it.
- A graph retriever is already in production and you need a regression benchmark for alias, hub, and collision changes.

Do **not** activate for single-hop FAQ retrieval, a tiny corpus where flat retrieval already meets the frozen gate, a request for general RAG architecture advice, or answer-quality grading. Do not run paid model calls, external indexing services, or third-party dataset downloads without explicit scope and budget; this workflow's own harness uses none.

## Required Outputs

In a private campaign directory outside the repository:

1. `corpus.jsonl`, `queries.jsonl` — frozen inputs with stable document ids and reviewed gold chains;
2. `campaign.json` — frozen decision, systems, thresholds, seed, and SHA-256 digests (start from [the template](templates/campaign.json));
3. `graph.json` (for graph systems) — compiled by `build-graph` with a content digest and a zero-call ledger;
4. one run file per system, `runs-<system>.jsonl`, including timeouts and errors;
5. `scorecard.json` and `scorecard.md` from `scripts/multihop_bench.py score`;
6. a decision note: adopt or keep baseline, retest triggers, three failure examples per candidate.

## Workflow

### 1. Frame the decision and freeze the inputs

Write the decision as a yes/no question ("replace flat BM25+vector with the subject-document graph for the runbook assistant?"). Build the gold set before touching any candidate:

- corpus rows `{doc_id, title, text}`; ids never change after freezing;
- query rows `{query_id, text, hops, answerable, gold_chain, difficulty}`; `gold_chain` lists every document needed to answer, bridge documents included; unanswerable queries have an empty chain;
- strata that matter: hop count (1, 2, 3+), aliases, hubs, name collisions, noisy documents, unanswerable.

Aim for 50+ multi-hop and 50+ single-hop queries; the scorer treats fewer than `min_queries` in a stratum as not decision-grade. Review each gold chain by hand: a chain that omits the real bridge document rewards the wrong system. Compute digests with `python3 scripts/multihop_bench.py digest corpus.jsonl queries.jsonl` and write them into `campaign.json`. Never edit either file after the first run; a change is a new campaign.

### 2. Declare matched baselines

Every system answers the same queries over the same corpus with the same `k`:

- **baseline**: the simplest credible flat retriever (lexical, vector, or hybrid, with the reranker you would actually ship);
- **candidate(s)**: the deterministic subject-document graph, plus ablations declared as separate systems (no alias file, no hub cap, depth 1, no reranker);
- **optional LLM-built graph**: only with explicit token and API budget, recorded in its `index_ledger`.

Match embedding model, reranker, chunking, top-k, and context budget. A candidate with a bigger reranker or larger `k` is a different experiment. Give each system a `complexity_rank`; ties between qualified candidates resolve to the simplest.

### 3. Build the graph without a model and read its ledger

```bash
python3 scripts/multihop_bench.py build-graph --corpus corpus.jsonl --aliases aliases.json --out graph.json
```

The reference builder takes subjects from titles (primary), a reviewed alias map, known-subject scans, and capitalized spans. It connects documents that share a subject, down-weights co-mentions, excludes hub subjects (document frequency above `max_subject_doc_fraction`), and excludes ambiguous primary names such as `Atlas (tool)` versus `Atlas (design system)`. It makes no model or network call and records `llm_calls: 0` in `build_stats`.

Read `content.ledger` before any scoring: ambiguous primary subjects, hubs, and subjects with several surface forms are the places where normalization will quietly hide or invent edges. Fix them with the alias map, then rebuild; the content digest changes, so refreeze the campaign.

To benchmark a different graph implementation, keep its own builder but emit the same `graph.json` shape, or omit `--graph` at scoring time and lose the provenance and reachability checks. Say which in the decision note.

### 4. Produce run records

For reference systems:

```bash
python3 scripts/multihop_bench.py run --corpus corpus.jsonl --queries queries.jsonl --system flat_bm25 --name flat --k 10 --out runs-flat.jsonl
python3 scripts/multihop_bench.py run --corpus corpus.jsonl --queries queries.jsonl --system subject_graph --graph graph.json --name graph --k 10 --out runs-graph.jsonl
```

The runner reads only `query_id` and `text`; gold chains are never visible to a retriever. For your own systems write the same JSONL: `system`, `query_id`, `status` (`ok`/`timeout`/`error`), `abstained`, `retrieved[]` of `{doc_id, score, path, via}`, `latency_ms`, `llm_calls`, `input_tokens`, `output_tokens`. A timeout or error is a record with an empty `retrieved`, never a missing row. For graph systems `path` is the document sequence from a seed to the item and `via` the subject that links each step.

### 5. Score

```bash
python3 scripts/multihop_bench.py score --campaign campaign.json --corpus corpus.jsonl --queries queries.jsonl \
  --runs runs-flat.jsonl runs-graph.jsonl --graph graph.json --format markdown --output scorecard.md
```

Exit code 2 means the campaign is invalid: digest mismatch, missing or duplicate records, retrieved ids outside the corpus, undeclared systems, non-finite numbers, a zero-LLM claim with no ledger. Repair the data and rerun; never edit a scorecard.

The scorer reports, per system and per stratum: Recall@k, **AllGold@k** (every gold document in the top k; the primary metric), MRR, nDCG, abstention rate for unanswerable queries, p50/p95 latency, total calls and tokens, index ledger, and statuses. For graph runs it also reports **provenance** (every expanded item's `path` and `via` resolves to documents that really share that subject) and **reachability** (whether each multi-hop gold chain is connected in the graph at all). Paired differences against the baseline use the same query resamples; intervals resample queries only.

### 6. Diagnose before deciding

- **Misses the graph cannot reach** (`graph_cannot_reach`): a construction gap such as a missing alias or an over-aggressive hub cap. Fix the graph, not the ranker.
- **Misses the graph reaches** (`graph_reaches_but_run_missed`): a traversal, seed, or ranking problem. Ablate hop depth, seed count, and reranking.
- **Regressions** (baseline AllGold, candidate not): read the three listed examples. Graph expansion that crowds out a correct seed is the usual cause.
- Provenance below 100% means the path report is not trustworthy even when recall looks good.
- A graph that wins on constructed gold chains but loses on queries with explicit multi-clause wording is a routing finding, not a failure; consider a router with a flat fallback.

### 7. Decide with the frozen rule

`adopt` requires, for a candidate: multi-hop sample at least `min_queries`; no timeout or error in the baseline run (a failed baseline query scores zero and would inflate the gain, so the verdict is `not_decision_grade`); lower paired-interval bound on multi-hop AllGold above `min_gain_pp`; single-hop point difference no worse than `-max_single_hop_regression_pp` on an adequate control stratum; query p95 latency within `max_latency_p95_ratio`; no failed candidate queries; claims hold (`claims_zero_offline_llm` and `claims_zero_query_llm` are checked against the ledgers, not accepted from configuration); provenance valid when a graph is supplied. Otherwise the verdict is `gate_failed`, `inconclusive`, `keep_baseline` (interval entirely negative), or `not_decision_grade`. The overall decision is the lowest-complexity adopted candidate, else keep the baseline. Never change thresholds, strata, or the baseline after seeing scores.

### 8. Close the loop

A retrieval win is not an answer-quality win. Before shipping, run the existing reader and a faithfulness check on the same queries (use `rag-evaluation-matrix`). Record index wall time, storage, and update cost: a graph rebuilt on every document change has a different bill than a one-off index. Set retest triggers: corpus growth of 25%, a new entity naming scheme, a reranker or embedding change, or a rising hub list in the ledger.

## Verification Scenarios

### Normal

Task: compare flat BM25 with a subject-document graph for a runbook corpus where the datastore behind a service is only named in the service's own page. Expect frozen digests, a graph ledger, matched runs, per-hop strata, AllGold@k with paired intervals, a provenance rate, and a decision tied to the frozen rule. With the bundled 17-query fixture the honest result is `inconclusive`: 8 multi-hop queries cannot clear a lower-bound gain above 0, even though the graph rescues three of them.

### Difficult

Task: the candidate raises Recall@5 but its AllGold lower bound spans zero, 12% of its expanded paths cite a subject that the two documents do not share, and the ledger lists a hub subject. Expect no adoption, a provenance gate failure, a hub or alias repair loop, and no claim that the graph "works" from recall alone.

### Should Not Activate

Task: "which chunk size should I use?", "explain GraphRAG", or "why did this one trace fail?". Route to RAG architecture, evaluation-matrix, or stage-fault-localization skills.

## Guardrails

- Synthetic or properly licensed data only. Public multi-hop benchmarks (MuSiQue, 2WikiMultiHopQA, HotpotQA, MultiHop-RAG) each carry their own license and terms; check them before copying text into a shared corpus, and do not redistribute them from this skill.
- Published leaderboard figures are self-reported by their authors and use their own readers and splits. Use them to choose hypotheses, never as your result. The Ontology-RAG README itself shows an ontology-free hybrid+rerank+diversity system ahead of its graph mode on MultiHop-RAG Hits@4, so expect corpus-dependent outcomes.
- The bundled retrievers are simple rehearsal baselines. A perfect score on the bundled fixture proves the harness works, not that a graph method generalizes; the fixture was written to contain bridges the graph can see.
- Intervals cover query sampling only. Re-run with another seed and with a fresh query sample before a close call.
- Never put credentials, private documents, or customer text in a corpus or a run record. Keep campaign directories private.
- No offline LLM call does not mean no cost: report indexing wall time, storage, and rebuild frequency.

See [the protocol reference](references/protocol.md) for record schemas, metric definitions, the ablation menu, and source notes.
