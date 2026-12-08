# Protocol reference

## Record schemas

**corpus.jsonl** — `{"doc_id": str, "title": str, "text": str}`. Ids are unique and never change after freezing. Titles with a parenthetical disambiguator (`Atlas (design system)`) share a normalized primary subject with their siblings; the builder flags that as ambiguous.

**queries.jsonl** — `{"query_id": str, "text": str, "hops": int>=1, "answerable": bool, "gold_chain": [doc_id...], "difficulty": str}`. `gold_chain` is the set of documents a correct answer needs, bridge documents included, ordered from the document the question names. Unanswerable queries use `"answerable": false`, `"gold_chain": []`, and `hops: 0`.

**runs-<system>.jsonl** — one record per query per system:

```json
{"system": "graph", "query_id": "m1", "status": "ok", "abstained": false,
 "retrieved": [{"doc_id": "ledger-service", "score": 1.0, "path": ["ledger-service"], "via": []},
               {"doc_id": "atlas-primary-store", "score": 0.6,
                "path": ["ledger-service", "atlas-primary-store"], "via": ["atlas primary store"]}],
 "latency_ms": 0.09, "llm_calls": 0, "input_tokens": 0, "output_tokens": 0}
```

Rules enforced by the scorer: every `doc_id` exists in the corpus; no repeats inside one list; `status != ok` means an empty list; numeric fields are finite, non-negative, and not booleans; every declared system has a record for every query; no records for undeclared systems or unknown queries. For flat systems `path` is `[doc_id]` and `via` is `[]`.

**graph.json** — `{"content": {...}, "content_sha256": str, "build_stats": {...}}`. `content_sha256` is the SHA-256 of canonical JSON of `content` only, so wall-clock timing never changes the digest. `content.subjects[key]` holds `docs`, `primary`, `df`, `idf`, `bridge_eligible`, `surfaces`; `content.edges` holds `{a, b, subject, type, weight}`; `content.ledger` lists ambiguous primary subjects, hub subjects, and subjects seen under several surface forms.

## Metric definitions

With `G` the gold set and `T` the top `k` retrieved ids:

- **Recall@k** = `|G ∩ T| / |G|`.
- **AllGold@k** = 1 when `G ⊆ T`, else 0. This is the chain-coverage metric and the primary metric: an answer that needs a bridge document cannot be built without it.
- **MRR** = reciprocal rank of the first gold document in the full list.
- **nDCG@k** uses binary relevance and the ideal ordering `min(|G|, k)` relevant items first.
- **Abstention rate** is reported only for unanswerable queries and is not part of the decision unless you add your own gate.
- **Provenance valid rate**: among expanded items (path longer than one document or non-empty `via`), the fraction where `path` ends at the item, `len(via) = len(path) - 1`, and for every step both documents list the named subject. Forged or stale paths lower it.
- **Reachability**: a multi-hop gold chain is reachable when all its documents share one connected component of the bridge-eligible graph. Unreachable chains cannot be won by any traversal; they point at construction.

Intervals are percentile bootstraps over queries (default 2000 resamples, 95%). Paired differences resample the same queries for baseline and candidate.

## Reference retrievers

- `flat_bm25`: BM25 (k1 1.5, b 0.75) over title (twice) plus text, with a small stopword list. It returns only documents with a positive score, so a query with no lexical overlap returns fewer than `k` items.
- `subject_graph`: normalized BM25 scores seed the top `seed_n` (2) documents plus any document whose unambiguous primary subject is named in the query. Expansion follows bridge-eligible edges for `depth` (2) steps with `decay` (0.6) and edge weight scaled by the largest edge weight; each document keeps its best path. Seeds stay ranked above their expansions by construction, so with small `k` raise `seed_n` carefully and ablate it.

Both are rehearsal-grade. Replace them with the retriever you are actually evaluating, keep the run-record shape, and keep the baseline at least as strong as what you would otherwise deploy.

## Ablation menu

Declare each as its own system so it passes the same validation:

1. no alias map (tests normalization value);
2. `--max-subject-doc-fraction` at 0.1, 0.25, and 1.0 (hub cap value and noise);
3. depth 1 versus 2 versus 3;
4. seeds 1 versus 2 versus 4;
5. co-mention edges removed (primary-link only);
6. flat baseline with and without the reranker;
7. optional: an LLM-built graph with its full call ledger.

Report each ablation by hop stratum. An ablation that wins single-hop and loses multi-hop points to a router rather than a replacement.

## Evidence the workflow rests on

- The Ontology-RAG repository at v1.1.0 (commit `337c59243abef0ed6e5bc5a147930df37d42998f`, Apache-2.0) describes a zero-offline-LLM compilation of documents into subjects, mentions, and links, with checksummed artifacts and a dependency-free reproduction script (`reproduce.sh`). Its README reports a three-benchmark macro Recall@5 of 86.48% for the light mode against 68.98% for a flat dense baseline and 73.42% with reranking, and reports 27,586 offline LLM calls for HippoRAG. Those figures are the authors' own, on their readers and splits. The same README reports an ontology-free hybrid+rerank+diversity system ahead of the light mode on MultiHop-RAG Hits@4 (80.71% versus 78.45%), which is why this skill treats the outcome as corpus-dependent.
- Benchmark datasets named there keep their own licenses. This skill ships none of them and none of the upstream code.
- The standalone upstream reference runner builds `Document`, `Chunk`, `Subject`, `SubjectMention`, and link tables with title-primary and capitalized-span subjects plus a coreference-style back-link, over SQLite FTS5 and open-weight encoders. The bundled builder here is a simplified, model-free analogue written for this skill (titles, alias map, known-subject scan, capitalized spans), not a port.

## What the bundled fixture shows

`tests/fixtures/` holds 24 synthetic runbook documents, 17 queries (7 single-hop, 8 multi-hop, 2 unanswerable), and an alias map. Against `campaign.json` there (k 5, `min_queries` 5), flat BM25 reaches AllGold 0.625 on the 8 multi-hop queries and the reference graph 1.0, with 51 of 51 expanded paths valid, all 8 gold chains reachable, and no single-hop regression. The paired lower bound is 0, so the verdict is `inconclusive`. The fixture exists to exercise the harness, including an ambiguous `Atlas` name, a hub (`Platform Team`), and an alias (`LedgerSvc`); it was written to contain bridges the graph can see.
