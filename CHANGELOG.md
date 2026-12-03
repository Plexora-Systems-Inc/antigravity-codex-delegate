# Changelog

All notable changes to this project will be documented in this file.

## [0.1.0] - 2026-12-01

### Added
- **Hybrid Gemini × Codex Orchestration**: Antigravity (Gemini) acts as Lead Orchestrator for requirements alignment, architecture, routing, and final verification, delegating bounded implementation and read-only audits to local OpenAI Codex CLI via `codex_runner.py`.
- **Dynamic Model Presets (`fast` / `standard` / `deep`)**: Zero hardcoded Codex model slugs; resolves active models at runtime from `~/.codex/models_cache.json` with preset reasoning efforts (`medium` for `fast`, `high` for `standard` and `deep`, optional `--effort xhigh`).
- **Flat Parallelism & Write Isolation**: Dispatches concurrent sibling `codex-worker --worktree` instances inside runner-managed linked Git worktrees while keeping Codex internal nested subagents disabled by default (`features.multi_agent=false`, `features.multi_agent_v2=false`; opt-in via `--allow-codex-subagents`).
- **Scoped Read-Only `codex-reviewer`**: Enforces `-s read-only` and scoped reviews (`--base`, `--uncommitted`, or explicit file paths) with structured `P0`–`P3` findings, adversarial red-team mode (`--adversarial`), and a 2-round rework escalation gate.
- **5-Layer Cross-Agent Context Sharing**: Combines concise `AGENTS.md`, single-writer `.agents/state.md`, scoped task packets, pinned session `resume` / `send_message`, and summary-only structured JSON returns.
- **Cross-Platform Packaging & Installers**: Supports Linux, macOS, and Windows via `agy plugin install ./plugin`, GitHub Release archives, `scripts/install.sh`, and `scripts/install.ps1`.
- **Visual Demo & Verification Suite**: Includes `demo/visual_demo.py` supporting `--mock` / `--live` CLI execution plus `--html-report` and `--markdown-report` outputs alongside unit tests and CI/CD workflows.
