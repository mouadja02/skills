# Writing the triples

One JSON object per line:

| Field | Content |
| --- | --- |
| `id` | Unique name |
| `role` | `fine` or `control` |
| `contrast` | Your label, for example `negation`, `amount`, `exception`. Each label is judged separately |
| `comparison` | `query-document` or `document-document`. The control must use the same one as the fine triples |
| `source` | The text or case the triple was made from. Triples with the same source count as one cluster. Default: the id |
| `anchor`, `positive`, `negative` | The texts |
| `reviewed` | `true` after a second person agreed |

## Fine-grained triples

Start from a real text of your collection. Copy it and change **one** thing that reverses or changes the answer. Then write a query that the original answers and the copy does not.

| Contrast | Original | Changed copy |
| --- | --- | --- |
| Negation | may be deleted after 30 days | may not be deleted after 30 days |
| Scope of a negation | not all staff may approve | all staff may not approve |
| Amount or unit | 5 mg twice a day | 50 mg twice a day |
| Exception | including accidental damage | except accidental damage |
| Date or version | valid from 2026 | valid until 2026 |

Rules:

- Both texts must read naturally and have about the same length. Otherwise the model separates them by style.
- Turn the pair around where you can: a second query that the changed copy answers. Use the same `source`.
- Ask as your users ask. Do not copy the decisive words of the right text into every query.
- Prefer near-copies that already exist, such as two versions of a contract. They are better evidence than invented ones.
- Do not select pairs by looking at the scores of the model under test.
- Keep personal and confidential data out, or use an embedding model that runs locally.

Do not write only negations. Which contrasts are fragile depends on how far apart the encoder puts the two texts, not on the kind of edit.

## Control triples

Use the same anchor and the same positive, with a negative about another topic. Take it from another item, not from random characters. If the control flips as often as the fine triples, compression damages retrieval as a whole, or the pipeline has an error such as a wrong prompt.

Recall, nDCG or a general benchmark is not a control here: it is scored in another way, so its number cannot be compared with a flip rate.

## Second-person check

Give another person the three texts without scores and without your label. They answer:

1. Does the positive answer the anchor?
2. Does the negative fail to answer it, or answer the opposite?
3. Do both texts read naturally?

Set `reviewed` to `true` only after three times yes. Repair or remove the others and note how many there were. A model may prepare drafts, but it does not replace this check. If a bad copy leaves the meaning unchanged, the two texts are nearly equal and flip by chance, which makes a good format look bad.
