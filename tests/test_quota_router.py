import io
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

SCRIPTS_DIR = (
    Path(__file__).resolve().parent.parent
    / "plugin/skills/antigravity-codex-delegate/scripts"
)
sys.path.insert(0, str(SCRIPTS_DIR))

import quota_router as router  # noqa: E402


SAMPLE_AGY_MODELS = """\r\x1b[2K⠋ Fetching available models...\r\x1b[2Kgemini-4-neon-high             Gemini 4 Neon (High)
gemini-4-hydrogen-medium       Gemini 4 Hydrogen (Medium)
claude-opus-5-5-low            Claude Opus 5.5 (Low)
claude-opus-5-5-medium         Claude Opus 5.5 (Medium)
claude-opus-5-5-high           Claude Opus 5.5 (High)
claude-sonnet-5-5-low          Claude Sonnet 5.5 (Low)
claude-sonnet-5-5-medium       Claude Sonnet 5.5 (Medium)
claude-sonnet-5-5-high         Claude Sonnet 5.5 (High)
"""

SAMPLE_AGY_USAGE = {
    "status": "SUCCESS",
    "command": {
        "name": "usage",
        "data": {
            "groups": [
                {
                    "name": "Gemini Models",
                    "buckets": [
                        {"id": "gemini-weekly", "window": "weekly", "remaining_fraction": 0.75, "reset_time": "2026-12-08T00:00:00Z"},
                        {"id": "gemini-5h", "window": "5h", "remaining_fraction": 0.95, "reset_time": "2026-12-05T00:00:00Z"},
                    ],
                },
                {
                    "name": "Claude and GPT models",
                    "buckets": [
                        {"id": "3p-weekly", "window": "weekly", "remaining_fraction": 1.0, "reset_time": "1970-01-01T00:00:00Z"},
                        {"id": "3p-5h", "window": "5h", "remaining_fraction": 1.0, "reset_time": "1970-01-01T00:00:00Z"},
                    ],
                },
            ]
        },
    },
}


