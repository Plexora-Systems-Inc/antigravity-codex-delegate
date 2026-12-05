import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from typing import Any
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT / "plugin/skills/antigravity-codex-delegate/scripts"
MCP_DIR = ROOT / "plugin/mcp"

for p in (str(SCRIPTS_DIR), str(MCP_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

import codex_runner as runner  # noqa: E402
import dashboard_server as server  # noqa: E402
import telemetry  # noqa: E402


class TelemetryAndMcpAppTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.telemetry_file = self.root / "events.jsonl"

    def test_telemetry_append_read_dedup_malformed_and_clear(self) -> None:
        self.assertTrue(
            telemetry.append_event(
                {
                    "timestamp": "2026-12-04T16:00:00Z",
                    "pool": "codex",
                    "mode": "execute",
                    "ok": True,
                    "preset": "standard",
                    "model": "gpt-6.2-sol",
                    "effort": "high",
                    "elapsed_sec": 12.5,
                    "usage": {"input_tokens": 1000, "cached_input_tokens": 800, "output_tokens": 200, "total_tokens": 1200},
                    "summary": "Implemented module cleanly.",
                },
                path=self.telemetry_file,
            )
        )
        # Inject malformed JSONL line to verify tolerance.
        with self.telemetry_file.open("a", encoding="utf-8") as fh:
            fh.write("{not-valid-json\n")
        self.assertTrue(
            telemetry.append_event(
                {
                    "timestamp": "2026-12-04T16:05:00Z",
                    "pool": "third_party",
                    "mode": "swarm-review",
                    "ok": True,
                    "model": "claude-sonnet-5-5-high",
                    "effort": "high",
                    "usage": {"input_tokens": 2000, "cached_input_tokens": 1000, "output_tokens": 400, "total_tokens": 2400},
                },
                path=self.telemetry_file,
            )
        )

        # Deduplicate across overlapping files
        summary = telemetry.read_events([self.telemetry_file, self.telemetry_file], limit=10)
        self.assertEqual(summary["total_runs"], 2)
        self.assertEqual(summary["total_tokens"], 3600)
        self.assertAlmostEqual(summary["cache_hit_rate"], 1800 / 3000)
        self.assertEqual(summary["by_pool"]["codex"]["runs"], 1)
        self.assertEqual(summary["by_pool"]["third_party"]["runs"], 1)
        self.assertEqual(summary["recent_events"][0]["pool"], "third_party")

        cleared = telemetry.clear_events([self.telemetry_file])
        self.assertEqual(cleared, 1)
        self.assertEqual(telemetry.read_events([self.telemetry_file])["total_runs"], 0)

    def test_mcp_server_stdio_handshake_resources_and_app_only_tools(self) -> None:
        telemetry.append_event(
            {
                "timestamp": "2026-12-04T16:10:00Z",
                "pool": "codex",
                "mode": "review",
                "ok": True,
                "preset": "standard",
                "model": "gpt-6.2-sol",
                "effort": "high",
                "verdict": "approve",
                "usage": {"input_tokens": 5000, "cached_input_tokens": 4000, "output_tokens": 300, "total_tokens": 5300},
                "summary": "Scoped review approved.",
            },
            path=self.telemetry_file,
        )
        requests = "\n".join([
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}}),
            json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "resources/list", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 3, "method": "resources/read", "params": {"uri": "ui://delegate/dashboard.html"}}),
            json.dumps({"jsonrpc": "2.0", "id": 4, "method": "tools/list", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "open_dashboard", "arguments": {}}}),
            json.dumps({"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "open_dashboard", "arguments": {"force": True}}}),
            json.dumps({"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "refresh_dashboard", "arguments": {"force": False}}}),
            json.dumps({"jsonrpc": "2.0", "id": 8, "method": "tools/call", "params": {"name": "open_dashboard", "arguments": {"action": "clear"}}}),
            json.dumps({"jsonrpc": "2.0", "id": 9, "method": "tools/call", "params": {"name": "clear_telemetry", "arguments": {}}}),
        ]) + "\n"

        env = os.environ.copy()
        env["ACD_TELEMETRY_FILE"] = str(self.telemetry_file)
        proc = subprocess.run(
            [sys.executable, str(MCP_DIR / "dashboard_server.py"), "--data-dir", str(self.root)],
            input=requests,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=25,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        replies = {item["id"]: item for item in map(json.loads, proc.stdout.splitlines())}
        self.assertEqual(set(replies.keys()), {1, 2, 3, 4, 5, 6, 7, 8, 9})

        self.assertEqual(replies[1]["result"]["serverInfo"]["name"], server.SERVER_NAME)
        res_list = replies[2]["result"]["resources"]
        self.assertEqual(res_list[0]["uri"], "ui://delegate/dashboard.html")
        self.assertEqual(res_list[0]["mimeType"], "text/html;profile=mcp-app")

        html_doc = replies[3]["result"]["contents"][0]["text"]
        self.assertIn("2026-01-26", html_doc)
        self.assertIn("ui/initialize", html_doc)
        self.assertIn('callAppTool("open_dashboard"', html_doc)
        self.assertNotIn("refresh_dashboard", html_doc)
        self.assertNotIn("clear_telemetry", html_doc)
        self.assertNotIn("<script src=", html_doc)

        tools = {t["name"]: t for t in replies[4]["result"]["tools"]}
        self.assertEqual(tools["open_dashboard"]["_meta"]["ui"]["resourceUri"], "ui://delegate/dashboard.html")
        self.assertIn("action", tools["open_dashboard"]["inputSchema"]["properties"])
        eps = tools["open_dashboard"]["_meta"]["com.google.antigravity/ui"]["entrypoints"]
        self.assertEqual({e["type"] for e in eps}, {"aux_pane", "global"})
        self.assertEqual(tools["refresh_dashboard"]["_meta"]["ui"]["visibility"], ["app"])
        self.assertEqual(tools["clear_telemetry"]["_meta"]["ui"]["visibility"], ["app"])

        sc_open = replies[5]["result"]["structuredContent"]
        self.assertEqual(sc_open["token_cost"], 0)
        self.assertEqual(sc_open["telemetry"]["total_runs"], 1)
        self.assertEqual(sc_open["telemetry"]["total_tokens"], 5300)

        sc_force = replies[6]["result"]["structuredContent"]
        self.assertEqual(sc_force["telemetry"]["total_runs"], 1)

        sc_refresh = replies[7]["result"]["structuredContent"]
        self.assertEqual(sc_refresh["telemetry"]["total_runs"], 1)

        sc_open_clear = replies[8]["result"]["structuredContent"]
        self.assertEqual(sc_open_clear["telemetry"]["total_runs"], 0)

        sc_clear = replies[9]["result"]["structuredContent"]
        self.assertEqual(sc_clear["telemetry"]["total_runs"], 0)

    def test_codex_runner_collect_run_records_telemetry_without_polluting_home(self) -> None:
        fake_bin = self.root / ("codex.cmd" if os.name == "nt" else "codex")
        fake_bin.write_text("#!/bin/sh\necho fake\n", encoding="utf-8")
        if os.name != "nt":
            os.chmod(fake_bin, 0o755)

        out_path = self.root / "run.md"
        events_path = self.root / "run.events.jsonl"
        events_path.write_text(
            "\n".join([
                json.dumps({"type": "thread.started", "thread_id": "thr_demo"}),
                json.dumps({
                    "type": "turn.completed",
                    "usage": {"input_tokens": 120, "cached_input_tokens": 80, "output_tokens": 25},
                }),
            ]) + "\n",
            encoding="utf-8",
        )
        ws = self.root / "ws"
        ws.mkdir()

        def fake_run(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
            out_idx = argv.index("-o") + 1
            Path(argv[out_idx]).write_text("Fixed cleanly.", encoding="utf-8")
            Path(kwargs["stdout"].name).write_text(events_path.read_text(encoding="utf-8"), encoding="utf-8")
            return subprocess.CompletedProcess(argv, 0)

        home_dir = self.root / "home"
        home_dir.mkdir()
        env = os.environ.copy()
        env.update({"HOME": str(home_dir), "USERPROFILE": str(home_dir), "ACD_TELEMETRY_FILE": str(self.telemetry_file)})
        with patch.dict(os.environ, env, clear=True), \
             patch.object(Path, "home", return_value=home_dir), \
             patch.object(runner, "resolve_codex_bin", return_value=str(fake_bin)), \
             patch.object(runner, "git", return_value=subprocess.CompletedProcess([], 1, "", "")), \
             patch.object(runner.subprocess, "run", side_effect=fake_run):
            rc = runner.main([
                "execute", "--workspace", str(ws), "--prompt", "hi",
                "--out", str(out_path), "--json-result",
            ])

        self.assertEqual(rc, 0)
        summary = telemetry.read_events([self.telemetry_file])
        self.assertEqual(summary["total_runs"], 1)
        self.assertEqual(summary["total_tokens"], 145)
        self.assertEqual(summary["recent_events"][0]["pool"], "codex")


if __name__ == "__main__":
    unittest.main()
