#!/usr/bin/env python3
"""Validate and run read-only QA evaluations against an MCP server.

Subcommands
  validate EVAL.xml            Offline lint of the evaluation file (no network, no model).
  run EVAL.xml ...             Connect to ONE MCP server, expose only read-only tools to a
                               model, score ten question/answer pairs, write a report.

Design rules (each one fixes a failure of the simple upstream harness this skill adapts):
  * every tool_use block in a model turn gets a tool_result, in order;
  * the agent loop has a turn cap and a per-call timeout;
  * tools are exposed only when the server marks them readOnlyHint=true or the operator
    names them with --allow-tool, and calls to any other tool are refused here as well;
  * the model name is mandatory (model ids go stale; there is no default);
  * server secrets travel by environment-variable NAME (--env-from, --header-from-env),
    never as values on the command line, and are never written to the report;
  * an empty or missing model answer is scored "no_answer", never an exception.

Works with the mcp Python SDK 1.x and 2.x client APIs (the field names differ: inputSchema
vs input_schema, isError vs is_error, readOnlyHint vs read_only_hint).
Requires Python 3.10+. `mcp` and `anthropic` are imported lazily, only by `run`.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
import time
import xml.etree.ElementTree as ET
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Awaitable, Callable

EXIT_OK, EXIT_FAIL, EXIT_USAGE = 0, 1, 2

TOOL_NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
WRITE_VERB_RE = re.compile(
    r"^\s*(?:please\s+)?(?:create|delete|remove|update|modify|edit|write|send|post|add|archive|"
    r"assign|close|reopen|merge|move|rename|set|publish|upload|invite|approve)\b",
    re.IGNORECASE,
)
UNSTABLE_RE = re.compile(
    r"\b(currently|right now|at the moment|today|latest|most recent|newest|as of now|open (?:issues|tickets|prs))\b",
    re.IGNORECASE,
)

SYSTEM_PROMPT = """You are answering a question using only the tools provided. They are read-only.
Work step by step with the tools; make small, targeted calls and use pagination.
When you are done, reply with exactly these tags:
<summary>the tool calls you made, in order, and how they led to the answer</summary>
<feedback>specific, actionable feedback on the tools: names, parameter descriptions, defaults, output size, error messages, anything that cost you extra calls</feedback>
<response>ONLY the final answer, in exactly the format the question asks for</response>
If you cannot find the answer with these tools, answer <response>NOT_FOUND</response>."""


class EvalFileError(Exception):
    """The evaluation file cannot be trusted or parsed."""


# --------------------------------------------------------------------------- file handling


def parse_eval(path: Path) -> list[dict[str, str]]:
    """Parse an evaluation XML file. Fails closed: any malformed shape raises EvalFileError."""
    try:
        raw = Path(path).read_bytes()
    except OSError as exc:
        raise EvalFileError(f"cannot read {path}: {exc}") from exc
    head = raw.lower()
    if b"<!doctype" in head or b"<!entity" in head:
        raise EvalFileError("DOCTYPE/ENTITY declarations are not allowed in evaluation files")
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        raise EvalFileError(f"XML parse error: {exc}") from exc
    if root.tag != "evaluation":
        raise EvalFileError(f"root element must be <evaluation>, found <{root.tag}>")
    pairs: list[dict[str, str]] = []
    for index, child in enumerate(root, start=1):
        if child.tag != "qa_pair":
            raise EvalFileError(f"unexpected element <{child.tag}> at position {index}")
        questions = child.findall("question")
        answers = child.findall("answer")
        if len(questions) != 1 or len(answers) != 1:
            raise EvalFileError(f"qa_pair {index} needs exactly one <question> and one <answer>")
        question = (questions[0].text or "").strip()
        answer = (answers[0].text or "").strip()
        if not question or not answer:
            raise EvalFileError(f"qa_pair {index} has an empty question or answer")
        pairs.append({"question": question, "answer": answer})
    if not pairs:
        raise EvalFileError("no <qa_pair> elements found")
    return pairs


def normalize(text: str | None) -> str:
    """Whitespace-normalised, case-sensitive form used for exact-match scoring."""
    return " ".join((text or "").split())


def lint_pairs(pairs: list[dict[str, str]], expected_count: int | None = 10) -> dict[str, Any]:
    """Return {'errors': [...], 'warnings': [...]} for a parsed evaluation."""
    errors: list[str] = []
    warnings: list[str] = []
    if expected_count is not None and len(pairs) != expected_count:
        errors.append(f"expected {expected_count} qa_pair elements, found {len(pairs)}")
    seen: dict[str, int] = {}
    for i, pair in enumerate(pairs, start=1):
        q, a = pair["question"], pair["answer"]
        key = normalize(q).lower()
        if key in seen:
            errors.append(f"qa_pair {i} repeats the question of qa_pair {seen[key]}")
        seen[key] = i
        if "\n" in a or len(a) > 200:
            errors.append(f"qa_pair {i}: answer must be one short verifiable value (single line, <=200 chars)")
        if WRITE_VERB_RE.search(q):
            errors.append(f"qa_pair {i}: question opens with a write-style instruction; evaluations must be read-only")
        if len(a) >= 3 and a.lower() in q.lower():
            errors.append(f"qa_pair {i}: the answer text appears inside the question")
        if UNSTABLE_RE.search(q):
            warnings.append(f"qa_pair {i}: time-relative wording may make the answer unstable")
        if a.count(",") >= 2 or a.startswith("["):
            warnings.append(f"qa_pair {i}: list-like answer; exact string comparison will be brittle")
        if "format" not in q.lower() and re.search(r"\d{4}[-/]\d{2}[-/]\d{2}|\bdate\b|\btime\b", a + " " + q, re.IGNORECASE):
            warnings.append(f"qa_pair {i}: date/time answer without an explicit format instruction in the question")
    return {"errors": errors, "warnings": warnings}


# --------------------------------------------------------------------------- tool selection


def _get(obj: Any, *names: str, default: Any = None) -> Any:
    """Read the first present attribute/key; supports SDK 1.x camelCase and 2.x snake_case."""
    for name in names:
        if isinstance(obj, dict):
            if name in obj and obj[name] is not None:
                return obj[name]
        else:
            value = getattr(obj, name, None)
            if value is not None:
                return value
    return default


def describe_tool(tool: Any) -> dict[str, Any]:
    annotations = _get(tool, "annotations")
    return {
        "name": _get(tool, "name"),
        "description": _get(tool, "description", default="") or "",
        "input_schema": _get(tool, "inputSchema", "input_schema", default={"type": "object", "properties": {}}),
        "read_only": bool(_get(annotations, "readOnlyHint", "read_only_hint", default=False)) if annotations is not None else False,
        "destructive": _get(annotations, "destructiveHint", "destructive_hint") if annotations is not None else None,
    }


def select_tools(tools: list[dict[str, Any]], allow: set[str]) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """Split server tools into (exposed to the model, excluded with a reason)."""
    exposed: list[dict[str, Any]] = []
    excluded: list[dict[str, str]] = []
    for tool in tools:
        name = tool["name"]
        if not TOOL_NAME_RE.match(name or ""):
            excluded.append({"name": str(name), "reason": "name does not match ^[A-Za-z0-9_-]{1,64}$ required by the model API"})
        elif tool["read_only"] or name in allow:
            exposed.append({"name": name, "description": tool["description"], "input_schema": tool["input_schema"]})
        else:
            excluded.append({"name": name, "reason": "not marked readOnlyHint=true and not named by --allow-tool"})
    return exposed, excluded


# --------------------------------------------------------------------------- agent loop


def result_text(result: Any, limit: int) -> tuple[str, bool, bool]:
    """Flatten an MCP CallToolResult to text. Returns (text, is_error, truncated)."""
    is_error = bool(_get(result, "isError", "is_error", default=False))
    parts: list[str] = []
    for block in _get(result, "content", default=[]) or []:
        text = _get(block, "text")
        parts.append(text if isinstance(text, str) else f"[non-text content: {_get(block, 'type', default='unknown')}]")
    text = "\n".join(parts)
    truncated = len(text) > limit
    if truncated:
        text = text[:limit] + f"\n[truncated {len(text) - limit} characters; narrow the query or paginate]"
    return text, is_error, truncated


def _block_type(block: Any) -> str | None:
    return _get(block, "type")


def extract_tag(text: str | None, tag: str) -> str | None:
    matches = re.findall(rf"<{tag}>(.*?)</{tag}>", text or "", re.DOTALL)
    return matches[-1].strip() if matches else None


ModelCreate = Callable[..., Any]
ToolCaller = Callable[[str, dict[str, Any]], Awaitable[Any]]


async def agent_loop(
    create: ModelCreate,
    model: str,
    question: str,
    tools: list[dict[str, Any]],
    call_tool: ToolCaller,
    *,
    max_turns: int = 20,
    max_tokens: int = 4096,
    tool_timeout: float = 60.0,
    result_limit: int = 50_000,
) -> dict[str, Any]:
    """Run one question to completion or to a hard stop. Never raises for model/tool faults."""
    exposed = {t["name"] for t in tools}
    messages: list[dict[str, Any]] = [{"role": "user", "content": question}]
    calls: list[dict[str, Any]] = []
    outcome: dict[str, Any] = {"final_text": None, "stop": "end_turn", "turns": 0, "error": None}
    for turn in range(1, max_turns + 1):
        outcome["turns"] = turn
        try:
            response = await asyncio.to_thread(
                create, model=model, max_tokens=max_tokens, system=SYSTEM_PROMPT, messages=messages, tools=tools
            )
        except Exception as exc:  # noqa: BLE001 - provider faults must not abort the whole run
            outcome.update(stop="model_error", error=f"{type(exc).__name__}: {exc}")
            break
        content = list(_get(response, "content", default=[]) or [])
        stop_reason = _get(response, "stop_reason")
        messages.append({"role": "assistant", "content": content})
        tool_uses = [b for b in content if _block_type(b) == "tool_use"]
        if not tool_uses:
            outcome["final_text"] = "".join(_get(b, "text", default="") or "" for b in content if _block_type(b) == "text") or None
            outcome["stop"] = stop_reason or "end_turn"
            break
        results = []
        for block in tool_uses:  # EVERY tool_use block must be answered, in order
            name, args, block_id = _get(block, "name"), _get(block, "input", default={}) or {}, _get(block, "id")
            started = time.monotonic()
            record = {"name": name, "arguments": args, "is_error": False, "truncated": False, "result_chars": 0, "refused": False, "seconds": 0.0}
            if name not in exposed:
                text, record["is_error"], record["refused"] = f"Error: tool {name!r} is not available in this evaluation.", True, True
            else:
                try:
                    raw = await asyncio.wait_for(call_tool(name, args), timeout=tool_timeout)
                    text, record["is_error"], record["truncated"] = result_text(raw, result_limit)
                except asyncio.TimeoutError:
                    text, record["is_error"] = f"Error: tool {name!r} timed out after {tool_timeout:g}s.", True
                except Exception as exc:  # noqa: BLE001
                    text, record["is_error"] = f"Error: tool {name!r} failed: {type(exc).__name__}: {exc}", True
            record["seconds"] = round(time.monotonic() - started, 3)
            record["result_chars"] = len(text)
            record["preview"] = text[:500]
            calls.append(record)
            results.append({"type": "tool_result", "tool_use_id": block_id, "content": text, **({"is_error": True} if record["is_error"] else {})})
        messages.append({"role": "user", "content": results})
    else:
        outcome["stop"] = "turn_limit"
    outcome["calls"] = calls
    return outcome


def score_task(expected: str, outcome: dict[str, Any]) -> dict[str, Any]:
    answer = extract_tag(outcome.get("final_text"), "response")
    if outcome["stop"] in ("turn_limit", "model_error"):
        status = outcome["stop"]
    elif answer is None or answer == "":
        status = "no_answer"
    elif normalize(answer) == normalize(expected):
        status = "correct"
    else:
        status = "incorrect"
    return {
        "status": status,
        "actual": answer,
        "summary": extract_tag(outcome.get("final_text"), "summary"),
        "feedback": extract_tag(outcome.get("final_text"), "feedback"),
    }


async def run_pairs(
    pairs: list[dict[str, str]],
    create: ModelCreate,
    model: str,
    tools: list[dict[str, Any]],
    call_tool: ToolCaller,
    **loop_kwargs: Any,
) -> list[dict[str, Any]]:
    results = []
    for index, pair in enumerate(pairs, start=1):
        started = time.monotonic()
        outcome = await agent_loop(create, model, pair["question"], tools, call_tool, **loop_kwargs)
        scored = score_task(pair["answer"], outcome)
        results.append(
            {
                "index": index,
                "question": pair["question"],
                "expected": pair["answer"],
                **scored,
                "turns": outcome["turns"],
                "error": outcome["error"],
                "tool_calls": outcome["calls"],
                "seconds": round(time.monotonic() - started, 3),
            }
        )
    return results


# --------------------------------------------------------------------------- reporting


def summarize(results: list[dict[str, Any]], excluded: list[dict[str, str]]) -> dict[str, Any]:
    total = len(results)
    counts: dict[str, int] = {}
    per_tool: dict[str, dict[str, int]] = {}
    for r in results:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
        for call in r["tool_calls"]:
            stats = per_tool.setdefault(call["name"], {"calls": 0, "errors": 0, "refused": 0, "truncated": 0})
            stats["calls"] += 1
            stats["errors"] += int(call["is_error"])
            stats["refused"] += int(call["refused"])
            stats["truncated"] += int(call["truncated"])
    correct = counts.get("correct", 0)
    return {
        "total": total,
        "correct": correct,
        "accuracy": round(correct / total, 4) if total else 0.0,
        "status_counts": counts,
        "total_tool_calls": sum(len(r["tool_calls"]) for r in results),
        "tools": per_tool,
        "excluded_tools": excluded,
    }


def render_markdown(summary: dict[str, Any], results: list[dict[str, Any]], meta: dict[str, Any]) -> str:
    lines = [
        "# MCP evaluation report",
        "",
        f"- Model: `{meta['model']}`  |  Server tools exposed: {meta['exposed']}  |  Excluded: {len(summary['excluded_tools'])}",
        f"- Accuracy: **{summary['correct']}/{summary['total']}** ({summary['accuracy'] * 100:.0f}%)  |  Status counts: {json.dumps(summary['status_counts'], sort_keys=True)}",
        f"- Total tool calls: {summary['total_tool_calls']}  |  Single run, task-sampling only: no confidence interval is implied.",
        "",
        "## Tools excluded from the model",
    ]
    lines += [f"- `{t['name']}`: {t['reason']}" for t in summary["excluded_tools"]] or ["- none"]
    lines += ["", "## Tool usage", ""]
    lines += [
        f"- `{n}`: {s['calls']} calls, {s['errors']} errors, {s['truncated']} truncated, {s['refused']} refused"
        for n, s in sorted(summary["tools"].items())
    ] or ["- no tool calls"]
    lines += ["", "## Tasks"]
    for r in results:
        lines += [
            "",
            f"### Task {r['index']}: {r['status']}",
            f"- Question: {r['question']}",
            f"- Expected: `{r['expected']}`  |  Actual: `{r['actual']}`",
            f"- Turns: {r['turns']}  |  Tool calls: {len(r['tool_calls'])}  |  {r['seconds']}s",
        ]
        if r["error"]:
            lines.append(f"- Error: {r['error']}")
        if r["feedback"]:
            lines += ["- Model feedback on the tools:", "", "  " + r["feedback"].replace("\n", "\n  ")]
    lines += [
        "",
        "## Reading this report",
        "- A failed task is evidence about the tool design OR about the question; re-solve the question by hand before editing tools.",
        "- `no_answer`, `turn_limit` and `model_error` are not wrong answers; fix the harness or the tool output size first.",
    ]
    return "\n".join(lines) + "\n"


def write_private(path: Path, text: str) -> None:
    """Write a report with mode 0600 (it may quote server data)."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(text)
    os.chmod(path, 0o600)


