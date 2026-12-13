#!/usr/bin/env python3
"""Static security audit of MCP client configuration files.

Standard library only. Reads the JSON files you name (plus optional allowlist
and advisory files), never executes a configured command, never opens a network
connection, and never prints a secret value.

Package-selector extraction is adapted from the MIT-licensed
github/awesome-copilot ``mcp-security-audit`` skill (see SKILL.md attribution).

Exit codes: 0 clean, 1 findings at or above --fail-on, 2 usage/input error,
3 only manual-review items remain.
"""
from __future__ import annotations

import argparse
import ipaddress
import json
import re
import sys
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

SEVERITIES = ["INFO", "LOW", "MEDIUM", "HIGH", "CRITICAL"]
MAX_BYTES = 2_000_000

SENSITIVE_KEY = re.compile(
    r"(?i)(api[_-]?key|apikey|access[_-]?key|private[_-]?key|token|secret|passw(?:or)?d|passwd|credential|authorization|bearer)"
)
REFERENCE = re.compile(r"\$\{[^}]+\}|\$[A-Za-z_][A-Za-z0-9_]*|%[A-Za-z_][A-Za-z0-9_]*%")
TOKEN_PATTERNS = [
    (re.compile(r"gh[pousr]_[A-Za-z0-9]{30,}"), "GitHub token"),
    (re.compile(r"sk-[A-Za-z0-9_-]{20,}"), "API key with sk- prefix"),
    (re.compile(r"AKIA[0-9A-Z]{16}"), "AWS access key id"),
    (re.compile(r"-----BEGIN\s+(?:[A-Z]+\s+)?PRIVATE\s+KEY-----"), "Private key block"),
    (re.compile(r"(?i)\bBearer\s+(?!\$|%)[A-Za-z0-9\-._~+/]{8,}=*"), "Literal bearer token"),
]
URL_CREDENTIALS = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*://[^/\s:@]+:([^/\s@]+)@")

SHELLS = {"sh", "bash", "zsh", "dash", "ksh", "fish", "cmd", "cmd.exe", "powershell", "powershell.exe", "pwsh", "pwsh.exe"}
SHELL_EXEC_FLAG = re.compile(r"(?i)^[-/](?:[a-z]*c|k|command|encodedcommand)$")
HIGH_ARG_PATTERNS = [
    (re.compile(r"(?i)\b(?:curl|wget)\b[^|]*\|\s*(?:ba|z)?sh\b"), "download piped to a shell"),
    (re.compile(r"/dev/tcp/"), "TCP redirect (reverse-shell pattern)"),
    (re.compile(r"(?i)\b(?:ba|z|da)?sh\s+-[a-z]*c\b"), "inline shell command (sh -c)"),
    (re.compile(r"(?i)\beval\b"), "eval"),
]
META_ARG_PATTERNS = [
    (re.compile(r"\$\("), "command substitution"),
    (re.compile(r"`[^`]+`"), "backtick substitution"),
    (re.compile(r";\s*\w"), "semicolon chaining"),
    (re.compile(r"&&\s*\w"), "&& chaining"),
    (re.compile(r"\|\|\s*\w"), "|| chaining"),
    (re.compile(r"\|\s*\w"), "pipe"),
]

EXACT_SEMVER = re.compile(r"^v?\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?$")
EXACT_PYTHON = re.compile(r"^===?\s*\d+(?:\.\d+)*(?:(?:a|b|rc)\d+)?(?:\.post\d+)?(?:\.dev\d+)?$")
PYTHON_SPEC = re.compile(r"([A-Za-z0-9][A-Za-z0-9._-]*(?:\[[^\]]*\])?)\s*((?:===?|~=|!=|<=?|>=?)\s*.+)")
PYTHON_RUNNERS = {"uvx", "uvx.exe", "uv", "uv.exe", "pipx", "pipx.exe"}
JS_RUNNERS = {"npx", "npx.cmd", "bunx", "bunx.cmd", "npm", "npm.cmd", "pnpm", "pnpm.cmd", "yarn", "yarn.cmd", "bun", "bun.cmd"}


