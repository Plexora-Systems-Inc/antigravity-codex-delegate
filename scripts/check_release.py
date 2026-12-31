#!/usr/bin/env python3
"""Validate release metadata and repository policy."""
from __future__ import annotations

import argparse
import ast
import json
from pathlib import Path
import re
from typing import Any

SEMVER = re.compile(
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-((?:0|[1-9]\d*|\d*[a-zA-Z-][0-9a-zA-Z-]*)(?:\.(?:0|[1-9]\d*|\d*[a-zA-Z-][0-9a-zA-Z-]*))*))?"
    r"(?:\+([0-9a-zA-Z-]+(?:\.[0-9a-zA-Z-]+)*))?$"
)
TOOLS = {"read_file", "write_file", "edit_file", "run_command", "manage_task", "send_message", "search_web"}


def frontmatter(text: str) -> str:
    match = re.match(r"\A---[ \t]*\n(.*?)^---[ \t]*$", text, re.M | re.S)
    return match.group(1) if match else ""


def declared_tools(text: str) -> set[str]:
    """Read the tools sequence from the repository's YAML frontmatter format."""
    header = frontmatter(text)
    if len(re.findall(r"^tools[ \t]*:", header, re.M)) != 1:
        raise ValueError("expected exactly one frontmatter tools sequence")
    lines = iter(header.splitlines())
    for line in lines:
        match = re.fullmatch(r"tools[ \t]*:[ \t]*(.*)", line)
        if match:
            inline = match[1].partition("#")[0].strip()
            if inline:
                if not (inline.startswith("[") and inline.endswith("]")):
                    raise ValueError("expected a tools sequence")
                items = inline[1:-1].split(",") if inline[1:-1].strip() else []
            else:
                items = []
                for entry in lines:
                    entry = entry.partition("#")[0].rstrip()
                    if not entry:
                        continue
                    item = re.fullmatch(r"[ \t]*-[ \t]+(.+)", entry)
                    if item:
                        items.append(item[1])
                    elif entry[0].isspace():
                        raise ValueError("expected a tool name")
                    else:
                        break
            return {item.strip().strip("'\"") for item in items}
    raise ValueError("missing frontmatter tools sequence")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parent.parent)
    parser.add_argument("--tag")
    args = parser.parse_args()
    root = args.repo_root.resolve()
    checks: list[tuple[str, bool, str]] = []
    def check(name: str, condition: object, detail: str = "") -> None:
        checks.append((name, bool(condition), detail))
    plugin = root / "plugin"
    manifest_path = plugin / "plugin.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        valid_json = True
    except (OSError, ValueError):
        manifest, valid_json = {}, False
    check("plugin.json exists and is valid JSON", manifest_path.is_file() and valid_json)
    fields = ("name", "displayName", "version", "description", "logo")
    check("required metadata strings", all(isinstance(manifest.get(k), str) and manifest[k].strip() for k in fields))
    version = manifest.get("version", "")
    check("version is SemVer", bool(SEMVER.fullmatch(version)))
    check("logo exists", bool(manifest.get("logo")) and (plugin / manifest.get("logo", "")).is_file())
    check("tag matches version", args.tag is None or args.tag == f"v{version}")
    leaked = []
    pattern = re.compile(r"/home/[a-zA-Z0-9._-]+|/Users/[a-zA-Z0-9._-]+|C:\\Users\\|C:/Users/")
    for path in plugin.rglob("*"):
        if path.is_file() and path.suffix.lower() in {".md", ".py", ".json", ".svg", ".txt", ".sh", ".ps1"}:
            try:
                if pattern.search(path.read_text(encoding="utf-8")): leaked.append(str(path.relative_to(root)))
            except (UnicodeError, OSError): pass
    check("no leaked personal absolute paths", not leaked, ", ".join(leaked))
    schemas = list((plugin / "skills/antigravity-codex-delegate/resources").glob("*.schema.json"))
    required_schemas = {"report.schema.json", "review.schema.json", "debate.schema.json"}
    schema_ok = required_schemas <= {p.name for p in schemas}
    def visit(node: Any) -> None:
        nonlocal schema_ok
        if isinstance(node, dict):
            if node.get("type") == "object" or "properties" in node:
                if node.get("additionalProperties") is not False or set(node.get("required", [])) != set(node.get("properties", {})): schema_ok = False
            for value in node.values(): visit(value)
        elif isinstance(node, list):
            for value in node: visit(value)
    try:
        for path in schemas: visit(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError): schema_ok = False
    check("report schemas enforce closed required objects", schema_ok)
    skills = sorted((plugin / "skills").glob("*/SKILL.md"))
    invalid_skills = []
    for path in skills:
        try:
            name = re.search(r"^name:[ \t]*([^\n#]+)", frontmatter(path.read_text(encoding="utf-8")), re.M)
            if not name or name[1].strip().strip("'\"") != path.parent.name:
                invalid_skills.append(path.parent.name)
        except (OSError, UnicodeError):
            invalid_skills.append(path.parent.name)
    check("skill frontmatter names match directories", len(skills) >= 1 and not invalid_skills,
          ", ".join(invalid_skills) if skills else "no SKILL.md files found")
    invalid_agents = []
    for path in sorted((plugin / "agents").glob("*.md")):
        try:
            read_only_agents = {"codex-reviewer.md", "codex-debater.md"}
            allowed = TOOLS - {"write_file", "edit_file"} if path.name in read_only_agents else TOOLS
            invalid = declared_tools(path.read_text(encoding="utf-8")) - allowed
            if invalid:
                raise ValueError("invalid tools " + ", ".join(sorted(invalid)))
        except (OSError, ValueError) as error:
            invalid_agents.append(f"{path.name} ({error})")
    check("agent tools are valid and read-only agents enforced", not invalid_agents, ", ".join(invalid_agents))
    scripts_dir = plugin / "skills/antigravity-codex-delegate/scripts"
    mcp_dir = plugin / "mcp"
    py_scripts = (
        (sorted(scripts_dir.glob("*.py")) if scripts_dir.is_dir() else [])
        + (sorted(mcp_dir.glob("*.py")) if mcp_dir.is_dir() else [])
    )
    unsafe_scripts = []
    for script_path in py_scripts:
        text = script_path.read_text(encoding="utf-8")
        if "shell=True" in text or "eval(" in text or "--dangerously-bypass-" in text:
            unsafe_scripts.append(script_path.name)
    check("scripts avoid shell=True, eval, and bypass flags", bool(py_scripts) and not unsafe_scripts, ", ".join(unsafe_scripts))
    mcp_cfg_path = plugin / "mcp_config.json"
    mcp_ok = False
    if mcp_cfg_path.is_file() and (mcp_dir / "dashboard_server.py").is_file() and (mcp_dir / "dashboard.html").is_file():
        try:
            mcp_cfg = json.loads(mcp_cfg_path.read_text(encoding="utf-8"))
            mcp_ok = isinstance(mcp_cfg.get("mcpServers"), dict) and "delegate_dashboard" in mcp_cfg["mcpServers"]
        except (OSError, ValueError):
            mcp_ok = False
    check("mcp_config.json and dashboard MCP App assets exist", mcp_ok)

    untyped_files: list[str] = []
    for py_path in sorted(root.rglob("*.py")):
        if ".git" in py_path.parts or "__pycache__" in py_path.parts:
            continue
        tree = ast.parse(py_path.read_text(encoding="utf-8"))
        missing_hints = False
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                fn_args = [a for a in (*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs) if a.arg not in ("self", "cls")]
                if node.args.vararg:
                    fn_args.append(node.args.vararg)
                if node.args.kwarg:
                    fn_args.append(node.args.kwarg)
                if node.returns is None or any(a.annotation is None for a in fn_args):
                    missing_hints = True
                    break
        if missing_hints:
            untyped_files.append(str(py_path.relative_to(root)))
    check("all Python scripts include full type hints", not untyped_files, ", ".join(untyped_files))
    failed = False
    for name, ok, detail in checks:
        print(("PASS" if ok else "FAIL") + "  " + name + (": " + detail if detail else ""))
        failed |= not ok
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
