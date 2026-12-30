#!/usr/bin/env python3
"""Zero-token structured deliberation ledger for multi-round 3-pool debates."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from typing import Any, Sequence

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import codex_runner  # noqa: E402
import telemetry  # noqa: E402

DOMAINS = (
    "investing",
    "psychology-behavioral",
    "engineering",
    "general-strategy",
    "other",
)
SCHEMA_PATH = SCRIPT_DIR.parent / "resources" / "debate.schema.json"


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _slug_id(topic: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", topic.lower()).strip("-")[:36] or "debate"
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    return f"{slug}-{stamp}"


def _write_json_atomic(path: Path, data: dict[str, Any]) -> None:
    path = path.expanduser().absolute()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    tmp_path = Path(tmp_name)
    try:
        if os.name != "nt":
            os.chmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
        os.replace(tmp_path, path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def load_ledger(path: Path) -> dict[str, Any]:
    """Load and lightly validate a debate ledger JSON file."""
    target = path.expanduser()
    if not target.is_file():
        raise ValueError(f"ledger file does not exist: {target}")
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except ValueError as err:
        raise ValueError(f"invalid JSON in ledger {target}: {err}") from None
    if not isinstance(data, dict) or "topic" not in data or "turns" not in data:
        raise ValueError(f"malformed debate ledger: {target}")
    data.setdefault("facts", [])
    data.setdefault("next_seq", 1)
    data.setdefault("max_rounds", 3)
    data.setdefault("domain", "general-strategy")
    return data


def load_debate_schema() -> dict[str, Any]:
    """Load resources/debate.schema.json."""
    if not SCHEMA_PATH.is_file():
        raise ValueError(f"debate schema missing: {SCHEMA_PATH}")
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    if not isinstance(schema, dict):
        raise ValueError("debate schema must be a JSON object")
    return schema


def init_ledger(
    path: Path,
    topic: str,
    domain: str = "general-strategy",
    max_rounds: int = 3,
    debate_id: str | None = None,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Initialize a new debate ledger file."""
    if max_rounds < 1:
        raise ValueError("--max-rounds must be >= 1")
    target = path.expanduser()
    if target.exists() and not overwrite:
        raise ValueError(f"ledger already exists: {target} (pass --overwrite to replace)")
    ledger: dict[str, Any] = {
        "schema_version": "1.0",
        "debate_id": debate_id or _slug_id(topic),
        "topic": topic.strip(),
        "domain": domain,
        "max_rounds": max_rounds,
        "created_at": _utc_now(),
        "updated_at": _utc_now(),
        "next_seq": 1,
        "facts": [],
        "turns": [],
    }
    _write_json_atomic(target, ledger)
    return ledger


def add_fact(
    path: Path,
    fact_id: str,
    statement: str,
    source: str = "",
    verified_by: str = "chair",
    resolves: list[str] | None = None,
) -> dict[str, Any]:
    """Append or update a verified shared fact in the ledger."""
    ledger = load_ledger(path)
    seq = int(ledger.get("next_seq", 1))
    ledger["next_seq"] = seq + 1
    clean_id = fact_id.strip()
    fact_entry: dict[str, Any] = {
        "id": clean_id,
        "statement": statement.strip(),
        "source": source.strip(),
        "verified_by": verified_by.strip() or "chair",
        "resolves": [item.strip() for item in (resolves or []) if item.strip()],
        "seq": seq,
        "added_at": _utc_now(),
    }
    facts: list[dict[str, Any]] = [f for f in ledger["facts"] if f.get("id") != clean_id]
    facts.append(fact_entry)
    ledger["facts"] = facts
    ledger["updated_at"] = _utc_now()
    _write_json_atomic(path, ledger)
    return fact_entry


def _unwrap_turn_payload(raw_data: Any) -> tuple[Any, dict[str, Any]]:
    """Support either raw debate JSON or a codex_runner --json-result envelope."""
    meta: dict[str, Any] = {}
    if (
        isinstance(raw_data, dict)
        and "result" in raw_data
        and isinstance(raw_data.get("result"), dict)
        and "stance" not in raw_data
        and "mode" in raw_data
    ):
        for key in ("pool", "plugin", "model", "effort", "preset", "elapsed_sec", "usage"):
            if raw_data.get(key) is not None:
                meta[key] = raw_data[key]
        return raw_data["result"], meta
    return raw_data, meta