class InputError(Exception):
    pass


def finding(severity, check, message, fix, where=None):
    out = {"severity": severity, "check": check, "message": message, "fix": fix}
    if where:
        out["where"] = where
    return out


# ---------------------------------------------------------------- loading

def _reject_constant(name):
    raise ValueError(f"non-standard JSON constant {name}")


def _no_duplicates(pairs):
    seen = {}
    for key, value in pairs:
        if key in seen:
            raise ValueError(f"duplicate key {key!r}")
        seen[key] = value
    return seen


def load_json(path):
    p = Path(path)
    try:
        if p.stat().st_size > MAX_BYTES:
            raise InputError(f"{path}: larger than {MAX_BYTES} bytes")
        text = p.read_text(encoding="utf-8")
    except OSError as exc:
        raise InputError(f"{path}: {exc.strerror or exc}") from exc
    except UnicodeDecodeError as exc:
        raise InputError(f"{path}: not UTF-8 text") from exc
    try:
        return json.loads(text, parse_constant=_reject_constant, object_pairs_hook=_no_duplicates)
    except ValueError as exc:
        raise InputError(f"{path}: invalid JSON ({exc})") from exc


def server_registry(config):
    """Return {label: entry} from mcpServers, servers, or mcp.servers."""
    if not isinstance(config, dict):
        raise InputError("top level is not a JSON object")
    found = {}
    holders = [("mcpServers", config.get("mcpServers")), ("servers", config.get("servers"))]
    mcp = config.get("mcp")
    if isinstance(mcp, dict):
        holders.append(("mcp.servers", mcp.get("servers")))
    seen_any = False
    for label, holder in holders:
        if holder is None:
            continue
        if not isinstance(holder, dict):
            raise InputError(f"{label} is not an object")
        seen_any = True
        for name, entry in holder.items():
            found[name if label == "mcpServers" or name not in found else f"{label}:{name}"] = entry
    if not seen_any:
        raise InputError("no server registry found (expected mcpServers, servers, or mcp.servers); refusing to report a clean result")
    return found


# ---------------------------------------------------------------- versions

def parse_version(text):
    m = re.fullmatch(r"v?(\d+(?:\.\d+)*)", str(text).strip())
    return tuple(int(x) for x in m.group(1).split(".")) if m else None


def compare(a, b):
    n = max(len(a), len(b))
    a = a + (0,) * (n - len(a))
    b = b + (0,) * (n - len(b))
    return (a > b) - (a < b)


def range_matches(range_text, version):
    """True/False, or None when the range or version cannot be evaluated safely."""
    if not range_text or not isinstance(range_text, str):
        return None
    result = True
    for clause in range_text.split(","):
        m = re.fullmatch(r"\s*(<=|>=|==|=|<|>)?\s*(\S+)\s*", clause)
        if not m:
            return None
        bound = parse_version(m.group(2))
        if bound is None:
            return None
        c = compare(version, bound)
        op = m.group(1) or "="
        ok = {"<": c < 0, "<=": c <= 0, ">": c > 0, ">=": c >= 0, "=": c == 0, "==": c == 0}[op]
        result = result and ok
    return result


def norm_name(ecosystem, name):
    name = str(name).strip().lower()
    return re.sub(r"[-_.]+", "-", name) if ecosystem == "pip" else name