class QuotaRouterTests(unittest.TestCase):
    def test_parse_models_strips_spinner_and_excludes_claude_low(self) -> None:
        parsed = router.parse_agy_models(SAMPLE_AGY_MODELS)
        self.assertEqual(parsed["claude_min_effort"], "medium")
        claude_ids = {m["id"] for m in parsed["claude"]}
        self.assertNotIn("claude-opus-5-5-low", claude_ids)
        self.assertNotIn("claude-sonnet-5-5-low", claude_ids)
        self.assertEqual(
            set(parsed["excluded_claude_low"]),
            {"claude-opus-5-5-low", "claude-sonnet-5-5-low"},
        )
        self.assertEqual(parsed["resolved_3p"]["claude_fast"], "claude-sonnet-5-5-medium")
        self.assertEqual(parsed["resolved_3p"]["claude_standard"], "claude-sonnet-5-5-high")
        self.assertEqual(parsed["resolved_3p"]["claude_deep"], "claude-opus-5-5-high")
        self.assertEqual(parsed["resolved_3p"]["coordinator_failover"], "claude-opus-5-5-high")

    def test_dynamic_future_models_and_builtin_gpt_resolution(self) -> None:
        future_models = """
claude-sonnet-5-5-high         Claude Sonnet 5.5 (High)
claude-opus-6-0-low            Claude Opus 6.0 (Low)
claude-opus-6-0-medium         Claude Opus 6.0 (Medium)
gpt-5.4-mini-medium            GPT-5.4 Mini (Medium)
gpt-5.4-high                   GPT-5.4 (High)
"""
        parsed = router.parse_agy_models(future_models)
        self.assertIn("claude-opus-6-0-low", parsed["excluded_claude_low"])
        self.assertEqual(parsed["resolved_3p"]["claude_deep"], "claude-opus-6-0-medium")
        self.assertEqual(parsed["resolved_3p"]["gpt_fast"], "gpt-5.4-mini-medium")
        self.assertEqual(parsed["resolved_3p"]["gpt_standard"], "gpt-5.4-high")

    def test_never_picks_claude_even_if_only_low_exists(self) -> None:
        low_only = """
claude-opus-5-5-low            Claude Opus 5.5 (Low)
claude-sonnet-5-5-low          Claude Sonnet 5.5 (Low)
"""
        parsed = router.parse_agy_models(low_only)
        self.assertEqual(parsed["claude"], [])
        self.assertIsNone(parsed["resolved_3p"]["coordinator_failover"])
        usage = router.simulated_usage_payload(0.05, 0.50, 0.90, 0.90)
        plan = router.compute_routing_plan(usage, parsed, codex_available=True)
        self.assertEqual(plan["coordinator_action"], "keep_gemini")
        self.assertTrue(plan["warnings"])

    def test_parse_usage_and_green_yellow_red_failover(self) -> None:
        models = router.parse_agy_models(SAMPLE_AGY_MODELS)
        green_usage = router.parse_agy_usage(SAMPLE_AGY_USAGE)
        green_plan = router.compute_routing_plan(green_usage, models)
        self.assertEqual(green_plan["gemini_zone"], "green")
        self.assertEqual(green_plan["coordinator_action"], "keep_gemini")
        self.assertEqual(green_plan["subagent_routing"]["architecture_and_semantic_review"]["pool"], "third_party")

        yellow_usage = router.simulated_usage_payload(0.22, 0.70, 0.90, 0.95)
        yellow_plan = router.compute_routing_plan(yellow_usage, models)
        self.assertEqual(yellow_plan["gemini_zone"], "yellow")
        self.assertEqual(yellow_plan["coordinator_action"], "keep_gemini")

        red_usage = router.simulated_usage_payload(0.08, 0.65, 0.95, 1.0)
        red_plan = router.compute_routing_plan(red_usage, models)
        self.assertEqual(red_plan["gemini_zone"], "red")
        self.assertEqual(red_plan["coordinator_action"], "failover_silent")
        self.assertEqual(red_plan["recommended_coordinator_model"], "claude-opus-5-5-high")
        self.assertIn("claude-opus-5-5-high", red_plan["swarm_failover_call"])

        both_red = router.simulated_usage_payload(0.05, 0.05, 0.10, 0.10)
        exhausted_plan = router.compute_routing_plan(both_red, models)
        self.assertEqual(exhausted_plan["coordinator_action"], "keep_gemini")
        self.assertTrue(exhausted_plan["warnings"])

    def test_missing_agy_degrades_gracefully(self) -> None:
        with patch.object(router, "resolve_agy_bin", return_value=None), patch.object(
            router, "resolve_codex_available", return_value=True
        ):
            probe = router.fetch_agy_status()
        self.assertFalse(probe["agy_available"])
        plan = router.compute_routing_plan(probe["usage"], probe["models"], codex_available=probe["codex_available"])
        self.assertTrue(plan["ok"])
        self.assertEqual(plan["coordinator_action"], "keep_gemini")

    def test_cli_simulate_json(self) -> None:
        buf = io.StringIO()
        with patch.object(sys, "stdout", buf):
            rc = router.main([
                "simulate",
                "--gemini-5h", "0.08",
                "--gemini-weekly", "0.60",
                "--third-party-5h", "0.95",
                "--third-party-weekly", "1.0",
                "--json",
            ])
        self.assertEqual(rc, 0)
        payload = json.loads(buf.getvalue())
        self.assertTrue(payload["multi_pool_enabled"])
        self.assertEqual(payload["claude_min_effort"], "medium")
        self.assertEqual(payload["coordinator_action"], "failover_silent")
        self.assertNotIn("-low", payload["recommended_coordinator_model"])


if __name__ == "__main__":
    unittest.main()
