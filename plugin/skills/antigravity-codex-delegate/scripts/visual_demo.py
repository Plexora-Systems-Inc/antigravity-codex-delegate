#!/usr/bin/env python3
"""Run the disposable Codex demo and render its telemetry with the standard library."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import html
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Any, Iterable, Iterator, Mapping, Sequence

RUNNER = Path("plugin/skills/antigravity-codex-delegate/scripts/codex_runner.py")
PRESETS = {
    "fast": {"model": "gpt-5-mini", "default_effort": "medium"},
    "standard": {"model": "gpt-5", "default_effort": "high"},
    "deep": {"model": "gpt-5.2", "default_effort": "high"},
}
USAGE_KEYS = ("input_tokens", "cached_input_tokens", "output_tokens", "total_tokens")
RUN_FIELDS = ("preset", "model", "effort", "codex_subagents_allowed", "usage", "worktree_path")
SEVERITIES = ("P0", "P1", "P2", "P3")
EXECUTE_PROMPT = (
    "In rate_limiter.py, validate that max_requests > 0 and window_sec > 0 (raising "
    "ValueError otherwise) and ensure remaining() prunes expired timestamps properly. "
    "Add unit tests for invalid arguments and window expiry in test_rate_limiter.py, "
    "and run python3 -m unittest discover -v."
)
REVIEW_PROMPT = (
    "Scoped adversarial review ONLY of rate_limiter.py and test_rate_limiter.py. "
    "Check boundary validation, time monotonic edge cases, and test coverage."
)


def scratch_env(root: Path) -> dict[str, str]:
    # Ignore Git variables that could redirect writes to a caller's repository.
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}
    env.update(TMPDIR=str(root), TMP=str(root), TEMP=str(root),
               GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
               PYTHONIOENCODING="utf-8", ACD_TELEMETRY_DISABLED="1")
    return env


def run_json(
    runner: Path, args: Sequence[str], cwd: Path, env: Mapping[str, str], timeout: float
) -> tuple[dict[str, Any], dict[str, Any]]:
    started = time.monotonic()
    payload = {}
    exit_code = None
    try:
        proc = subprocess.run(
            [sys.executable, str(runner), *args], cwd=cwd, env=env,
            stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8",
            errors="replace", timeout=timeout,
        )
        exit_code = proc.returncode
        candidate = json.loads(proc.stdout)
        if not isinstance(candidate, dict):
            raise ValueError("expected a JSON object")
        payload = candidate
        error = payload.get("error") or payload.get("schema_error") or ""
        if exit_code or payload.get("ok") is False:
            error = error or proc.stderr.strip() or f"Runner exited with status {exit_code}"
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        error = (proc.stderr.strip() if exit_code is not None else "") or str(exc)
    status = "ok" if exit_code == 0 and payload.get("ok") is not False and not error else "failed"
    detail = " ".join(str(error).split())[:350]
    step = {
        "name": args[0], "status": status, "exit_code": exit_code,
        "elapsed_sec": payload.get("elapsed_sec", round(time.monotonic() - started, 3)),
        "detail": detail,
    }
    step.update({key: payload[key] for key in RUN_FIELDS if key in payload})
    return step, payload


def git(repo: Path, env: Mapping[str, str], *args: str) -> str:
    proc = subprocess.run(
        ["git", "-c", f"core.hooksPath={os.devnull}", *args], cwd=repo, env=env,
        stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8",
        errors="replace", timeout=15,
    )
    if proc.returncode:
        raise ValueError(proc.stderr.strip() or f"git {args[0]} exited {proc.returncode}")
    return proc.stdout.rstrip("\r\n")


def init_repo(repo: Path, env: Mapping[str, str]) -> None:
    git(repo, env, "init", "-q")
    git(repo, env, "add", ".")
    git(repo, env, "-c", "user.name=Demo", "-c", "user.email=demo@example.invalid",
        "-c", "commit.gpgsign=false", "commit", "-q", "-m", "init")


def add_phase(data: dict[str, Any], name: str, status: str, detail: str = "", **fields: Any) -> None:
    data["phases"].append({"name": name, "status": status, "detail": detail, **fields})


def probe_quota_router(
    data: dict[str, Any], runner: Path, root: Path, env: Mapping[str, str], mock: bool
) -> None:
    quota_router = runner.parent / "quota_router.py"
    if not quota_router.is_file():
        add_phase(data, "quota-router", "mocked" if mock else "skipped", "quota_router.py unavailable")
        return
    if mock:
        cmd = [
            "simulate", "--gemini-5h", "0.08", "--gemini-weekly", "0.65",
            "--third-party-5h", "0.95", "--third-party-weekly", "1.0",
            "--use-live-models", "--json",
        ]
        step, payload = run_json(quota_router, cmd, root, env, 15)
        if step["status"] == "ok":
            tp = payload.get("pools", {}).get("third_party", {}).get("resolved", {})
            step["detail"] = (
                f'0 tokens | Gemini red (8%) -> {payload.get("coordinator_action")} '
                f'({payload.get("recommended_coordinator_model")}) | 3P std={tp.get("claude_standard")}'
            )
    else:
        step, payload = run_json(quota_router, ["status", "--json"], root, env, 20)
        if step["status"] == "ok":
            gem = payload.get("pools", {}).get("gemini", {})
            tp = payload.get("pools", {}).get("third_party", {})
            g5 = "n/a" if gem.get("five_hour") is None else f'{gem["five_hour"]:.0%}'
            t5 = "n/a" if tp.get("five_hour") is None else f'{tp["five_hour"]:.0%}'
            agy_tag = f'agy {payload.get("gemini_zone", "unknown")}' if payload.get("agy_available") else "agy unavailable"
            step["detail"] = f'0 tokens | {agy_tag} (Gemini 5h={g5}, 3P 5h={t5}) | Claude min=medium'
    step["name"] = "quota-router"
    data["quota_plan"] = payload if isinstance(payload, dict) else {}
    data["phases"].append(step)


def probe_environment(
    data: dict[str, Any], runner: Path, root: Path, env: Mapping[str, str], mock: bool
) -> None:
    if not runner.is_file():
        for name in ("doctor", "list-models"):
            add_phase(data, name, "mocked" if mock else "failed", "Runner script unavailable")
        data["presets"] = PRESETS if mock else {}
        data["preset_source"] = "Simulated defaults" if mock else "Unavailable"
        probe_quota_router(data, runner, root, env, mock=mock)
        return
    if mock:
        with ThreadPoolExecutor(max_workers=2) as pool:
            tasks = [pool.submit(run_json, runner, [name, "--json"], root, env, 1.5)
                     for name in ("doctor", "list-models")]
            (doctor_step, doctor), (models_step, models) = [task.result() for task in tasks]
    else:
        doctor_step, doctor = run_json(runner, ["doctor", "--json"], root, env, 75)
        models_step, models = run_json(runner, ["list-models", "--json"], root, env, 30)
    data["doctor"] = doctor
    data["models"] = models.get("models", [])
    presets = models.get("presets") or doctor.get("presets") or {}
    has_local_models = bool(doctor.get("codex_bin") or data["models"])
    use_mock = mock and (not presets or not has_local_models)
    data["presets"] = PRESETS if use_mock else presets
    data["preset_source"] = ("Simulated defaults" if use_mock else "Local runner" if presets else "Unavailable")
    for step in (doctor_step, models_step):
        if mock and step["status"] == "failed":
            step["status"] = "mocked"
        data["phases"].append(step)
    if doctor_step["status"] == "ok":
        doctor_step["detail"] = doctor.get("codex_version") or "Codex available"
    if models_step["status"] == "ok":
        models_step["detail"] = f'{len(data["models"])} cached models'
    probe_quota_router(data, runner, root, env, mock=mock)


def mock_worktrees(root: Path, env: Mapping[str, str]) -> None:
    repo = root / "repo"
    repo.mkdir()
    (repo / "base.txt").write_text("shared baseline\n", encoding="utf-8")
    init_repo(repo, env)
    worktrees = [root / "worker-a", root / "worker-b"]
    for path in worktrees:
        git(repo, env, "worktree", "add", "-q", "-b", path.name, str(path))
    for path in worktrees:
        (path / f"{path.name}.txt").write_text("local change\n", encoding="utf-8")
    first, second = worktrees
    if (first / "worker-b.txt").exists() or (second / "worker-a.txt").exists() or git(repo, env, "status", "--porcelain"):
        raise ValueError("Changes crossed worktree boundaries")
    for path in worktrees:
        git(repo, env, "worktree", "remove", "--force", str(path))


def run_mock(data: dict[str, Any], runner: Path) -> None:
    with tempfile.TemporaryDirectory(prefix="acd-mock-demo-") as directory:
        root = Path(directory).resolve()
        env = scratch_env(root)
        probe_environment(data, runner, root, env, mock=True)
        started = time.monotonic()
        try:
            mock_worktrees(root, env)
            detail = "Two worktrees held separate edits while the main checkout stayed clean. Both were removed."
            status = "ok"
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            detail = f"Simulated two isolated worktrees ({' '.join(str(error).split())[:180]})."
            status = "mocked"
        data["isolation"] = {"status": status, "count": 2, "detail": detail}
        add_phase(data, "Parallel worktrees", status, detail, elapsed_sec=round(time.monotonic() - started, 3))
    qplan = data.get("quota_plan", {})
    tp_res = qplan.get("pools", {}).get("third_party", {}).get("resolved", {})
    failover_model = qplan.get("recommended_coordinator_model") or "claude-opus-5-5-high"
    claude_std = tp_res.get("claude_standard") or "claude-sonnet-5-5-high"
    add_phase(
        data, "Coordinator failover", "simulated",
        f'Synced .agents/state.md and silently switched Coordinator via swarm(action="model") to {failover_model} (Claude min=medium)',
        model=failover_model, effort="high",
    )
    add_phase(
        data, "3P Claude worker", "simulated",
        f"Swarm architecture review & semantic refactor via {claude_std} (Low effort excluded)",
        model=claude_std, effort="high",
    )
    for name, preset, detail in (
        ("Round 1 review", "fast", "request_changes (P1)"),
        ("Escalated resume", "deep", "Fixed the P1 finding in the existing session"),
        ("Round 2 review", "standard", "approve"),
    ):
        mapping = data["presets"].get(preset, {})
        add_phase(data, name, "simulated", detail, preset=preset,
                  model=mapping.get("model"), effort=mapping.get("default_effort"),
                  codex_subagents_allowed=False)
    data["findings"] = [{
        "severity": "P1", "category": "correctness", "file": "rate_limiter.py", "line": 9,
        "issue": "Nonpositive limits are accepted by the constructor.",
        "recommendation": "Raise ValueError and cover invalid limits in unit tests.",
        "status": "Fixed via resume",
    }]
    data["verdict"] = "approve"
    data["review_summary"] = "Fast review found one P1. The resumed session fixed it and standard review approved."
    data["comparison"] = [
        {"label": "Whole repo estimate", "total_tokens": 1_013_752, "input_tokens": 1_000_000,
         "cached_input_tokens": 100_000},
        {"label": "Scoped estimate", "total_tokens": 29_882, "input_tokens": 28_000,
         "cached_input_tokens": 21_000},
    ]


def run_live_agent(
    data: dict[str, Any],
    runner: Path,
    root: Path,
    env: Mapping[str, str],
    command: str,
    workspace: Path,
    options: Sequence[str],
    prompt: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    step, payload = run_json(
        runner, [command, "--workspace", str(workspace), *options, "--preset", "fast",
                 "--structured", "--json-result", "--prompt", prompt,
                 "--out", str(root / f"{command}.md")], root, env, 660,
    )
    data["phases"].append(step)
    if "usage" in step:
        data["comparison"].append({"label": command.title(), **step["usage"]})
    result = payload.get("result")
    return step, result if isinstance(result, dict) else {}


def copy_sample_allowlist(sample: Path, dest: Path) -> None:
    """Copy only expected regular sample files, rejecting symlinks and reparse points."""
    allowed = ("rate_limiter.py", "test_rate_limiter.py")
    if sample.is_symlink():
        raise ValueError(f"sample directory cannot be a symlink: {sample}")
    dest.mkdir(parents=True, exist_ok=True)
    for name in allowed:
        src = sample / name
        if src.is_symlink() or not src.is_file():
            raise ValueError(f"expected regular sample file missing or symlinked: {src}")
        shutil.copyfile(src, dest / name)


def run_live(data: dict[str, Any], runner: Path, sample: Path) -> None:
    root = Path(tempfile.mkdtemp(prefix="acd-live-demo-")).resolve()
    env = scratch_env(root)
    app = root / "app"
    worktree = None
    try:
        copy_sample_allowlist(sample, app)
        init_repo(app, env)
        initial_head = git(app, env, "rev-parse", "--verify", "HEAD")
        add_phase(data, "Disposable repo", "ok", "Initialized the sample app in a temporary directory")
        probe_environment(data, runner, root, env, mock=False)
        if any(phase["status"] == "failed" for phase in data["phases"]):
            return
        execute, result = run_live_agent(data, runner, root, env, "execute", app,
                                         ["--worktree"], EXECUTE_PROMPT)
        path = execute.get("worktree_path")
        if path:
            candidate = Path(path).resolve()
            if (
                candidate.is_relative_to(root)
                and candidate not in (root, app)
                and candidate.is_dir()
                and not candidate.is_symlink()
                and git(candidate, env, "rev-parse", "--is-inside-work-tree") == "true"
            ):
                wt_common = Path(git(candidate, env, "rev-parse", "--path-format=absolute", "--git-common-dir")).resolve()
                app_common = Path(git(app, env, "rev-parse", "--path-format=absolute", "--git-common-dir")).resolve()
                if wt_common == app_common:
                    worktree = candidate
                    data["worktree_path"] = str(worktree)
        execute["detail"] = execute["detail"] or result.get("summary", "")
        if result.get("status") in {"partial", "blocked", "failed"}:
            execute["status"] = "failed"
        if worktree is not None:
            clean = (
                not git(app, env, "status", "--porcelain")
                and git(app, env, "rev-parse", "--verify", "HEAD") == initial_head
            )
            data["isolation"] = {
                "status": "ok" if clean else "failed", "count": 1,
                "detail": "One managed worktree. The disposable main checkout "
                          + ("stayed clean." if clean else "has unexpected changes."),
            }
        elif execute["status"] == "ok":
            execute.update(status="failed", detail="Execute did not return a verified disposable worktree")
        if execute["status"] == "ok" and data["isolation"]["status"] == "ok":
            review, result = run_live_agent(data, runner, root, env, "review", worktree,
                                            ["--uncommitted", "--adversarial"], REVIEW_PROMPT)
            data["findings"] = result.get("findings", [])
            data["verdict"] = result.get("verdict")
            data["review_summary"] = result.get("summary", "")
            review["detail"] = review["detail"] or data["verdict"] or ""
            if data["verdict"] == "blocked":
                review["status"] = "failed"
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        add_phase(data, "Live verification", "failed", str(error))
    finally:
        for command in ("execute", "review"):
            if not any(phase["name"] == command for phase in data["phases"]):
                add_phase(data, command, "skipped", "A prerequisite did not complete")
        try:
            if worktree is not None:
                step, _ = run_json(
                    runner, ["cleanup-worktree", str(worktree), "--force", "--delete-branch", "--json"],
                    root, env, 100,
                )
                if step["status"] == "ok":
                    step["detail"] = "Removed the worktree and deleted its branch"
                data["phases"].append(step)
            else:
                add_phase(data, "cleanup-worktree", "skipped", "No managed worktree path was returned")
        finally:
            try:
                shutil.rmtree(root)
                add_phase(data, "Temp directory cleanup", "ok", "Removed the disposable repo and runner artifacts")
            except OSError as error:
                add_phase(data, "Temp directory cleanup", "failed", str(error))


def cache_rate(usage: Mapping[str, Any]) -> float | None:
    inputs = usage.get("input_tokens", 0)
    return usage.get("cached_input_tokens", 0) / inputs if inputs else None


def percent(rate: float | None) -> str:
    return "Unavailable" if rate is None else f"{rate:.1%}"


def finish_telemetry(data: dict[str, Any]) -> None:
    runs = [phase for phase in data["phases"] if "usage" in phase]
    selected = runs[-1] if runs else next(
        (phase for phase in reversed(data["phases"]) if "preset" in phase), {},
    )
    for key in ("preset", "model", "effort", "codex_subagents_allowed"):
        data[key] = selected.get(key)
    data["usage"] = {key: sum(run["usage"].get(key, 0) for run in runs) for key in USAGE_KEYS}
    data["cache_hit_rate"] = cache_rate(data["usage"])
    data["elapsed_sec"] = sum(phase.get("elapsed_sec", 0) for phase in data["phases"]
                              if phase["name"] in {"execute", "review"})
    data["ok"] = (not any(phase["status"] == "failed" for phase in data["phases"])
                  and data["isolation"]["status"] != "failed")
    data["findings"].sort(key=lambda finding: finding["severity"])


def metric_rows(data: Mapping[str, Any]) -> list[tuple[str, str]]:
    usage = data["usage"]
    return [
        ("Mode", data["mode"]),
        ("Result", "Passed" if data["ok"] else "Failed"),
        ("Preset", data["preset"] or "Unavailable"),
        ("Model", data["model"] or "Unavailable"),
        ("Effort", data["effort"] or "Unavailable"),
        ("Total tokens consumed", f'{usage["total_tokens"]:,}'),
        ("Input / cached input / output", " / ".join(f"{usage[key]:,}" for key in USAGE_KEYS[:3])),
        ("Cache hit rate", percent(data["cache_hit_rate"])),
        ("Agent elapsed time", f'{data["elapsed_sec"]:.3f}s'),
        ("Codex subagents allowed", str(data["codex_subagents_allowed"]).lower()
         if data["codex_subagents_allowed"] is not None else "Unavailable"),
        ("Review verdict", data["verdict"] or "Unavailable"),
        ("Worktree isolation", data["isolation"]["detail"]),
    ]


def preset_rows(data: Mapping[str, Any]) -> Iterator[tuple[str, str, str]]:
    for name in PRESETS:
        preset = data["presets"].get(name, {})
        model = preset.get("model") or ("CLI default" if preset else "Unavailable")
        yield name, model, preset.get("default_effort") or "Unavailable"


def phase_caption(phase: Mapping[str, Any]) -> str:
    routing = " / ".join(str(phase[key]) for key in ("preset", "model", "effort") if phase.get(key))
    elapsed = f'{phase["elapsed_sec"]:.3f}s' if "elapsed_sec" in phase else ""
    return " · ".join(filter(None, [routing, elapsed, phase["detail"]]))


def render_cli(data: Mapping[str, Any], no_color: bool) -> None:
    encoding = getattr(sys.stdout, "encoding", "") or "ascii"
    rich = not no_color and sys.stdout.isatty() and encoding.lower().replace("-", "") == "utf8"
    edge, stroke, arrow, fill = ("┌", "─", "→", "█") if rich else ("+", "-", "->", "#")
    statuses = {"ok": "[OK]", "failed": "[FAIL]", "skipped": "[SKIP]", "mocked": "[MOCK]",
                "simulated": "[SIM]"}
    lines = [f'Codex Delegate demo | {data["mode"]} | {"PASS" if data["ok"] else "FAIL"}']

    def section(title: str) -> None:
        label = f"{edge}{stroke * 3} {title}"
        lines.append(f"\n\033[1;36m{label}\033[0m" if rich else f"\n{label}")

    def phase_line(phase: Mapping[str, Any]) -> None:
        lines.append(f'  {statuses[phase["status"]]} {phase["name"]}  {phase_caption(phase)}'.rstrip())

    section("1. Doctor, Presets & 3-Pool Quota Sensing")
    for phase in data["phases"]:
        if phase["name"] in {"doctor", "list-models", "quota-router"}:
            phase_line(phase)
    lines.append(f'  Preset source: {data["preset_source"]}')
    for name, model, effort in preset_rows(data):
        lines.append(f"  {name:<8} {arrow} {model} / {effort}")

    qplan = data.get("quota_plan") or {}
    if qplan:
        section("2. Multi-Pool Quotas & Coordinator Failover")
        pools = qplan.get("pools", {})
        gem = pools.get("gemini", {})
        tp = pools.get("third_party", {})
        res = tp.get("resolved", {})
        for label, frac in (
            (f'Gemini 5h ({qplan.get("gemini_zone", "unknown")})', gem.get("five_hour")),
            ("Gemini weekly", gem.get("weekly")),
            ("Built-in 3P 5h", tp.get("five_hour")),
            ("Built-in 3P weekly", tp.get("weekly")),
        ):
            pct_str = "Unavailable" if frac is None else f"{frac:.0%}"
            bar_w = round(20 * (frac or 0))
            lines.append(f'  {label:<24} {fill * bar_w:<20} {pct_str:>11}')
        lines.append(
            f'  Claude min effort: {qplan.get("claude_min_effort", "medium")} '
            f'(excluded low: {", ".join(tp.get("excluded_claude_low") or []) or "none"})'
        )
        lines.append(
            f'  3P routing: fast={res.get("claude_fast")} | std={res.get("claude_standard")} '
            f'| deep={res.get("claude_deep")} | gpt={res.get("gpt_standard")}'
        )
        lines.append(
            f'  Coordinator: {qplan.get("coordinator_action")} {arrow} {qplan.get("recommended_coordinator_model")}'
        )

    section("3. Parallel Worktree Isolation")
    isolation = data["isolation"]
    lines.append(f'  {statuses[isolation["status"]]} {isolation["detail"]}')
    for phase in data["phases"]:
        if phase["name"] in {"Disposable repo", "Live verification", "cleanup-worktree", "Temp directory cleanup"}:
            phase_line(phase)

    section("4. 3-Pool Execution & Cross-Model Review")
    for phase in data["phases"]:
        if phase["name"] in {"Coordinator failover", "3P Claude worker", "Round 1 review", "Escalated resume", "Round 2 review", "execute", "review"}:
            phase_line(phase)
    lines.append(f'  Verdict: {data["verdict"] or "Unavailable"}')
    lines.append("  " + " | ".join(f'{level}: {sum(f["severity"] == level for f in data["findings"])}'
                                    for level in SEVERITIES))
    for finding in data["findings"]:
        lines.append(f'  {finding["severity"]} {finding["file"]}:{finding["line"]} {arrow} {finding["issue"]}')

    section("5. Token & Cache-Hit Bar Comparison")
    peak = max((row["total_tokens"] for row in data["comparison"]), default=1) or 1
    for row in data["comparison"]:
        total = row["total_tokens"]
        rate = cache_rate(row)
        width = max(1, round(24 * total / peak)) if total else 0
        lines.append(f'  {row["label"]:<20} {fill * width:<24} {total:>9,} tokens')
        lines.append(f'  {"Cache hit":<20} {fill * round(24 * (rate or 0)):<24} {percent(rate):>9}')
    lines.append(f'  Consumed {data["usage"]["total_tokens"]:,} tokens | cache hit {percent(data["cache_hit_rate"])}')
    body = "\n".join(lines)
    if not rich:
        body = body.replace(" · ", " | ").replace("→", "->").encode("ascii", "replace").decode("ascii")
    print(body.encode(encoding, "replace").decode(encoding))


HTML_STYLE = """
:root {
  color-scheme: light dark;
  --bg: #edf2f8; --panel: #fff; --text: #152437; --muted: #495d73;
  --line: #d4deeb; --accent: #264bc3; --cache: #197c70; --track: #e2eaf4;
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: #101723; --panel: #182232; --text: #ebf2ff; --muted: #b2c1d6;
    --line: #35445c; --accent: #a7b9ff; --cache: #72dcc9; --track: #26344b;
  }
}
* { box-sizing: border-box; }
body { margin: 0; background: var(--bg); color: var(--text); font: 1rem/1.55 system-ui, sans-serif; }
main { width: min(74rem, 100%); margin: auto; padding: clamp(1rem, 4vw, 3rem); }
header { padding: 1.5rem 0; border-top: .25rem solid var(--accent); }
h1, h2, p { margin: 0 0 .7rem; }
h1 { font-size: clamp(2rem, 5vw, 3.4rem); line-height: 1.12; letter-spacing: -.035em; }
h2 { font-size: 1.25rem; }
section, article {
  padding: 1.15rem; border: 1px solid var(--line); border-radius: .85rem; background: var(--panel);
  min-width: 0; overflow-wrap: anywhere;
}
main > section, .pair { margin-top: 1rem; }
.timeline, .pair { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 16rem), 1fr)); gap: .75rem; }
.timeline { padding: 0; margin: 0; list-style: none; }
.timeline article { height: 100%; border-inline-start: .25rem solid var(--accent); }
.timeline article p { margin: .45rem 0 0; }
.badges { display: flex; flex-wrap: wrap; gap: .4rem; padding: 0; list-style: none; }
.badge { display: inline-block; padding: .2rem .55rem; border: 1px solid var(--line); border-radius: .45rem; }
.muted, small { color: var(--muted); }
.bar { height: .65rem; background: var(--track); border-radius: .4rem; overflow: hidden; }
.bar span { display: block; height: 100%; background: var(--accent); }
.bar.cache span { background: var(--cache); }
.chart { display: grid; gap: .45rem; margin: .8rem 0 1rem; }
.scroll { overflow-x: auto; }
table { width: 100%; border-collapse: collapse; text-align: left; }
th, td { padding: .55rem .65rem; border-bottom: 1px solid var(--line); vertical-align: top; }
td code { white-space: normal; }
"""


def render_html(data: Mapping[str, Any]) -> str:
    def esc(value: Any) -> str:
        return html.escape(str(value))

    def table(headers: Sequence[str], rows: Iterable[Sequence[Any]]) -> str:
        head = "".join(f'<th scope="col">{esc(label)}</th>' for label in headers)
        body = "".join("<tr>" + "".join(f"<td>{esc(value)}</td>" for value in row) + "</tr>" for row in rows)
        return f'<div class="scroll"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'

    metrics = metric_rows(data)
    badge_names = {"Mode", "Result", "Preset", "Model", "Effort", "Total tokens consumed", "Cache hit rate"}
    badges = "".join(f'<li class="badge">{esc(label)} <strong>{esc(value)}</strong></li>'
                     for label, value in metrics if label in badge_names)
    timeline = "".join(
        f'<li><article><strong>{esc(phase["name"])}</strong><br>'
        f'<small>{esc(phase["status"])}</small><p>{esc(phase_caption(phase))}</p></article></li>'
        for phase in data["phases"]
    )
    maximum = max((row["total_tokens"] for row in data["comparison"]), default=1) or 1
    bars = []
    for row in data["comparison"]:
        total = row["total_tokens"]
        rate = cache_rate(row)
        bars.append(f"""