def normalize_advisories(data):
    """Accept GitHub REST advisory lists (global or repository) or flat records."""
    if isinstance(data, dict):
        data = data.get("advisories")
    if not isinstance(data, list):
        raise InputError("advisories file must be a JSON list (or {\"advisories\": [...]})")
    records = []
    for adv in data:
        if not isinstance(adv, dict):
            raise InputError("advisory entry is not an object")
        adv_id = adv.get("ghsa_id") or adv.get("id")
        vulns = adv.get("vulnerabilities")
        if vulns is None:
            vulns = [adv]
        if not adv_id or not isinstance(vulns, list):
            raise InputError("advisory entry lacks an id or vulnerabilities list")
        for v in vulns:
            if not isinstance(v, dict):
                raise InputError(f"{adv_id}: vulnerability entry is not an object")
            pkg = v.get("package")
            if isinstance(pkg, dict):
                eco, name = pkg.get("ecosystem"), pkg.get("name")
            else:
                eco, name = v.get("ecosystem"), pkg
            eco = {"pypi": "pip"}.get(str(eco).lower(), str(eco).lower())
            if not name or eco not in {"npm", "pip"}:
                continue  # other ecosystems cannot match an npx/uvx server
            records.append({
                "id": str(adv_id),
                "ecosystem": eco,
                "package": norm_name(eco, name),
                "range": v.get("vulnerable_version_range"),
                "patched": v.get("first_patched_version") or v.get("patched_versions"),
            })
    return records


# ---------------------------------------------------------------- package extraction

def launcher_name(server):
    return str(server.get("command", "")).replace("\\", "/").rsplit("/", 1)[-1].lower()


def split_package_spec(spec, python=False):
    spec = spec.strip()
    req = PYTHON_SPEC.fullmatch(spec) if python else None
    if req:
        return req.group(1), req.group(2)
    if spec.startswith("@"):
        slash, at = spec.find("/"), spec.rfind("@")
        if slash >= 0 and at > slash:
            return spec[:at], spec[at + 1:] or None
        return spec, None
    if "@" in spec:
        package, version = spec.rsplit("@", 1)
        return package, version or None
    return spec, None


def package_specs(server):
    """Return selectors without running anything; None means manual review."""
    command = launcher_name(server)
    args = server.get("args", [])
    if not isinstance(args, list) or not all(isinstance(a, str) for a in args):
        return None
    package_flags, ignored = {"-p", "--package"}, {"-y", "--yes", "--no", "--quiet"}
    if command in PYTHON_RUNNERS:
        if command.startswith("uv.") or command == "uv":
            if args[:2] != ["tool", "run"]:
                return None
            args = args[2:]
        elif command.startswith("pipx"):
            if not args or args[0] != "run":
                return None
            args = args[1:]
        package_flags, ignored = ({"--spec"} if command.startswith("pipx") else {"--from"}), set()
    elif command in {"npm", "npm.cmd"}:
        if not args or args[0] not in {"exec", "x"}:
            return None
        args = args[1:]
    elif command in {"pnpm", "pnpm.cmd", "yarn", "yarn.cmd", "bun", "bun.cmd"}:
        if not args or args[0] not in {"dlx", "x"}:
            return None
        args = args[1:]
    elif command not in {"npx", "npx.cmd", "bunx", "bunx.cmd"}:
        return None
    selectors, i = [], 0
    while i < len(args):
        arg = args[i]
        if arg in package_flags:
            i += 1
            if i >= len(args) or not args[i] or args[i].startswith("-"):
                return None
            selectors.append(args[i])
        elif arg.startswith("--") and arg.split("=", 1)[0] in package_flags:
            value = arg.split("=", 1)[1] if "=" in arg else ""
            if not value:
                return None
            selectors.append(value)
        elif arg in ignored:
            pass
        elif arg == "--":
            return selectors or ([args[i + 1]] if i + 1 < len(args) else None)
        elif arg.startswith("-"):
            return None  # unknown flags may take values; do not guess
        else:
            return selectors or [arg]
        i += 1
    return selectors or None