def record_turn(
    path: Path,
    agent: str,
    turn_data: Any,
    pool: str | None = None,
    plugin: str | None = None,
    model: str | None = None,
    effort: str | None = None,
    elapsed_sec: float | None = None,
    usage: dict[str, int] | None = None,
    log_telemetry: bool = False,
) -> dict[str, Any]:
    """Validate and record one agent's debate turn in the ledger."""
    ledger = load_ledger(path)
    payload, env_meta = _unwrap_turn_payload(turn_data)
    schema = load_debate_schema()
    codex_runner.validate_json_schema(payload, schema)

    seq = int(ledger.get("next_seq", 1))
    ledger["next_seq"] = seq + 1

    resolved_pool = (pool or env_meta.get("pool") or "gemini").strip()
    resolved_plugin = (plugin or env_meta.get("plugin") or "").strip() or None
    resolved_model = (model or env_meta.get("model") or "host-default").strip()
    resolved_effort = effort if effort is not None else env_meta.get("effort")
    resolved_elapsed = float(elapsed_sec) if elapsed_sec is not None else float(env_meta.get("elapsed_sec") or 0.0)
    resolved_usage = usage if usage is not None else (
        env_meta.get("usage") if isinstance(env_meta.get("usage"), dict) else {}
    )

    turn_record: dict[str, Any] = {
        "seq": seq,
        "recorded_at": _utc_now(),
        "agent": agent.strip(),
        "pool": resolved_pool,
        "plugin": resolved_plugin,
        "model": resolved_model,
        "effort": resolved_effort,
        "elapsed_sec": resolved_elapsed,
        "usage": telemetry._normalize_usage(resolved_usage),
        "round": int(payload["round"]),
        "persona": payload["persona"],
        "domain": payload["domain"],
        "stance": payload["stance"],
        "confidence": float(payload["confidence"]),
        "uncertainty_drivers": payload["uncertainty_drivers"],
        "key_assumptions": payload["key_assumptions"],
        "evidence_refs": payload["evidence_refs"],
        "challenges": payload["challenges"],
        "concessions": payload["concessions"],
        "conditional_plan": payload["conditional_plan"],
        "convergence_vote": payload["convergence_vote"],
        "summary": payload["summary"],
    }
    ledger["turns"].append(turn_record)
    ledger["updated_at"] = _utc_now()
    _write_json_atomic(path, ledger)

    if log_telemetry:
        blocking_count = sum(
            1 for ch in payload["challenges"] if str(ch.get("severity", "")).lower() == "blocking"
        )
        telemetry.append_event({
            "pool": resolved_pool,
            "plugin": resolved_plugin,
            "mode": f"deliberate-r{payload['round']}",
            "status": "done",
            "ok": True,
            "model": resolved_model,
            "effort": resolved_effort,
            "elapsed_sec": resolved_elapsed,
            "usage": turn_record["usage"],
            "summary": payload["summary"],
            "debate": {
                "debate_id": ledger["debate_id"],
                "domain": payload["domain"],
                "round": int(payload["round"]),
                "persona": payload["persona"],
                "confidence": float(payload["confidence"]),
                "blocking_challenges": blocking_count,
                "convergence_vote": payload["convergence_vote"],
            },
        })
    return turn_record