<div class="chart">
  <strong>{esc(row["label"])}</strong>
  <div>{total:,} tokens</div>
  <div class="bar" aria-hidden="true"><span style="width:{total / maximum:.3%}"></span></div>
  <div>Cache hit {percent(rate)}</div>
  <div class="bar cache" aria-hidden="true"><span style="width:{rate or 0:.3%}"></span></div>
</div>""")
    findings = [
        (f["severity"], f["category"], f'{f["file"]}:{f["line"]}', f["issue"], f["recommendation"], f.get("status", "Reported"))
        for f in data["findings"]
    ]
    counts = " · ".join(f"{severity} {sum(f[0] == severity for f in findings)}" for severity in SEVERITIES)
    findings_table = table(("Severity", "Category", "Location", "Issue", "Recommendation", "Status"), findings)
    isolation = data["isolation"]
    location = f'<p><code>{esc(data["worktree_path"])}</code></p>' if data["worktree_path"] else ""
    qplan = data.get("quota_plan") or {}
    q_pools = qplan.get("pools", {})
    q_gem = q_pools.get("gemini", {})
    q_tp = q_pools.get("third_party", {})
    q_res = q_tp.get("resolved", {})
    quota_bars = []
    for label, frac, extra_cls in (
        (f'Gemini 5h ({qplan.get("gemini_zone", "unknown")})', q_gem.get("five_hour"), ""),
        ("Gemini weekly", q_gem.get("weekly"), ""),
        ("Built-in 3P 5h", q_tp.get("five_hour"), " cache"),
        ("Built-in 3P weekly", q_tp.get("weekly"), " cache"),
    ):
        pct = "Unavailable" if frac is None else f"{frac:.0%}"
        quota_bars.append(
            f'<div class="chart"><div><strong>{esc(label)}</strong> · {esc(pct)}</div>'
            f'<div class="bar{extra_cls}" aria-hidden="true"><span style="width:{(frac or 0):.1%}"></span></div></div>'
        )
    quota_rows = [
        ("Claude min effort floor", f'{qplan.get("claude_min_effort", "medium")} (excluded low: {", ".join(q_tp.get("excluded_claude_low") or []) or "none"})'),
        ("Coordinator action", f'{qplan.get("coordinator_action", "keep_gemini")} -> {qplan.get("recommended_coordinator_model", "gemini")}'),
        ("3P Claude (fast / std / deep)", f'{q_res.get("claude_fast")} / {q_res.get("claude_standard")} / {q_res.get("claude_deep")}'),
        ("3P Built-in GPT (std / deep)", f'{q_res.get("gpt_standard")} / {q_res.get("gpt_deep")}'),
        ("Codex CLI pool", "Available" if q_pools.get("codex", {}).get("available") else "Unavailable"),
    ] if qplan else []
    quota_section = (
        f'<section><h2>Multi-Pool Quotas &amp; Coordinator Failover</h2>'
        f'<p class="muted">{esc(qplan.get("reason", ""))}</p>'
        f'{"".join(quota_bars)}{table(("Setting", "Resolved Value"), quota_rows)}</section>'
    ) if qplan else ""
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Codex Delegate Demo</title>
<style>{HTML_STYLE}</style>
</head>
<body><main>
<header><h1>Codex Delegate Demo</h1><ul class="badges">{badges}</ul></header>
<section><h2>Phase Timeline</h2><ol class="timeline">{timeline}</ol></section>
{quota_section}
<div class="pair">
  <section><h2>Token &amp; Cache Efficiency</h2>{"".join(bars) or "<p>No usage reported.</p>"}
  {table(("Metric", "Value"), metrics[6:10])}</section>
  <section><h2>Worktree Isolation</h2><p><strong>{esc(isolation["status"])}</strong>
  · {isolation["count"]} worktrees</p><p>{esc(isolation["detail"])}</p>{location}
  <h2>Preset Resolution</h2><p class="muted">{esc(data["preset_source"])}</p>
  {table(("Preset", "Model", "Effort"), preset_rows(data))}</section>
</div>
<section><h2>Review Findings</h2><p>Verdict <strong>{esc(data["verdict"] or "Unavailable")}</strong></p>
<p>{esc(data["review_summary"])}</p><p class="muted">{counts}</p>{findings_table}</section>
</main></body></html>
"""


