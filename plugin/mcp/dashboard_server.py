#!/usr/bin/env python3
"""Zero-dependency Antigravity MCP App server for Codex Delegate telemetry & 3-pool quotas."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import time
from typing import Any, Sequence

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "skills" / "antigravity-codex-delegate" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import codex_runner  # noqa: E402
import quota_router  # noqa: E402
import telemetry  # noqa: E402

SERVER_NAME = "antigravity-codex-delegate-dashboard"
SERVER_VERSION = "0.2.2"
APP_URI = "ui://delegate/dashboard.html"
APP_MIME = "text/html;profile=mcp-app"
DEFAULT_CACHE_TTL_SEC = 20.0


def _iso_utc() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _tool_definitions() -> list[dict[str, Any]]:
    return [
        {
            "name": "open_dashboard",
            "title": "Codex Delegate",
            "description": (
                "Open the 0-token Codex Delegate dashboard showing 3-pool quotas, dynamically assigned models, "
                "Coordinator failover state, and Codex CLI token/cache telemetry."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "force": {
                        "type": "boolean",
                        "description": "Bypass the short in-memory quota/preset cache.",
                    },
                    "action": {
                        "type": "string",
                        "enum": ["snapshot", "clear"],
                        "description": "Optional action: 'snapshot' (default) or 'clear' to reset local telemetry.",
                    },
                },
                "additionalProperties": False,
            },
            "_meta": {
                "ui": {
                    "resourceUri": APP_URI,
                    "visibility": ["model", "app"],
                },
                "com.google.antigravity/ui": {
                    "entrypoints": [
                        {"type": "aux_pane", "title": "Codex Delegate"},
                        {"type": "global", "title": "Codex Delegate"},
                    ]
                },
            },
        },
        {
            "name": "refresh_dashboard",
            "title": "Refresh Dashboard",
            "description": "App-only 0-token refresh of 3-pool quotas, presets, and local JSONL telemetry.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "force": {"type": "boolean"},
                },
                "additionalProperties": False,
            },
            "_meta": {
                "ui": {
                    "visibility": ["app"],
                }
            },
        },
        {
            "name": "clear_telemetry",
            "title": "Clear Telemetry",
            "description": "App-only reset of local Codex Delegate JSONL telemetry history.",
            "inputSchema": {
                "type": "object",
                "properties": {},
                "additionalProperties": False,
            },
            "_meta": {
                "ui": {
                    "visibility": ["app"],
                }
            },
        },
    ]


class DashboardState:
    def __init__(
        self,
        data_dir: Path | str | None = None,
        html_path: Path | str | None = None,
        cache_ttl: float = DEFAULT_CACHE_TTL_SEC,
        brain_dir: Path | str | None = None,
    ) -> None:
        self.data_dir = Path(data_dir).expanduser() if data_dir else None
        self.html_path = Path(html_path).expanduser() if html_path else (Path(__file__).resolve().parent / "dashboard.html")
        self.cache_ttl = cache_ttl
        self.brain_dir = Path(brain_dir).expanduser() if brain_dir else None
        self._cached_probe: dict[str, Any] | None = None
        self._cached_at = 0.0

    def resolve_brain_dir(self) -> tuple[bool, Path | None]:
        if self.brain_dir is not None:
            return True, self.brain_dir
        env_brain = os.environ.get("ACD_BRAIN_DIR")
        if env_brain is not None:
            stripped = env_brain.strip()
            if not stripped or stripped.lower() == "none":
                return False, None
            return True, Path(stripped).expanduser()
        return True, telemetry.default_brain_dir()

    def telemetry_paths(self) -> list[Path]:
        override = os.environ.get("ACD_TELEMETRY_FILE", "").strip()
        if override:
            return [Path(override).expanduser()]
        paths = [telemetry.default_telemetry_path()]
        if self.data_dir is not None:
            data_file = telemetry.default_telemetry_path(data_dir=self.data_dir)
            if data_file != paths[0]:
                paths.append(data_file)
        return paths

    def load_html(self) -> str:
        env_html = os.environ.get("ACD_DASHBOARD_HTML", "").strip()
        target = Path(env_html).expanduser() if env_html else self.html_path
        return target.read_text(encoding="utf-8")

    def _probe_env(self, force: bool = False) -> dict[str, Any]:
        now = time.monotonic()
        if not force and self._cached_probe is not None and (now - self._cached_at) < self.cache_ttl:
            return self._cached_probe

        try:
            agy_probe = quota_router.fetch_agy_status()
            qplan = quota_router.compute_routing_plan(
                agy_probe["usage"], agy_probe["models"], codex_available=agy_probe["codex_available"]
            )
            qplan["agy_available"] = agy_probe["agy_available"]
            qplan["warnings"] = list(dict.fromkeys(agy_probe["warnings"] + qplan["warnings"]))
        except Exception as exc:
            qplan = {
                "ok": False,
                "token_cost": 0,
                "multi_pool_enabled": True,
                "claude_min_effort": quota_router.CLAUDE_MIN_EFFORT,
                "gemini_zone": "unknown",
                "coordinator_action": "keep_gemini",
                "recommended_coordinator_model": "gemini",
                "pools": {"gemini": {}, "third_party": {"resolved": {}, "excluded_claude_low": []}, "codex": {}},
                "warnings": [f"Quota probe error: {exc}"],
                "reason": "Fallback state while quota probe recovers.",
            }

        try:
            codex_bin = codex_runner.resolve_codex_bin()
            cached = codex_runner.load_cached_models()
            presets = codex_runner.resolve_all_presets(codex_runner.read_config(), cached)
        except Exception:
            codex_bin = None
            cached = []
            presets = {}

        self._cached_probe = {
            "quota_plan": qplan,
            "codex": {
                "bin": codex_bin,
                "available": bool(codex_bin),
                "cached_count": len(cached),
                "presets": presets,
            },
        }
        self._cached_at = now
        return self._cached_probe

    def snapshot(self, force: bool = False) -> dict[str, Any]:
        env_probe = self._probe_env(force=force)
        include_brain, brain_path = self.resolve_brain_dir()
        events_summary = telemetry.read_all_events(
            paths=self.telemetry_paths(),
            brain_dir=brain_path,
            limit=50,
            include_brain=include_brain,
        )
        qplan = env_probe["quota_plan"]
        pools = qplan.get("pools", {})
        gem = pools.get("gemini", {})
        tp = pools.get("third_party", {})
        g5 = "n/a" if gem.get("five_hour") is None else f'{gem["five_hour"]:.0%}'
        gw = "n/a" if gem.get("weekly") is None else f'{gem["weekly"]:.0%}'
        t5 = "n/a" if tp.get("five_hour") is None else f'{tp["five_hour"]:.0%}'
        tw = "n/a" if tp.get("weekly") is None else f'{tp["weekly"]:.0%}'
        cache_rate = events_summary.get("cache_hit_rate")
        cache_str = "n/a" if cache_rate is None else f"{cache_rate:.1%}"

        summary_text = (
            f"Codex Delegate v{SERVER_VERSION} (0 LLM tokens) | "
            f"Gemini {qplan.get('gemini_zone', 'unknown').upper()} (5h={g5}, wk={gw}) | "
            f"3P Claude/GPT (5h={t5}, wk={tw}, Claude>={qplan.get('claude_min_effort', 'medium')}) | "
            f"Coordinator={qplan.get('recommended_coordinator_model', 'gemini')} | "
            f"Active={events_summary.get('active_runs', 0)}, Runs={events_summary['total_runs']}, "
            f"tokens={events_summary['total_tokens']:,}, cache={cache_str}"
        )

        payload = {
            "version": SERVER_VERSION,
            "generated_at": _iso_utc(),
            "token_cost": 0,
            "telemetry_paths": [str(p) for p in self.telemetry_paths()],
            "quota_plan": qplan,
            "codex": env_probe["codex"],
            "telemetry": events_summary,
        }
        return {
            "content": [{"type": "text", "text": summary_text}],
            "structuredContent": payload,
            "isError": False,
        }


def handle_request(req: dict[str, Any], state: DashboardState) -> dict[str, Any] | None:
    method = req.get("method")
    req_id = req.get("id")
    params = req.get("params") if isinstance(req.get("params"), dict) else {}

    if req_id is None or (isinstance(method, str) and method.startswith("notifications/")):
        return None

    def ok(result: dict[str, Any]) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": req_id, "result": result}

    def err(code: int, message: str) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}

    if method == "initialize":
        proto = params.get("protocolVersion") or "2025-06-18"
        return ok({
            "protocolVersion": proto,
            "capabilities": {
                "tools": {"listChanged": False},
                "resources": {"listChanged": False},
            },
            "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
        })

    if method == "ping":
        return ok({})

    if method == "resources/list":
        return ok({
            "resources": [
                {
                    "uri": APP_URI,
                    "name": "Codex Delegate Dashboard",
                    "description": "Interactive 0-token multi-pool quota, model allocation, and Codex telemetry panel",
                    "mimeType": APP_MIME,
                    "_meta": {"ui": {"prefersBorder": False}},
                }
            ]
        })

    if method == "resources/read":
        uri = params.get("uri")
        if uri != APP_URI:
            return err(-32602, f"Unknown resource URI: {uri}")
        try:
            text = state.load_html()
        except OSError as exc:
            return err(-32603, f"Could not load dashboard HTML: {exc}")
        return ok({
            "contents": [
                {
                    "uri": APP_URI,
                    "mimeType": APP_MIME,
                    "text": text,
                    "_meta": {"ui": {"prefersBorder": False}},
                }
            ]
        })

    if method == "tools/list":
        return ok({"tools": _tool_definitions()})

    if method == "tools/call":
        tool_name = params.get("name")
        arguments = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
        if tool_name == "open_dashboard":
            if arguments.get("action") == "clear":
                telemetry.clear_events(state.telemetry_paths(), write_marker=True)
                return ok(state.snapshot(force=False))
            force = bool(arguments.get("force", False))
            return ok(state.snapshot(force=force))
        if tool_name == "refresh_dashboard":
            force = bool(arguments.get("force", False))
            return ok(state.snapshot(force=force))
        if tool_name == "clear_telemetry":
            telemetry.clear_events(state.telemetry_paths(), write_marker=True)
            return ok(state.snapshot(force=False))
        return ok({
            "content": [{"type": "text", "text": f"Unknown tool: {tool_name}"}],
            "isError": True,
        })

    return err(-32601, f"Method not found: {method}")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=None)
    parser.add_argument("--html", type=Path, default=None)
    args = parser.parse_args(argv)

    if hasattr(sys.stdin, "reconfigure"):
        sys.stdin.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace", newline="\n")

    state = DashboardState(data_dir=args.data_dir, html_path=args.html)

    while True:
        line = sys.stdin.readline()
        if not line:
            break
        line = line.strip()
        if not line:
            continue
        try:
            request = json.loads(line)
        except ValueError as exc:
            reply = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": f"Parse error: {exc}"}}
        else:
            if not isinstance(request, dict):
                reply = {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}}
            else:
                reply = handle_request(request, state)
        if reply is not None:
            sys.stdout.write(json.dumps(reply, ensure_ascii=True) + "\n")
            sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
