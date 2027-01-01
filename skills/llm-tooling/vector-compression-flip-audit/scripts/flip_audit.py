#!/usr/bin/env python3
"""Count the retrieval decisions that embedding compression reverses.

Standard library only, no network. Input is JSON Lines; see references/method.md.

  flip_audit.py texts --triples triples.jsonl --out texts.jsonl
  flip_audit.py audit --triples triples.jsonl --vectors vectors.jsonl --setting binary ...
  flip_audit.py audit --triples triples.jsonl --scores scores.jsonl ...

Exit codes: 0 report written, 1 a required setting failed, 2 invalid input,
3 a required setting has no plain "keep" (incomplete, inconclusive or qualified).
"""
import argparse
import json
import math
import re
import struct
import sys

Z = 1.959963984540054
FORMATS = ("float32", "float16", "int8", "int4", "binary", "asym-binary")
COMPARISONS = ("query-document", "document-document")
MIN_CALIBRATION = 100


class InputError(Exception):
    pass


# ---------------------------------------------------------------- input

def _reject_constant(name):
    raise InputError(f"non-finite number {name}")


def read_jsonl(path):
    rows = []
    try:
        with open(path, encoding="utf-8") as handle:
            for number, line in enumerate(handle, 1):
                if not line.strip():
                    continue
                try:
                    row = json.loads(line, parse_constant=_reject_constant)
                except (ValueError, RecursionError) as error:
                    raise InputError(f"{path}:{number}: not valid JSON: {error}") from None
                except InputError as error:
                    raise InputError(f"{path}:{number}: {error}") from None
                if not isinstance(row, dict):
                    raise InputError(f"{path}:{number}: expected an object")
                rows.append((f"{path}:{number}", row))
    except (OSError, UnicodeDecodeError) as error:
        raise InputError(f"cannot read {path}: {error}") from None
    if not rows:
        raise InputError(f"{path}: no rows")
    return rows