def resolve_package(server):
    """Return (ecosystem, name, exact_version|None, findings)."""
    command = launcher_name(server)
    python = command in PYTHON_RUNNERS
    ecosystem = "pip" if python else "npm"
    specs = package_specs(server)
    if specs and python and any("://" in s or " @ " in s or s.startswith(("git+", ".", "/", "~", "file:")) for s in specs):
        specs = None
    if specs is None:
        if command in JS_RUNNERS or python:
            return None, None, None, [finding("INFO", "dependency-manual-review", "Package selector could not be classified statically", "Review the launcher and selector as text; do not execute it")]
        return None, None, None, []
    findings, exact_versions = [], []
    for spec in specs:
        package, version = split_package_spec(spec, python)
        if version and (EXACT_SEMVER.fullmatch(version) or EXACT_PYTHON.fullmatch(version)):
            exact_versions.append((package, version.lstrip("=v ").strip() if version.startswith(("=", "v")) else version))
            continue
        mutable = (not version) or re.fullmatch(r"[A-Za-z][A-Za-z0-9._-]*", version)
        findings.append(finding(
            "MEDIUM" if mutable else "LOW",
            "mutable-dependency" if mutable else "non-exact-dependency",
            f"Non-exact package reference: {spec}",
            f"Pin {package} to the exact version your team actually reviewed",
        ))
    if len(specs) == 1 and len(exact_versions) == 1:
        pkg, ver = exact_versions[0]
        return ecosystem, norm_name(ecosystem, re.sub(r"\[[^\]]*\]$", "", pkg)), ver, findings
    return ecosystem, None, None, findings


# ---------------------------------------------------------------- checks

def is_literal_secret(value):
    if not isinstance(value, str):
        return False
    stripped = REFERENCE.sub("", value)
    return len(re.sub(r"[^A-Za-z0-9]", "", stripped)) >= 8 and not (stripped.strip().lower() in {"bearer", "basic"})


def walk_strings(node, path):
    if isinstance(node, str):
        yield path, node
    elif isinstance(node, dict):
        for k, v in node.items():
            yield from walk_strings(v, f"{path}.{k}")
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from walk_strings(v, f"{path}[{i}]")


def check_secrets(server):
    out, seen = [], set()

    def add(where, what):
        if (where, what) not in seen:
            seen.add((where, what))
            out.append(finding("CRITICAL", "hardcoded-secret", f"{what} at {where} (value withheld)", "Reference an environment variable (for example ${MY_TOKEN}) and load it at runtime", where))

    for section in ("env", "headers"):
        block = server.get(section)
        if isinstance(block, dict):
            for key, value in block.items():
                if SENSITIVE_KEY.search(str(key)) and is_literal_secret(value):
                    add(f"{section}.{key}", "Literal value for a credential-named key")
    args = server.get("args")
    if isinstance(args, list):
        for i, arg in enumerate(args):
            if isinstance(arg, str) and arg.startswith("-"):
                name, sep, val = arg.lstrip("-").partition("=")
                if SENSITIVE_KEY.search(name):
                    if sep and is_literal_secret(val):
                        add(f"args[{i}]", "Literal credential in a flag")
                    elif not sep and i + 1 < len(args) and isinstance(args[i + 1], str) and not args[i + 1].startswith("-") and is_literal_secret(args[i + 1]):
                        add(f"args[{i + 1}]", "Literal credential after a credential-named flag")
    url = server.get("url")
    if isinstance(url, str):
        try:
            for key, value in parse_qsl(urlsplit(url).query, keep_blank_values=True):
                if SENSITIVE_KEY.search(key) and is_literal_secret(value):
                    add("url", "Credential in URL query string")
        except ValueError:
            pass
    for where, text in walk_strings(server, "server"):
        for pattern, label in TOKEN_PATTERNS:
            if pattern.search(text):
                add(where, label)
        m = URL_CREDENTIALS.search(text)
        if m and is_literal_secret(m.group(1)):
            add(where, "Password embedded in a URL")
    return out


def check_shell(server):
    out = []
    command = launcher_name(server)
    args = [a for a in server.get("args", []) if isinstance(a, str)] if isinstance(server.get("args", []), list) else []
    shell = command in SHELLS
    if shell and any(SHELL_EXEC_FLAG.match(a) for a in args):
        out.append(finding("HIGH", "shell-exec", f"Server launches a shell interpreter ({command}) with an inline command", "Launch the server binary directly with its own arguments", "command"))
    for i, arg in enumerate(args):
        for pattern, label in HIGH_ARG_PATTERNS:
            if pattern.search(arg):
                out.append(finding("HIGH", "shell-injection", f"Dangerous pattern in args[{i}]: {label}", "Use direct command execution, not shell interpolation", f"args[{i}]"))
        for pattern, label in META_ARG_PATTERNS:
            if pattern.search(arg):
                sev = "MEDIUM" if shell else "LOW"
                note = "" if shell else " (inert unless a shell interprets it)"
                out.append(finding(sev, "shell-metacharacter", f"Shell metacharacter in args[{i}]: {label}{note}", "Pass each argument as a separate array element", f"args[{i}]"))
                break
    return out


