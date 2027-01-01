# Method

## Decision and flip

A triple has an anchor (usually a query), a positive text and a negative text. The decision is:

- 1 if the positive is closer to the anchor than the negative,
- 0 if the negative is closer,
- 0.5 if both scores are equal. 1-bit codes often tie, because the score is a whole number of differing bits.

The flip of an item is the absolute difference between its decision at full precision and its decision after compression. The flip rate is the mean flip. Accuracy is the mean decision. If 60 items turn wrong and 60 turn right among 400, accuracy does not move and the flip rate is 30%.

If neither text is on the candidate list, no decision was made. The helper counts a full flip and lists the item as `not_returned`. If only one text is missing, the other one wins.

`confident_reversals` counts items that were right with a margin above the median of their group and are lost after compression. Many of them show that the flips are more than noise between close scores.

## Interval and sample size

The report uses the 95% Wilson interval. Items with the same `source` are treated as one cluster: the number of independent items is n² / Σ(cluster size²). This is cautious, because it assumes that items of one source always fail together.

| Limit | Pairs needed if nothing flips |
| --- | --- |
| 1% | 381 |
| 2% | 189 |
| 3% | 125 |
| 5% | 73 |

- `pass`: the upper end is within the limit.
- `fail`: the lower end is above the limit.
- `inconclusive`: the interval crosses the limit.
- `incomplete`: below the number in the table, or items without a score.

With several formats and contrasts, some intervals will be wrong by chance. If a result is close to the limit, repeat it with new pairs instead of adding formats until one passes.

## What is simulated

Vectors are cut to the requested dimensions, scaled to length 1, compressed, scaled again and compared by cosine.

| Setting | Simulation |
| --- | --- |
| `float32@d` | First d dimensions. Only meaningful for models trained for truncation |
| `float16` | IEEE half precision, as in pgvector `halfvec` |
| `int8`, `int4` | Each dimension is cut at the 1st and 99th percentile of the calibration vectors of the same role and rounded to 256 or 16 levels |
| `binary` | One bit per dimension: 1 if the value is above 0. Score from the number of differing bits |
| `asym-binary` | 1-bit documents, full-precision query |

Engines use other int8 scales (one range per index, symmetric ranges, provider-side int8). The simulation removes weak candidates; it does not stand in for the engine.

## Angle model for 1-bit codes

Assume that each sign bit acts like a random plane through the origin. Two vectors at angle θ then differ in a bit with probability θ/π. For anchor a, positive p and negative n with the angles ap, an and pn:

- a bit separates n from the other two with probability (an + pn − ap) / 2π,
- a bit separates p from the other two with probability (ap + pn − an) / 2π.

The order of the two documents depends on which of these happens more often over all bits. A normal approximation gives the chance that the order differs from full precision. Nothing is fitted to observed flips. Small differences between angles and few bits give many flips; this is why near-copies suffer and other topics do not.

Real dimensions are not random planes, so a gap of some points is normal. The model is a plausibility check, not a gate.

## Own check, 2027-01-01

Model `BAAI/bge-small-en-v1.5` (384 dimensions, ONNX). 500 items of the public NevIR test split ([dataset](https://huggingface.co/datasets/orionweller/NevIR), MIT, Weller et al.) give 1,000 negation triples; the control uses the same queries and right documents with a document of another item. Limits 5% and 5%. Calibration: 1,049 texts of the training split.

| Setting | Negation flips (95% interval) | Negation accuracy | Control flips |
| --- | --- | --- | --- |
| full precision | – | 0.557 | – |
| float16 | 0.0% (0.0–0.8) | 0.557 | 0.0% |
| int8 | 2.2% (1.2–3.9) | 0.551 | 0.3% |
| int4 | 14.0% (11.2–17.3) | 0.557 | 0.3% |
| binary | 34.6% (30.6–38.9) | 0.533 | 1.8% |
| asym-binary | 30.9% (27.0–35.1) | 0.535 | 1.4% |

int4 is the clearest case: 70 decisions turned wrong, 70 turned right, accuracy did not move. The angle model expected 36.0% for binary on the negation triples and 2.9% on the control.

The same triples in pgvector 1.0.0 with 1,203 chunks:

| Setting | Negation flips | Control flips | Negation pairs with no text on the list |
| --- | --- | --- | --- |
| `halfvec` | 0.0% | 0.0% | – |
| `binary_quantize`, all pairs scored | 34.6% | 1.8% | – |
| binary top 20, rescored with `halfvec` | 14.5% | 15.1% | 139 |
| full precision, top 20 | 6.5% | 7.0% | 65 |
| binary top 100, rescored with `halfvec` | 4.2% (2.8–6.3) | 4.8% (3.2–7.0) | 37 |
| full precision, top 100 | 2.4% | 2.3% | 24 |

What this shows, and what it does not:

- The simulation and the engine agree for float16 and binary.
- Rescoring repairs the order, not the list. In the top-20 run only 6 returned pairs were reversed.
- A short list loses pairs without compression too. Report the full-precision list of the same depth next to the compressed one.
- Building the HNSW index again changed the candidate list for 15 of the 2,000 triples and moved the top-100 result from 4.2% to 4.4%. Differences of that size between two runs are not a finding.
- The NevIR pairs were used as published and counted as reviewed. We did not check them again.
- Accuracy 0.557 is close to chance. This encoder does not separate negation well, compressed or not. Other encoders and your own texts will give other numbers.
