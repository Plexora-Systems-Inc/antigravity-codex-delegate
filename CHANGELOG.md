# Changelog

All notable changes to this project will be documented in this file.

## [0.3.0] - 2026-12-29

### Added
- **General-Domain 3-Pool Structured Deliberation & Debate Engine**: Extends multi-agent critique beyond code review to high-stakes decisions including **investing**, **psychology & behavioral analysis**, **engineering architecture**, and **general strategy**.
- **Strict Debate Schema, Personas & Templates (`resources/`)**: Added closed Draft-07 `debate.schema.json`, `debate-personas.md` (Round 0 Shared Fact Pack checklist + 4 domain persona packs), `debate-round1-blind.md` (blind independent drafts), and `debate-cross-exam.md` (delta cross-exam & falsifiable challenges).
- **0-Token Debate Ledger CLI (`scripts/debate_ledger.py`)**: Pure-stdlib ledger supporting `init`, `add-fact`, `record` (schema-validated + optional `--log-telemetry`), `status` (Evidence Gate `trigger_evidence_gate`, `escalate_value_tradeoff`, `converged_ready_for_synthesis`, `continue_rebuttal_round`, `max_rounds_reached_arbitrate`), `delta`, and `render` (4-layer convergence synthesis scaffold).
- **Neutral Read-Only `deliberate` Mode & `codex-debater` Agent**: Added `DELIBERATE_HEADER` and `codex_runner.py deliberate` (`-s read-only`, default `debate.schema.json` when `--structured`) plus optional `--round`/`--persona` on `deliberate`, `resume`, and `fork`; added read-only `plugin/agents/codex-debater.md`.
- **Telemetry & Dashboard Debate Badges (`telemetry.py`, `dashboard_server.py`, `dashboard.html`)**: Recognizes `codex-debater`, extracts `debate` metadata (`persona`, `confidence`, `blocking_challenges`, `convergence_vote`), labels runs as `deliberate-r<N>`, and renders compact debate badges in the live dashboard.
- **Policy & Packaging Updates**: Extended `scripts/check_release.py` to enforce `debate.schema.json` closed-object checks and read-only tools for `codex-debater.md`, and added `debate_ledger.py` executable permissions in `scripts/install.sh` and `.github/workflows/release.yml`.

## [0.2.3] - 2026-12-06

### Fixed
- **Clear History & Reopen State Consistency**: Fixed `dashboard.html` skipping initial live fetch when the host replays a cached `ui/notifications/tool-result` on reopen, queued user-triggered `Clear History` / `Refresh` clicks during in-flight 5s auto-refresh polls so clicks are never silently dropped, and narrowed `cleared_at.txt` exemptions in `telemetry.py` so idle `waiting` Swarm workers from before clear are hidden until revived.

## [0.2.2] - 2026-12-05

### Added
- **0-Token Live Multi-Pool Subagent Tracking (`telemetry.py`, `codex_runner.py`, `dashboard_server.py`)**: Added live active-run markers for `codex_runner.py` (`active/<run_id>.json` with PID liveness and partial token reads) and 0-token scanning of local Antigravity brain metadata (`subagents/*.json`, `swarm/members.json`, and subagent `transcript.jsonl`) to display `running`, `waiting`, `done`, `error`, `interrupted`, and `killed` statuses across all 3 pools (`codex`, `gemini`, `third_party`) with normalized cache hit rates.
- **Dashboard `Pool / Plugin`, Live Polling & Local Timezone (`dashboard.html`)**: Added `Pool / Plugin` caller badges (`antigravity-codex-delegate`, `swarm`, `antigravity-native`, custom plugins), pulsing `RUNNING` status pills, `Active` count badge, system local timezone formatting (`formatLocalTimestamp`), and 5-second 0-token auto-refresh.
- **Cross-Platform Prerequisites & Login Guide (`README.md`, `README.zh-CN.md`)**: Added Linux/macOS/Windows setup and verification steps for Google Antigravity App/`agy` CLI, Python 3.10+, Git, and OpenAI Codex CLI (`codex login`).

