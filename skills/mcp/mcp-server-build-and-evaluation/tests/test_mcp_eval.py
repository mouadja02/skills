"""Offline tests for scripts/mcp_eval.py. Run: python -W error::ResourceWarning -m unittest discover -s tests -v

Pure-logic tests need only the standard library. Integration tests need the `mcp` package
(1.x or 2.x) and are skipped, with a visible reason, when it is absent. No network, no
credentials, no model: the model is a scripted stub.
"""

import argparse
import asyncio
import contextlib
import importlib.util
import io
import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import mcp_eval as ev  # noqa: E402

FIXTURE = ROOT / "tests" / "fixtures" / "notes_server.py"
HAS_MCP = importlib.util.find_spec("mcp") is not None


def ten_pairs(**overrides):
    pairs = [
        {"question": f"Which owner has the most notes created before 202{i % 5}? Answer with the owner name only (variant {i}).", "answer": f"owner{i}"}
        for i in range(10)
    ]
    pairs[0].update(overrides)
    return pairs


def write_xml(directory, pairs, raw=None):
    path = Path(directory) / "eval.xml"
    if raw is not None:
        path.write_text(raw, encoding="utf-8")
        return path
    body = "".join(f"<qa_pair><question>{p['question']}</question><answer>{p['answer']}</answer></qa_pair>" for p in pairs)
    path.write_text(f"<evaluation>{body}</evaluation>", encoding="utf-8")
    return path


def text_block(text):
    return {"type": "text", "text": text}


def tool_use(block_id, name, **args):
    return {"type": "tool_use", "id": block_id, "name": name, "input": args}


