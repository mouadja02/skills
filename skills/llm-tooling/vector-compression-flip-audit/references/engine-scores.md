# Scores from the real index

`scores.jsonl` has one line per triple and setting:

```json
{"id": "neg-001-a", "setting": "full", "positive": 0.2123, "negative": 0.2187}
{"id": "neg-001-a", "setting": "binary-top100-rescored", "positive": 0.2125, "negative": null}
```

- The setting `full` is required for every triple. It is the exact full-precision score, without an index.
- `null` means that the engine did not return this text. Write the line anyway.
- Use `--lower-is-closer` if the numbers are distances. All settings in one file must point in the same direction.
- Settings may use different scales. Only the order of the two scores matters.

Measure three kinds of settings:

1. **Pair scores:** both texts scored in the compressed format, without a candidate list. This isolates the format.
2. **The real query:** the candidate list from the compressed index, then rescoring, with the list depth you plan to use.
3. **A full-precision list of the same depth.** The difference between 2 and 3 is the part caused by compression. Decide before measuring whether your limit applies to the whole query or to that difference.

Load the test texts into a copy of the real collection, or into a sample large enough to compete with them. In a small collection, candidate lists look better than in production.

## pgvector

Checked with pgvector 1.0.0 on PostgreSQL 17 on 2027-01-01. Replace 384 with your dimensions. Run it in a test database with the tables `chunks(id, embedding)`, `queries(id, embedding)` and `triples(id text, q, p, n)`, where q, p and n are the ids of the anchor, positive and negative. Run `psql -qAt` and write the output to `scores.jsonl`.

Exact reference, half precision and 1-bit pair scores:

```sql
SELECT json_build_object('id', t.id, 'setting', s.setting, 'positive', s.p, 'negative', s.n)
FROM triples t
JOIN queries q ON q.id = t.q
JOIN chunks a ON a.id = t.p
JOIN chunks b ON b.id = t.n
CROSS JOIN LATERAL (VALUES
  ('full', a.embedding <=> q.embedding, b.embedding <=> q.embedding),
  ('halfvec', a.embedding::halfvec(384) <=> q.embedding::halfvec(384),
              b.embedding::halfvec(384) <=> q.embedding::halfvec(384)),
  ('binary', binary_quantize(a.embedding)::bit(384) <~> binary_quantize(q.embedding)::bit(384),
             binary_quantize(b.embedding)::bit(384) <~> binary_quantize(q.embedding)::bit(384))
) AS s(setting, p, n);
```

Real two-stage query, 100 candidates from the 1-bit index, rescored at half precision:

```sql
CREATE INDEX chunks_binary ON chunks
  USING hnsw ((binary_quantize(embedding)::bit(384)) bit_hamming_ops);
ANALYZE chunks;
SET hnsw.ef_search = 100;

SELECT json_build_object('id', t.id, 'setting', 'binary-top100-rescored',
  'positive', max(s.d) FILTER (WHERE s.id = t.p),
  'negative', max(s.d) FILTER (WHERE s.id = t.n))
FROM triples t
JOIN queries q ON q.id = t.q
LEFT JOIN LATERAL (
  SELECT c.id, c.embedding::halfvec(384) <=> q.embedding::halfvec(384) AS d
  FROM (
    SELECT id, embedding FROM chunks
    ORDER BY binary_quantize(embedding)::bit(384) <~> binary_quantize(q.embedding)::bit(384)
    LIMIT 100
  ) c
) s ON s.id IN (t.p, t.n)
GROUP BY t.id;
```

Full-precision list of the same depth:

```sql
SET enable_indexscan = off;

SELECT json_build_object('id', t.id, 'setting', 'full-top100',
  'positive', max(s.d) FILTER (WHERE s.id = t.p),
  'negative', max(s.d) FILTER (WHERE s.id = t.n))
FROM triples t
JOIN queries q ON q.id = t.q
LEFT JOIN LATERAL (
  SELECT id, embedding <=> q.embedding AS d FROM chunks
  ORDER BY embedding <=> q.embedding LIMIT 100
) s ON s.id IN (t.p, t.n)
GROUP BY t.id;
```

- The `LEFT JOIN` keeps triples without any returned text. An inner join would drop exactly the pairs that were lost.
- Check with `EXPLAIN` that the two-stage query uses `chunks_binary`. The expression in `ORDER BY` must match the index expression.
- `hnsw.ef_search` is 40 by default. Before version 1.0 an index scan returns at most about that many rows unless `hnsw.iterative_scan` is on, so a `LIMIT 100` alone does not give 100 candidates.
- These statements print `<=>` distances. Use `--lower-is-closer`.

## Other engines

The same three settings apply. Look up the current documentation of your version for:

- exact search without an index, for `full`;
- searching the compressed vectors **without** automatic rescoring. Some engines rescore by default, and then the format itself was never tested;
- the number of candidates fetched before rescoring, often called oversampling;
- whether the stored originals used for rescoring are kept after the migration. If they are deleted, the rescoring you measured will not exist.
