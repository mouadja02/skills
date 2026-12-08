#!/usr/bin/env python3
"""Deterministic multi-hop retrieval benchmark harness (standard library only).

Subcommands
  digest       print SHA-256 digests of files (to freeze a campaign manifest)
  build-graph  compile a corpus into a zero-LLM subject-document graph
  run          run a reference retriever (flat_bm25 or subject_graph) and emit run records
  score        validate a campaign and score any number of run files

The reference retrievers are small, auditable stand-ins so a campaign can be
rehearsed offline. Real systems plug in by writing the same run-record JSONL.
Nothing here calls a model, a network service, or a subprocess.

Exit codes: 0 ok, 2 invalid input or invalid campaign (data must be fixed).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import random
import re
import sys
import time
from collections import defaultdict
from pathlib import Path

CAMPAIGN_SCHEMA = "multihop-retrieval-campaign/v1"
GRAPH_SCHEMA = "subject-document-graph/v1"
RUN_STATUSES = {"ok", "timeout", "error"}
STOPWORDS = frozenset(
    "a an and are as at be by for from how in is it of on or that the this to was what when where which who whom why with does do did has have had its their".split()
)
SENT_START_STOP = frozenset(
    "the a an it its this that these those when if then each every all any some there their they he she we you our after before during while".split()
)


class InputError(Exception):
    """Invalid input; the CLI maps this to exit code 2."""


# ----------------------------------------------------------------------------- io

def _no_const(name: str):
    raise InputError(f"non-finite JSON constant {name!r} is not allowed")


def read_json(path: str | Path):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh, parse_constant=_no_const)
    except (OSError, ValueError) as exc:
        raise InputError(f"cannot read JSON {path}: {exc}") from exc


def read_jsonl(path: str | Path) -> list[dict]:
    rows = []
    try:
        with open(path, "r", encoding="utf-8") as fh:
            for lineno, line in enumerate(fh, 1):
                if not line.strip():
                    continue
                try:
                    row = json.loads(line, parse_constant=_no_const)
                except (ValueError, InputError) as exc:
                    raise InputError(f"{path}:{lineno}: {exc}") from exc
                if not isinstance(row, dict):
                    raise InputError(f"{path}:{lineno}: record must be a JSON object")
                rows.append(row)
    except OSError as exc:
        raise InputError(f"cannot read {path}: {exc}") from exc
    return rows


def sha256_file(path: str | Path) -> str:
    h = hashlib.sha256()
    try:
        with open(path, "rb") as fh:
            for block in iter(lambda: fh.read(1 << 20), b""):
                h.update(block)
    except OSError as exc:
        raise InputError(f"cannot read {path}: {exc}") from exc
    return h.hexdigest()


def canonical_sha256(obj) -> str:
    blob = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


def write_text_atomic(path: str | Path, text: str) -> None:
    p = Path(path)
    tmp = p.with_name(p.name + ".tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
        tmp.replace(p)
    except OSError as exc:
        raise InputError(f"cannot write {path}: {exc}") from exc


def is_num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


# ------------------------------------------------------------------ corpus/queries

def load_corpus(path) -> dict[str, dict]:
    docs: dict[str, dict] = {}
    for row in read_jsonl(path):
        did, title, text = row.get("doc_id"), row.get("title"), row.get("text")
        if not isinstance(did, str) or not did or not isinstance(title, str) or not isinstance(text, str):
            raise InputError("corpus rows need string doc_id, title and text")
        if did in docs:
            raise InputError(f"duplicate doc_id {did!r}")
        docs[did] = {"doc_id": did, "title": title, "text": text}
    if not docs:
        raise InputError("corpus is empty")
    return docs


def load_queries(path, corpus: dict[str, dict] | None = None) -> list[dict]:
    queries, seen = [], set()
    for row in read_jsonl(path):
        qid, text = row.get("query_id"), row.get("text")
        if not isinstance(qid, str) or not qid or not isinstance(text, str):
            raise InputError("query rows need string query_id and text")
        if qid in seen:
            raise InputError(f"duplicate query_id {qid!r}")
        seen.add(qid)
        queries.append(row)
    if not queries:
        raise InputError("query file is empty")
    return queries


def validate_gold(queries: list[dict], corpus: dict[str, dict]) -> None:
    for q in queries:
        qid = q["query_id"]
        answerable = q.get("answerable", True)
        if not isinstance(answerable, bool):
            raise InputError(f"{qid}: answerable must be boolean")
        chain = q.get("gold_chain", [])
        if not isinstance(chain, list) or not all(isinstance(d, str) for d in chain):
            raise InputError(f"{qid}: gold_chain must be a list of doc ids")
        if answerable and not chain:
            raise InputError(f"{qid}: answerable query needs a gold_chain")
        if not answerable and chain:
            raise InputError(f"{qid}: unanswerable query must have an empty gold_chain")
        if len(set(chain)) != len(chain):
            raise InputError(f"{qid}: gold_chain repeats a document")
        missing = [d for d in chain if d not in corpus]
        if missing:
            raise InputError(f"{qid}: gold documents not in corpus: {missing}")
        hops = q.get("hops")
        if answerable and (not isinstance(hops, int) or isinstance(hops, bool) or hops < 1):
            raise InputError(f"{qid}: answerable query needs integer hops >= 1")


# ---------------------------------------------------------------- normalization

def norm_key(surface: str, alias_map: dict[str, str] | None = None) -> str:
    s = re.sub(r"\([^)]*\)", " ", surface.lower())
    s = re.sub(r"[^a-z0-9]+", " ", s).strip()
    s = re.sub(r"^(the|a|an) ", "", s)
    s = re.sub(r"\s+", " ", s)
    if alias_map and s in alias_map:
        return alias_map[s]
    return s


def tokens(text: str) -> list[str]:
    return [t for t in re.findall(r"[a-z0-9]+", text.lower()) if t not in STOPWORDS]


_SPAN_RE = re.compile(r"[A-Z][A-Za-z0-9]*(?:[ -][A-Z][A-Za-z0-9]*)*")
_SENT_RE = re.compile(r"[^.!?\n]+[.!?]?")


def capitalized_spans(sentence: str) -> list[str]:
    """Multi-token capitalized spans, plus single tokens that are not sentence-initial."""
    out = []
    for m in _SPAN_RE.finditer(sentence):
        span = m.group(0)
        parts = re.split(r"[ -]", span)
        while parts and parts[0].lower() in SENT_START_STOP:
            parts = parts[1:]
        if not parts:
            continue
        start = m.start() == len(sentence) - len(sentence.lstrip())
        if len(parts) == 1 and start:
            continue
        out.append(" ".join(parts))
    return out


# ----------------------------------------------------------------- graph builder

def build_graph(corpus: dict[str, dict], alias_file: dict | None = None, max_subject_doc_fraction: float = 0.25,
                min_subject_len: int = 3) -> dict:
    """Compile a corpus into a deterministic subject-document graph.

    Subjects come from document titles (PRIMARY), configured aliases, known-subject
    scans, and capitalized spans. No model, no network, no randomness.
    """
    if not 0 < max_subject_doc_fraction <= 1:
        raise InputError("max_subject_doc_fraction must be in (0, 1]")
    started = time.perf_counter()
    alias_map: dict[str, str] = {}
    for canonical, aliases in (alias_file or {}).items():
        if not isinstance(canonical, str) or not isinstance(aliases, list):
            raise InputError("aliases must map canonical name -> list of aliases")
        ck = norm_key(canonical)
        for a in aliases:
            if not isinstance(a, str):
                raise InputError("alias entries must be strings")
            alias_map[norm_key(a)] = ck

    primary_docs: dict[str, list[str]] = defaultdict(list)
    for did in sorted(corpus):
        primary_docs[norm_key(corpus[did]["title"], alias_map)].append(did)
    primary_key_of = {d: norm_key(corpus[d]["title"], alias_map) for d in corpus}
    known = sorted((k for k in primary_docs if len(k) >= min_subject_len), key=lambda k: (-len(k), k))

    mentions: dict[str, set[str]] = defaultdict(set)      # subject key -> doc ids
    surfaces: dict[str, set[str]] = defaultdict(set)      # subject key -> surface forms seen
    for did in sorted(corpus):
        doc = corpus[did]
        pk = primary_key_of[did]
        mentions[pk].add(did)
        surfaces[pk].add(doc["title"])
        text_norm = " " + norm_key_text(doc["text"], alias_map) + " "
        for k in known:
            if k != pk and f" {k} " in text_norm:
                mentions[k].add(did)
        for alias_key, canon in sorted(alias_map.items()):
            if canon != pk and f" {alias_key} " in text_norm and len(alias_key) >= min_subject_len:
                mentions[canon].add(did)
                surfaces[canon].add(alias_key)
        for sm in _SENT_RE.finditer(doc["text"]):
            for span in capitalized_spans(sm.group(0)):
                k = norm_key(span, alias_map)
                if len(k) >= min_subject_len and k != pk:
                    mentions[k].add(did)
                    surfaces[k].add(span)

    n_docs = len(corpus)
    max_df = max(2, int(math.floor(max_subject_doc_fraction * n_docs)))
    ambiguous = sorted(k for k, ds in primary_docs.items() if len(ds) > 1)
    subjects, hubs = {}, []
    for k in sorted(mentions):
        ds = sorted(mentions[k])
        df = len(ds)
        is_hub = df > max_df
        is_ambiguous = k in ambiguous
        if is_hub:
            hubs.append(k)
        subjects[k] = {
            "docs": ds,
            "primary": sorted(primary_docs.get(k, [])),
            "df": df,
            "idf": round(math.log(1 + n_docs / df), 6),
            "bridge_eligible": (df >= 2) and not is_hub and not is_ambiguous,
            "surfaces": sorted(surfaces[k]),
        }

    edges = []
    for k in sorted(subjects):
        s = subjects[k]
        if not s["bridge_eligible"]:
            continue
        for i, a in enumerate(s["docs"]):
            for b in s["docs"][i + 1:]:
                is_link = (a in s["primary"]) != (b in s["primary"])
                edges.append({"a": a, "b": b, "subject": k, "type": "primary_link" if is_link else "co_mention",
                              "weight": round(s["idf"] * (1.0 if is_link else 0.5), 6)})
    collisions = [{"key": k, "docs": primary_docs[k]} for k in ambiguous]
    surface_collisions = [{"key": k, "surfaces": sorted(v)} for k, v in sorted(surfaces.items()) if len(v) > 1]
    content = {
        "schema": GRAPH_SCHEMA,
        "params": {"max_subject_doc_fraction": max_subject_doc_fraction, "min_subject_len": min_subject_len,
                   "max_df": max_df, "alias_count": len(alias_map)},
        "doc_ids": sorted(corpus),
        "subjects": subjects,
        "edges": edges,
        "ledger": {"ambiguous_primary_subjects": collisions, "hub_subjects": hubs,
                   "multi_surface_subjects": surface_collisions},
    }
    return {
        "content": content,
        "content_sha256": canonical_sha256(content),
        "build_stats": {"wall_s": round(time.perf_counter() - started, 6), "llm_calls": 0, "network_calls": 0,
                        "input_tokens": 0, "output_tokens": 0},
    }


def norm_key_text(text: str, alias_map: dict[str, str]) -> str:
    s = re.sub(r"[^a-z0-9]+", " ", text.lower())
    return re.sub(r"\s+", " ", s).strip()


def load_graph(path) -> dict:
    g = read_json(path)
    if not isinstance(g, dict) or "content" not in g or "content_sha256" not in g:
        raise InputError("graph file needs content and content_sha256")
    if canonical_sha256(g["content"]) != g["content_sha256"]:
        raise InputError("graph content digest mismatch: file was edited after build")
    if g["content"].get("schema") != GRAPH_SCHEMA:
        raise InputError("unsupported graph schema")
    return g


# ------------------------------------------------------------- reference retrievers

class Bm25:
    def __init__(self, corpus: dict[str, dict], k1: float = 1.5, b: float = 0.75):
        self.k1, self.b = k1, b
        self.tf, self.len, df = {}, {}, defaultdict(int)
        for did, d in corpus.items():
            toks = tokens(d["title"] + " " + d["title"] + " " + d["text"])
            counts: dict[str, int] = defaultdict(int)
            for t in toks:
                counts[t] += 1
            self.tf[did], self.len[did] = counts, len(toks)
            for t in counts:
                df[t] += 1
        n = len(corpus)
        self.avg = sum(self.len.values()) / n
        self.idf = {t: math.log(1 + (n - c + 0.5) / (c + 0.5)) for t, c in df.items()}

    def scores(self, query: str) -> dict[str, float]:
        qt = tokens(query)
        out = {}
        for did, counts in self.tf.items():
            s = 0.0
            for t in qt:
                f = counts.get(t, 0)
                if f:
                    s += self.idf[t] * f * (self.k1 + 1) / (f + self.k1 * (1 - self.b + self.b * self.len[did] / self.avg))
            if s > 0:
                out[did] = s
        return out


def rank(scores: dict[str, float], k: int) -> list[tuple[str, float]]:
    return sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))[:k]


def retrieve_flat(bm: Bm25, query: str, k: int) -> list[dict]:
    return [{"doc_id": d, "score": round(s, 6), "path": [d], "via": []} for d, s in rank(bm.scores(query), k)]


def retrieve_graph(bm: Bm25, graph: dict, corpus: dict[str, dict], query: str, k: int,
                   seed_n: int = 2, depth: int = 2, decay: float = 0.6) -> list[dict]:
    content = graph["content"]
    adj: dict[str, list[tuple[str, float, str]]] = defaultdict(list)
    for e in content["edges"]:
        adj[e["a"]].append((e["b"], e["weight"], e["subject"]))
        adj[e["b"]].append((e["a"], e["weight"], e["subject"]))
    w_ref = max([e["weight"] for e in content["edges"]] or [1.0])
    base = bm.scores(query)
    top = max(base.values()) if base else 1.0
    seeds = {d: s / top for d, s in rank(base, seed_n)}
    qnorm = " " + norm_key_text(query, {}) + " "
    for key, subj in sorted(content["subjects"].items()):
        if subj["primary"] and len(subj["primary"]) == 1 and f" {key} " in qnorm:
            seeds.setdefault(subj["primary"][0], 1.0)
    best: dict[str, tuple[float, list[str], list[str]]] = {d: (s, [d], []) for d, s in seeds.items()}
    frontier = dict(best)
    for _ in range(depth):
        nxt: dict[str, tuple[float, list[str], list[str]]] = {}
        for d, (s, path, via) in sorted(frontier.items()):
            for nb, w, subj in sorted(adj.get(d, [])):
                if nb in path:
                    continue
                cand = s * decay * min(1.0, w / w_ref)
                if cand > best.get(nb, (0.0,))[0] and cand > nxt.get(nb, (0.0,))[0]:
                    nxt[nb] = (cand, path + [nb], via + [subj])
        best.update(nxt)
        frontier = nxt
    ranked = sorted(best.items(), key=lambda kv: (-kv[1][0], kv[0]))[:k]
    return [{"doc_id": d, "score": round(s, 6), "path": p, "via": v} for d, (s, p, v) in ranked]


def cmd_run(args) -> int:
    corpus = load_corpus(args.corpus)
    queries = load_queries(args.queries)  # gold fields are never read below
    bm = Bm25(corpus)
    if args.system == "subject_graph" and not args.graph:
        raise InputError("subject_graph needs --graph")
    graph = load_graph(args.graph) if args.system == "subject_graph" else None
    lines = []
    for q in queries:
        started = time.perf_counter()
        if args.system == "flat_bm25":
            items = retrieve_flat(bm, q["text"], args.k)
        else:
            items = retrieve_graph(bm, graph, corpus, q["text"], args.k)
        lines.append(json.dumps({
            "system": args.name or args.system, "query_id": q["query_id"], "status": "ok", "abstained": False,
            "retrieved": items, "latency_ms": round((time.perf_counter() - started) * 1000, 3),
            "llm_calls": 0, "input_tokens": 0, "output_tokens": 0,
        }, sort_keys=True))
    write_text_atomic(args.out, "\n".join(lines) + "\n")
    print(f"wrote {len(lines)} records for {args.name or args.system} -> {args.out}")
    return 0


# ------------------------------------------------------------------------ scoring

def metrics_for(gold: list[str], retrieved: list[str], k: int) -> dict[str, float]:
    topk = retrieved[:k]
    g = set(gold)
    hit = [d for d in topk if d in g]
    first = next((i for i, d in enumerate(retrieved, 1) if d in g), None)
    dcg = sum(1.0 / math.log2(i + 1) for i, d in enumerate(topk, 1) if d in g)
    idcg = sum(1.0 / math.log2(i + 1) for i in range(1, min(len(g), k) + 1))
    return {
        "recall": len(set(hit)) / len(g),
        "all_gold": 1.0 if g <= set(topk) else 0.0,
        "mrr": 1.0 / first if first else 0.0,
        "ndcg": dcg / idcg if idcg else 0.0,
    }


def percentile(values: list[float], p: float) -> float:
    s = sorted(values)
    if not s:
        return float("nan")
    pos = (len(s) - 1) * p
    lo, hi = int(math.floor(pos)), int(math.ceil(pos))
    return s[lo] + (s[hi] - s[lo]) * (pos - lo)


def boot_ci(vals: list[float], rng: random.Random, n_boot: int, conf: float) -> list[float]:
    n = len(vals)
    means = sorted(sum(vals[rng.randrange(n)] for _ in range(n)) / n for _ in range(n_boot))
    a = (1 - conf) / 2
    return [means[int(a * (n_boot - 1))], means[int(math.ceil((1 - a) * (n_boot - 1)))]]


def paired_boot(diffs: list[float], rng: random.Random, n_boot: int, conf: float) -> dict:
    n = len(diffs)
    mean = sum(diffs) / n
    ci = boot_ci(diffs, rng, n_boot, conf)
    return {"n": n, "mean_pp": round(mean * 100, 3), "ci_pp": [round(ci[0] * 100, 3), round(ci[1] * 100, 3)]}


def load_runs(paths: list[str]) -> dict[str, dict[str, dict]]:
    runs: dict[str, dict[str, dict]] = defaultdict(dict)
    for p in paths:
        for row in read_jsonl(p):
            sysname, qid = row.get("system"), row.get("query_id")
            if not isinstance(sysname, str) or not isinstance(qid, str):
                raise InputError(f"{p}: run record needs string system and query_id")
            if qid in runs[sysname]:
                raise InputError(f"duplicate run record for ({sysname}, {qid})")
            runs[sysname][qid] = row
    return runs


def check_run_row(row: dict, corpus: dict[str, dict], k_max: int) -> None:
    sysname, qid = row["system"], row["query_id"]
    where = f"({sysname}, {qid})"
    if row.get("status") not in RUN_STATUSES:
        raise InputError(f"{where}: status must be one of {sorted(RUN_STATUSES)}")
    if not isinstance(row.get("abstained"), bool):
        raise InputError(f"{where}: abstained must be boolean")
    items = row.get("retrieved")
    if not isinstance(items, list):
        raise InputError(f"{where}: retrieved must be a list")
    seen = set()
    for it in items:
        did = it.get("doc_id") if isinstance(it, dict) else None
        if did not in corpus:
            raise InputError(f"{where}: retrieved doc_id {did!r} is not in the corpus")
        if did in seen:
            raise InputError(f"{where}: retrieved list repeats {did!r}")
        seen.add(did)
    if row["status"] != "ok" and items:
        raise InputError(f"{where}: non-ok status must have an empty retrieved list")
    for field in ("latency_ms", "llm_calls", "input_tokens", "output_tokens"):
        if not is_num(row.get(field)) or row[field] < 0:
            raise InputError(f"{where}: {field} must be a finite non-negative number")


def provenance_ok(item: dict, graph_content: dict) -> bool:
    path, via = item.get("path"), item.get("via")
    if not isinstance(path, list) or not path or path[-1] != item["doc_id"]:
        return False
    if len(path) == 1:
        return not via
    if not isinstance(via, list) or len(via) != len(path) - 1:
        return False
    subjects = graph_content["subjects"]
    for a, b, subj in zip(path, path[1:], via):
        s = subjects.get(subj)
        if not s or a not in s["docs"] or b not in s["docs"]:
            return False
    return True


def strata_of(q: dict) -> list[str]:
    if not q.get("answerable", True):
        return ["unanswerable"]
    h = q["hops"]
    names = ["answerable", f"hops_{min(h, 3)}{'+' if h >= 3 else ''}", "single_hop" if h == 1 else "multi_hop"]
    if isinstance(q.get("difficulty"), str):
        names.append(f"difficulty:{q['difficulty']}")
    return names


def validate_campaign(c: dict) -> None:
    if not isinstance(c, dict) or c.get("schema") != CAMPAIGN_SCHEMA:
        raise InputError(f"campaign schema must be {CAMPAIGN_SCHEMA!r}")
    systems = c.get("systems")
    if not isinstance(systems, dict) or len(systems) < 2:
        raise InputError("campaign needs at least a baseline and one candidate")
    base = c.get("baseline")
    if base not in systems:
        raise InputError("baseline must be a declared system")
    for name, spec in systems.items():
        if not isinstance(spec, dict) or not isinstance(spec.get("complexity_rank"), int):
            raise InputError(f"system {name!r} needs integer complexity_rank")
    for key in ("k", "n_boot", "seed", "min_queries"):
        if not isinstance(c.get(key), int) or isinstance(c.get(key), bool) or c[key] < 1:
            raise InputError(f"campaign.{key} must be a positive integer")
    conf = c.get("confidence")
    if not is_num(conf) or not 0.5 <= conf < 1:
        raise InputError("campaign.confidence must be in [0.5, 1)")
    for key in ("min_gain_pp", "max_single_hop_regression_pp", "max_latency_p95_ratio"):
        if not is_num(c.get(key)) or c[key] < 0:
            raise InputError(f"campaign.{key} must be a finite non-negative number")
    if not isinstance(c.get("frozen"), dict):
        raise InputError("campaign.frozen must hold corpus_sha256 and queries_sha256")


def score_campaign(campaign: dict, corpus_path, queries_path, run_paths, graph_path=None) -> dict:
    validate_campaign(campaign)
    frozen = campaign["frozen"]
    for key, path in (("corpus_sha256", corpus_path), ("queries_sha256", queries_path)):
        if frozen.get(key) != sha256_file(path):
            raise InputError(f"{key} does not match the file on disk; the campaign was not frozen against these bytes")
    corpus = load_corpus(corpus_path)
    queries = load_queries(queries_path)
    validate_gold(queries, corpus)
    qids = [q["query_id"] for q in queries]
    graph = None
    if graph_path:
        graph = load_graph(graph_path)
        if frozen.get("graph_sha256") and frozen["graph_sha256"] != graph["content_sha256"]:
            raise InputError("graph_sha256 does not match the graph content")
        if graph["content"]["doc_ids"] != sorted(corpus):
            raise InputError("graph was built from a different corpus")

    runs = load_runs(run_paths)
    systems = campaign["systems"]
    undeclared = sorted(set(runs) - set(systems))
    if undeclared:
        raise InputError(f"run records for undeclared systems: {undeclared}")
    k = campaign["k"]
    for name in systems:
        if name not in runs:
            raise InputError(f"declared system {name!r} has no run records")
        extra = sorted(set(runs[name]) - set(qids))
        if extra:
            raise InputError(f"{name}: records for unknown queries {extra[:3]}")
        missing = [q for q in qids if q not in runs[name]]
        if missing:
            raise InputError(f"{name}: missing records for {len(missing)} queries (first: {missing[0]}); timeouts must be recorded, not dropped")
        for row in runs[name].values():
            check_run_row(row, corpus, k)

    claim_violations: dict[str, list[str]] = defaultdict(list)
    for name, spec in systems.items():
        ledger = spec.get("index_ledger")
        if spec.get("claims_zero_offline_llm"):
            if not isinstance(ledger, dict) or not is_num(ledger.get("llm_calls")):
                raise InputError(f"{name}: claims_zero_offline_llm needs index_ledger.llm_calls from the call ledger")
            if ledger["llm_calls"] != 0 or ledger.get("input_tokens", 0) != 0 or ledger.get("output_tokens", 0) != 0:
                claim_violations[name].append("offline_llm_usage_nonzero")
        if spec.get("claims_zero_query_llm"):
            total = sum(r["llm_calls"] + r["input_tokens"] + r["output_tokens"] for r in runs[name].values())
            if total != 0:
                claim_violations[name].append("query_llm_usage_nonzero")

    by_id = {q["query_id"]: q for q in queries}
    per_q: dict[str, dict[str, dict]] = {name: {} for name in systems}
    for name in systems:
        for qid in qids:
            q, row = by_id[qid], runs[name][qid]
            ids = [it["doc_id"] for it in row["retrieved"]]
            rec = {"status": row["status"], "abstained": row["abstained"]}
            if q.get("answerable", True):
                rec.update(metrics_for(q["gold_chain"], ids, k))
            per_q[name][qid] = rec

    rng = random.Random(campaign["seed"])
    n_boot, conf = campaign["n_boot"], campaign["confidence"]
    strata: dict[str, list[str]] = defaultdict(list)
    for q in queries:
        for s in strata_of(q):
            strata[s].append(q["query_id"])

    reachable = None
    if graph is not None:
        parent = {d: d for d in corpus}

        def find(x):
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        for e in graph["content"]["edges"]:
            parent[find(e["a"])] = find(e["b"])
        reachable = {q["query_id"]: len({find(d) for d in q["gold_chain"]}) == 1
                     for q in queries if q.get("answerable", True)}

    report: dict = {"schema": "multihop-retrieval-scorecard/v1", "campaign_id": campaign.get("campaign_id"),
                    "k": k, "n_queries": len(qids), "systems": {}, "paired": {}, "claim_violations": dict(claim_violations)}
    for name in systems:
        sysrep: dict = {"strata": {}, "statuses": defaultdict(int)}
        for row in runs[name].values():
            sysrep["statuses"][row["status"]] += 1
        sysrep["statuses"] = dict(sysrep["statuses"])
        lat = [runs[name][q]["latency_ms"] for q in qids]
        sysrep["latency_ms"] = {"p50": round(percentile(lat, 0.5), 3), "p95": round(percentile(lat, 0.95), 3)}
        sysrep["usage"] = {key: sum(runs[name][q][key] for q in qids) for key in ("llm_calls", "input_tokens", "output_tokens")}
        sysrep["index_ledger"] = systems[name].get("index_ledger")
        for s, ids in sorted(strata.items()):
            if s == "unanswerable":
                ab = [1.0 if per_q[name][q]["abstained"] else 0.0 for q in ids]
                sysrep["strata"][s] = {"n": len(ids), "abstention_rate": round(sum(ab) / len(ab), 4)}
                continue
            cell = {"n": len(ids)}
            for m in ("recall", "all_gold", "mrr", "ndcg"):
                vals = [per_q[name][q][m] for q in ids]
                ci = boot_ci(vals, rng, n_boot, conf)
                cell[m] = {"mean": round(sum(vals) / len(vals), 4), "ci": [round(ci[0], 4), round(ci[1], 4)]}
            sysrep["strata"][s] = cell
        if graph is not None:
            checked = valid = 0
            for q in qids:
                for it in runs[name][q]["retrieved"]:
                    if len(it.get("path", [])) > 1 or it.get("via"):
                        checked += 1
                        valid += 1 if provenance_ok(it, graph["content"]) else 0
            sysrep["provenance"] = {"expanded_items": checked, "valid": valid,
                                    "valid_rate": round(valid / checked, 4) if checked else None}
            if reachable is not None:
                miss = [q for q in strata.get("multi_hop", []) if per_q[name][q]["all_gold"] == 0]
                sysrep["multi_hop_misses"] = {"total": len(miss),
                                              "graph_cannot_reach": sum(1 for q in miss if not reachable[q]),
                                              "graph_reaches_but_run_missed": sum(1 for q in miss if reachable[q])}
        report["systems"][name] = sysrep
    if reachable is not None:
        mh = strata.get("multi_hop", [])
        report["graph_reachability"] = {"multi_hop_n": len(mh), "reachable": sum(1 for q in mh if reachable[q]),
                                        "unreachable_queries": [q for q in mh if not reachable[q]][:10]}

    base = campaign["baseline"]
    # A failed baseline query scores zero, which would inflate every candidate's gain.
    base_failed = len(qids) - report["systems"][base]["statuses"].get("ok", 0)
    verdicts: dict[str, dict] = {}
    for name in systems:
        if name == base:
            continue
        paired = {}
        for s in ("multi_hop", "single_hop", "hops_2", "hops_3+"):
            ids = strata.get(s, [])
            if not ids:
                continue
            diffs = [per_q[name][q]["all_gold"] - per_q[base][q]["all_gold"] for q in ids]
            paired[s] = paired_boot(diffs, rng, n_boot, conf)
        report["paired"][name] = paired
        reasons, gates = [], {}
        multi = paired.get("multi_hop")
        if not multi or multi["n"] < campaign["min_queries"]:
            verdict = "not_decision_grade"
            reasons.append(f"multi_hop n={multi['n'] if multi else 0} < min_queries={campaign['min_queries']}")
        elif base_failed:
            verdict = "not_decision_grade"
            reasons.append(f"baseline has {base_failed} non-ok queries; fix or rerun it before comparing")
        else:
            gates["primary_gain"] = multi["ci_pp"][0] > campaign["min_gain_pp"]
            sh = paired.get("single_hop")
            if sh and sh["n"] >= campaign["min_queries"]:
                gates["single_hop_no_regression"] = sh["mean_pp"] >= -campaign["max_single_hop_regression_pp"]
            else:
                gates["single_hop_no_regression"] = False
                reasons.append("single-hop control stratum is below min_queries; regression is unmeasured")
            bl, cl = report["systems"][base]["latency_ms"]["p95"], report["systems"][name]["latency_ms"]["p95"]
            gates["latency_p95_ratio"] = cl <= bl * campaign["max_latency_p95_ratio"]
            gates["claims_hold"] = name not in claim_violations
            if graph is not None and "provenance" in report["systems"][name] and report["systems"][name]["provenance"]["valid_rate"] is not None:
                gates["provenance_valid"] = report["systems"][name]["provenance"]["valid_rate"] == 1.0
            gates["no_failed_queries"] = report["systems"][name]["statuses"].get("ok", 0) == len(qids)
            non_primary_failed = [g for g, ok in gates.items() if g != "primary_gain" and not ok]
            if gates["primary_gain"] and not non_primary_failed:
                verdict = "adopt"
            elif gates["primary_gain"]:
                verdict = "gate_failed"
                reasons += [f"gate failed: {g}" for g in non_primary_failed]
            elif multi["ci_pp"][1] < 0:
                verdict = "keep_baseline"
                reasons.append("candidate is worse than the baseline on multi-hop all-gold")
            else:
                verdict = "inconclusive"
                reasons.append("multi-hop gain interval does not clear min_gain_pp")
        verdicts[name] = {"verdict": verdict, "gates": gates, "reasons": reasons + [f"claim violation: {v}" for v in claim_violations.get(name, [])]}
    report["verdicts"] = verdicts
    adopt = sorted((n for n, v in verdicts.items() if v["verdict"] == "adopt"), key=lambda n: (systems[n]["complexity_rank"], n))
    report["decision"] = {"adopt": adopt[0]} if adopt else {"keep_baseline": base}

    examples: dict[str, dict] = {}
    for name in verdicts:
        lost = [q for q in qids if by_id[q].get("answerable", True) and per_q[base][q]["all_gold"] == 1 and per_q[name][q]["all_gold"] == 0]
        won = [q for q in qids if by_id[q].get("answerable", True) and per_q[base][q]["all_gold"] == 0 and per_q[name][q]["all_gold"] == 1]
        def brief(q):
            return {"query_id": q, "gold_chain": by_id[q].get("gold_chain"),
                    "baseline_top": [i["doc_id"] for i in runs[base][q]["retrieved"]][:k],
                    "candidate_top": [i["doc_id"] for i in runs[name][q]["retrieved"]][:k]}
        examples[name] = {"regressions": [brief(q) for q in lost[:3]], "rescues": [brief(q) for q in won[:3]]}
    report["examples"] = examples
    report["notes"] = ["Intervals resample queries only; retriever and corpus variation are not in them.",
                       "Retrieval metrics are not answer quality: pair a decision with a reader-level check before shipping."]
    return report


def render_markdown(rep: dict) -> str:
    out = [f"# Multi-hop retrieval scorecard ({rep.get('campaign_id')})", "",
           f"k={rep['k']}, queries={rep['n_queries']}", "",
           f"**Decision:** {json.dumps(rep['decision'])}", ""]
    if rep.get("graph_reachability"):
        out.insert(-1, f"Graph reachability of multi-hop gold chains: {json.dumps(rep['graph_reachability'])}")
    for name, v in rep["verdicts"].items():
        out.append(f"- `{name}`: **{v['verdict']}**; gates={json.dumps(v['gates'])}; " + ("; ".join(v["reasons"]) or "no issues"))
    out.append("")
    for name, s in rep["systems"].items():
        out.append(f"## {name}")
        out.append(f"latency p50/p95 ms: {s['latency_ms']['p50']}/{s['latency_ms']['p95']}; usage: {json.dumps(s['usage'])}; statuses: {json.dumps(s['statuses'])}")
        if s.get("index_ledger"):
            out.append(f"index ledger: {json.dumps(s['index_ledger'])}")
        if s.get("provenance"):
            out.append(f"provenance: {json.dumps(s['provenance'])}")
        if s.get("multi_hop_misses"):
            out.append(f"multi-hop misses by cause: {json.dumps(s['multi_hop_misses'])}")
        for stratum, cell in s["strata"].items():
            if "all_gold" in cell:
                out.append(f"- {stratum} (n={cell['n']}): all_gold={cell['all_gold']['mean']} {cell['all_gold']['ci']}, recall={cell['recall']['mean']}, mrr={cell['mrr']['mean']}, ndcg={cell['ndcg']['mean']}")
            else:
                out.append(f"- {stratum} (n={cell['n']}): abstention_rate={cell['abstention_rate']}")
        out.append("")
    out.append("## Paired all-gold difference vs baseline (percentage points)")
    for name, paired in rep["paired"].items():
        for stratum, p in paired.items():
            out.append(f"- `{name}` {stratum}: {p['mean_pp']} {p['ci_pp']} (n={p['n']})")
    out.append("")
    for name, ex in rep["examples"].items():
        out.append(f"## Failure and rescue examples: {name}")
        for kind in ("regressions", "rescues"):
            for e in ex[kind]:
                out.append(f"- {kind[:-1]} {e['query_id']}: gold={e['gold_chain']} baseline={e['baseline_top']} candidate={e['candidate_top']}")
    out.append("")
    out.extend(f"> {n}" for n in rep["notes"])
    return "\n".join(out) + "\n"


def cmd_score(args) -> int:
    report = score_campaign(read_json(args.campaign), args.corpus, args.queries, args.runs, args.graph)
    text = render_markdown(report) if args.format == "markdown" else json.dumps(report, indent=2, sort_keys=True) + "\n"
    if args.output:
        write_text_atomic(args.output, text)
    else:
        sys.stdout.write(text)
        sys.stdout.flush()
    return 0


def cmd_digest(args) -> int:
    for p in args.files:
        print(f"{sha256_file(p)}  {p}")
    return 0


def cmd_build_graph(args) -> int:
    corpus = load_corpus(args.corpus)
    aliases = read_json(args.aliases) if args.aliases else None
    graph = build_graph(corpus, aliases, args.max_subject_doc_fraction)
    write_text_atomic(args.out, json.dumps(graph, indent=1, sort_keys=True) + "\n")
    c = graph["content"]
    print(f"graph: {len(c['subjects'])} subjects, {len(c['edges'])} edges, sha256={graph['content_sha256']}, llm_calls=0")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("digest"); d.add_argument("files", nargs="+"); d.set_defaults(fn=cmd_digest)
    b = sub.add_parser("build-graph"); b.add_argument("--corpus", required=True); b.add_argument("--aliases")
    b.add_argument("--max-subject-doc-fraction", type=float, default=0.25); b.add_argument("--out", required=True)
    b.set_defaults(fn=cmd_build_graph)
    r = sub.add_parser("run"); r.add_argument("--corpus", required=True); r.add_argument("--queries", required=True)
    r.add_argument("--system", choices=["flat_bm25", "subject_graph"], required=True); r.add_argument("--graph")
    r.add_argument("--name"); r.add_argument("--k", type=int, default=10); r.add_argument("--out", required=True)
    r.set_defaults(fn=cmd_run)
    s = sub.add_parser("score"); s.add_argument("--campaign", required=True); s.add_argument("--corpus", required=True)
    s.add_argument("--queries", required=True); s.add_argument("--runs", nargs="+", required=True)
    s.add_argument("--graph"); s.add_argument("--format", choices=["json", "markdown"], default="json")
    s.add_argument("--output"); s.set_defaults(fn=cmd_score)
    args = ap.parse_args(argv)
    try:
        code = args.fn(args)
        sys.stdout.flush()
        return code
    except InputError as exc:
        print(f"invalid: {exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"invalid: I/O failure: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
