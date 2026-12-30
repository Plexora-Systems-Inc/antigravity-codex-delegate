#!/usr/bin/env python3
"""Local zero-token JSONL telemetry and live multi-pool scanner for antigravity-codex-delegate."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sys
import time
from typing import Any, Sequence

DEFAULT_LIMIT = 50
MAX_SUMMARY_CHARS = 240
DEFAULT_MAX_CONVERSATIONS = 15
RUNNING_STALE_SEC = 90.0
EMPTY_SUBAGENT_RUNNING_SEC = 60.0
ACTIVE_STATUSES = {"running", "waiting"}
INTERRUPTED_EXIT_CODES = {124, 130, 143}


def default_telemetry_path(data_dir: Path | str | None = None) -> Path:
    """Return telemetry JSONL path honoring ACD_TELEMETRY_FILE and optional data_dir."""
    override = os.environ.get("ACD_TELEMETRY_FILE", "").strip()
    if override:
        return Path(override).expanduser()
    if data_dir:
        return Path(data_dir).expanduser() / "events.jsonl"
    return Path.home() / ".gemini" / "antigravity" / "codex-delegate" / "events.jsonl"


def default_brain_dir() -> Path:
    """Return default Antigravity brain directory."""
    return Path.home() / ".gemini" / "antigravity" / "brain"


def active_runs_dir(telemetry_path: Path | str | None = None) -> Path:
    """Return directory storing live active Codex runs alongside telemetry JSONL."""
    base = Path(telemetry_path).expanduser() if telemetry_path is not None else default_telemetry_path()
    return base.parent / "active"


def cleared_marker_path(telemetry_path: Path | str | None = None) -> Path:
    """Return marker file storing the timestamp of the last history clear."""
    base = Path(telemetry_path).expanduser() if telemetry_path is not None else default_telemetry_path()
    return base.parent / "cleared_at.txt"


def _chmod_private(target: Path, mode: int = 0o600) -> None:
    if os.name != "nt":
        try:
            os.chmod(target, mode)
        except OSError:
            pass


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _ts_from_epoch(epoch_sec: float) -> str:
    return datetime.fromtimestamp(epoch_sec, tz=timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _parse_iso_epoch(value: Any) -> float | None:
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def _normalize_usage(usage: Any) -> dict[str, int]:
    if not isinstance(usage, dict):
        usage = {}
    return {
        "input_tokens": int(usage.get("input_tokens") or 0),
        "cached_input_tokens": int(usage.get("cached_input_tokens") or 0),
        "output_tokens": int(usage.get("output_tokens") or 0),
        "total_tokens": int(usage.get("total_tokens") or 0),
    }


def _normalize_status(item: dict[str, Any]) -> str:
    raw = str(item.get("status") or "").strip().lower()
    if raw in {"running", "waiting", "done", "error", "interrupted", "killed"}:
        return raw
    exit_code = item.get("exit_code")
    if isinstance(exit_code, int) and exit_code in INTERRUPTED_EXIT_CODES:
        return "interrupted"
    return "done" if item.get("ok") else "error"


def _normalize_plugin(item: dict[str, Any]) -> str:
    raw = str(item.get("plugin") or "").strip()
    if raw:
        return raw
    pool = str(item.get("pool") or "").strip().lower()
    mode = str(item.get("mode") or "").strip().lower()
    if pool == "codex":
        return "antigravity-codex-delegate"
    if "swarm" in mode:
        return "swarm"
    return "antigravity-native" if pool in {"gemini", "third_party"} else "unknown"


def _clean_summary(text: Any) -> str:
    if text is None:
        return ""
    return " ".join(str(text).split())[:MAX_SUMMARY_CHARS]


def _pid_is_alive(pid: Any) -> bool:
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return False
    if os.name == "nt":
        try:
            import ctypes

            kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
            handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
            if not handle:
                return False
            try:
                exit_code = ctypes.c_ulong()
                if kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                    return exit_code.value == 259  # STILL_ACTIVE
                return True
            finally:
                kernel32.CloseHandle(handle)
        except Exception:
            return True
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def append_event(event: dict[str, Any], path: Path | str | None = None) -> bool:
    """Append one JSONL telemetry event safely; never raises on I/O errors."""
    if os.environ.get("ACD_TELEMETRY_DISABLED", "").strip() == "1":
        return False
    if not isinstance(event, dict):
        return False
    try:
        target = Path(path).expanduser() if path is not None else default_telemetry_path()
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        _chmod_private(target.parent, 0o700)

        record = dict(event)
        record.setdefault("timestamp", _utc_now())
        record["usage"] = _normalize_usage(record.get("usage"))
        record["status"] = _normalize_status(record)
        record["plugin"] = _normalize_plugin(record)
        if record.get("summary") is not None:
            record["summary"] = _clean_summary(record["summary"])

        line = json.dumps(record, ensure_ascii=True) + "\n"
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            _chmod_private(target, 0o600)
            with os.fdopen(fd, "a", encoding="utf-8") as fh:
                fh.write(line)
        except BaseException:
            try:
                os.close(fd)
            except OSError:
                pass
            raise
        return True
    except Exception:
        return False


def write_active_run(run_id: str, meta: dict[str, Any], telemetry_path: Path | str | None = None) -> bool:
    """Write or update a live active Codex run marker atomically."""
    if os.environ.get("ACD_TELEMETRY_DISABLED", "").strip() == "1":
        return False
    try:
        act_dir = active_runs_dir(telemetry_path)
        act_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        _chmod_private(act_dir, 0o700)
        safe_id = re.sub(r"[^A-Za-z0-9_.-]+", "_", run_id).strip("._") or f"run-{os.getpid()}"
        target = act_dir / f"{safe_id}.json"
        tmp = act_dir / f".{safe_id}.{os.getpid()}.tmp"

        record = dict(meta)
        record["run_id"] = safe_id
        record["pool"] = str(record.get("pool") or "codex")
        record["plugin"] = str(record.get("plugin") or "antigravity-codex-delegate")
        record["status"] = str(record.get("status") or "running")
        record["ok"] = record["status"] in ACTIVE_STATUSES
        record.setdefault("started_at", _utc_now())
        record["timestamp"] = record["started_at"]
        record["usage"] = _normalize_usage(record.get("usage"))

        payload = json.dumps(record, ensure_ascii=True) + "\n"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            _chmod_private(tmp, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(payload)
        except BaseException:
            try:
                os.close(fd)
            except OSError:
                pass
            tmp.unlink(missing_ok=True)
            raise
        os.replace(tmp, target)
        return True
    except Exception:
        return False


def remove_active_run(run_id: str, telemetry_path: Path | str | None = None) -> None:
    """Remove a finished active Codex run marker cleanly."""
    try:
        safe_id = re.sub(r"[^A-Za-z0-9_.-]+", "_", run_id).strip("._") or f"run-{os.getpid()}"
        target = active_runs_dir(telemetry_path) / f"{safe_id}.json"
        target.unlink(missing_ok=True)
    except OSError:
        pass


def _read_partial_codex_usage(events_file: Any) -> dict[str, int]:
    if not isinstance(events_file, str) or not events_file.strip():
        return _normalize_usage(None)
    path = Path(events_file).expanduser()
    if not path.is_file():
        return _normalize_usage(None)
    summed = {"input_tokens": 0, "cached_input_tokens": 0, "output_tokens": 0, "total_tokens": 0}
    last_usage: dict[str, int] | None = None
    completed = False
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return summed
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if not isinstance(ev, dict):
            continue
        u = ev.get("usage")
        if not isinstance(u, dict):
            continue
        counts = _normalize_usage(u)
        if not counts["total_tokens"]:
            counts["total_tokens"] = counts["input_tokens"] + counts["output_tokens"]
        last_usage = counts
        if ev.get("type") == "turn.completed":
            completed = True
            for key in summed:
                summed[key] += counts[key]
    return summed if completed else (last_usage or summed)


def read_active_runs(paths: Sequence[Path | str] | Path | str | None = None) -> list[dict[str, Any]]:
    """Read active Codex runs across telemetry parent directories."""
    if paths is None:
        paths = [default_telemetry_path()]
    elif isinstance(paths, (str, Path)):
        paths = [Path(paths)]

    seen_ids: set[str] = set()
    active_items: list[dict[str, Any]] = []
    now = time.time()

    for candidate in paths:
        if not candidate:
            continue
        act_dir = active_runs_dir(candidate)
        if not act_dir.is_dir():
            continue
        try:
            files = sorted(act_dir.glob("*.json"))
        except OSError:
            continue
        for fpath in files:
            try:
                item = json.loads(fpath.read_text(encoding="utf-8", errors="replace"))
            except (OSError, ValueError):
                continue
            if not isinstance(item, dict):
                continue
            run_id = str(item.get("run_id") or fpath.stem)
            if run_id in seen_ids:
                continue
            seen_ids.add(run_id)

            pid = item.get("pid")
            alive = _pid_is_alive(pid)
            started_epoch = _parse_iso_epoch(item.get("started_at") or item.get("timestamp"))
            if started_epoch is None:
                try:
                    started_epoch = fpath.stat().st_mtime
                except OSError:
                    started_epoch = now

            status = "running" if alive else "interrupted"
            elapsed_sec = round(max(0.0, now - started_epoch), 1)
            usage = _read_partial_codex_usage(item.get("events_file"))
            summary = _clean_summary(item.get("summary"))
            if not alive and not summary:
                summary = "Process exited unexpectedly."
            elif alive and not summary:
                summary = "Running Codex CLI task..."

            active_event: dict[str, Any] = {
                "event_id": f"codex-active-{run_id}",
                "run_id": run_id,
                "timestamp": item.get("started_at") or _ts_from_epoch(started_epoch),
                "pool": str(item.get("pool") or "codex"),
                "plugin": str(item.get("plugin") or "antigravity-codex-delegate"),
                "mode": str(item.get("mode") or "execute"),
                "status": status,
                "ok": status in ACTIVE_STATUSES,
                "preset": item.get("preset"),
                "model": item.get("model") or "cli-default",
                "effort": item.get("effort"),
                "workspace": item.get("workspace"),
                "elapsed_sec": elapsed_sec,
                "usage": usage,
                "summary": summary,
            }
            if isinstance(item.get("debate"), dict):
                active_event["debate"] = item["debate"]
            elif item.get("persona") or item.get("debate_round") is not None:
                active_event["debate"] = {
                    "round": item.get("debate_round"),
                    "persona": item.get("persona"),
                }
            active_items.append(active_event)
    return active_items


def _findings_counts(findings: Any) -> dict[str, int] | None:
    counts = {"P0": 0, "P1": 0, "P2": 0, "P3": 0}
    if not isinstance(findings, list):
        return None
    for item in findings:
        if isinstance(item, dict):
            sev = str(item.get("severity", "")).upper()
            if sev in counts:
                counts[sev] += 1
    return counts


def _extract_debate_meta(report: dict[str, Any], parsed_result: Any) -> dict[str, Any] | None:
    is_debate_result = isinstance(parsed_result, dict) and (
        "convergence_vote" in parsed_result and "persona" in parsed_result
    )
    is_debate_mode = str(report.get("mode") or "").lower() == "deliberate" or report.get("debate_round") is not None
    if not is_debate_result and not is_debate_mode:
        return None
    meta: dict[str, Any] = {}
    if is_debate_result:
        round_num = parsed_result.get("round")
        if round_num is None:
            round_num = report.get("debate_round")
        challenges = parsed_result.get("challenges")
        blocking_count = (
            sum(1 for ch in challenges if isinstance(ch, dict) and str(ch.get("severity", "")).lower() == "blocking")
            if isinstance(challenges, list)
            else 0
        )
        meta = {
            "domain": parsed_result.get("domain"),
            "round": round_num,
            "persona": parsed_result.get("persona") or report.get("persona"),
            "confidence": parsed_result.get("confidence"),
            "blocking_challenges": blocking_count,
            "convergence_vote": parsed_result.get("convergence_vote"),
        }
    else:
        meta = {
            "round": report.get("debate_round"),
            "persona": report.get("persona"),
        }
    return {k: v for k, v in meta.items() if v is not None}


def event_from_codex_report(
    report: dict[str, Any], parsed_result: Any, source_workspace: Path | str
) -> dict[str, Any]:
    """Build a compact telemetry record from codex_runner collect_run()."""
    usage = _normalize_usage(report.get("usage"))
    verdict = None
    counts = None
    summary = None
    if isinstance(parsed_result, dict):
        verdict = parsed_result.get("verdict")
        counts = _findings_counts(parsed_result.get("findings"))
        summary = parsed_result.get("summary")
    elif isinstance(parsed_result, str) and parsed_result.strip():
        summary = parsed_result.strip()

    debate_meta = _extract_debate_meta(report, parsed_result)
    mode_value = report.get("mode")
    if debate_meta is not None and debate_meta.get("round") is not None:
        mode_value = f"deliberate-r{debate_meta['round']}"

    ok_flag = bool(report.get("ok"))
    exit_code = report.get("exit_code")
    if ok_flag:
        status = "done"
    elif isinstance(exit_code, int) and exit_code in INTERRUPTED_EXIT_CODES:
        status = "interrupted"
    else:
        status = "error"

    record = {
        "pool": "codex",
        "plugin": "antigravity-codex-delegate",
        "mode": mode_value,
        "status": status,
        "ok": ok_flag,
        "exit_code": exit_code,
        "preset": report.get("preset"),
        "model": report.get("model"),
        "effort": report.get("effort"),
        "codex_subagents_allowed": bool(report.get("codex_subagents_allowed")),
        "workspace": str(source_workspace),
        "worktree_path": report.get("worktree_path"),
        "elapsed_sec": report.get("elapsed_sec"),
        "usage": usage,
    }
    if verdict is not None:
        record["verdict"] = verdict
    if counts is not None:
        record["findings_counts"] = counts
    if debate_meta is not None:
        record["debate"] = debate_meta
    if summary:
        record["summary"] = _clean_summary(summary)
    return record


def _infer_pool(model: str, type_name: str) -> str:
    m_low = (model or "").lower()
    t_low = (type_name or "").lower()
    if "claude" in m_low or "gpt" in m_low:
        return "third_party"
    if "gemini" in m_low:
        return "gemini"
    if t_low in {"codex-worker", "codex-reviewer", "codex-debater"}:
        return "codex"
    return "gemini"


def _infer_plugin(type_name: str, is_swarm: bool) -> str:
    t_low = (type_name or "").strip().lower()
    if t_low in {"codex-worker", "codex-reviewer", "codex-debater"}:
        return "antigravity-codex-delegate"
    if is_swarm or t_low == "worker":
        return "swarm"
    if ":" in type_name:
        prefix = type_name.split(":", 1)[0].strip()
        if prefix:
            return prefix
    return "antigravity-native"


def _extract_parent_subagent_errors(transcript_path: Path) -> dict[str, str]:
    """Scan parent transcript lightly for host-reported subagent error messages."""
    errors: dict[str, str] = {}
    if not transcript_path.is_file():
        return errors
    try:
        text = transcript_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return errors

    err_re = re.compile(r'with id "([A-Za-z0-9_-]{4,})"\s+encountered an error[^:]*:\s*(.+)', re.I)
    for line in text.splitlines():
        if "encountered an error" not in line:
            continue
        content = line
        try:
            obj = json.loads(line)
            if isinstance(obj, dict) and isinstance(obj.get("content"), str):
                content = obj["content"]
        except ValueError:
            pass
        match = err_re.search(content)
        if match:
            sub_id = match.group(1)
            msg = _clean_summary(match.group(2))
            errors[sub_id] = msg
    return errors


def _inspect_subagent_transcript(transcript_path: Path) -> dict[str, Any]:
    """Extract live model, normalized token usage, timestamps, and last-step state."""
    info: dict[str, Any] = {
        "exists": False,
        "model": "",
        "usage": _normalize_usage(None),
        "started_at": None,
        "updated_at": None,
        "mtime": None,
        "last_step": None,
        "step_count": 0,
    }
    if not transcript_path.is_file():
        return info

    info["exists"] = True
    try:
        info["mtime"] = transcript_path.stat().st_mtime
    except OSError:
        info["mtime"] = None

    raw_input = 0
    cache_read = 0
    output = 0
    try:
        text = transcript_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return info

    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if not isinstance(entry, dict):
            continue
        info["step_count"] += 1
        info["last_step"] = entry
        created_at = entry.get("created_at")
        if isinstance(created_at, str) and created_at:
            if info["started_at"] is None:
                info["started_at"] = created_at
            info["updated_at"] = created_at

        if entry.get("type") == "PLANNER_RESPONSE":
            if isinstance(entry.get("model"), str) and entry["model"].strip():
                info["model"] = entry["model"].strip()
            raw_input += int(entry.get("input_tokens") or 0)
            cache_read += int(entry.get("cache_read_tokens") or 0)
            output += int(entry.get("output_tokens") or 0)

    total_input = raw_input + cache_read
    info["usage"] = {
        "input_tokens": total_input,
        "cached_input_tokens": cache_read,
        "output_tokens": output,
        "total_tokens": total_input + output,
    }
    return info


def scan_antigravity_subagents(
    brain_dir: Path | str | None = None,
    max_conversations: int = DEFAULT_MAX_CONVERSATIONS,
    cleared_after: str | None = None,
) -> list[dict[str, Any]]:
    """Scan local Antigravity brain metadata for 0-token live subagent & swarm telemetry."""
    root = Path(brain_dir).expanduser() if brain_dir is not None else default_brain_dir()
    if not root.is_dir():
        return []

    cleared_epoch = _parse_iso_epoch(cleared_after)
    now = time.time()

    conv_candidates: list[tuple[float, Path]] = []
    try:
        for child in root.iterdir():
            if not child.is_dir():
                continue
            sys_dir = child / ".system_generated"
            sub_dir = sys_dir / "subagents"
            swarm_file = sys_dir / "swarm" / "members.json"
            if not sub_dir.is_dir() and not swarm_file.is_file():
                continue
            try:
                mtime = (sub_dir if sub_dir.is_dir() else swarm_file).stat().st_mtime
            except OSError:
                mtime = 0.0
            conv_candidates.append((mtime, child))
    except OSError:
        return []

    conv_candidates.sort(key=lambda pair: pair[0], reverse=True)
    if max_conversations > 0:
        conv_candidates = conv_candidates[:max_conversations]

    events: list[dict[str, Any]] = []
    seen_sub_ids: set[str] = set()

    for _, conv_dir in conv_candidates:
        sys_dir = conv_dir / ".system_generated"
        swarm_by_id: dict[str, tuple[str, dict[str, Any]]] = {}
        swarm_file = sys_dir / "swarm" / "members.json"
        if swarm_file.is_file():
            try:
                swarm_data = json.loads(swarm_file.read_text(encoding="utf-8", errors="replace"))
                members = swarm_data.get("members") if isinstance(swarm_data, dict) else None
                if isinstance(members, dict):
                    for m_name, m_info in members.items():
                        if isinstance(m_info, dict) and isinstance(m_info.get("conversation_id"), str):
                            swarm_by_id[m_info["conversation_id"]] = (str(m_name), m_info)
            except (OSError, ValueError):
                pass

        parent_errors = _extract_parent_subagent_errors(sys_dir / "logs" / "transcript.jsonl")
        sub_dir = sys_dir / "subagents"
        sub_files: list[Path] = []
        if sub_dir.is_dir():
            try:
                sub_files = sorted(sub_dir.glob("*.json"))
            except OSError:
                sub_files = []

        for sub_file in sub_files:
            try:
                meta = json.loads(sub_file.read_text(encoding="utf-8", errors="replace"))
            except (OSError, ValueError):
                continue
            if not isinstance(meta, dict):
                continue
            sub_id = str(meta.get("conversationId") or sub_file.stem).strip()
            if not sub_id or sub_id in seen_sub_ids:
                continue
            seen_sub_ids.add(sub_id)

            desc = meta.get("subagentDescriptor") if isinstance(meta.get("subagentDescriptor"), dict) else {}
            type_name = str(desc.get("typeName") or "subagent").strip()
            role = str(desc.get("role") or type_name).strip()
            host_state = str(meta.get("state") or "").strip().upper()

            swarm_entry = swarm_by_id.get(sub_id)
            swarm_name = swarm_entry[0] if swarm_entry else None
            swarm_info = swarm_entry[1] if swarm_entry else {}

            t_info = _inspect_subagent_transcript(root / sub_id / ".system_generated" / "logs" / "transcript.jsonl")
            model = (
                t_info["model"]
                or str(swarm_info.get("applied_model") or swarm_info.get("model") or "").strip()
                or "host-default"
            )
            pool = _infer_pool(model, type_name)
            plugin = _infer_plugin(type_name, swarm_entry is not None)

            try:
                sub_mtime = sub_file.stat().st_mtime
            except OSError:
                sub_mtime = now

            err_msg = parent_errors.get(sub_id)
            swarm_phase = str(swarm_info.get("phase") or "").strip().upper()
            swarm_killed = bool(swarm_info.get("killed"))

            if err_msg:
                status = "error"
            elif host_state == "SUBAGENT_STATE_KILLED" or swarm_killed or swarm_phase == "KILLED":
                status = "killed"
            elif swarm_entry is not None and swarm_phase == "WAITING":
                status = "waiting"
            elif not t_info["exists"]:
                status = "running" if (now - sub_mtime) < EMPTY_SUBAGENT_RUNNING_SEC else "interrupted"
            else:
                last_step = t_info["last_step"] or {}
                last_status = str(last_step.get("status") or "").upper()
                last_type = str(last_step.get("type") or "").upper()
                has_tools = bool(last_step.get("tool_calls"))
                t_mtime = t_info["mtime"] if t_info["mtime"] is not None else sub_mtime

                if last_status != "DONE":
                    status = "running"
                elif last_type == "PLANNER_RESPONSE" and not has_tools:
                    status = "done"
                elif (now - t_mtime) < RUNNING_STALE_SEC:
                    status = "running"
                else:
                    status = "interrupted"

            started_epoch = _parse_iso_epoch(t_info["started_at"]) or sub_mtime
            updated_epoch = _parse_iso_epoch(t_info["updated_at"]) or t_info["mtime"] or sub_mtime
            updated_iso = t_info["updated_at"] or _ts_from_epoch(updated_epoch)

            if cleared_epoch is not None and status != "running":
                if updated_epoch <= cleared_epoch:
                    continue

            if status in ACTIVE_STATUSES:
                elapsed_sec = round(max(0.0, now - started_epoch), 1)
            else:
                elapsed_sec = round(max(0.0, updated_epoch - started_epoch), 1)

            if swarm_name:
                mode_label = f"swarm:{swarm_name}"
            elif role and role != type_name:
                mode_label = f"{type_name}: {role}"
            else:
                mode_label = type_name

            if err_msg:
                summary = err_msg
            elif status == "running":
                summary = f"{role} (running)"
            elif status == "waiting":
                summary = f"{role} (waiting on board)"
            elif status == "killed":
                summary = f"{role} (killed)"
            elif status == "interrupted":
                summary = f"{role} (interrupted mid-turn)"
            else:
                summary = f"{role}"

            events.append({
                "event_id": sub_id,
                "parent_conversation_id": conv_dir.name,
                "timestamp": updated_iso,
                "pool": pool,
                "plugin": plugin,
                "mode": mode_label,
                "status": status,
                "ok": status in {"done", "running", "waiting"},
                "model": model,
                "effort": None,
                "elapsed_sec": elapsed_sec,
                "usage": t_info["usage"],
                "summary": _clean_summary(summary),
            })

    return events


def _aggregate_events(raw_events: list[dict[str, Any]], limit: int | None) -> dict[str, Any]:
    def _sort_key(ev: dict[str, Any]) -> tuple[int, float]:
        is_active = 1 if _normalize_status(ev) in ACTIVE_STATUSES else 0
        epoch = _parse_iso_epoch(ev.get("timestamp")) or 0.0
        return (is_active, epoch)

    raw_events.sort(key=_sort_key, reverse=True)

    total_tokens = 0
    total_input = 0
    total_cached = 0
    total_output = 0
    active_runs = 0
    by_pool: dict[str, dict[str, int]] = {}
    by_model: dict[str, dict[str, Any]] = {}
    by_plugin: dict[str, dict[str, int]] = {}

    for ev in raw_events:
        ev["status"] = _normalize_status(ev)
        ev["plugin"] = _normalize_plugin(ev)
        if ev["status"] in ACTIVE_STATUSES:
            active_runs += 1

        u = ev["usage"]
        total_tokens += u["total_tokens"]
        total_input += u["input_tokens"]
        total_cached += u["cached_input_tokens"]
        total_output += u["output_tokens"]

        pool = str(ev.get("pool") or "unknown")
        p_entry = by_pool.setdefault(pool, {"runs": 0, "total_tokens": 0, "input_tokens": 0, "cached_input_tokens": 0})
        p_entry["runs"] += 1
        p_entry["total_tokens"] += u["total_tokens"]
        p_entry["input_tokens"] += u["input_tokens"]
        p_entry["cached_input_tokens"] += u["cached_input_tokens"]

        plugin = ev["plugin"]
        pl_entry = by_plugin.setdefault(plugin, {"runs": 0, "total_tokens": 0})
        pl_entry["runs"] += 1
        pl_entry["total_tokens"] += u["total_tokens"]

        model = str(ev.get("model") or "cli-default")
        m_entry = by_model.setdefault(model, {"pool": pool, "runs": 0, "total_tokens": 0, "input_tokens": 0, "cached_input_tokens": 0})
        m_entry["runs"] += 1
        m_entry["total_tokens"] += u["total_tokens"]
        m_entry["input_tokens"] += u["input_tokens"]
        m_entry["cached_input_tokens"] += u["cached_input_tokens"]

    cache_hit_rate = min(1.0, total_cached / total_input) if total_input else None
    recent = raw_events[: max(0, int(limit))] if limit is not None else raw_events

    return {
        "total_runs": len(raw_events),
        "active_runs": active_runs,
        "total_tokens": total_tokens,
        "total_input_tokens": total_input,
        "total_cached_input_tokens": total_cached,
        "total_output_tokens": total_output,
        "cache_hit_rate": cache_hit_rate,
        "by_pool": by_pool,
        "by_model": by_model,
        "by_plugin": by_plugin,
        "recent_events": recent,
    }


def _read_jsonl_events(paths: Sequence[Path | str]) -> list[dict[str, Any]]:
    raw_events: list[dict[str, Any]] = []
    seen = set()
    for candidate in paths:
        if not candidate:
            continue
        path = Path(candidate).expanduser()
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                item = json.loads(line)
            except ValueError:
                continue
            if not isinstance(item, dict):
                continue
            item["usage"] = _normalize_usage(item.get("usage"))
            item["status"] = _normalize_status(item)
            item["plugin"] = _normalize_plugin(item)
            sig = (
                str(item.get("timestamp", "")),
                str(item.get("pool", "")),
                str(item.get("mode", "")),
                str(item.get("model", "")),
                item["usage"]["total_tokens"],
            )
            if sig in seen:
                continue
            seen.add(sig)
            raw_events.append(item)
    return raw_events


def _latest_cleared_at(paths: Sequence[Path | str]) -> str | None:
    latest_epoch: float | None = None
    latest_iso: str | None = None
    for candidate in paths:
        if not candidate:
            continue
        marker = cleared_marker_path(candidate)
        if not marker.is_file():
            continue
        try:
            raw = marker.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            continue
        ep = _parse_iso_epoch(raw)
        if ep is not None and (latest_epoch is None or ep > latest_epoch):
            latest_epoch = ep
            latest_iso = raw
    return latest_iso


def read_events(
    paths: Sequence[Path | str] | Path | str | None = None, limit: int | None = DEFAULT_LIMIT
) -> dict[str, Any]:
    """Read, deduplicate, and aggregate JSONL telemetry events across paths."""
    if paths is None:
        paths = [default_telemetry_path()]
    elif isinstance(paths, (str, Path)):
        paths = [Path(paths)]
    raw_events = _read_jsonl_events(paths)
    return _aggregate_events(raw_events, limit=limit)


def read_all_events(
    paths: Sequence[Path | str] | Path | str | None = None,
    brain_dir: Path | str | None = None,
    limit: int | None = DEFAULT_LIMIT,
    include_brain: bool = True,
) -> dict[str, Any]:
    """Aggregate live active Codex runs, JSONL telemetry, and Antigravity brain subagents."""
    if paths is None:
        paths = [default_telemetry_path()]
    elif isinstance(paths, (str, Path)):
        paths = [Path(paths)]

    cleared_after = _latest_cleared_at(paths)
    combined: list[dict[str, Any]] = []
    combined.extend(read_active_runs(paths=paths))
    combined.extend(_read_jsonl_events(paths))
    if include_brain:
        combined.extend(scan_antigravity_subagents(brain_dir=brain_dir, cleared_after=cleared_after))

    return _aggregate_events(combined, limit=limit)


def clear_events(
    paths: Sequence[Path | str] | Path | str | None = None,
    write_marker: bool = False,
) -> int:
    """Remove stored JSONL telemetry files cleanly (and optionally record clear marker)."""
    if paths is None:
        paths = [default_telemetry_path()]
    elif isinstance(paths, (str, Path)):
        paths = [Path(paths)]
    cleared = 0
    now_iso = _utc_now()
    for candidate in paths:
        if not candidate:
            continue
        path = Path(candidate).expanduser()
        try:
            if path.is_file():
                path.unlink()
                cleared += 1
        except OSError:
            pass
        act_dir = active_runs_dir(path)
        if act_dir.is_dir():
            try:
                for af in act_dir.glob("*.json"):
                    try:
                        data = json.loads(af.read_text(encoding="utf-8", errors="replace"))
                        if not _pid_is_alive(data.get("pid")):
                            af.unlink(missing_ok=True)
                    except (OSError, ValueError):
                        af.unlink(missing_ok=True)
            except OSError:
                pass
        if write_marker:
            try:
                marker = cleared_marker_path(path)
                marker.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                marker.write_text(now_iso + "\n", encoding="utf-8")
                _chmod_private(marker, 0o600)
            except OSError:
                pass
    return cleared


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p_log = sub.add_parser("log", help="Append one JSON telemetry event")
    p_log.add_argument("--pool", required=True)
    p_log.add_argument("--plugin", default=None)
    p_log.add_argument("--mode", required=True)
    p_log.add_argument("--status", default=None)
    p_log.add_argument("--model", default="cli-default")
    p_log.add_argument("--effort", default=None)
    p_log.add_argument("--preset", default=None)
    p_log.add_argument("--elapsed-sec", type=float, default=0.0)
    p_log.add_argument("--total-tokens", type=int, default=0)
    p_log.add_argument("--input-tokens", type=int, default=0)
    p_log.add_argument("--cached-input-tokens", type=int, default=0)
    p_log.add_argument("--output-tokens", type=int, default=0)
    p_log.add_argument("--summary", default="")
    p_log.add_argument("--ok", action="store_true")
    p_log.add_argument("--file", type=Path, default=None)

    p_sum = sub.add_parser("summary", help="Print telemetry aggregates")
    p_sum.add_argument("--limit", type=int, default=DEFAULT_LIMIT)
    p_sum.add_argument("--file", type=Path, default=None)
    p_sum.add_argument("--all", action="store_true", help="Include live active runs and Antigravity brain subagents")
    p_sum.add_argument("--json", action="store_true")

    p_clr = sub.add_parser("clear", help="Clear telemetry log")
    p_clr.add_argument("--file", type=Path, default=None)

    args = parser.parse_args(argv)
    if args.command == "log":
        ok = append_event(
            {
                "pool": args.pool,
                "plugin": args.plugin,
                "mode": args.mode,
                "status": args.status,
                "ok": args.ok,
                "preset": args.preset,
                "model": args.model,
                "effort": args.effort,
                "elapsed_sec": args.elapsed_sec,
                "usage": {
                    "input_tokens": args.input_tokens,
                    "cached_input_tokens": args.cached_input_tokens,
                    "output_tokens": args.output_tokens,
                    "total_tokens": args.total_tokens,
                },
                "summary": args.summary,
            },
            path=args.file,
        )
        return 0 if ok else 1
    if args.command == "summary":
        paths = [args.file] if args.file else [default_telemetry_path()]
        summary = read_all_events(paths=paths, limit=args.limit) if args.all else read_events(paths=paths, limit=args.limit)
        if args.json:
            print(json.dumps(summary, indent=2, ensure_ascii=True))
        else:
            print(f"Runs: {summary['total_runs']} (Active: {summary['active_runs']}) | Total tokens: {summary['total_tokens']:,}")
        return 0
    paths = [args.file] if args.file else [default_telemetry_path()]
    cleared = clear_events(paths, write_marker=True)
    print(json.dumps({"cleared_files": cleared}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
