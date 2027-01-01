---
name: vector-compression-flip-audit
description: >-
  Use when a vector index is about to move to halfvec, int8, binary or truncated (Matryoshka) embeddings, or after a new embedding model or index format, and similar texts must not be confused: "not", amounts, doses, dates, exceptions. Counts the single retrieval decisions that reverse on minimal pairs next to a coarse control, because recall and accuracy can stay flat while many answers change, and returns keep, rescore or reject with the queries at risk. Not for HNSW recall tuning, choosing an embedding model, or LLM weight quantization.
version: "1.0.0"
license: MIT
---

# Vector Compression Flip Audit

Compression is usually approved because recall@10 or an accuracy score barely moves. That score is a balance: decisions that turn wrong are offset by decisions that turn right by luck. For "may be deleted" against "may not be deleted", the balance says nothing about how many answers changed.

This skill counts the changed decisions one by one. The output is a set of test triples, a report with one verdict per format (`keep`, `rescore`, `reject`, or no verdict yet), and the list of queries whose correct answer is lost.

**The rule:** a format passes only if the whole confidence interval of its flip rate is within a limit that was fixed before measuring, for every kind of contrast and for a coarse control.

## When to Use

- Before an index moves to half precision, int8, int4, 1-bit codes or fewer dimensions.
- After a change of embedding model, prompt, chunking or index format on a compressed index.
- When users report that search returns the clause, dose or version that says the opposite, and recall looks fine.

Use something else for these:

- Low recall of an HNSW index on uncompressed vectors: tune the index (`ef_search`, then `m`). Flips are not the question.
- **Related skill:** `qdrant-search-quality` isolates index, filter and model causes in Qdrant.
- **Related skill:** `rag-stage-fault-localization` finds the failing stage of a whole RAG pipeline.
- Memory, latency and recall per format: measure them separately. This audit does not replace them.

If someone only shows you numbers and asks for a decision, go to "Reading existing results".

## Prerequisites

- Python 3.10 or later for the helper. It needs no packages and no network.
- The embedding model in use, with its query and document prompts. Embedding may cost money or send text to a provider: use texts that may leave your system, and ask first.
- For the final verdict, a test copy of the real index. Do not build test indexes on a production database without approval.

## Procedure

1. **Fix the limits with the owner of the risk.** One limit for fine-grained pairs, one for the control, for example 5% and 2%. They depend on what a wrong clause costs. Published flip rates are not limits. Zero flips prove a 5% limit only from 73 independent pairs, and a 2% limit from 189. Real flips need more: plan 300 or more source texts per contrast.
2. **Write the triples** from your own texts: a query, the text that answers it, and a near-copy whose meaning is changed. Cover each contrast that matters to you (negation, amount, exception, date). Add a **control** with the same queries and the same right texts, but a wrong text about another topic. Rules and the second-person check are in [references/pair-authoring.md](references/pair-authoring.md); the format is in [templates/triples.example.jsonl](templates/triples.example.jsonl).
3. **Embed once at full precision.** List the texts, then add a `vector` to each line with the same model, prompt and role as production:

   ```bash
   python3 scripts/flip_audit.py texts --triples triples.jsonl --out texts.jsonl
   ```

4. **Simulate the candidates** before you build anything. This takes seconds and removes most formats:

   ```bash
   python3 scripts/flip_audit.py audit --triples triples.jsonl --vectors vectors.jsonl \
     --calibration calibration.jsonl --setting float16 --setting int8 --setting binary \
     --setting float32@512 --max-fine-flip 0.05 --max-control-flip 0.02 --rescore-with int8
   ```

   `@512` keeps the first 512 dimensions; use it only for models trained for that. int8 and int4 need `--calibration`: vectors of at least 100 other texts per role, better some thousands.
