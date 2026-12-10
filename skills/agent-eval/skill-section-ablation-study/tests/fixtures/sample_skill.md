---
name: parser-null-fix
description: Use when fixing the null-handling defect in the tokenizer of the sample parser package.
---

# Parser null fix

Fix the defect in `src/parser.py` where an empty token list raises instead of returning an empty tree.

## Procedure

1. Open `src/parser.py` and read `build_tree`.
2. Find the line that indexes `tokens[0]` before the length check.
3. Move the length check above the index and return an empty tree when the list is empty.
4. Keep the change to that one function.

```bash
python3 -m pytest tests/test_parser.py -q
```

## Examples

Before: `build_tree([])` raises `IndexError` in `src/parser.py`.
After: `build_tree([])` returns `Tree(children=[])`.

## Validation

Run the visible parser tests and confirm the new empty-list case passes. The change belongs in `src/parser.py`.

```bash
python3 -m pytest tests/test_parser.py -q && git diff --stat
```

## Recovery advice

If the tests still fail, re-read the traceback and check whether `src/parser.py` is the file named in it before editing anything else. Do not retry the same command unchanged.
