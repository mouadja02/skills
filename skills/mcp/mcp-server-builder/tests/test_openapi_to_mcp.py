"""Offline regression tests for scripts/openapi_to_mcp.py and mcp_validator.py.

Run from the skill folder:  python3 -m unittest discover -s tests -v
Only the standard library is needed; no network, credentials or MCP SDK.
"""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
GENERATOR = SCRIPTS / "openapi_to_mcp.py"
VALIDATOR = SCRIPTS / "mcp_validator.py"

HOSTILE_SPEC = {
    "openapi": "3.0.3",
    "info": {"title": "Billing", "version": "1.0.0"},
    "paths": {
        "/invoices/{id}": {
            "get": {
                "operationId": "getInvoice",
                "summary": "Get a customer's invoice by id",
                "parameters": [
                    {"name": "id", "in": "path", "required": True,
                     "description": "Invoice \"id\" (it's a uuid)", "schema": {"type": "string"}},
                    {"name": "format", "in": "query", "schema": {"type": "string", "enum": ["pdf", "json"]}},
                    {"name": "limit", "in": "query", "schema": {"type": "integer"}},
                ],
            }
        },
        "/invoices": {
            "post": {
                "operationId": "create-invoice",
                "summary": "Create an invoice \\ with back\\slash and caf\u00e9",
                "requestBody": {"content": {"application/json": {"schema": {
                    "type": "object", "required": ["amount"],
                    "properties": {"amount": {"type": "number"}, "tags": {"type": "array"}, "paid": {"type": "boolean"}},
                }}}},
            }
        },
        "/quote": {"get": {"operationId": "import", "summary": 'Say """hello""" world'}},
        "/one": {"get": {"operationId": "1password", "summary": "Leading digit name"}},
    },
}


def generate(spec, language, out_dir, server_name="billing's-mcp"):
    spec_path = Path(out_dir) / "openapi.json"
    spec_path.write_text(json.dumps(spec), encoding="utf-8")
    return subprocess.run(
        [sys.executable, "-B", str(GENERATOR), "--input", str(spec_path), "--server-name", server_name,
         "--language", language, "--output-dir", str(Path(out_dir) / language), "--format", "json"],
        capture_output=True, text=True, check=False,
    )


class PythonScaffoldTests(unittest.TestCase):
    def test_hostile_descriptions_still_produce_valid_python(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = generate(HOSTILE_SPEC, "python", tmp)
            self.assertEqual(result.returncode, 0, result.stderr)
            source = (Path(tmp) / "python" / "server.py").read_text(encoding="utf-8")
            tree = compile(source, "server.py", "exec")  # SyntaxError fails the test
            self.assertIsNotNone(tree)
            self.assertIn("def tool_import(", source)       # keyword operationId is made safe
            self.assertIn("def tool_1password(", source)    # leading digit is made safe
            self.assertIn("name='import'", source)           # the public tool name is unchanged
            self.assertIn("customer's invoice", source)

    def test_manifest_matches_generated_tools(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(generate(HOSTILE_SPEC, "python", tmp).returncode, 0)
            manifest = json.loads((Path(tmp) / "python" / "tool_manifest.json").read_text(encoding="utf-8"))
            self.assertEqual([t["name"] for t in manifest["tools"]],
                             ["getinvoice", "create_invoice", "import", "1password"])


class TypeScriptScaffoldTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        result = generate(HOSTILE_SPEC, "typescript", self._tmp.name)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.source = (Path(self._tmp.name) / "typescript" / "server.ts").read_text(encoding="utf-8")

    def test_uses_the_fastmcp_package_api(self):
        self.assertIn("server.addTool({", self.source)
        self.assertIn('server.start({ transportType: "stdio" });', self.source)
        self.assertIn('version: "1.0.0"', self.source)
        self.assertNotIn("server.tool(", self.source)
        self.assertNotIn("server.run()", self.source)

    def test_strings_are_json_escaped_not_single_quoted(self):
        self.assertIn('description: "Get a customer\'s invoice by id"', self.source)
        self.assertNotIn("'Get a customer's", self.source)
        self.assertIn('description: "Say \\"\\"\\"hello\\"\\"\\" world"', self.source)
        self.assertIn('name: "billing\'s-mcp"', self.source)

    def test_parameters_become_zod_with_required_and_optional(self):
        self.assertIn('"id": z.string().describe("Invoice \\"id\\" (it\'s a uuid)"),', self.source)
        self.assertIn('"format": z.enum(["pdf", "json"]).optional(),', self.source)
        self.assertIn('"limit": z.number().optional(),', self.source)
        self.assertIn('"amount": z.number(),', self.source)
        self.assertIn('"tags": z.array(z.any()).optional(),', self.source)
        self.assertIn("parameters: z.object({}),", self.source)


class FailClosedTests(unittest.TestCase):
    def test_spec_without_operations_exits_nonzero(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = generate({"openapi": "3.0.3", "paths": {}}, "python", tmp)
            self.assertEqual(result.returncode, 2)
            self.assertIn("No operations", result.stderr)

    def test_duplicate_tool_names_are_caught_by_strict_validator(self):
        spec = json.loads(json.dumps(HOSTILE_SPEC))
        spec["paths"]["/invoices"]["get"] = {"operationId": "create_invoice", "summary": "List invoices"}
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(generate(spec, "python", tmp).returncode, 0)
            result = subprocess.run(
                [sys.executable, "-B", str(VALIDATOR), "--input", str(Path(tmp) / "python" / "tool_manifest.json"),
                 "--strict", "--format", "text"],
                capture_output=True, text=True, check=False,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("duplicate tool name: create_invoice", result.stdout)


if __name__ == "__main__":
    unittest.main()