5. **Look at full precision first.** If the report says "near chance at full precision", the encoder cannot tell the pairs apart even without compression. Fix that (reranker, other model, keyword filter) before you discuss formats. A `keep` then only means "not worse than bad".
6. **Measure the surviving formats in the real index** and pass the scores. A simulation never gives an unqualified `keep`. Ready SQL for pgvector and rules for other engines are in [references/engine-scores.md](references/engine-scores.md):

   ```bash
   python3 scripts/flip_audit.py audit --triples triples.jsonl --scores scores.jsonl --lower-is-closer \
     --max-fine-flip 0.05 --max-control-flip 0.02 --require binary-top100-rescored
   ```

   For a compressed index with rescoring, run the real two-stage query. A text that is not on the candidate list gets `null`. Never skip such a pair: rescoring cannot bring back a missing text. Run a full-precision list of the same depth as well, because a short list loses pairs without any compression.
7. **Decide** with the table below and hand over the report: limits, number of pairs and sources, flips in both directions, accuracy, control, missing candidates, what was not tested, and the at-risk queries.
8. **Keep the triples and the `--require` command** and repeat them after each change of model, prompt, chunking or index format. Exit code 0 is a plain `keep`, 1 is `reject` or `rescore`, 2 is invalid input, 3 means the evidence is not sufficient.

## Verdicts

| Verdict | Meaning | Next step |
| --- | --- | --- |
| `keep` | Every contrast and the control are within the limits | Use it, unless a qualifier is listed |
| `rescore` | It fails alone, but the format given in `--rescore-with` passes | Build the two-stage query and measure it as its own setting |
| `reject` | At least one group is above its limit | Use more bits or dimensions, or a deeper list |
| `inconclusive` | The interval crosses a limit | Add source texts, not variants of the same text |
| `incomplete` | No matching control, too few pairs, or scores missing | Supply them. Never report this as a pass |

Qualifiers such as "simulated", "near chance" or "not reviewed by a second person" mean that the verdict is not final.

## Reading existing results

When you get numbers instead of files, work through these points and give a decision for each format:

1. Flip rate = (right to wrong + wrong to right + half of the ties) / **all** pairs. Show it next to the accuracy change, and say that the two directions cancel in the accuracy.
2. Compare the **upper end of the 95% interval** with the limit, also for the group that seems to pass. 6 changes in 300 are 2.0%, but the interval reaches 4.3%: a 3% limit is not proven.
3. Pairs that were skipped because a text was missing go back into the count. Give the best and the worst case.
4. Was the control scored in the same way, with the same queries? Recall and nDCG are not a control for fine distinctions.
5. Was the rescored variant run on the control too?
6. What was accuracy at full precision? Close to 0.5 means the encoder is the first problem.

## Verification

- `python3 -m unittest discover -s tests` runs offline in under a minute.
- Before you trust a report, run the audit with `--setting float32`. It must show 0 flips.
- For plain 1-bit codes the report also shows what an angle model expects. A large gap between the two is a reason to check prompts, roles and bit order. It is not a pass criterion.
- Open five at-risk items and read the texts. If a "wrong" text is in fact also a right answer, repair the triples first.

## Pitfalls

- **Approving on accuracy or recall.** In our own check, 1-bit codes changed 34.6% of 1,000 negation decisions while accuracy went from 0.557 to 0.533. See [references/method.md](references/method.md).
- **One average over all contrasts.** Amounts can be stable while negation fails. The helper judges each contrast separately.
- **Counting only pairs that were returned.** In the same check, top-20 rescoring reversed 6 returned pairs, but 139 pairs were not on the list at all.
- **Many variants of few texts.** Pairs from one source fail together. Set `source` so that the interval is honest.
- **Fitting int8 ranges on the test texts.** The result looks better than production. The helper refuses it.
- **Mixing prompts or roles** between full-precision and compressed vectors. That measures the prompt, not the format.
- **Trusting a simulation of someone else's int8.** Engines scale differently. Only scores from your engine count.

## Limits

This is an original workflow. The flip rate, the matched control and the angle argument follow Imran et al., "Small Vectors, Lost Meaning" ([arXiv 2612.43014v1](https://arxiv.org/abs/2612.43014)), in our own words and code; that is one preprint on English text. Our own check used one small encoder and 1,203 chunks. Product quantization, rotated codes and learned compression are not simulated, but you can audit them through scores. The audit covers pairs you thought of; it does not prove that other distinctions survive.
