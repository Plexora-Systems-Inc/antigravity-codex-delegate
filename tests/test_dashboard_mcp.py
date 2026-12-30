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
        env["ACD_BRAIN_DIR"] = ""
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
        self.assertEqual(summary["recent_events"][0]["plugin"], "antigravity-codex-delegate")
        self.assertEqual(summary["recent_events"][0]["status"], "done")

    def test_active_codex_run_live_running_and_interrupted_detection(self) -> None:
        partial_events = self.root / "partial.events.jsonl"
        partial_events.write_text(
            json.dumps({
                "type": "turn.completed",
                "usage": {"input_tokens": 300, "cached_input_tokens": 200, "output_tokens": 50},
            }) + "\n",
            encoding="utf-8",
        )
        self.assertTrue(
            telemetry.write_active_run(
                "live-run-1",
                {
                    "pid": os.getpid(),
                    "mode": "execute",
                    "preset": "standard",
                    "model": "gpt-6.2-sol",
                    "effort": "high",
                    "workspace": str(self.root),
                    "events_file": str(partial_events),
                },
                telemetry_path=self.telemetry_file,
            )
        )
        self.assertTrue(
            telemetry.write_active_run(
                "dead-run-2",
                {
                    "pid": 9999999,
                    "mode": "review",
                    "preset": "standard",
                    "model": "gpt-6.2-sol",
                    "effort": "high",
                    "workspace": str(self.root),
                },
                telemetry_path=self.telemetry_file,
            )
        )

        summary = telemetry.read_all_events(paths=[self.telemetry_file], include_brain=False)
        self.assertEqual(summary["total_runs"], 2)
        self.assertEqual(summary["active_runs"], 1)
        by_id = {ev["run_id"]: ev for ev in summary["recent_events"]}
        self.assertEqual(by_id["live-run-1"]["status"], "running")
        self.assertEqual(by_id["live-run-1"]["plugin"], "antigravity-codex-delegate")
        self.assertEqual(by_id["live-run-1"]["usage"]["total_tokens"], 350)
        self.assertEqual(by_id["dead-run-2"]["status"], "interrupted")

        telemetry.remove_active_run("live-run-1", telemetry_path=self.telemetry_file)
        telemetry.remove_active_run("dead-run-2", telemetry_path=self.telemetry_file)
        after = telemetry.read_all_events(paths=[self.telemetry_file], include_brain=False)
        self.assertEqual(after["total_runs"], 0)

    def test_brain_scanner_multipool_statuses_plugins_and_clear_marker(self) -> None:
        brain = self.root / "brain"
        parent_id = "conv-parent-1"
        p_sys = brain / parent_id / ".system_generated"
        (p_sys / "subagents").mkdir(parents=True)
        (p_sys / "swarm").mkdir(parents=True)
        (p_sys / "logs").mkdir(parents=True)

        # Parent transcript records a 429 error for sub-err
        (p_sys / "logs" / "transcript.jsonl").write_text(
            json.dumps({
                "type": "SYSTEM_MESSAGE",
                "content": 'The subagent Swarm Worker (sub-err) with id "sub-err" encountered an error: RESOURCE_EXHAUSTED (code 429)',
            }) + "\n",
            encoding="utf-8",
        )

        # Swarm members file
        (p_sys / "swarm" / "members.json").write_text(
            json.dumps({
                "title": "Test Swarm",
                "members": {
                    "reviewer": {
                        "conversation_id": "sub-wait",
                        "role": "worker",
                        "phase": "WAITING",
                        "applied_model": "claude-sonnet-5-5-high",
                        "killed": False,
                    },
                    "errored": {
                        "conversation_id": "sub-err",
                        "role": "worker",
                        "phase": "KILLED",
                        "applied_model": "claude-sonnet-5-5-high",
                        "killed": True,
                    },
                },
            }),
            encoding="utf-8",
        )

        def mk_sub(sub_id: str, type_name: str, role: str, state: str, steps: list[dict[str, Any]], stale_sec: float = 0.0) -> None:
            (p_sys / "subagents" / f"{sub_id}.json").write_text(
                json.dumps({
                    "conversationId": sub_id,
                    "subagentDescriptor": {"typeName": type_name, "role": role},
                    "state": state,
                }),
                encoding="utf-8",
            )
            t_path = brain / sub_id / ".system_generated" / "logs" / "transcript.jsonl"
            t_path.parent.mkdir(parents=True)
            t_path.write_text("\n".join(json.dumps(s) for s in steps) + "\n", encoding="utf-8")
            if stale_sec > 0:
                old = os.path.getmtime(t_path) - stale_sec
                os.utime(t_path, (old, old))

        mk_sub("sub-done", "research", "Codebase Analyst", "SUBAGENT_STATE_ALIVE", [
            {"type": "USER_INPUT", "status": "DONE", "created_at": "2026-12-05T10:00:00Z"},
            {
                "type": "PLANNER_RESPONSE", "status": "DONE", "created_at": "2026-12-05T10:00:10Z",
                "model": "gemini-4-hydrogen-tiered-high",
                "input_tokens": 100, "cache_read_tokens": 900, "output_tokens": 50,
            },
        ])
        mk_sub("sub-run", "codex-worker", "Delegate Worker", "SUBAGENT_STATE_ALIVE", [
            {"type": "PLANNER_RESPONSE", "status": "RUNNING", "created_at": "2026-12-05T10:01:00Z", "model": "gemini-4-hydrogen-tiered-medium"},
        ])
        mk_sub("sub-wait", "worker", "Swarm Worker (reviewer)", "SUBAGENT_STATE_ALIVE", [
            {"type": "PLANNER_RESPONSE", "status": "DONE", "created_at": "2026-12-05T10:02:00Z", "model": "claude-sonnet-5-5-high"},
        ])
        mk_sub("sub-err", "worker", "Swarm Worker (errored)", "SUBAGENT_STATE_KILLED", [
            {"type": "PLANNER_RESPONSE", "status": "DONE", "created_at": "2026-12-05T10:03:00Z", "model": "claude-sonnet-5-5-high"},
        ])
        mk_sub("sub-int", "self", "Stalled Helper", "SUBAGENT_STATE_ALIVE", [
            {"type": "GENERIC", "status": "DONE", "created_at": "2026-12-05T10:04:00Z"},
        ], stale_sec=300.0)
        mk_sub("sub-kill", "custom-plugin:helper", "Plugin Helper", "SUBAGENT_STATE_KILLED", [
            {"type": "PLANNER_RESPONSE", "status": "DONE", "created_at": "2026-12-05T10:05:00Z", "model": "gemini-4-flash"},
        ])

        summary = telemetry.read_all_events(paths=[self.telemetry_file], brain_dir=brain, limit=20)
        self.assertEqual(summary["total_runs"], 6)
        self.assertEqual(summary["active_runs"], 2)  # sub-run + sub-wait
        self.assertLessEqual(summary["cache_hit_rate"], 1.0)
        self.assertAlmostEqual(summary["cache_hit_rate"], 0.9)

        by_id = {ev["event_id"]: ev for ev in summary["recent_events"]}
        self.assertEqual((by_id["sub-done"]["pool"], by_id["sub-done"]["plugin"], by_id["sub-done"]["status"]), ("gemini", "antigravity-native", "done"))
        self.assertEqual((by_id["sub-run"]["pool"], by_id["sub-run"]["plugin"], by_id["sub-run"]["status"]), ("gemini", "antigravity-codex-delegate", "running"))
        self.assertEqual((by_id["sub-wait"]["pool"], by_id["sub-wait"]["plugin"], by_id["sub-wait"]["status"]), ("third_party", "swarm", "waiting"))
        self.assertEqual((by_id["sub-err"]["pool"], by_id["sub-err"]["plugin"], by_id["sub-err"]["status"]), ("third_party", "swarm", "error"))
        self.assertIn("429", by_id["sub-err"]["summary"])
        self.assertEqual(by_id["sub-int"]["status"], "interrupted")
        self.assertEqual((by_id["sub-kill"]["plugin"], by_id["sub-kill"]["status"]), ("custom-plugin", "killed"))

        # Clear marker hides historical completed/errored/idle-waiting events, keeps actively running tasks
        telemetry.clear_events([self.telemetry_file], write_marker=True)
        after_clear = telemetry.read_all_events(paths=[self.telemetry_file], brain_dir=brain, limit=20)
        remaining_ids = {ev["event_id"] for ev in after_clear["recent_events"]}
        self.assertEqual(remaining_ids, {"sub-run"})

    def test_dashboard_html_local_timezone_and_pool_plugin_column(self) -> None:
        html_doc = (MCP_DIR / "dashboard.html").read_text(encoding="utf-8")
        self.assertIn("formatLocalTimestamp", html_doc)
        self.assertIn("Pool / Plugin", html_doc)
        self.assertIn("Auto 5s", html_doc)
        self.assertIn("v0.3.0", html_doc)
        self.assertIn("ev.debate", html_doc)
        self.assertIn("blocking: ", html_doc)
        self.assertIn("convergence_vote", html_doc)
        self.assertNotIn('.replace("Z", "")', html_doc)

    def test_debate_telemetry_metadata_and_debater_inference(self) -> None:
        self.assertEqual(telemetry._infer_pool("host-default", "codex-debater"), "codex")
        self.assertEqual(telemetry._infer_plugin("codex-debater", False), "antigravity-codex-delegate")

        ev = telemetry.event_from_codex_report(
            {
                "ok": True,
                "mode": "resume",
                "debate_round": 2,
                "persona": "short_seller_risk",
                "exit_code": 0,
                "preset": "standard",
                "model": "gpt-6.2-sol",
                "effort": "high",
                "elapsed_sec": 4.2,
                "usage": {"input_tokens": 500, "cached_input_tokens": 300, "output_tokens": 120, "total_tokens": 620},
            },
            {
                "domain": "investing",
                "round": 2,
                "persona": "short_seller_risk",
                "confidence": 0.67,
                "challenges": [
                    {"severity": "blocking"},
                    {"severity": "minor"},
                ],
                "convergence_vote": "needs_evidence",
                "summary": "Waiting on Q4 margin fact.",
            },
            self.root,
        )
        self.assertEqual(ev["mode"], "deliberate-r2")
        self.assertEqual(ev["debate"]["persona"], "short_seller_risk")
        self.assertAlmostEqual(ev["debate"]["confidence"], 0.67)
        self.assertEqual(ev["debate"]["blocking_challenges"], 1)
        self.assertEqual(ev["debate"]["convergence_vote"], "needs_evidence")


if __name__ == "__main__":
    unittest.main()
