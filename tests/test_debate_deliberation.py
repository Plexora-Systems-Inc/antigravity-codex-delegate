import json
import os
from pathlib import Path
import sys
import tempfile
from typing import Any
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT / "plugin/skills/antigravity-codex-delegate/scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import debate_ledger as dl  # noqa: E402
import telemetry  # noqa: E402


def _make_turn(
    domain: str,
    round_num: int,
    persona: str,
    stance: str,
    confidence: float,
    vote: str,
    assumptions: list[dict[str, str]] | None = None,
    challenges: list[dict[str, str]] | None = None,
    concessions: list[dict[str, str]] | None = None,
    conditional_plan: str = "Proceed only if verification passes.",
    summary: str = "Concise turn summary.",
) -> dict[str, Any]:
    return {
        "domain": domain,
        "round": round_num,
        "persona": persona,
        "stance": stance,
        "confidence": confidence,
        "uncertainty_drivers": ["Pending longitudinal data"],
        "key_assumptions": assumptions or [
            {
                "id": f"{persona}-A1",
                "statement": "Baseline thesis assumption",
                "fragility": "medium",
                "evidence_type": "estimate",
            }
        ],
        "evidence_refs": ["F1"],
        "challenges": challenges or [],
        "concessions": concessions or [],
        "conditional_plan": conditional_plan,
        "convergence_vote": vote,
        "summary": summary,
    }


class DebateDeliberationTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.ledger = self.root / "ledger.json"
        self.telemetry_file = self.root / "events.jsonl"

    def test_investing_evidence_gate_delta_concessions_and_render(self) -> None:
        dl.init_ledger(
            self.ledger,
            topic="Allocate 15% cash to semiconductor ETF?",
            domain="investing",
            max_rounds=3,
            debate_id="semi-etf-test",
        )
        dl.add_fact(
            self.ledger,
            fact_id="F1",
            statement="Forward P/E is 26x vs 10y median 21x",
            source="Mock Fact Pack 2026-12",
        )
        st0 = dl.compute_status(dl.load_ledger(self.ledger))
        self.assertEqual(st0["action"], "awaiting_round1")

        # Round 1: bull + bear with blocking factual challenge
        bull_r1 = _make_turn(
            domain="investing",
            round_num=1,
            persona="long_term_compounder",
            stance="Stage 3 tranches over 90 days.",
            confidence=0.72,
            vote="needs_rebuttal",
            assumptions=[{
                "id": "B-A1",
                "statement": "AI capex grows >20% YoY in 2027",
                "fragility": "high",
                "evidence_type": "estimate",
            }],
        )
        bear_r1 = _make_turn(
            domain="investing",
            round_num=1,
            persona="short_seller_risk",
            stance="Hold cash until hyperscaler capex guidance confirms.",
            confidence=0.68,
            vote="needs_evidence",
            challenges=[{
                "target_agent": "bull",
                "target_id": "B-A1",
                "challenge_type": "factual",
                "severity": "blocking",
                "critique": "2027 capex consensus has not been verified in Fact Pack.",
                "counterexample": "2022 inventory digestion cut capex expectations sharply.",
                "falsification_signal": "Top-4 hyperscaler FY27 capex guide >= +15% YoY.",
            }],
        )
        with patch.dict(os.environ, {"ACD_TELEMETRY_FILE": str(self.telemetry_file)}):
            dl.record_turn(
                self.ledger, agent="bull", turn_data=bull_r1,
                pool="gemini", model="gemini-pro", log_telemetry=True,
            )
            dl.record_turn(
                self.ledger, agent="bear", turn_data=bear_r1,
                pool="codex", model="gpt-6.2-sol", log_telemetry=True,
            )

        st1 = dl.compute_status(dl.load_ledger(self.ledger))
        self.assertEqual(st1["action"], "trigger_evidence_gate")
        self.assertEqual(len(st1["open_blocking_factual"]), 1)
        self.assertEqual(st1["needs_evidence_agents"], ["bear"])

        # Telemetry recorded debate metadata
        ev_sum = telemetry.read_events([self.telemetry_file])
        self.assertEqual(ev_sum["total_runs"], 2)
        by_mode = {e["debate"]["persona"]: e for e in ev_sum["recent_events"]}
        self.assertEqual(by_mode["short_seller_risk"]["mode"], "deliberate-r1")
        self.assertEqual(by_mode["short_seller_risk"]["debate"]["blocking_challenges"], 1)

        # Chair verifies missing fact -> gate clears for Round 2
        dl.add_fact(
            self.ledger,
            fact_id="F2",
            statement="Hyperscaler FY27 consensus capex guide is +18% YoY",
            source="Mock Earnings Digest 2026-12",
            resolves=["B-A1"],
        )
        st_after_fact = dl.compute_status(dl.load_ledger(self.ledger))
        self.assertEqual(st_after_fact["action"], "continue_rebuttal_round")

        delta_md = dl.format_delta(dl.load_ledger(self.ledger))
        self.assertIn("F2", delta_md)
        self.assertIn("Hyperscaler FY27 consensus capex", delta_md)

        # Round 2: both converge with explicit concession
        bull_r2 = _make_turn(
            domain="investing",
            round_num=2,
            persona="long_term_compounder",
            stance="Cap allocation at 10% across 3 tranches with 12% drawdown pause.",
            confidence=0.70,
            vote="converged",
            concessions=[{
                "accepted_id": "B-A1",
                "from_agent": "bear",
                "why_convinced": "Agreed to verify capex guide before releasing tranche 2.",
            }],
            conditional_plan="Buy 3.3% now, 3.3% after Q1 guide >= +15%, pause on >12% drawdown.",
            summary="Staged 10% entry with drawdown guardrail.",
        )
        bear_r2 = _make_turn(
            domain="investing",
            round_num=2,
            persona="short_seller_risk",
            stance="Accept staged 10% entry with explicit capex and drawdown kill-switch.",
            confidence=0.66,
            vote="converged",
            concessions=[{
                "accepted_id": "B-A1",
                "from_agent": "bull",
                "why_convinced": "F2 confirms +18% capex consensus.",
            }],
            conditional_plan="Halt tranches if capex guide drops below +10% YoY.",
            summary="Conditionally aligned with staged sizing.",
        )
        dl.record_turn(self.ledger, agent="bull", turn_data=bull_r2, pool="gemini", model="gemini-pro")
        dl.record_turn(self.ledger, agent="bear", turn_data=bear_r2, pool="codex", model="gpt-6.2-sol")

        st2 = dl.compute_status(dl.load_ledger(self.ledger))
        self.assertEqual(st2["action"], "converged_ready_for_synthesis")

        rendered = dl.render_synthesis(dl.load_ledger(self.ledger))
        self.assertIn("## 1. Consensus Actions & Guardrails", rendered)
        self.assertIn("## 2. Conditional Decision Tree & Kill-Switches", rendered)
        self.assertIn("## 3. Cognitive Bias & Blind-Spot Audit", rendered)
        self.assertIn("## 4. Unreconciled Value Trade-offs for User", rendered)
        self.assertIn("conceded `B-A1`", rendered)

    def test_psychology_value_tradeoff_escalation(self) -> None:
        dl.init_ledger(
            self.ledger,
            topic="Leave high-paying role for sabbatical?",
            domain="psychology-behavioral",
            max_rounds=3,
        )
        analyst = _make_turn(
            domain="psychology-behavioral",
            round_num=1,
            persona="cognitive_behavioral_analyst",
            stance="Run a 2-week unpaid trial before resigning to reduce catastrophizing.",
            confidence=0.64,
            vote="converged",
            challenges=[{
                "target_agent": "empath",
                "target_id": "E-A1",
                "challenge_type": "bias",
                "severity": "major",
                "critique": "Risk of emotional exhaustion distorting long-term career optionality.",
                "counterexample": "Burnout peaks can feel permanent despite recovering after rest.",
                "falsification_signal": "Energy score after 14 days away from Slack.",
            }],
        )
        empath = _make_turn(
            domain="psychology-behavioral",
            round_num=1,
            persona="human_systems_empath",
            stance="Autonomy vs financial safety is a personal value choice for the user.",
            confidence=0.58,
            vote="value_tradeoff_for_user",
        )
        dl.record_turn(self.ledger, agent="analyst", turn_data=analyst, pool="third_party")
        dl.record_turn(self.ledger, agent="empath", turn_data=empath, pool="gemini")

        status = dl.compute_status(dl.load_ledger(self.ledger))
        self.assertEqual(status["action"], "escalate_value_tradeoff")
        self.assertEqual(status["value_tradeoff_agents"], ["empath"])
        rendered = dl.render_synthesis(dl.load_ledger(self.ledger))
        self.assertIn("Autonomy vs financial safety", rendered)

    def test_max_rounds_reached_arbitrate(self) -> None:
        dl.init_ledger(self.ledger, topic="Pick database engine", domain="engineering", max_rounds=2)
        t1 = _make_turn(
            domain="engineering",
            round_num=2,
            persona="minimalist_architect",
            stance="Keep Postgres.",
            confidence=0.75,
            vote="needs_rebuttal",
        )
        t2 = _make_turn(
            domain="engineering",
            round_num=2,
            persona="sre_security_redteam",
            stance="Evaluate CockroachDB.",
            confidence=0.71,
            vote="needs_rebuttal",
        )
        dl.record_turn(self.ledger, agent="arch", turn_data=t1, pool="third_party")
        dl.record_turn(self.ledger, agent="sre", turn_data=t2, pool="codex")
        status = dl.compute_status(dl.load_ledger(self.ledger))
        self.assertEqual(status["action"], "max_rounds_reached_arbitrate")

    def test_schema_validation_rejects_invalid_turn(self) -> None:
        dl.init_ledger(self.ledger, topic="Schema check", domain="general-strategy")
        bad_turn = _make_turn(
            domain="general-strategy",
            round_num=1,
            persona="opportunity_strategist",
            stance="Act now.",
            confidence=0.8,
            vote="converged",
        )
        bad_turn["unexpected_field"] = "nope"
        with self.assertRaises(ValueError):
            dl.record_turn(self.ledger, agent="opt", turn_data=bad_turn)

        missing_turn = _make_turn(
            domain="general-strategy",
            round_num=1,
            persona="opportunity_strategist",
            stance="Act now.",
            confidence=0.8,
            vote="invalid_vote",
        )
        with self.assertRaises(ValueError):
            dl.record_turn(self.ledger, agent="opt", turn_data=missing_turn)


if __name__ == "__main__":
    unittest.main()
