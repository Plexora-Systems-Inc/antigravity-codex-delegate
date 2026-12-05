#!/usr/bin/env python3
"""Local zero-token JSONL telemetry store for antigravity-codex-delegate."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
from typing import Any, Sequence

DEFAULT_LIMIT = 50
MAX_SUMMARY_CHARS = 240


def default_telemetry_path(data_dir: Path | str | None = None) -> Path:
    """Return telemetry JSONL path honoring ACD_TELEMETRY_FILE and optional data_dir."""
    override = os.environ.get("ACD_TELEMETRY_FILE", "").strip()
    if override:
        return Path(override).expanduser()
    if data_dir:
        return Path(data_dir).expanduser() / "events.jsonl"
    return Path.home() / ".gemini" / "antigravity" / "codex-delegate" / "events.jsonl"


def _chmod_private(target: Path, mode: int = 0o600) -> None:
    if os.name != "nt":
        try:
            os.chmod(target, mode)
        except OSError:
            pass


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _normalize_usage(usage: Any) -> dict[str, int]:
    if not isinstance(usage, dict):
        usage = {}
    return {
        "input_tokens": int(usage.get("input_tokens") or 0),
        "cached_input_tokens": int(usage.get("cached_input_tokens") or 0),
        "output_tokens": int(usage.get("output_tokens") or 0),
        "total_tokens": int(usage.get("total_tokens") or 0),
    }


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
        if record.get("summary") is not None:
            record["summary"] = " ".join(str(record["summary"]).split())[:MAX_SUMMARY_CHARS]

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

    record = {
        "pool": "codex",
        "mode": report.get("mode"),
        "ok": bool(report.get("ok")),
        "exit_code": report.get("exit_code"),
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
    if summary:
        record["summary"] = " ".join(str(summary).split())[:MAX_SUMMARY_CHARS]
    return record


def read_events(
    paths: Sequence[Path | str] | Path | str | None = None, limit: int | None = DEFAULT_LIMIT
) -> dict[str, Any]:
    """Read, deduplicate, and aggregate JSONL telemetry events across paths."""
    if paths is None:
        paths = [default_telemetry_path()]
    elif isinstance(paths, (str, Path)):
        paths = [Path(paths)]

    raw_events = []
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

    raw_events.sort(key=lambda e: str(e.get("timestamp", "")), reverse=True)

    total_tokens = 0
    total_input = 0
    total_cached = 0
    total_output = 0
    by_pool = {}
    by_model = {}

    for ev in raw_events:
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

        model = str(ev.get("model") or "cli-default")
        m_entry = by_model.setdefault(model, {"pool": pool, "runs": 0, "total_tokens": 0, "input_tokens": 0, "cached_input_tokens": 0})
        m_entry["runs"] += 1
        m_entry["total_tokens"] += u["total_tokens"]
        m_entry["input_tokens"] += u["input_tokens"]
        m_entry["cached_input_tokens"] += u["cached_input_tokens"]

    cache_hit_rate = (total_cached / total_input) if total_input else None
    recent = raw_events[: max(0, int(limit))] if limit is not None else raw_events

    return {
        "total_runs": len(raw_events),
        "total_tokens": total_tokens,
        "total_input_tokens": total_input,
        "total_cached_input_tokens": total_cached,
        "total_output_tokens": total_output,
        "cache_hit_rate": cache_hit_rate,
        "by_pool": by_pool,
        "by_model": by_model,
        "recent_events": recent,
    }


def clear_events(paths: Sequence[Path | str] | Path | str | None = None) -> int:
    """Remove stored JSONL telemetry files cleanly."""
    if paths is None:
        paths = [default_telemetry_path()]
    elif isinstance(paths, (str, Path)):
        paths = [Path(paths)]
    cleared = 0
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
    return cleared


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p_log = sub.add_parser("log", help="Append one JSON telemetry event")
    p_log.add_argument("--pool", required=True)
    p_log.add_argument("--mode", required=True)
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
    p_sum.add_argument("--json", action="store_true")

    p_clr = sub.add_parser("clear", help="Clear telemetry log")
    p_clr.add_argument("--file", type=Path, default=None)

    args = parser.parse_args(argv)
    if args.command == "log":
        ok = append_event(
            {
                "pool": args.pool,
                "mode": args.mode,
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
        summary = read_events(paths=paths, limit=args.limit)
        if args.json:
            print(json.dumps(summary, indent=2, ensure_ascii=True))
        else:
            print(f"Runs: {summary['total_runs']} | Total tokens: {summary['total_tokens']:,}")
        return 0
    paths = [args.file] if args.file else [default_telemetry_path()]
    cleared = clear_events(paths)
    print(json.dumps({"cleared_files": cleared}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