# --------------------------------------------------------------------------- MCP connection


@asynccontextmanager
async def open_session(args: argparse.Namespace):
    """Yield an initialised mcp ClientSession (stdio subprocess or Streamable HTTP)."""
    try:
        from mcp import ClientSession, StdioServerParameters
    except ImportError as exc:
        raise SystemExit("the `mcp` package is required for `run` (pip install mcp)") from exc
    if args.stdio_command:
        from mcp.client.stdio import stdio_client

        env = {}
        for name in args.env_from or []:
            if name not in os.environ:
                raise SystemExit(f"--env-from {name}: variable is not set in this shell")
            env[name] = os.environ[name]
        params = StdioServerParameters(command=args.stdio_command, args=list(args.arg or []), env=env or None)
        async with stdio_client(params) as streams:
            async with ClientSession(streams[0], streams[1]) as session:
                await session.initialize()
                yield session
    else:
        from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

        headers = {}
        for item in args.header_from_env or []:
            header, _, var = item.partition("=")
            if not header or not var or var not in os.environ:
                raise SystemExit(f"--header-from-env {item!r}: use HEADER=ENV_VAR_NAME with the variable set")
            headers[header.strip()] = os.environ[var]
        async with create_mcp_http_client(headers=headers or None) as http_client:
            async with streamable_http_client(args.url, http_client=http_client) as streams:
                async with ClientSession(streams[0], streams[1]) as session:
                    await session.initialize()
                    yield session