## [0.2.1] - 2026-12-05

### Fixed
- **MCP App Tool Routing (`dashboard.html`, `dashboard_server.py`)**: Routed dashboard refresh and clear actions through the registered `open_dashboard` tool (`force` / `action="clear"`) for reliable Antigravity MCP App execution.
- **Version & Copy Consistency**: Aligned plugin version metadata and standardized English copy in plugin documentation and UI labels.

## [0.2.0] - 2026-12-04

### Added
- **Default-On 3-Pool Multi-Model Routing (`quota_router.py`)**: Expands orchestration across Antigravity Gemini subagents, Antigravity built-in Claude/GPT models (dispatched via native `swarm`), and local OpenAI Codex CLI (`codex_runner.py`), using 0-token `agy usage --json` and `agy models` discovery with zero hardcoded model slugs.
- **Claude `medium+` Effort Floor**: Strictly filters out all `*-low` / `(Low)` built-in Claude variants during discovery and routing, defaulting routine 3P tasks to Sonnet (`medium`/`high`) and reserving Opus (`medium`/`high`) for complex architecture or Coordinator failover.
- **Silent Coordinator Failover**: When Gemini quota drops into the red zone (`5h <= 10%` or `weekly <= 10%`) while the 3P Claude/GPT pool has headroom (`> 15%`), seamlessly switches the Swarm Coordinator via `swarm(action="model")`, preserves `.agents/state.md` 5-layer context synchronization, and reports the switch.
- **3-Pool Visual Demo & Post-Install Telemetry**: Upgraded `visual_demo.py`, `scripts/install.sh`, and `scripts/install.ps1` to verify and display multi-pool quota levels, resolved 3P models, excluded `-low` variants, and Coordinator failover flows in CLI, HTML, and Markdown/Mermaid reports.
- **0-Token Antigravity MCP App Dashboard**: Added `plugin/mcp_config.json`, stdlib `plugin/mcp/dashboard_server.py`, self-contained `plugin/mcp/dashboard.html`, and automatic `telemetry.py` (`events.jsonl`) logging from `codex_runner.py`, surfacing live quotas, model assignments, and token/cache telemetry in Antigravity App's side pane `+` menu and sidebar with zero LLM token overhead on refresh.

## [0.1.0] - 2026-12-01

### Added
- **Hybrid Gemini × Codex Orchestration**: Antigravity (Gemini) acts as Lead Orchestrator for requirements alignment, architecture, routing, and final verification, delegating bounded implementation and read-only audits to local OpenAI Codex CLI via `codex_runner.py`.
- **Dynamic Model Presets (`fast` / `standard` / `deep`)**: Zero hardcoded Codex model slugs; resolves active models at runtime from `~/.codex/models_cache.json` with preset reasoning efforts (`medium` for `fast`, `high` for `standard` and `deep`, optional `--effort xhigh`).
- **Flat Parallelism & Write Isolation**: Dispatches concurrent sibling `codex-worker --worktree` instances inside runner-managed linked Git worktrees while keeping Codex internal nested subagents disabled by default (`features.multi_agent=false`, `features.multi_agent_v2=false`; opt-in via `--allow-codex-subagents`).
- **Scoped Read-Only `codex-reviewer`**: Enforces `-s read-only` and scoped reviews (`--base`, `--uncommitted`, or explicit file paths) with structured `P0`–`P3` findings, adversarial red-team mode (`--adversarial`), and a 2-round rework escalation gate.
- **5-Layer Cross-Agent Context Sharing**: Combines concise `AGENTS.md`, single-writer `.agents/state.md`, scoped task packets, pinned session `resume` / `send_message`, and summary-only structured JSON returns.
- **Cross-Platform Packaging & Installers**: Supports Linux, macOS, and Windows via `agy plugin install ./plugin`, GitHub Release archives, `scripts/install.sh`, and `scripts/install.ps1`.
- **Visual Demo & Verification Suite**: Includes `demo/visual_demo.py` supporting `--mock` / `--live` CLI execution plus `--html-report` and `--markdown-report` outputs alongside unit tests and CI/CD workflows.