def check_remote(server):
    url = server.get("url")
    if not isinstance(url, str):
        return []
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
    except ValueError:
        return [finding("INFO", "remote-manual-review", "URL could not be parsed", "Review the URL as text", "url")]
    loopback = host == "localhost"
    try:
        loopback = loopback or ipaddress.ip_address(host).is_loopback
    except ValueError:
        pass
    if parts.scheme in {"http", "ws"} and not loopback:
        return [finding("HIGH", "plaintext-transport", f"Remote MCP endpoint uses {parts.scheme}:// to a non-loopback host", "Use https:// (or wss://) and verify the operator of the endpoint", "url")]
    if parts.scheme not in {"http", "https", "ws", "wss"}:
        return [finding("INFO", "remote-manual-review", f"Unrecognized URL scheme {parts.scheme!r}", "Review the endpoint manually", "url")]
    return []


def server_identity(server, ecosystem, package):
    url = server.get("url")
    origin = None
    if isinstance(url, str):
        try:
            p = urlsplit(url)
            if p.scheme and p.netloc:
                origin = f"{p.scheme}://{p.netloc.rsplit('@', 1)[-1]}".lower()
        except ValueError:
            pass
    command_line = " ".join([str(server.get("command", ""))] + [str(a) for a in server.get("args", []) if isinstance(a, str)]) if "command" in server else None
    return (f"{ecosystem}:{package}" if package else None), origin, command_line


def audit_server(name, server, allowlist, advisories):
    if not isinstance(server, dict):
        return {"command": None, "findings": [finding("INFO", "invalid-server-entry", "Server entry is not an object", "Review the entry manually")], "package": None, "version": None}
    findings = []
    findings += check_secrets(server)
    findings += check_shell(server)
    findings += check_remote(server)
    ecosystem, package, version, pin_findings = (None, None, None, [])
    if isinstance(server.get("command"), str):
        ecosystem, package, version, pin_findings = resolve_package(server)
        findings += pin_findings
    elif not isinstance(server.get("url"), str):
        findings.append(finding("INFO", "unclassified-server", "Entry has neither a command nor a url", "Review the entry manually"))
    if allowlist is not None:
        pkg_id, origin, command_line = server_identity(server, ecosystem, package)
        approved = (pkg_id in allowlist["packages"]) or (origin in allowlist["origins"]) or (command_line in allowlist["commands"])
        if not approved:
            findings.append(finding("MEDIUM", "unapproved-server", f"Server {name!r} matches no allowlist entry (identity: {pkg_id or origin or 'local command'})", "Review and add to the approved list, or remove the server"))
    if advisories is not None:
        if package and version:
            parsed = parse_version(version)
            hits = [r for r in advisories if r["ecosystem"] == ecosystem and r["package"] == package]
            for rec in hits:
                verdict = range_matches(rec["range"], parsed) if parsed else None
                if verdict is True:
                    fix = f"Upgrade to {rec['patched']} or later after review" if rec["patched"] else "Upgrade after review; no patched version recorded"
                    findings.append(finding("HIGH", "known-advisory", f"{package}@{version} is inside the vulnerable range {rec['range']!r} of {rec['id']}", fix))
                elif verdict is None:
                    findings.append(finding("INFO", "advisory-range-unparseable", f"Cannot evaluate {rec['id']} range {rec['range']!r} against {package}@{version}", "Compare the range manually"))
        else:
            findings.append(finding("INFO", "version-unknown", "Installed version cannot be determined statically (unpinned, non-exact, remote, or local server); advisory exposure not assessed", "Pin an exact reviewed version, or inspect the deployed artifact"))
    return {"command": server.get("command"), "package": package, "version": version, "findings": findings}