def _latest_turns_by_agent(turns: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    latest: dict[str, dict[str, Any]] = {}
    for turn in turns:
        agent = str(turn.get("agent") or "").strip()
        if not agent:
            continue
        prev = latest.get(agent)
        if prev is None or (int(turn.get("round", 0)), int(turn.get("seq", 0))) >= (
            int(prev.get("round", 0)),
            int(prev.get("seq", 0)),
        ):
            latest[agent] = turn
    return latest


def _accepted_and_resolved_ids(ledger: dict[str, Any]) -> tuple[set[str], int]:
    accepted: set[str] = set()
    for turn in ledger.get("turns", []):
        for con in turn.get("concessions", []):
            if isinstance(con, dict) and con.get("accepted_id"):
                accepted.add(str(con["accepted_id"]))
    max_fact_seq = 0
    for fact in ledger.get("facts", []):
        if isinstance(fact, dict):
            max_fact_seq = max(max_fact_seq, int(fact.get("seq", 0)))
            for rid in fact.get("resolves", []):
                accepted.add(str(rid))
    return accepted, max_fact_seq


def compute_status(ledger: dict[str, Any]) -> dict[str, Any]:
    """Compute convergence status and next recommended orchestration action."""
    turns: list[dict[str, Any]] = list(ledger.get("turns", []))
    max_rounds = int(ledger.get("max_rounds", 3))
    accepted_ids, max_fact_seq = _accepted_and_resolved_ids(ledger)

    if not turns:
        return {
            "debate_id": ledger["debate_id"],
            "topic": ledger["topic"],
            "domain": ledger["domain"],
            "current_round": 0,
            "max_rounds": max_rounds,
            "facts_count": len(ledger.get("facts", [])),
            "turns_count": 0,
            "agents": [],
            "action": "awaiting_round1",
            "open_blocking_challenges": [],
            "open_blocking_factual": [],
            "needs_evidence_agents": [],
            "value_tradeoff_agents": [],
            "votes": {},
            "confidences": {},
        }

    current_round = max(int(t.get("round", 1)) for t in turns)
    latest_by_agent = _latest_turns_by_agent(turns)

    open_blocking: list[dict[str, Any]] = []
    open_blocking_factual: list[dict[str, Any]] = []
    needs_evidence_agents: list[str] = []
    value_tradeoff_agents: list[str] = []
    votes: dict[str, str] = {}
    confidences: dict[str, float] = {}

    for agent_name, turn in sorted(latest_by_agent.items()):
        t_seq = int(turn.get("seq", 0))
        vote = str(turn.get("convergence_vote") or "")
        votes[agent_name] = vote
        confidences[agent_name] = float(turn.get("confidence", 0.0))

        if vote == "needs_evidence" and t_seq >= max_fact_seq:
            needs_evidence_agents.append(agent_name)
        if vote == "value_tradeoff_for_user":
            value_tradeoff_agents.append(agent_name)

        for ch in turn.get("challenges", []):
            if not isinstance(ch, dict):
                continue
            if str(ch.get("severity", "")).lower() != "blocking":
                continue
            target_id = str(ch.get("target_id") or "")
            if target_id in accepted_ids:
                continue
            ch_type = str(ch.get("challenge_type") or "").lower()
            entry = {
                "from_agent": agent_name,
                "round": int(turn.get("round", 1)),
                "target_agent": ch.get("target_agent"),
                "target_id": target_id,
                "challenge_type": ch_type,
                "critique": ch.get("critique"),
                "falsification_signal": ch.get("falsification_signal"),
            }
            if ch_type == "factual":
                if t_seq >= max_fact_seq:
                    open_blocking_factual.append(entry)
                    open_blocking.append(entry)
            else:
                open_blocking.append(entry)

    all_converged = bool(latest_by_agent) and all(v == "converged" for v in votes.values())

    if open_blocking_factual or needs_evidence_agents:
        action = "trigger_evidence_gate"
    elif value_tradeoff_agents:
        action = "escalate_value_tradeoff"
    elif all_converged and not open_blocking:
        action = "converged_ready_for_synthesis"
    elif current_round >= max_rounds:
        action = "max_rounds_reached_arbitrate"
    else:
        action = "continue_rebuttal_round"

    return {
        "debate_id": ledger["debate_id"],
        "topic": ledger["topic"],
        "domain": ledger["domain"],
        "current_round": current_round,
        "max_rounds": max_rounds,
        "facts_count": len(ledger.get("facts", [])),
        "turns_count": len(turns),
        "agents": sorted(latest_by_agent.keys()),
        "action": action,
        "open_blocking_challenges": open_blocking,
        "open_blocking_factual": open_blocking_factual,
        "needs_evidence_agents": needs_evidence_agents,
        "value_tradeoff_agents": value_tradeoff_agents,
        "votes": votes,
        "confidences": confidences,
    }


def format_delta(ledger: dict[str, Any], target_round: int | None = None) -> str:
    """Format a compact delta markdown packet for the next cross-exam round."""
    status = compute_status(ledger)
    turns: list[dict[str, Any]] = list(ledger.get("turns", []))
    accepted_ids, _ = _accepted_and_resolved_ids(ledger)

    if target_round is not None:
        scoped_turns = [t for t in turns if int(t.get("round", 0)) <= target_round]
    else:
        scoped_turns = turns
    latest_by_agent = _latest_turns_by_agent(scoped_turns)

    lines: list[str] = [
        f"### Debate Delta: {ledger['topic']} (`{ledger['debate_id']}`)",
        f"- Domain: `{ledger['domain']}` | Round: `{status['current_round']}/{status['max_rounds']}` | Next Action: `{status['action']}`",
        "",
        "#### Shared Fact Pack",
    ]
    facts: list[dict[str, Any]] = ledger.get("facts", [])
    if not facts:
        lines.append("- (No shared facts recorded yet.)")
    else:
        for fact in facts:
            src = f" — *{fact['source']}*" if fact.get("source") else ""
            lines.append(f"- `{fact['id']}`: {fact['statement']}{src}")

    lines.extend(["", "#### Latest Agent Positions"])
    if not latest_by_agent:
        lines.append("- (No turns recorded yet.)")
    else:
        for agent_name, turn in sorted(latest_by_agent.items()):
            conf_pct = round(float(turn.get("confidence", 0.0)) * 100)
            lines.append(
                f"- **{agent_name}** (`{turn['persona']}`, R{turn['round']}, conf `{conf_pct}%`, vote `{turn['convergence_vote']}`): "
                f"{turn['stance']}"
            )
            for asm in turn.get("key_assumptions", []):
                lines.append(
                    f"  - `{asm['id']}` [{asm['evidence_type']} | fragility={asm['fragility']}]: {asm['statement']}"
                )
            lines.append(f"  - Conditional plan: {turn['conditional_plan']}")

    lines.extend(["", "#### Open Challenges (Unconceded)"])
    open_items: list[str] = []
    for agent_name, turn in sorted(latest_by_agent.items()):
        for ch in turn.get("challenges", []):
            if str(ch.get("target_id", "")) in accepted_ids:
                continue
            open_items.append(
                f"- [{ch['severity'].upper()} | {ch['challenge_type']}] **{agent_name}** → "
                f"`{ch['target_agent']}`.`{ch['target_id']}`: {ch['critique']} "
                f"(falsify: {ch['falsification_signal']})"
            )
    lines.extend(open_items if open_items else ["- (None open.)"])

    lines.extend(["", "#### Recorded Concessions"])
    con_items: list[str] = []
    for turn in scoped_turns:
        for con in turn.get("concessions", []):
            con_items.append(
                f"- **{turn['agent']}** accepted `{con['accepted_id']}` from `{con['from_agent']}`: {con['why_convinced']}"
            )
    lines.extend(con_items if con_items else ["- (None recorded.)"])
    return "\n".join(lines) + "\n"


def render_synthesis(ledger: dict[str, Any]) -> str:
    """Render the 4-layer convergence synthesis scaffold from the ledger."""
    status = compute_status(ledger)
    turns: list[dict[str, Any]] = list(ledger.get("turns", []))
    latest_by_agent = _latest_turns_by_agent(turns)

    lines: list[str] = [
        f"# Deliberation Synthesis: {ledger['topic']}",
        "",
        f"- **Debate ID**: `{ledger['debate_id']}`",
        f"- **Domain**: `{ledger['domain']}`",
        f"- **Rounds Completed**: `{status['current_round']} / {status['max_rounds']}`",
        f"- **Gate Status**: `{status['action']}`",
        "",
        "## 1. Consensus Actions & Guardrails",
    ]
    if latest_by_agent:
        for agent_name, turn in sorted(latest_by_agent.items()):
            lines.append(f"- **{agent_name}** (`{turn['persona']}`, `{turn['convergence_vote']}`): {turn['summary']}")
    else:
        lines.append("- (No agent turns recorded.)")

    lines.extend(["", "## 2. Conditional Decision Tree & Kill-Switches"])
    for agent_name, turn in sorted(latest_by_agent.items()):
        lines.append(f"- **{agent_name}** conditional plan: {turn['conditional_plan']}")
    for ch in status["open_blocking_challenges"]:
        lines.append(
            f"- Kill-switch / verification trigger (`{ch['challenge_type']}` on `{ch['target_id']}`): "
            f"{ch['falsification_signal']}"
        )

    lines.extend(["", "## 3. Cognitive Bias & Blind-Spot Audit"])
    bias_challenges: list[str] = []
    uncertainties: list[str] = []
    for turn in turns:
        for ch in turn.get("challenges", []):
            if str(ch.get("challenge_type", "")).lower() in {"bias", "risk", "logical"}:
                bias_challenges.append(
                    f"- R{turn['round']} **{turn['agent']}** [{ch['challenge_type']}/{ch['severity']}] "
                    f"→ `{ch['target_agent']}`.`{ch['target_id']}`: {ch['critique']}"
                )
    for agent_name, turn in sorted(latest_by_agent.items()):
        for driver in turn.get("uncertainty_drivers", []):
            uncertainties.append(f"- ({agent_name}) {driver}")
    lines.extend(bias_challenges if bias_challenges else ["- (No bias/risk/logical challenges flagged.)"])
    if uncertainties:
        lines.extend(["", "**Remaining Uncertainty Drivers**", *uncertainties])

    lines.extend(["", "## 4. Unreconciled Value Trade-offs for User"])
    if status["value_tradeoff_agents"]:
        for agent_name in status["value_tradeoff_agents"]:
            turn = latest_by_agent[agent_name]
            lines.append(f"- **{agent_name}** escalated value trade-off: {turn['stance']} — {turn['conditional_plan']}")
    elif status["open_blocking_challenges"]:
        for ch in status["open_blocking_challenges"]:
            lines.append(
                f"- Unresolved blocking disagreement (`{ch['from_agent']}` → `{ch['target_agent']}`.`{ch['target_id']}`): "
                f"{ch['critique']}"
            )
    else:
        lines.append("- (No unreconciled value trade-offs escalated.)")

    lines.extend(["", "---", "", "## Appendix: Shared Fact Pack & Concession Log"])
    if ledger.get("facts"):
        for fact in ledger["facts"]:
            src = f" ({fact['source']})" if fact.get("source") else ""
            lines.append(f"- `{fact['id']}`: {fact['statement']}{src}")
    else:
        lines.append("- (No shared facts recorded.)")

    lines.append("")
    concessions_found = False
    for turn in turns:
        for con in turn.get("concessions", []):
            concessions_found = True
            lines.append(
                f"- R{turn['round']} **{turn['agent']}** conceded `{con['accepted_id']}` "
                f"from `{con['from_agent']}`: {con['why_convinced']}"
            )
    if not concessions_found:
        lines.append("- (No explicit concessions recorded.)")
    return "\n".join(lines) + "\n"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init", help="Initialize a new debate ledger JSON file")
    p_init.add_argument("--ledger", type=Path, required=True)
    p_init.add_argument("--topic", required=True)
    p_init.add_argument("--domain", choices=DOMAINS, default="general-strategy")
    p_init.add_argument("--max-rounds", type=int, default=3)
    p_init.add_argument("--debate-id", default=None)
    p_init.add_argument("--overwrite", action="store_true")

    p_fact = sub.add_parser("add-fact", help="Add or update a verified shared fact")
    p_fact.add_argument("--ledger", type=Path, required=True)
    p_fact.add_argument("--id", required=True, dest="fact_id")
    p_fact.add_argument("--statement", required=True)
    p_fact.add_argument("--source", default="")
    p_fact.add_argument("--verified-by", default="chair")
    p_fact.add_argument("--resolves", action="append", default=[])

    p_rec = sub.add_parser("record", help="Validate and append a debate turn JSON file")
    p_rec.add_argument("--ledger", type=Path, required=True)
    p_rec.add_argument("--agent", required=True)
    p_rec.add_argument("--turn-file", type=Path, required=True)
    p_rec.add_argument("--pool", default=None)
    p_rec.add_argument("--plugin", default=None)
    p_rec.add_argument("--model", default=None)
    p_rec.add_argument("--effort", default=None)
    p_rec.add_argument("--elapsed-sec", type=float, default=None)
    p_rec.add_argument("--total-tokens", type=int, default=None)
    p_rec.add_argument("--input-tokens", type=int, default=None)
    p_rec.add_argument("--cached-input-tokens", type=int, default=None)
    p_rec.add_argument("--output-tokens", type=int, default=None)
    p_rec.add_argument("--log-telemetry", action="store_true")

    p_status = sub.add_parser("status", help="Inspect convergence status and next gate action")
    p_status.add_argument("--ledger", type=Path, required=True)
    p_status.add_argument("--json", action="store_true")

    p_delta = sub.add_parser("delta", help="Generate compact delta markdown for next round")
    p_delta.add_argument("--ledger", type=Path, required=True)
    p_delta.add_argument("--round", type=int, default=None)

    p_render = sub.add_parser("render", help="Render 4-layer synthesis markdown scaffold")
    p_render.add_argument("--ledger", type=Path, required=True)
    p_render.add_argument("--out", type=Path, default=None)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "init":
            ledger = init_ledger(
                args.ledger,
                topic=args.topic,
                domain=args.domain,
                max_rounds=args.max_rounds,
                debate_id=args.debate_id,
                overwrite=args.overwrite,
            )
            print(json.dumps({"ok": True, "debate_id": ledger["debate_id"], "ledger": str(args.ledger)}))
            return 0
        if args.command == "add-fact":
            fact = add_fact(
                args.ledger,
                fact_id=args.fact_id,
                statement=args.statement,
                source=args.source,
                verified_by=args.verified_by,
                resolves=args.resolves,
            )
            print(json.dumps({"ok": True, "fact": fact}))
            return 0
        if args.command == "record":
            raw_text = args.turn_file.expanduser().read_text(encoding="utf-8")
            turn_data = json.loads(raw_text)
            usage: dict[str, int] | None = None
            if any(
                v is not None
                for v in (args.total_tokens, args.input_tokens, args.cached_input_tokens, args.output_tokens)
            ):
                usage = {
                    "input_tokens": int(args.input_tokens or 0),
                    "cached_input_tokens": int(args.cached_input_tokens or 0),
                    "output_tokens": int(args.output_tokens or 0),
                    "total_tokens": int(args.total_tokens or 0),
                }
            rec = record_turn(
                args.ledger,
                agent=args.agent,
                turn_data=turn_data,
                pool=args.pool,
                plugin=args.plugin,
                model=args.model,
                effort=args.effort,
                elapsed_sec=args.elapsed_sec,
                usage=usage,
                log_telemetry=args.log_telemetry,
            )
            print(json.dumps({
                "ok": True,
                "agent": rec["agent"],
                "round": rec["round"],
                "persona": rec["persona"],
                "convergence_vote": rec["convergence_vote"],
            }))
            return 0
        if args.command == "status":
            ledger = load_ledger(args.ledger)
            status = compute_status(ledger)
            if args.json:
                print(json.dumps(status, indent=2, ensure_ascii=False))
            else:
                print(
                    f"Debate {status['debate_id']} ({status['domain']}) | "
                    f"Round {status['current_round']}/{status['max_rounds']} | "
                    f"Action: {status['action']}"
                )
            return 0
        if args.command == "delta":
            ledger = load_ledger(args.ledger)
            print(format_delta(ledger, target_round=args.round), end="")
            return 0
        ledger = load_ledger(args.ledger)
        rendered = render_synthesis(ledger)
        if args.out is not None:
            out_path = args.out.expanduser().absolute()
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(rendered, encoding="utf-8")
            print(json.dumps({"ok": True, "out": str(out_path)}))
        else:
            print(rendered, end="")
        return 0
    except (OSError, ValueError) as err:
        print(f"{args.command}: {err}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
