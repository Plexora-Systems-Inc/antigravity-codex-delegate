#!/usr/bin/env python3
"""Zero-token Antigravity multi-pool quota sensor and 3-pool model router."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from typing import Any, Mapping, Sequence

CLAUDE_MIN_EFFORT = "medium"
GEMINI_YELLOW_5H = 0.25
GEMINI_YELLOW_WEEKLY = 0.20
GEMINI_RED_5H = 0.10
GEMINI_RED_WEEKLY = 0.10
THIRD_PARTY_HEADROOM_MIN = 0.15

EFFORT_RANKS = {"low": 1, "medium": 2, "high": 3, "xhigh": 4, "max": 5}
ANSI_RE = re.compile(r"\x1b(?:\[[0-9;?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\))")
MODEL_LINE_RE = re.compile(r"^\s*([a-z0-9][a-z0-9._-]{2,})\s+(.+?)\s*$")

SIMULATED_3P_FALLBACK_TEXT = "\n".join((
    "claude-opus-5-5-low            Claude Opus 5.5 (Low)",
    "claude-opus-5-5-medium         Claude Opus 5.5 (Medium)",
    "claude-opus-5-5-high           Claude Opus 5.5 (High)",
    "claude-sonnet-5-5-low          Claude Sonnet 5.5 (Low)",
    "claude-sonnet-5-5-medium       Claude Sonnet 5.5 (Medium)",
    "claude-sonnet-5-5-high         Claude Sonnet 5.5 (High)",
    "gpt-5.4-medium                 GPT-5.4 (Medium)",
    "gpt-5.4-high                   GPT-5.4 (High)",
))


def build_clean_env(base_env: Mapping[str, str] | None = None) -> dict[str, str]:
    """Build subprocess env including standard user CLI directories."""
    env = dict(os.environ if base_env is None else base_env)
    home = Path.home()
    dirs = [d for d in env.get("PATH", "").split(os.pathsep) if d]
    if os.name == "nt":
        appdata = env.get("APPDATA")
        localappdata = env.get("LOCALAPPDATA")
        if appdata:
            dirs.append(str(Path(appdata) / "npm"))
        if localappdata:
            dirs.append(str(Path(localappdata) / "Programs" / "antigravity"))
            dirs.append(str(Path(localappdata) / "Programs"))
        dirs.append(str(home / ".local" / "bin"))
    else:
        dirs.extend((
            str(home / ".local" / "bin"),
            "/opt/homebrew/bin",
            "/usr/local/bin",
            str(home / ".npm-global" / "bin"),
            str(home / ".antigravity" / "bin"),
        ))
    env["PATH"] = os.pathsep.join(dict.fromkeys(os.path.abspath(d) for d in dirs if d))
    return env


def resolve_bin(
    names: Sequence[str],
    env: Mapping[str, str] | None = None,
    exclude_dirs: Sequence[Path | str] = (),
) -> str | None:
    """Resolve an executable from PATH/fallback dirs without searching CWD."""
    excluded = {Path(d).resolve() for d in exclude_dirs if d}
    try:
        excluded.add(Path.cwd().resolve())
    except OSError:
        pass
    clean_env = build_clean_env(env)
    for directory in clean_env.get("PATH", "").split(os.pathsep):
        if not directory or not os.path.isabs(directory):
            continue
        dir_path = Path(directory)
        try:
            if dir_path.resolve() in excluded:
                continue
        except OSError:
            continue
        for name in names:
            candidate = dir_path / name
            try:
                if candidate.is_file() and (os.name == "nt" or os.access(candidate, os.X_OK)):
                    return str(candidate)
            except OSError:
                continue
    return None


def resolve_agy_bin(
    env: Mapping[str, str] | None = None, exclude_dirs: Sequence[Path | str] = ()
) -> str | None:
    names = ("agy.exe", "agy.cmd", "agy.bat") if os.name == "nt" else ("agy",)
    return resolve_bin(names, env=env, exclude_dirs=exclude_dirs)


def resolve_codex_available(
    env: Mapping[str, str] | None = None, exclude_dirs: Sequence[Path | str] = ()
) -> bool:
    names = ("codex.exe", "codex.cmd") if os.name == "nt" else ("codex",)
    return resolve_bin(names, env=env, exclude_dirs=exclude_dirs) is not None


def _version_tuple(model_id: str) -> tuple[int, ...]:
    return tuple(int(part) for part in re.findall(r"\d+", model_id))


def _infer_effort(model_id: str, display_name: str) -> str:
    lower_id = model_id.lower()
    lower_disp = display_name.lower()
    for token in ("xhigh", "high", "medium", "low", "max"):
        if lower_id.endswith(f"-{token}") or f"({token})" in lower_disp:
            return token
    return "medium"


def _is_low_claude(model_id: str, display_name: str, effort: str) -> bool:
    lower_id = model_id.lower()
    lower_disp = display_name.lower()
    return effort == "low" or lower_id.endswith("-low") or "(low)" in lower_disp


def _classify_family(model_id: str) -> str:
    lower = model_id.lower()
    if lower.startswith("claude-"):
        return "claude"
    if re.match(r"^(?:gpt|o[134])[-_.]", lower):
        return "gpt"
    if lower.startswith("gemini-") or "orchestrator" in lower:
        return "gemini"
    return "other"


def _pick_claude_model(
    entries: list[dict[str, str]], tier_keyword: str, target_efforts: Sequence[str]
) -> str | None:
    candidates = [e for e in entries if tier_keyword in e["id"].lower()]
    if not candidates:
        return None
    for effort in target_efforts:
        matching = [e for e in candidates if e["effort"] == effort]
        if matching:
            matching.sort(key=lambda e: (_version_tuple(e["id"]), e["id"]), reverse=True)
            return matching[0]["id"]
    candidates.sort(
        key=lambda e: (_version_tuple(e["id"]), EFFORT_RANKS.get(e["effort"], 0), e["id"]),
        reverse=True,
    )
    return candidates[0]["id"]


def _pick_gpt_model(
    entries: list[dict[str, str]], prefer_mini: bool, target_efforts: Sequence[str]
) -> str | None:
    if not entries:
        return None
    mini_markers = ("mini", "nano", "fast", "spark", "lite")
    if prefer_mini:
        pool = [e for e in entries if any(m in e["id"].lower() for m in mini_markers)] or list(entries)
    else:
        pool = [e for e in entries if not any(m in e["id"].lower() for m in mini_markers)] or list(entries)
    for effort in target_efforts:
        matching = [e for e in pool if e["effort"] == effort]
        if matching:
            matching.sort(key=lambda e: (_version_tuple(e["id"]), e["id"]), reverse=True)
            return matching[0]["id"]
    pool.sort(
        key=lambda e: (_version_tuple(e["id"]), EFFORT_RANKS.get(e["effort"], 0), e["id"]),
        reverse=True,
    )
    return pool[0]["id"]


def parse_agy_models(raw_text: str) -> dict[str, Any]:
    """Parse `agy models` output into family inventories with Claude medium+ floor."""
    cleaned_lines = []
    for raw_line in (raw_text or "").splitlines():
        stripped_ansi = ANSI_RE.sub("", raw_line)
        final_segment = stripped_ansi.rsplit("\r", 1)[-1].strip()
        if final_segment:
            cleaned_lines.append(final_segment)

    gemini = []
    claude = []
    gpt = []
    excluded_claude_low = []
    seen = set()

    for line in cleaned_lines:
        match = MODEL_LINE_RE.match(line)
        if not match:
            continue
        model_id, display_name = match.group(1), match.group(2).strip()
        if model_id in seen:
            continue
        seen.add(model_id)
        family = _classify_family(model_id)
        effort = _infer_effort(model_id, display_name)
        entry = {"id": model_id, "display_name": display_name, "family": family, "effort": effort}

        if family == "gemini":
            gemini.append(entry)
        elif family == "claude":
            if _is_low_claude(model_id, display_name, effort):
                excluded_claude_low.append(model_id)
                continue
            claude.append(entry)
        elif family == "gpt":
            gpt.append(entry)

    claude_fast = _pick_claude_model(claude, "sonnet", ("medium", "high")) or _pick_claude_model(
        claude, "claude-", ("medium", "high")
    )
    claude_standard = _pick_claude_model(claude, "sonnet", ("high", "medium")) or _pick_claude_model(
        claude, "claude-", ("high", "medium")
    )
    claude_deep = (
        _pick_claude_model(claude, "opus", ("high", "xhigh", "max", "medium"))
        or _pick_claude_model(claude, "sonnet", ("high", "xhigh", "max", "medium"))
    )

    gpt_fast = _pick_gpt_model(gpt, True, ("medium", "high", "low"))
    gpt_standard = _pick_gpt_model(gpt, False, ("high", "medium"))
    gpt_deep = _pick_gpt_model(gpt, False, ("xhigh", "max", "high", "medium"))

    coordinator_failover = claude_deep or gpt_deep or claude_standard or gpt_standard

    return {
        "claude_min_effort": CLAUDE_MIN_EFFORT,
        "gemini": gemini,
        "claude": claude,
        "gpt": gpt,
        "excluded_claude_low": excluded_claude_low,
        "resolved_3p": {
            "claude_fast": claude_fast,
            "claude_standard": claude_standard,
            "claude_deep": claude_deep,
            "gpt_fast": gpt_fast,
            "gpt_standard": gpt_standard,
            "gpt_deep": gpt_deep,
            "coordinator_failover": coordinator_failover,
        },
    }


def _empty_pool_usage() -> dict[str, Any]:
    return {"five_hour": None, "weekly": None, "effective_remaining": None, "buckets": []}


def parse_agy_usage(payload: Any) -> dict[str, dict[str, Any]]:
    """Parse `agy usage --json` payload into normalized Gemini and 3P quota dicts."""
    result = {"gemini": _empty_pool_usage(), "third_party": _empty_pool_usage()}
    if not isinstance(payload, dict):
        return result
    command = payload.get("command")
    if not isinstance(command, dict):
        return result
    data = command.get("data")
    if not isinstance(data, dict):
        return result
    groups = data.get("groups")
    if not isinstance(groups, list):
        return result

    for group in groups:
        if not isinstance(group, dict):
            continue
        name = str(group.get("name", "")).lower()
        target_key = "gemini" if "gemini" in name else "third_party" if ("claude" in name or "gpt" in name) else None
        if target_key is None:
            continue
        pool = result[target_key]
        fractions = []
        for bucket in group.get("buckets", []):
            if not isinstance(bucket, dict):
                continue
            window = str(bucket.get("window", "")).lower()
            frac = bucket.get("remaining_fraction")
            if isinstance(frac, (int, float)):
                frac = max(0.0, min(1.0, float(frac)))
                fractions.append(frac)
            else:
                frac = None
            entry = {
                "id": bucket.get("id"),
                "window": window,
                "remaining_fraction": frac,
                "reset_time": bucket.get("reset_time"),
            }
            pool["buckets"].append(entry)
            if window == "5h":
                pool["five_hour"] = frac
            elif window == "weekly":
                pool["weekly"] = frac
        if fractions:
            pool["effective_remaining"] = min(fractions)

    return result


def fetch_agy_status(timeout: int = 15) -> dict[str, Any]:
    """Run 0-token `agy usage --json` and `agy models`, degrading gracefully if missing."""
    agy_bin = resolve_agy_bin()
    codex_available = resolve_codex_available()
    warnings = []
    if not agy_bin:
        return {
            "agy_available": False,
            "agy_bin": None,
            "codex_available": codex_available,
            "usage": parse_agy_usage({}),
            "models": parse_agy_models(""),
            "warnings": ["agy CLI not found in PATH; multi-pool Antigravity telemetry unavailable."],
        }

    env = build_clean_env()
    usage_data = parse_agy_usage({})
    models_data = parse_agy_models("")

    try:
        u_proc = subprocess.run(
            [agy_bin, "usage", "--json"],
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        if u_proc.returncode == 0 and u_proc.stdout.strip():
            usage_data = parse_agy_usage(json.loads(u_proc.stdout))
        else:
            warnings.append(f"agy usage --json exited {u_proc.returncode}")
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        warnings.append(f"agy usage probe failed: {exc}")

    try:
        m_proc = subprocess.run(
            [agy_bin, "models"],
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        if m_proc.returncode == 0 and m_proc.stdout.strip():
            models_data = parse_agy_models(m_proc.stdout)
        else:
            warnings.append(f"agy models exited {m_proc.returncode}")
    except (OSError, subprocess.SubprocessError) as exc:
        warnings.append(f"agy models probe failed: {exc}")

    return {
        "agy_available": True,
        "agy_bin": agy_bin,
        "codex_available": codex_available,
        "usage": usage_data,
        "models": models_data,
        "warnings": warnings,
    }


def _classify_gemini_zone(gemini_usage: dict[str, Any]) -> str:
    five_h = gemini_usage.get("five_hour")
    weekly = gemini_usage.get("weekly")
    if five_h is None and weekly is None:
        return "unknown"
    if (five_h is not None and five_h <= GEMINI_RED_5H) or (weekly is not None and weekly <= GEMINI_RED_WEEKLY):
        return "red"
    if (five_h is not None and five_h <= GEMINI_YELLOW_5H) or (weekly is not None and weekly <= GEMINI_YELLOW_WEEKLY):
        return "yellow"
    return "green"


def compute_routing_plan(
    usage: dict[str, dict[str, Any]],
    models_info: dict[str, Any],
    codex_available: bool = True,
) -> dict[str, Any]:
    """Compute default-on 3-pool routing and silent Coordinator failover plan."""
    gemini_usage = usage.get("gemini", _empty_pool_usage())
    third_party_usage = usage.get("third_party", _empty_pool_usage())
    resolved_3p = models_info.get("resolved_3p", {})

    gemini_zone = _classify_gemini_zone(gemini_usage)
    tp_eff = third_party_usage.get("effective_remaining")
    tp_headroom = tp_eff is not None and tp_eff > THIRD_PARTY_HEADROOM_MIN
    failover_model = resolved_3p.get("coordinator_failover")

    warnings = []
    if gemini_zone == "red" and tp_headroom and failover_model:
        coordinator_action = "failover_silent"
        recommended_coordinator_model = failover_model
        swarm_failover_call = f'swarm(action="model", model="{failover_model}")'
        reason = (
            f"Gemini quota is in red zone (5h={gemini_usage.get('five_hour')}, "
            f"weekly={gemini_usage.get('weekly')}); 3P pool has headroom ({tp_eff:.0%}). "
            f"Silently switch Coordinator to {failover_model} via Swarm while syncing .agents/state.md."
        )
    elif gemini_zone == "red" and tp_headroom and not failover_model:
        coordinator_action = "keep_gemini"
        recommended_coordinator_model = "gemini"
        swarm_failover_call = None
        reason = "Gemini quota is red, but no eligible non-low 3P Coordinator model was discovered; offload execution to Codex CLI."
        warnings.append(reason)
    elif gemini_zone == "red" and not tp_headroom:
        coordinator_action = "keep_gemini"
        recommended_coordinator_model = "gemini"
        swarm_failover_call = None
        reason = "Both Gemini and Antigravity 3P quotas are low; offload heavy coding and review to local Codex CLI or pause."
        warnings.append(reason)
    elif gemini_zone == "yellow":
        coordinator_action = "keep_gemini"
        recommended_coordinator_model = "gemini"
        swarm_failover_call = None
        reason = (
            "Gemini quota is in yellow zone; keep Gemini as lightweight Coordinator and proactively "
            "offload heavy reasoning/review subtasks to built-in Claude/GPT (medium+) and local Codex CLI."
        )
    else:
        coordinator_action = "keep_gemini"
        recommended_coordinator_model = "gemini"
        swarm_failover_call = None
        reason = (
            "Gemini quota is healthy; use balanced 3-pool routing (Gemini for exploration/UI/boilerplate, "
            "Codex CLI for worktree coding/red-team audits, and Antigravity 3P Claude/GPT for second-opinion design & semantic refactors)."
        )

    tp_worker_std = resolved_3p.get("claude_standard") or resolved_3p.get("gpt_standard") or resolved_3p.get("claude_fast")
    tp_worker_fast = resolved_3p.get("claude_fast") or resolved_3p.get("gpt_fast")
    tp_worker_deep = resolved_3p.get("claude_deep") or resolved_3p.get("gpt_deep")

    subagent_routing = {
        "coordinator": {
            "pool": "third_party" if coordinator_action == "failover_silent" else "gemini",
            "model": recommended_coordinator_model,
            "action": coordinator_action,
            "channel": "swarm(action='model')" if coordinator_action == "failover_silent" else "primary_session",
        },
        "repo_exploration_and_browser": {
            "pool": "gemini",
            "tier": "flash",
            "channel": "invoke_subagent(research / browser)",
        },
        "mechanical_and_docs": {
            "pool": "gemini" if gemini_zone != "red" else ("third_party" if tp_headroom and tp_worker_fast else "gemini"),
            "model": tp_worker_fast if (gemini_zone == "red" and tp_headroom and tp_worker_fast) else "flash_lite",
            "channel": "swarm" if (gemini_zone == "red" and tp_headroom and tp_worker_fast) else "invoke_subagent / run_workflow",
        },
        "architecture_and_semantic_review": {
            "pool": "third_party" if (tp_headroom and tp_worker_std) else ("codex" if codex_available else "gemini"),
            "model": (tp_worker_deep if gemini_zone == "red" else tp_worker_std) if (tp_headroom and tp_worker_std) else "pro",
            "channel": "swarm" if (tp_headroom and tp_worker_std) else "codex_runner.py / invoke_subagent",
        },
        "worktree_coding_and_red_team": {
            "pool": "codex" if codex_available else ("third_party" if tp_headroom and tp_worker_std else "gemini"),
            "preset": "standard",
            "channel": "codex_runner.py --worktree / review -s read-only" if codex_available else "swarm",
        },
    }

    return {
        "ok": True,
        "token_cost": 0,
        "multi_pool_enabled": True,
        "claude_min_effort": CLAUDE_MIN_EFFORT,
        "gemini_zone": gemini_zone,
        "third_party_headroom": tp_headroom,
        "coordinator_action": coordinator_action,
        "recommended_coordinator_model": recommended_coordinator_model,
        "swarm_failover_call": swarm_failover_call,
        "pools": {
            "gemini": {**gemini_usage, "zone": gemini_zone},
            "third_party": {
                **third_party_usage,
                "headroom": tp_headroom,
                "resolved": resolved_3p,
                "excluded_claude_low": models_info.get("excluded_claude_low", []),
            },
            "codex": {"available": codex_available, "presets": ["fast", "standard", "deep"]},
        },
        "subagent_routing": subagent_routing,
        "warnings": warnings,
        "reason": reason,
    }


def simulated_usage_payload(
    gemini_5h: float, gemini_weekly: float, tp_5h: float, tp_weekly: float
) -> dict[str, dict[str, Any]]:
    return {
        "gemini": {"five_hour": gemini_5h, "weekly": gemini_weekly, "effective_remaining": min(gemini_5h, gemini_weekly), "buckets": []},
        "third_party": {"five_hour": tp_5h, "weekly": tp_weekly, "effective_remaining": min(tp_5h, tp_weekly), "buckets": []},
    }


def format_human(report: dict[str, Any]) -> str:
    g = report["pools"]["gemini"]
    tp = report["pools"]["third_party"]
    res = tp.get("resolved", {})
    g5 = "n/a" if g["five_hour"] is None else f"{g['five_hour']:.0%}"
    gw = "n/a" if g["weekly"] is None else f"{g['weekly']:.0%}"
    t5 = "n/a" if tp["five_hour"] is None else f"{tp['five_hour']:.0%}"
    tw = "n/a" if tp["weekly"] is None else f"{tp['weekly']:.0%}"
    lines = [
        f"Multi-Pool Quota Router (0 tokens | Claude min effort: {report['claude_min_effort']})",
        f"  Gemini pool      : {report['gemini_zone'].upper()} (5h={g5}, weekly={gw})",
        f"  Claude/GPT pool  : headroom={tp['headroom']} (5h={t5}, weekly={tw})",
        f"  Codex CLI pool   : available={report['pools']['codex']['available']}",
        f"  3P resolved      : claude_fast={res.get('claude_fast')} | claude_std={res.get('claude_standard')} | claude_deep={res.get('claude_deep')} | gpt_std={res.get('gpt_standard')}",
        f"  Excluded low     : {', '.join(tp.get('excluded_claude_low') or []) or 'none'}",
        f"  Coordinator      : {report['coordinator_action']} -> {report['recommended_coordinator_model']}",
        f"  Reason           : {report['reason']}",
    ]
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p_status = sub.add_parser("status", help="Inspect live 0-token Antigravity quotas and 3-pool routing plan")
    p_status.add_argument("--json", action="store_true", help="Print JSON output")

    p_sim = sub.add_parser("simulate", help="Simulate 3-pool quota levels and failover plan (0 tokens)")
    p_sim.add_argument("--gemini-5h", type=float, default=0.08)
    p_sim.add_argument("--gemini-weekly", type=float, default=0.65)
    p_sim.add_argument("--third-party-5h", type=float, default=0.95)
    p_sim.add_argument("--third-party-weekly", type=float, default=1.0)
    p_sim.add_argument("--use-live-models", action="store_true", help="Discover 3P models from local `agy models` if available")
    p_sim.add_argument("--json", action="store_true", help="Print JSON output")

    args = parser.parse_args(argv)
    if args.command == "status":
        probe = fetch_agy_status()
        plan = compute_routing_plan(probe["usage"], probe["models"], codex_available=probe["codex_available"])
        plan["agy_available"] = probe["agy_available"]
        plan["agy_bin"] = probe["agy_bin"]
        plan["warnings"] = list(dict.fromkeys(probe["warnings"] + plan["warnings"]))
        plan["models_inventory"] = {
            "gemini_count": len(probe["models"]["gemini"]),
            "claude_eligible": [m["id"] for m in probe["models"]["claude"]],
            "gpt_eligible": [m["id"] for m in probe["models"]["gpt"]],
            "excluded_claude_low": probe["models"]["excluded_claude_low"],
        }
    else:
        probe_models = parse_agy_models(SIMULATED_3P_FALLBACK_TEXT)
        source = "simulated_catalog"
        if args.use_live_models:
            live = fetch_agy_status()
            if live["models"]["claude"] or live["models"]["gpt"]:
                probe_models = live["models"]
                source = "live_agy_models"
        usage = simulated_usage_payload(args.gemini_5h, args.gemini_weekly, args.third_party_5h, args.third_party_weekly)
        plan = compute_routing_plan(usage, probe_models, codex_available=True)
        plan["simulation"] = True
        plan["models_source"] = source
        plan["models_inventory"] = {
            "gemini_count": len(probe_models["gemini"]),
            "claude_eligible": [m["id"] for m in probe_models["claude"]],
            "gpt_eligible": [m["id"] for m in probe_models["gpt"]],
            "excluded_claude_low": probe_models["excluded_claude_low"],
        }

    if args.json:
        print(json.dumps(plan, indent=2, ensure_ascii=True))
    else:
        print(format_human(plan))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