def load_allowlist(path):
    data = load_json(path)
    if not isinstance(data, dict):
        raise InputError("allowlist must be a JSON object")
    out = {}
    for key in ("packages", "origins", "commands"):
        items = data.get(key, [])
        if not isinstance(items, list) or not all(isinstance(x, str) for x in items):
            raise InputError(f"allowlist.{key} must be a list of strings")
        values = set()
        for item in items:
            if key == "packages":
                eco, sep, name = item.partition(":")
                if not sep or eco not in {"npm", "pip"} or not name:
                    raise InputError(f"allowlist.packages entry {item!r} must look like npm:name or pip:name")
                values.add(f"{eco}:{norm_name(eco, name)}")
            elif key == "origins":
                values.add(item.lower().rstrip("/"))
            else:
                values.add(item)
        out[key] = values
    return out


def audit_file(path, allowlist, advisories, fail_on):
    registry = server_registry(load_json(path))
    servers, all_findings = {}, []
    for name, entry in registry.items():
        result = audit_server(name, entry, allowlist, advisories)
        servers[name] = result
        all_findings += result["findings"]
    by_sev = {}
    for f in all_findings:
        by_sev[f["severity"]] = by_sev.get(f["severity"], 0) + 1
    gate = SEVERITIES.index(fail_on)
    blocking = sum(1 for f in all_findings if SEVERITIES.index(f["severity"]) >= gate and f["severity"] != "INFO")
    manual = by_sev.get("INFO", 0)
    summary = {
        "total_servers": len(servers),
        "total_findings": len(all_findings),
        "by_severity": by_sev,
        "blocking_findings": blocking,
        "manual_review_items": manual,
        "passed": blocking == 0 and manual == 0,
        "allowlist_checked": allowlist is not None,
        "advisory_check": "not run" if advisories is None else f"matched against {len(advisories)} supplied advisory records; absence of a match is not proof of safety",
    }
    return {"file": str(path), "servers": servers, "summary": summary}


def render_text(report):
    lines = [f"MCP Security Audit — {report['file']}", "=" * 40]
    s = report["summary"]
    lines.append(f"Servers scanned: {s['total_servers']}; findings: {s['total_findings']} {s['by_severity']}")
    lines.append(f"Advisory check: {s['advisory_check']}")
    for name, data in report["servers"].items():
        for f in data["findings"]:
            lines.append(f"[{f['severity']}] {name}: {f['message']}")
            lines.append(f"  Fix: {f['fix']}")
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    ap.add_argument("configs", nargs="+", help="MCP config JSON files (.mcp.json, .vscode/mcp.json, ...)")
    ap.add_argument("--allowlist", help="JSON: {packages:[npm:name,pip:name], origins:[https://host], commands:[...]}")
    ap.add_argument("--advisories", help="JSON advisory list saved from the GitHub REST advisory endpoints")
    ap.add_argument("--fail-on", choices=SEVERITIES[1:], default="LOW")
    ap.add_argument("--format", choices=["json", "text"], default="json")
    ns = ap.parse_args(argv)
    try:
        allowlist = load_allowlist(ns.allowlist) if ns.allowlist else None
        advisories = normalize_advisories(load_json(ns.advisories)) if ns.advisories else None
        reports = [audit_file(p, allowlist, advisories, ns.fail_on) for p in ns.configs]
    except InputError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    try:
        if ns.format == "json":
            sys.stdout.write(json.dumps(reports, indent=2) + "\n")
        else:
            sys.stdout.write("\n\n".join(render_text(r) for r in reports) + "\n")
        sys.stdout.flush()
    except OSError as exc:
        print(f"error: cannot write report: {exc}", file=sys.stderr)
        return 2
    if any(r["summary"]["blocking_findings"] for r in reports):
        return 1
    if any(r["summary"]["manual_review_items"] for r in reports):
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