async def list_all_tools(session: Any) -> list[dict[str, Any]]:
    from mcp.types import PaginatedRequestParams

    tools: list[dict[str, Any]] = []
    cursor = None
    for _ in range(100):  # hard page cap
        listing = await session.list_tools(params=PaginatedRequestParams(cursor=cursor) if cursor else None)
        tools += [describe_tool(t) for t in _get(listing, "tools", default=[])]
        cursor = _get(listing, "nextCursor", "next_cursor")
        if not cursor:
            break
    return tools


def make_anthropic_create() -> ModelCreate:
    try:
        import anthropic
    except ImportError as exc:
        raise SystemExit("the `anthropic` package is required for `run` (pip install anthropic)") from exc
    if not os.environ.get("ANTHROPIC_API_KEY"):
        raise SystemExit("ANTHROPIC_API_KEY is not set; use a least-privilege key reserved for evaluation")
    return anthropic.Anthropic().messages.create


# --------------------------------------------------------------------------- CLI


def cmd_validate(args: argparse.Namespace) -> int:
    try:
        pairs = parse_eval(Path(args.eval_file))
    except EvalFileError as exc:
        print(json.dumps({"ok": False, "errors": [str(exc)], "warnings": [], "count": 0}, indent=2))
        return EXIT_FAIL
    lint = lint_pairs(pairs, None if args.any_count else 10)
    ok = not lint["errors"]
    print(json.dumps({"ok": ok, "count": len(pairs), **lint}, indent=2))
    sys.stdout.flush()
    return EXIT_OK if ok else EXIT_FAIL