class Script:
    """Scripted stand-in for anthropic.messages.create; records every request."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.requests = []

    def __call__(self, **kwargs):
        self.requests.append(json.loads(json.dumps(kwargs, default=str)))
        item = self.responses.pop(0) if self.responses else {"content": [text_block("<response>NOT_FOUND</response>")], "stop_reason": "end_turn"}
        if isinstance(item, Exception):
            raise item
        return item


def reply(*blocks, stop="end_turn"):
    return {"content": list(blocks), "stop_reason": stop}


TOOLS = [{"name": "t_read", "description": "d", "input_schema": {"type": "object", "properties": {}}}]


class FileAndLintTests(unittest.TestCase):
    def test_valid_file_parses_and_lints_clean(self):
        with tempfile.TemporaryDirectory() as d:
            pairs = ev.parse_eval(write_xml(d, ten_pairs()))
        self.assertEqual(len(pairs), 10)
        self.assertEqual(ev.lint_pairs(pairs)["errors"], [])

    def test_fail_closed_shapes(self):
        cases = {
            "doctype": '<!DOCTYPE evaluation [<!ENTITY x "y">]><evaluation><qa_pair><question>q</question><answer>a</answer></qa_pair></evaluation>',
            "wrong_root": "<tests><qa_pair><question>q</question><answer>a</answer></qa_pair></tests>",
            "missing_answer": "<evaluation><qa_pair><question>q</question></qa_pair></evaluation>",
            "two_answers": "<evaluation><qa_pair><question>q</question><answer>a</answer><answer>b</answer></qa_pair></evaluation>",
            "empty_answer": "<evaluation><qa_pair><question>q</question><answer>  </answer></qa_pair></evaluation>",
            "stray_element": "<evaluation><note/></evaluation>",
            "empty": "<evaluation></evaluation>",
            "malformed": "<evaluation><qa_pair>",
        }
        for name, raw in cases.items():
            with self.subTest(name), tempfile.TemporaryDirectory() as d:
                with self.assertRaises(ev.EvalFileError):
                    ev.parse_eval(write_xml(d, [], raw=raw))

    def test_unreadable_file_is_an_eval_error(self):
        with self.assertRaises(ev.EvalFileError):
            ev.parse_eval(Path("/nonexistent/eval.xml"))

    def test_lint_errors_and_warnings(self):
        pairs = ten_pairs()
        self.assertTrue(any("expected 10" in e for e in ev.lint_pairs(pairs[:9])["errors"]))
        self.assertEqual(ev.lint_pairs(pairs[:9], None)["errors"], [])
        dup = ten_pairs()
        dup[1]["question"] = dup[0]["question"]
        self.assertTrue(any("repeats" in e for e in ev.lint_pairs(dup)["errors"]))
        write = ten_pairs(question="Create a note called Retro and tell me its id.")
        self.assertTrue(any("write-style" in e for e in ev.lint_pairs(write)["errors"]))
        leak = ten_pairs(question="Is the owner ada the one with most notes? Answer ada or grace.", answer="ada")
        self.assertTrue(any("appears inside" in e for e in ev.lint_pairs(leak)["errors"]))
        multi = ten_pairs(answer="line1\nline2")
        self.assertTrue(any("single line" in e for e in ev.lint_pairs(multi)["errors"]))
        # "who created" is a read question and must NOT trip the write-verb check
        ok = ten_pairs(question="Who created the oldest note? Answer with the owner name only.")
        self.assertFalse(any("write-style" in e for e in ev.lint_pairs(ok)["errors"]))
        w = ev.lint_pairs(ten_pairs(question="How many open issues are currently assigned to the team? Number only.", answer="3,4,5"))["warnings"]
        self.assertTrue(any("unstable" in x for x in w) and any("list-like" in x for x in w))

    def test_validate_cli_exit_codes_and_json(self):
        with tempfile.TemporaryDirectory() as d:
            good = write_xml(d, ten_pairs())
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(ev.main(["validate", str(good)]), ev.EXIT_OK)
            self.assertTrue(json.loads(out.getvalue())["ok"])
            bad = write_xml(d, [], raw="<evaluation><qa_pair>")
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(ev.main(["validate", str(bad)]), ev.EXIT_FAIL)
            self.assertFalse(json.loads(out.getvalue())["ok"])

    def test_run_requires_sandbox_confirmation_and_model(self):
        for argv in (
            ["run", "e.xml", "--model", "m", "--stdio-command", "python"],
            ["run", "e.xml", "--i-confirm-sandbox", "--stdio-command", "python"],
            ["run", "e.xml", "--model", "m", "--i-confirm-sandbox"],
        ):
            with self.subTest(argv), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as ctx:
                    ev.main(argv)
                self.assertEqual(ctx.exception.code, 2)


class ToolSelectionTests(unittest.TestCase):
    class Ann:
        def __init__(self, **kw):
            self.__dict__.update(kw)

    class Tool:
        def __init__(self, name, annotations=None, **kw):
            self.name, self.description, self.annotations = name, "d", annotations
            self.__dict__.update(kw)

    def test_sdk_1x_and_2x_field_names_both_read(self):
        v1 = self.Tool("a", self.Ann(readOnlyHint=True), inputSchema={"type": "object", "x": 1})
        v2 = self.Tool("b", self.Ann(read_only_hint=True), input_schema={"type": "object", "x": 2})
        none = self.Tool("c", None, inputSchema={"type": "object"})
        d1, d2, d3 = (ev.describe_tool(t) for t in (v1, v2, none))
        self.assertTrue(d1["read_only"] and d2["read_only"])
        self.assertEqual((d1["input_schema"]["x"], d2["input_schema"]["x"]), (1, 2))
        self.assertFalse(d3["read_only"])

    def test_select_excludes_writes_bad_names_and_honours_allow(self):
        tools = [
            {"name": "ro", "description": "", "input_schema": {}, "read_only": True},
            {"name": "rw", "description": "", "input_schema": {}, "read_only": False},
            {"name": "bad.name", "description": "", "input_schema": {}, "read_only": True},
            {"name": "x" * 65, "description": "", "input_schema": {}, "read_only": True},
        ]
        exposed, excluded = ev.select_tools(tools, set())
        self.assertEqual([t["name"] for t in exposed], ["ro"])
        self.assertEqual({e["name"] for e in excluded}, {"rw", "bad.name", "x" * 65})
        exposed, _ = ev.select_tools(tools, {"rw"})
        self.assertEqual([t["name"] for t in exposed], ["ro", "rw"])


class AgentLoopTests(unittest.TestCase):
    def run_loop(self, script, call_tool, **kw):
        return asyncio.run(ev.agent_loop(script, "m", "q?", TOOLS, call_tool, **kw))

    def test_every_parallel_tool_use_gets_a_result_in_order(self):
        script = Script(
            reply(tool_use("u1", "t_read", i=1), tool_use("u2", "t_read", i=2), stop="tool_use"),
            reply(text_block("<response>ok</response>")),
        )

        async def call(name, args):
            return {"content": [{"type": "text", "text": f"r{args['i']}"}], "isError": False}

        out = self.run_loop(script, call)
        results = script.requests[1]["messages"][-1]["content"]
        self.assertEqual([r["tool_use_id"] for r in results], ["u1", "u2"])
        self.assertEqual([r["content"] for r in results], ["r1", "r2"])
        self.assertEqual(len(out["calls"]), 2)
        self.assertEqual(ev.score_task("ok", out)["status"], "correct")

    def test_unexposed_tool_is_refused_not_called(self):
        script = Script(reply(tool_use("u1", "notes_add", title="x"), stop="tool_use"), reply(text_block("<response>NOT_FOUND</response>")))
        called = []

        async def call(name, args):
            called.append(name)
            return {}

        out = self.run_loop(script, call)
        self.assertEqual(called, [])
        self.assertTrue(out["calls"][0]["refused"])
        self.assertIn("not available", script.requests[1]["messages"][-1]["content"][0]["content"])

    def test_turn_limit_stops_a_looping_model(self):
        loop = [reply(tool_use(f"u{i}", "t_read"), stop="tool_use") for i in range(10)]

        async def call(name, args):
            return {"content": [{"type": "text", "text": "again"}]}

        out = self.run_loop(Script(*loop), call, max_turns=3)
        self.assertEqual(out["stop"], "turn_limit")
        self.assertEqual(out["turns"], 3)
        self.assertEqual(ev.score_task("a", out)["status"], "turn_limit")

    def test_model_error_and_empty_answer_do_not_raise(self):
        async def call(name, args):
            return {}

        out = self.run_loop(Script(RuntimeError("boom")), call)
        self.assertEqual(ev.score_task("a", out)["status"], "model_error")
        self.assertIn("RuntimeError", out["error"])
        out = self.run_loop(Script(reply()), call)  # no content at all
        self.assertEqual(ev.score_task("a", out)["status"], "no_answer")
        out = self.run_loop(Script(reply(text_block("I think it is a."))), call)  # no <response> tag
        self.assertEqual(ev.score_task("a", out)["status"], "no_answer")

    def test_tool_timeout_and_exception_become_error_results(self):
        script = Script(
            reply(tool_use("u1", "t_read"), tool_use("u2", "t_read"), stop="tool_use"),
            reply(text_block("<response>a</response>")),
        )
        state = {"n": 0}

        async def call(name, args):
            state["n"] += 1
            if state["n"] == 1:
                await asyncio.sleep(5)
            raise ValueError("bad args")

        out = self.run_loop(script, call, tool_timeout=0.05)
        results = script.requests[1]["messages"][-1]["content"]
        self.assertIn("timed out", results[0]["content"])
        self.assertIn("ValueError", results[1]["content"])
        self.assertTrue(all(r.get("is_error") for r in results))
        self.assertEqual(ev.score_task("a", out)["status"], "correct")

    def test_large_result_is_truncated_and_flagged(self):
        script = Script(reply(tool_use("u1", "t_read"), stop="tool_use"), reply(text_block("<response>a</response>")))

        async def call(name, args):
            return {"content": [{"type": "text", "text": "y" * 500}]}

        out = self.run_loop(script, call, result_limit=100)
        self.assertTrue(out["calls"][0]["truncated"])
        self.assertIn("truncated 400 characters", script.requests[1]["messages"][-1]["content"][0]["content"])

    def test_non_text_content_is_marked_not_dropped(self):
        text, is_error, _ = ev.result_text({"content": [{"type": "image"}, {"type": "text", "text": "t"}], "is_error": True}, 100)
        self.assertEqual(text, "[non-text content: image]\nt")
        self.assertTrue(is_error)

    def test_scoring_normalises_whitespace_only(self):
        mk = lambda t: {"final_text": t, "stop": "end_turn", "turns": 1, "error": None}  # noqa: E731
        self.assertEqual(ev.score_task("New York", mk("<response> New   York </response>"))["status"], "correct")
        self.assertEqual(ev.score_task("New York", mk("<response>new york</response>"))["status"], "incorrect")
        self.assertEqual(ev.score_task("1", mk("<response>x</response><response>1</response>"))["status"], "correct")


class ReportTests(unittest.TestCase):
    def test_summary_markdown_and_private_file(self):
        results = [
            {"index": 1, "question": "q", "expected": "a", "status": "correct", "actual": "a", "summary": "s", "feedback": "rename tool",
             "turns": 2, "error": None, "seconds": 0.1,
             "tool_calls": [{"name": "t", "is_error": False, "refused": False, "truncated": True}]},
            {"index": 2, "question": "q2", "expected": "b", "status": "turn_limit", "actual": None, "summary": None, "feedback": None,
             "turns": 3, "error": None, "seconds": 0.2, "tool_calls": []},
        ]
        summary = ev.summarize(results, [{"name": "notes_add", "reason": "not marked readOnlyHint=true and not named by --allow-tool"}])
        self.assertEqual((summary["correct"], summary["total"], summary["accuracy"]), (1, 2, 0.5))
        self.assertEqual(summary["tools"]["t"]["truncated"], 1)
        md = ev.render_markdown(summary, results, {"model": "m", "exposed": 1})
        self.assertIn("notes_add", md)
        self.assertIn("1/2", md)
        self.assertIn("rename tool", md)
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "r.md"
            ev.write_private(p, md)
            self.assertEqual(stat.S_IMODE(p.stat().st_mode), 0o600)


@unittest.skipUnless(HAS_MCP, "mcp SDK not installed; integration tests skipped")
class StdioIntegrationTests(unittest.TestCase):
    def args(self, **kw):
        ns = dict(stdio_command=sys.executable, arg=[str(FIXTURE)], env_from=None, url=None, header_from_env=None)
        ns.update(kw)
        return argparse.Namespace(**ns)

    def test_lists_tools_excludes_the_write_tool_and_runs_a_scripted_question(self):
        async def go():
            async with ev.open_session(self.args()) as session:
                tools = await ev.list_all_tools(session)
                exposed, excluded = ev.select_tools(tools, set())

                async def call(name, arguments):
                    return await session.call_tool(name, arguments)

                script = Script(
                    reply(tool_use("u1", "notes_search", query="re", limit=1), stop="tool_use"),
                    reply(tool_use("u2", "notes_get", note_id="n2"), tool_use("u3", "notes_add", title="sneaky"), stop="tool_use"),
                    reply(text_block("<summary>s</summary><feedback>f</feedback><response>grace</response>")),
                )
                results = await ev.run_pairs([{"question": "Who owns the Retro note?", "answer": "grace"}], script, "m", exposed, call)
                big = await call("notes_dump", {})
                return tools, exposed, excluded, results, ev.result_text(big, 1000)

        tools, exposed, excluded, results, big = asyncio.run(go())
        self.assertEqual({t["name"] for t in tools}, {"notes_search", "notes_get", "notes_add", "notes_dump"})
        self.assertEqual({e["name"] for e in excluded}, {"notes_add"})
        self.assertNotIn("notes_add", {t["name"] for t in exposed})
        r = results[0]
        self.assertEqual(r["status"], "correct")
        self.assertEqual([c["name"] for c in r["tool_calls"]], ["notes_search", "notes_get", "notes_add"])
        self.assertTrue(r["tool_calls"][2]["refused"])  # the write attempt never reached the server
        self.assertTrue(big[2])  # 200k chars truncated at 1000

    def test_missing_env_variable_and_header_mapping_fail_early(self):
        os.environ.pop("MCP_EVAL_TEST_ABSENT", None)

        async def go(args):
            async with ev.open_session(args):
                pass

        with self.assertRaises(SystemExit):
            asyncio.run(go(self.args(env_from=["MCP_EVAL_TEST_ABSENT"])))
        with self.assertRaises(SystemExit):
            asyncio.run(go(self.args(stdio_command=None, url="http://127.0.0.1:9/mcp", header_from_env=["Authorization"])))

    def test_streamable_http_path_with_header_from_env(self):
        import socket
        import subprocess
        import time

        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        os.environ["MCP_EVAL_TEST_AUTH"] = "Bearer test-token"
        proc = subprocess.Popen([sys.executable, "-B", str(FIXTURE), "--http", str(port)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            for _ in range(100):  # wait for the listener, up to ~10 s
                with socket.socket() as probe:
                    probe.settimeout(0.1)
                    if probe.connect_ex(("127.0.0.1", port)) == 0:
                        break
                time.sleep(0.1)
            else:
                self.fail("fixture HTTP server did not start")
            args = self.args(stdio_command=None, arg=None, url=f"http://127.0.0.1:{port}/mcp", header_from_env=["Authorization=MCP_EVAL_TEST_AUTH"])

            async def go():
                async with ev.open_session(args) as session:
                    tools = await ev.list_all_tools(session)
                    result = await session.call_tool("notes_get", {"note_id": "n1"})
                    return tools, ev.result_text(result, 1000)

            tools, (text, is_error, _) = asyncio.run(go())
            self.assertEqual(len(tools), 4)
            self.assertFalse(is_error)
            self.assertIn("Kickoff", text)
        finally:
            proc.terminate()
            proc.wait(timeout=10)
            os.environ.pop("MCP_EVAL_TEST_AUTH", None)

    def test_forwarded_env_value_never_reaches_the_report(self):
        os.environ["MCP_EVAL_TEST_TOKEN"] = "sentinel-secret-value"
        try:
            async def go():
                async with ev.open_session(self.args(env_from=["MCP_EVAL_TEST_TOKEN"])) as session:
                    return await ev.list_all_tools(session)

            tools = asyncio.run(go())
            exposed, excluded = ev.select_tools(tools, set())
            report = ev.render_markdown(ev.summarize([], excluded), [], {"model": "m", "exposed": len(exposed)})
            self.assertNotIn("sentinel-secret-value", report)
        finally:
            os.environ.pop("MCP_EVAL_TEST_TOKEN", None)


if __name__ == "__main__":
    unittest.main()