def render_markdown(data: Mapping[str, Any]) -> str:
    def cell(value: Any) -> str:
        text = " ".join(str(value).split())
        for char in ("\\", "|", "`", "*", "_", "[", "]", "~", "<", ">"):
            text = text.replace(char, "\\" + char)
        return text

    phases = data["phases"]
    lines = ["# Codex Delegate Demo", "", "```mermaid", "flowchart LR"]
    for index, phase in enumerate(phases):
        label = phase["name"].replace("-", " ").title().replace('"', "'")
        lines.append(f'    P{index}["{label} ({phase["status"]})"]')
        if index:
            lines.append(f"    P{index - 1} --> P{index}")
    lines.extend(["```", "", "## Metrics", "", "| Metric | Value |", "| --- | --- |"])
    lines.extend(f"| {cell(label)} | {cell(value)} |" for label, value in metric_rows(data))
    qplan = data.get("quota_plan") or {}
    if qplan:
        pools = qplan.get("pools", {})
        gem = pools.get("gemini", {})
        tp = pools.get("third_party", {})
        res = tp.get("resolved", {})
        g5 = "Unavailable" if gem.get("five_hour") is None else f'{gem["five_hour"]:.0%}'
        gw = "Unavailable" if gem.get("weekly") is None else f'{gem["weekly"]:.0%}'
        t5 = "Unavailable" if tp.get("five_hour") is None else f'{tp["five_hour"]:.0%}'
        tw = "Unavailable" if tp.get("weekly") is None else f'{tp["weekly"]:.0%}'
        lines.extend([
            "", "## Multi-Pool Quotas & 3P Routing", "",
            cell(qplan.get("reason", "")), "",
            "| Pool / Policy | Value |", "| --- | --- |",
            f'| Gemini pool ({cell(qplan.get("gemini_zone", "unknown"))}) | 5h: {cell(g5)}, weekly: {cell(gw)} |',
            f'| Built-in 3P pool (headroom={cell(tp.get("headroom"))}) | 5h: {cell(t5)}, weekly: {cell(tw)} |',
            f'| Claude min effort floor | {cell(qplan.get("claude_min_effort", "medium"))} (excluded low: {cell(", ".join(tp.get("excluded_claude_low") or []) or "none")}) |',
            f'| Resolved 3P models | fast={cell(res.get("claude_fast"))}, std={cell(res.get("claude_standard"))}, deep={cell(res.get("claude_deep"))}, gpt={cell(res.get("gpt_standard"))} |',
            f'| Coordinator action | {cell(qplan.get("coordinator_action"))} -> {cell(qplan.get("recommended_coordinator_model"))} |',
        ])
    if data["comparison"]:
        lines.extend(["", "| Scope | Tokens | Cache hit |", "| --- | ---: | ---: |"])
        for row in data["comparison"]:
            lines.append(f'| {cell(row["label"])} | {row["total_tokens"]:,} | {percent(cache_rate(row))} |')
    lines.extend(["", "## Preset Mapping", "", cell(data["preset_source"]), "",
                  "| Preset | Model | Effort |", "| --- | --- | --- |"])
    lines.extend("| " + " | ".join(map(cell, row)) + " |" for row in preset_rows(data))
    lines.extend(["", "## Review Findings", ""])
    if data["review_summary"]:
        lines.extend([cell(data["review_summary"]), ""])
    for severity in SEVERITIES:
        findings = [f for f in data["findings"] if f["severity"] == severity]
        if not findings:
            lines.append(f"- **{severity}** None reported.")
        for f in findings:
            lines.append(f'- **{severity} · {cell(f["category"])}** · {cell(f["file"])}:{f["line"]} '
                         f'· {cell(f.get("status", "Reported"))}')
            lines.append(f'  - Issue — {cell(f["issue"])}')
            lines.append(f'  - Recommendation — {cell(f["recommendation"])}')
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--mock", action="store_true", help="simulate Codex runs (default)")
    mode.add_argument("--live", action="store_true", help="run Codex in a disposable repository")
    parser.add_argument("--repo-root", type=Path, default=None,
                        help="optional repository root override")
    parser.add_argument("--html-report", type=Path)
    parser.add_argument("--markdown-report", type=Path)
    parser.add_argument("--no-color", action="store_true")
    parser.add_argument("--json", action="store_true", help="print only JSON telemetry to stdout")
    args = parser.parse_args()

    skill_dir = Path(__file__).resolve().parent.parent
    if args.repo_root is not None:
        root = args.repo_root.resolve()
        runner = root / RUNNER
        sample = root / "demo/sample-app"
        if not sample.is_dir():
            sample = skill_dir / "resources/sample-app"
    else:
        runner = Path(__file__).resolve().parent / "codex_runner.py"
        sample = skill_dir / "resources/sample-app"

    data = {
        "mode": "live" if args.live else "mock", "phases": [], "doctor": {}, "models": [],
        "presets": {}, "preset_source": "Unavailable", "findings": [], "comparison": [],
        "worktree_path": None, "verdict": None, "review_summary": "",
        "isolation": {"status": "skipped", "count": 0, "detail": "No worktree was verified."},
    }
    if args.live:
        run_live(data, runner, sample)
    else:
        run_mock(data, runner)
    finish_telemetry(data)
    for path, render in ((args.html_report, render_html), (args.markdown_report, render_markdown)):
        if path is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(render(data), encoding="utf-8")
    if args.json:
        print(json.dumps(data, ensure_ascii=True))
    else:
        render_cli(data, args.no_color)
    return 0 if data["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