async def cmd_run_async(args: argparse.Namespace, create: ModelCreate | None = None) -> int:
    pairs = parse_eval(Path(args.eval_file))
    lint = lint_pairs(pairs, None if args.any_count else 10)
    if lint["errors"]:
        print(json.dumps({"ok": False, **lint}, indent=2), file=sys.stderr)
        return EXIT_FAIL
    create = create or make_anthropic_create()
    async with open_session(args) as session:
        all_tools = await list_all_tools(session)
        exposed, excluded = select_tools(all_tools, set(args.allow_tool or []))
        if not exposed:
            print("No read-only tools to expose. Mark tools readOnlyHint=true or pass --allow-tool NAME.", file=sys.stderr)
            return EXIT_FAIL

        async def call_tool(name: str, arguments: dict[str, Any]) -> Any:
            return await session.call_tool(name, arguments)

        results = await run_pairs(
            pairs, create, args.model, exposed, call_tool,
            max_turns=args.max_turns, max_tokens=args.max_tokens, tool_timeout=args.tool_timeout, result_limit=args.max_result_chars,
        )
    if not args.include_results:
        for r in results:
            for call in r["tool_calls"]:
                call.pop("preview", None)
    summary = summarize(results, excluded)
    meta = {"model": args.model, "exposed": len(exposed)}
    if args.output_json:
        write_private(Path(args.output_json), json.dumps({"meta": meta, "summary": summary, "results": results}, indent=2, ensure_ascii=False))
    markdown = render_markdown(summary, results, meta)
    if args.output_md:
        write_private(Path(args.output_md), markdown)
    else:
        print(markdown)
    return EXIT_OK


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)

    v = sub.add_parser("validate", help="lint an evaluation XML file offline")
    v.add_argument("eval_file")
    v.add_argument("--any-count", action="store_true", help="do not require exactly ten qa_pair elements")
    v.set_defaults(func=cmd_validate)

    r = sub.add_parser("run", help="run the evaluation against one MCP server")
    r.add_argument("eval_file")
    r.add_argument("--model", required=True, help="model id; mandatory, no default (ids go stale)")
    target = r.add_mutually_exclusive_group(required=True)
    target.add_argument("--stdio-command", help="command that launches a local server over stdio")
    target.add_argument("--url", help="Streamable HTTP endpoint of an already running server")
    r.add_argument("--arg", action="append", help="argument for --stdio-command (repeatable)")
    r.add_argument("--env-from", action="append", metavar="NAME", help="forward this environment variable NAME to the stdio server")
    r.add_argument("--header-from-env", action="append", metavar="HEADER=ENV_VAR", help="HTTP header whose value is read from ENV_VAR")
    r.add_argument("--allow-tool", action="append", metavar="NAME", help="expose a tool that lacks readOnlyHint=true (you vouch it is read-only)")
    r.add_argument("--max-turns", type=int, default=20)
    r.add_argument("--max-tokens", type=int, default=4096)
    r.add_argument("--tool-timeout", type=float, default=60.0)
    r.add_argument("--max-result-chars", type=int, default=50_000)
    r.add_argument("--include-results", action="store_true", help="keep 500-char previews of tool results in the JSON report")
    r.add_argument("--any-count", action="store_true")
    r.add_argument("--output-json")
    r.add_argument("--output-md")
    r.add_argument("--i-confirm-sandbox", action="store_true", required=True,
                   help="required: the server points at disposable/sandbox data with a least-privilege credential")
    r.set_defaults(func=None)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "validate":
            return args.func(args)
        return asyncio.run(cmd_run_async(args))
    except EvalFileError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_FAIL
    except BrokenPipeError:
        return EXIT_FAIL


if __name__ == "__main__":
    sys.exit(main())