def finite(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(float(value))
    except OverflowError:
        return False


def load_triples(path):
    triples, ids, seen = [], set(), set()
    for where, row in read_jsonl(path):
        for key in ("id", "role", "contrast", "comparison", "anchor", "positive", "negative"):
            if not isinstance(row.get(key), str) or not row[key].strip():
                raise InputError(f"{where}: '{key}' must be a non-empty string")
        if row["role"] not in ("fine", "control"):
            raise InputError(f"{where}: role must be 'fine' or 'control'")
        if row["comparison"] not in COMPARISONS:
            raise InputError(f"{where}: comparison must be one of {', '.join(COMPARISONS)}")
        source = row.get("source", row["id"])
        if not isinstance(source, str) or not source.strip():
            raise InputError(f"{where}: 'source' must be a non-empty string")
        if not isinstance(row.get("reviewed", False), bool):
            raise InputError(f"{where}: 'reviewed' must be true or false")
        if row["positive"] == row["negative"]:
            raise InputError(f"{where}: positive and negative are the same text")
        texts = (row["anchor"], row["positive"], row["negative"])
        if row["id"] in ids:
            raise InputError(f"{where}: duplicate id {row['id']!r}")
        if texts in seen:
            raise InputError(f"{where}: duplicate triple")
        ids.add(row["id"])
        seen.add(texts)
        triples.append({**row, "source": source, "reviewed": row.get("reviewed", False)})
    return triples


def keys_of(triple):
    """(role, text) of anchor, positive and negative. Encoders often use one prompt per role."""
    anchor_role = "query" if triple["comparison"] == "query-document" else "document"
    return ((anchor_role, triple["anchor"]), ("document", triple["positive"]), ("document", triple["negative"]))


def load_vectors(path):
    vectors, width = {}, None
    for where, row in read_jsonl(path):
        role, text, vector = row.get("role"), row.get("text"), row.get("vector")
        if role not in ("query", "document") or not isinstance(text, str) or not text.strip():
            raise InputError(f"{where}: need role 'query' or 'document' and a text")
        if not isinstance(vector, list) or not vector or not all(finite(x) for x in vector):
            raise InputError(f"{where}: vector must be a non-empty list of finite numbers")
        width = width or len(vector)
        if len(vector) != width:
            raise InputError(f"{where}: vector has {len(vector)} dimensions, expected {width}")
        if not any(vector):
            raise InputError(f"{where}: zero vector")
        if (role, text) in vectors:
            raise InputError(f"{where}: duplicate vector for this role and text")
        vectors[(role, text)] = [float(x) for x in vector]
    return vectors, width


def load_scores(path, triples, lower_is_closer):
    known = {t["id"] for t in triples}
    table = {}
    for where, row in read_jsonl(path):
        setting, item = row.get("setting"), row.get("id")
        if not isinstance(setting, str) or not setting.strip():
            raise InputError(f"{where}: 'setting' must be a non-empty string")
        if not isinstance(item, str) or item not in known:
            raise InputError(f"{where}: unknown triple id {item!r}")
        pair = []
        for key in ("positive", "negative"):
            if key not in row:
                raise InputError(f"{where}: '{key}' is missing; write null if the text was not returned")
            value = row[key]
            if value is not None and not finite(value):
                raise InputError(f"{where}: '{key}' must be a finite number or null")
            if value is None and setting == "full":
                raise InputError(f"{where}: the full-precision reference cannot be null; use exact search")
            pair.append(None if value is None else (-value if lower_is_closer else value))
        if item in table.setdefault(setting, {}):
            raise InputError(f"{where}: duplicate score for {setting!r} and {item!r}")
        table[setting][item] = tuple(pair)
    full = table.pop("full", {})
    if len(full) != len(known):
        raise InputError(f"{path}: setting 'full' has scores for {len(full)} of {len(known)} triples")
    if not table:
        raise InputError(f"{path}: no compressed setting next to 'full'")
    return full, table


# ---------------------------------------------------------------- compression

def dot(a, b):
    return math.fsum(x * y for x, y in zip(a, b))


def unit(vector, what="vector"):
    norm = math.sqrt(dot(vector, vector))
    if norm == 0 or not math.isfinite(norm):
        raise InputError(f"{what} has no usable length after truncation or rounding")
    return [x / norm for x in vector]


def parse_setting(name, width):
    match = re.fullmatch(r"([a-z0-9-]+?)(?:@([1-9][0-9]{0,6}))?", name)
    if not match or match[1] not in FORMATS:
        raise InputError(f"unknown setting {name!r}; use {', '.join(FORMATS)}, optionally with @dimensions")
    dims = int(match[2]) if match[2] else width
    if dims > width:
        raise InputError(f"{name}: vectors have only {width} dimensions")
    return match[1], dims


def percentile(ordered, share):
    position = share * (len(ordered) - 1)
    low = math.floor(position)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


def fit_ranges(calibration, dims):
    ranges = {}
    for role in ("query", "document"):
        rows = [unit(v[:dims]) for (r, _), v in calibration.items() if r == role]
        if rows:
            columns = [sorted(column) for column in zip(*rows)]
            ranges[role] = (len(rows), [(percentile(c, 0.01), percentile(c, 0.99)) for c in columns])
    return ranges


def round_scalar(vector, ranges, bits):
    levels = 2 ** bits - 1
    out = []
    for value, (low, high) in zip(vector, ranges):
        if high <= low:
            out.append(low)
            continue
        step = (high - low) / levels
        out.append(low + step * round((min(max(value, low), high) - low) / step))
    return unit(out, "vector")


def sign_bits(vector):
    bits = 0
    for value in vector:
        bits = bits << 1 | (value > 0)
    return bits


def simulate(triples, vectors, name, width, calibration):
    """Return ({id: (score positive, score negative)}, {id: predicted flip probability})."""
    kind, dims = parse_setting(name, width)
    short = {}
    for triple in triples:
        for key in keys_of(triple):
            if key not in short:
                short[key] = unit(vectors[key][:dims])
    ranges = fit_ranges(calibration, dims) if kind in ("int8", "int4") else {}
    codes = {}

    def encode(key):
        if key not in codes:
            vector = short[key]
            if kind == "float16":
                vector = unit([struct.unpack("<e", struct.pack("<e", x))[0] for x in vector])
            elif kind in ("int8", "int4"):
                vector = round_scalar(vector, ranges[key[0]][1], 8 if kind == "int8" else 4)
            elif kind == "binary":
                vector = sign_bits(vector)
            elif kind == "asym-binary":
                vector = [(1.0 if x > 0 else -1.0) / math.sqrt(dims) for x in vector]
            codes[key] = vector
        return codes[key]

    scores, predicted = {}, {}
    for triple in triples:
        anchor, positive, negative = keys_of(triple)
        if kind == "binary":
            pair = tuple(1 - 2 * (encode(anchor) ^ encode(x)).bit_count() / dims for x in (positive, negative))
            predicted[triple["id"]] = angle_flip_probability(short[anchor], short[positive], short[negative], dims)
        elif kind == "asym-binary":
            pair = tuple(dot(short[anchor], encode(x)) for x in (positive, negative))
        else:
            pair = tuple(dot(encode(anchor), encode(x)) for x in (positive, negative))
        scores[triple["id"]] = pair
    return scores, predicted


def angle_flip_probability(a, p, n, bits):
    """Chance that sign codes reverse this decision, if sign bits act like random hyperplanes.

    A bit separates n from {a, p} with probability (an + pn - ap) / 2pi and p from {a, n} with
    (ap + pn - an) / 2pi. Their count difference decides the order; normal approximation.
    """
    def angle(x, y):
        return math.acos(max(-1.0, min(1.0, dot(x, y))))
    ap, an, pn = angle(a, p), angle(a, n), angle(p, n)
    up, down = max(0.0, (an + pn - ap) / (2 * math.pi)), max(0.0, (ap + pn - an) / (2 * math.pi))
    variance = up + down - (up - down) ** 2
    if ap == an:
        return 0.5
    if variance <= 0:
        return 0.0
    return 0.5 * math.erfc(abs(up - down) * math.sqrt(bits / variance) / math.sqrt(2))


# ---------------------------------------------------------------- measurement

def decide(pair):
    """1 positive first, 0 negative first, 0.5 tie, None neither text was returned."""
    positive, negative = pair
    if positive is None and negative is None:
        return None
    if positive is None:
        return 0.0
    if negative is None:
        return 1.0
    return 0.5 if positive == negative else float(positive > negative)


def wilson(rate, n):
    centre = (rate + Z * Z / (2 * n)) / (1 + Z * Z / n)
    half = Z * math.sqrt(rate * (1 - rate) / n + Z * Z / (4 * n * n)) / (1 + Z * Z / n)
    return max(0.0, centre - half), min(1.0, centre + half)


def effective_n(items):
    """Items from one source text are not independent; treat each source as one cluster (Kish)."""
    sizes = {}
    for item in items:
        sizes[item["source"]] = sizes.get(item["source"], 0) + 1
    return len(items) ** 2 / sum(size * size for size in sizes.values())


def needed(limit):
    """Independent items at which zero flips would just prove the limit."""
    return math.ceil(Z * Z * (1 - limit) / limit)


def measure(items, full, scores, predicted, limit):
    scored = [t for t in items if t["id"] in scores]
    result = {"items": len(items), "unscored": len(items) - len(scored)}
    if not scored:
        return {**result, "status": "incomplete", "reason": "no scores"}
    margins = {t["id"]: full[t["id"]][0] - full[t["id"]][1] for t in scored}
    ordered = sorted(abs(m) for m in margins.values())
    median = percentile(ordered, 0.5)
    counts = dict.fromkeys(("right_to_wrong", "wrong_to_right", "ties", "not_returned", "candidates_missing", "confident_reversals"), 0)
    flips = before = after = 0.0
    changed = []
    for triple in scored:
        item = triple["id"]
        old, new = decide(full[item]), decide(scores[item])
        flip = 1.0 if new is None else abs(new - old)
        flips += flip
        counts["candidates_missing"] += None in scores[item]
        before += old
        after += new or 0.0
        if new is None:
            kind = "not_returned"
        elif flip == 1:
            kind = "right_to_wrong" if old == 1 else "wrong_to_right"
        else:
            kind = "ties" if flip else None
        if kind:
            counts[kind] += 1
            changed.append({"id": item, "contrast": triple["contrast"], "change": kind,
                            "full_margin": round(margins[item], 6)})
        if old == 1 and new in (0.0, None) and margins[item] > median:
            counts["confident_reversals"] += 1
    n, n_eff = len(scored), effective_n(scored)
    rate = flips / n
    low, high = wilson(rate, n_eff)
    result.update(counts, independent_items=round(n_eff, 1), full_accuracy=round(before / n, 4),
                  compressed_accuracy=round(after / n, 4), flip_rate=round(rate, 4),
                  interval=[round(low, 4), round(high, 4)], limit=limit, changed=changed)
    if predicted:
        result["angle_model_flip_rate"] = round(math.fsum(predicted[t["id"]] for t in scored) / n, 4)
    if low > limit:
        result.update(status="fail", reason="the whole interval is above the limit")
    elif result["unscored"]:
        result.update(status="incomplete", reason=f"{result['unscored']} items have no score")
    elif n_eff < needed(limit):
        result.update(status="incomplete",
                      reason=f"{needed(limit)} independent items are needed to prove this limit even without a flip")
    elif high > limit:
        result.update(status="inconclusive", reason="the interval crosses the limit; add items")
    else:
        result.update(status="pass", reason="the whole interval is within the limit")
    weak = before / n < 0.55 or wilson(before / n, n_eff)[0] <= 0.5
    result["full_precision_near_chance"] = weak
    return result


def judge(triples, full, scores, predicted, limits, simulated):
    groups = {}
    for triple in triples:
        groups.setdefault((triple["role"], triple["comparison"], triple["contrast"]), []).append(triple)
    report, qualifiers, problems = [], [], []
    for (role, comparison, contrast), items in sorted(groups.items(), key=lambda g: (g[0][0] != "fine", g[0])):
        entry = {"role": role, "comparison": comparison, "contrast": contrast,
                 **measure(items, full, scores, predicted, limits[role])}
        report.append(entry)
        if entry.get("full_precision_near_chance"):
            qualifiers.append(f"{role} group '{contrast}' is near chance at full precision: the encoder, "
                              "not the compression, is the first problem")
        unreviewed = sum(not t["reviewed"] for t in items)
        if role == "fine" and unreviewed:
            qualifiers.append(f"fine group '{contrast}': {unreviewed} of {len(items)} triples not reviewed by a second person")
    fine = {g["comparison"] for g in report if g["role"] == "fine"}
    control = {g["comparison"] for g in report if g["role"] == "control"}
    if not fine:
        problems.append("no fine-grained triples")
    problems += [f"no control for the comparison '{c}'" for c in sorted(fine - control)]
    if simulated:
        qualifiers.append("simulated from vectors: repeat with scores from the real index")
    states = {g["status"] for g in report}
    if "fail" in states:
        verdict = "reject"
    elif problems or "incomplete" in states:
        verdict = "incomplete"
    else:
        verdict = "inconclusive" if "inconclusive" in states else "keep"
    return {"verdict": verdict, "problems": problems, "qualifiers": qualifiers, "groups": report}


def audit(args):
    limits = {"fine": args.max_fine_flip, "control": args.max_control_flip}
    for name, value in limits.items():
        if not (math.isfinite(value) and 0 < value < 1):
            raise InputError(f"the {name} limit must be between 0 and 1")
    triples = load_triples(args.triples)
    results = {}
    if args.scores:
        if args.setting or args.calibration:
            raise InputError("--setting and --calibration belong to --vectors; settings come from the scores file")
        full, table = load_scores(args.scores, triples, args.lower_is_closer)
        for name, scores in table.items():
            results[name] = judge(triples, full, scores, {}, limits, False)
    else:
        if args.lower_is_closer:
            raise InputError("--lower-is-closer belongs to --scores")
        if not args.setting:
            raise InputError("give at least one --setting, for example --setting binary")
        vectors, width = load_vectors(args.vectors)
        missing = {key for t in triples for key in keys_of(t)} - vectors.keys()
        if missing:
            raise InputError(f"{len(missing)} texts have no vector, for example {sorted(missing)[0]!r}")
        calibration = {}
        if any(parse_setting(s, width)[0] in ("int8", "int4") for s in args.setting):
            if not args.calibration:
                raise InputError("int8 and int4 need --calibration with vectors of other texts")
            calibration, other = load_vectors(args.calibration)
            if other != width:
                raise InputError("calibration vectors have a different number of dimensions")
            tested = {key[1] for t in triples for key in keys_of(t)}
            if any(text in tested for _, text in calibration):
                raise InputError("calibration texts also occur in the triples")
            for role in {key[0] for t in triples for key in keys_of(t)}:
                count = sum(key[0] == role for key in calibration)
                if count < MIN_CALIBRATION:
                    raise InputError(f"calibration has {count} {role} vectors, need at least {MIN_CALIBRATION}")
        full, _ = simulate(triples, vectors, "float32", width, {})
        for name in dict.fromkeys(args.setting):
            scores, predicted = simulate(triples, vectors, name, width, calibration)
            results[name] = judge(triples, full, scores, predicted, limits, True)
    for name in [args.rescore_with] * bool(args.rescore_with) + (args.require or []):
        if name not in results:
            raise InputError(f"setting {name!r} was not measured")
    if args.rescore_with and results[args.rescore_with]["verdict"] == "keep":
        for name, result in results.items():
            # Rescoring reorders a candidate list. It cannot bring back a text that is not on the list.
            if result["verdict"] == "reject" and not any(g.get("candidates_missing") for g in result["groups"]):
                result["verdict"] = "rescore"
                result["qualifiers"].append(
                    f"only with {args.rescore_with} rescoring, and only after a run through the real two-stage query "
                    "in which texts missing from the candidate list are null")
    return {"schema_version": 1, "evidence": "scores" if args.scores else "simulation", "limits": limits,
            "triples": len(triples), "settings": results}


def render(report, show):
    lines = [f"Evidence: {report['evidence']}. Limits: fine {report['limits']['fine']:.1%}, "
             f"control {report['limits']['control']:.1%}. Triples: {report['triples']}."]
    for name, result in report["settings"].items():
        lines += ["", f"## {name}: {result['verdict']}{' (qualified)' if result['qualifiers'] else ''}"]
        lines += [f"- Problem: {text}" for text in result["problems"]]
        lines += [f"- Qualifier: {text}" for text in result["qualifiers"]]
        changed = []
        for g in result["groups"]:
            head = f"- {g['role']} / {g['contrast']} / {g['comparison']}: {g['status']} ({g['reason']})"
            if "flip_rate" in g:
                head += (f". n={g['items']}, flips {g['flip_rate']:.1%} [{g['interval'][0]:.1%}, {g['interval'][1]:.1%}]"
                         f", accuracy {g['full_accuracy']:.3f} -> {g['compressed_accuracy']:.3f}"
                         f", right to wrong {g['right_to_wrong']}, wrong to right {g['wrong_to_right']}"
                         f", ties {g['ties']}, one or both texts missing {g['candidates_missing']}"
                         f", confident reversals {g['confident_reversals']}")
                if "angle_model_flip_rate" in g:
                    head += f", angle model {g['angle_model_flip_rate']:.1%}"
                changed += [c for c in g["changed"] if g["role"] == "fine" and c["full_margin"] > 0]
            lines.append(head)
        changed.sort(key=lambda c: -abs(c["full_margin"]))
        for c in changed[:show]:
            lines.append(f"  - at risk: {c['id']} ({c['contrast']}, {c['change']}, full margin {c['full_margin']:+.4f})")
    return "\n".join(lines) + "\n"


def emit(text, path):
    try:
        if path:
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(text)
        else:
            sys.stdout.write(text)
            sys.stdout.flush()
    except OSError as error:
        raise InputError(f"cannot write output: {error}") from None


def texts(args):
    keys = dict.fromkeys(key for t in load_triples(args.triples) for key in keys_of(t))
    emit("".join(json.dumps({"role": r, "text": t}, ensure_ascii=False) + "\n" for r, t in keys), args.out)
    return 0


def run_audit(args):
    report = audit(args)
    text = json.dumps(report, indent=1, allow_nan=False) + "\n" if args.format == "json" else render(report, args.show)
    emit(text, args.out)
    required = [report["settings"][name] for name in args.require or []]
    if any(r["verdict"] in ("reject", "rescore") for r in required):
        return 1
    return 3 if any(r["verdict"] != "keep" or r["qualifiers"] for r in required) else 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    sub = commands.add_parser("texts", help="check the triples and list the texts to embed")
    sub.add_argument("--triples", required=True)
    sub.add_argument("--out")
    sub.set_defaults(run=texts)
    sub = commands.add_parser("audit", help="count reversed decisions per setting")
    sub.add_argument("--triples", required=True)
    evidence = sub.add_mutually_exclusive_group(required=True)
    evidence.add_argument("--vectors", help="full-precision vectors; compression is simulated")
    evidence.add_argument("--scores", help="scores from the real index, with setting 'full' as the reference")
    sub.add_argument("--setting", action="append", help="format[@dimensions]; repeatable")
    sub.add_argument("--calibration", help="vectors of other texts, for int8 and int4 ranges")
    sub.add_argument("--lower-is-closer", action="store_true", help="the scores are distances")
    sub.add_argument("--max-fine-flip", type=float, required=True)
    sub.add_argument("--max-control-flip", type=float, required=True)
    sub.add_argument("--rescore-with", help="measured setting that would rescore the candidates")
    sub.add_argument("--require", action="append", help="exit 1 or 3 unless this setting is a plain keep")
    sub.add_argument("--format", choices=("text", "json"), default="text")
    sub.add_argument("--show", type=int, default=10, help="changed decisions to list per setting")
    sub.add_argument("--out")
    sub.set_defaults(run=run_audit)
    args = parser.parse_args(argv)
    try:
        return args.run(args)
    except InputError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
