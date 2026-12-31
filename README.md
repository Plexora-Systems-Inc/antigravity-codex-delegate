<p align="center">
  <img src="plugin/assets/logo.svg" width="96" height="96" alt="antigravity-codex-delegate logo" />
</p>

# antigravity-codex-delegate

<p align="center">
  <strong>English</strong> | <a href="README.zh-CN.md">简体中文</a>
</p>

**Hybrid 3-Pool Orchestration Plugin (Gemini × Built-in Claude/GPT × Codex CLI) for Google Antigravity (v0.3.0)**

`antigravity-codex-delegate` puts **Antigravity** in the role of Lead Architect and Orchestrator, dynamically routing work across **three independent quota pools** by default: **Antigravity Gemini subagents** (`flash_lite`/`flash`/`pro`/`research`/`browser`), **Antigravity built-in Claude & GPT models** (via native `swarm`, enforcing a `medium+` floor for Claude and silent Coordinator failover if Gemini hits quota limits), and local **OpenAI Codex CLI** (`codex-worker`/`codex-reviewer` with `--worktree` isolation and scoped reviews). All pools share one lean 5-layer context contract.

---

## 1. Architecture Overview

```text
User ──▶ Antigravity Coordinator (Gemini default; silent swarm(action="model") failover to Opus/top 3P if red)
           ├──▶ invoke_subagent("codex-worker")   ──▶ codex_runner.py execute / resume / fork (--worktree)
           ├──▶ invoke_subagent("codex-reviewer") ──▶ codex_runner.py review (-s read-only, P0-P3)
           ├──▶ native swarm (built-in 3P pool)   ──▶ Claude Sonnet/Opus (medium+ only, no Low) & built-in GPT
           └──▶ Antigravity Gemini subagents      ──▶ research / browser / flash_lite / flash / pro
```

Core responsibilities:
- **Coordinator & 0-Token Quota Router (`quota_router.py`)**: Checks `agy usage --json` and `agy models` at 0 API tokens, steers tasks across all 3 pools, keeps Claude at **`medium` effort or higher** (never `Low`), and silently fails the Coordinator over to Opus/flagship 3P when Gemini reaches the red zone (`5h <= 10%` or `weekly <= 10%`).
- **`codex-worker` / `codex-reviewer` & `codex_runner.py`**: Pure-stdlib runner handling isolated Git worktree coding, dynamic presets (`fast`/`standard`/`deep`), and strict `-s read-only` scoped red-team reviews.
- **Built-in Claude/GPT via Native `swarm`**: Dispatches semantic refactors or second-opinion design reviews using Antigravity's separate 3P quota pool while sharing `.agents/state.md`.

---

## 2. Prerequisites & Cross-Platform Setup (Linux / macOS / Windows)

This plugin uses **zero third-party `pip` packages** (pure Python standard library). Before installing, make sure the required tools below are set up for your OS:

### 2.1 Required & Recommended Environment

| Dependency | Requirement | Why It's Needed |
| :--- | :--- | :--- |
| **Google Antigravity App & `agy` CLI** | Desktop App + `agy` in `PATH` | Runs the host IDE, native `swarm` / subagents, and `agy usage` / `agy models` for 0-token quota routing |
| **Python** | **3.10+** | Runs `codex_runner.py`, `quota_router.py`, `telemetry.py`, and the `dashboard_server.py` MCP App |
| **Git** | **2.30+** | Required for `--worktree` parallel write isolation and `--base` / `--uncommitted` scoped reviews |
| **OpenAI Codex CLI** | `@openai/codex` (logged in) | Executes `codex-worker` / `codex-reviewer` tasks locally using your ChatGPT or OpenAI API account |

<details>
<summary><strong>Step-by-step installation &amp; login commands for Linux, macOS, and Windows</strong></summary>

#### 1. Google Antigravity Desktop App & `agy` CLI
- **Install**: Download and install the **Google Antigravity Desktop App** for Linux, macOS, or Windows, then sign in with your Google account inside the app.
- **Enable & verify `agy` CLI**: Open Antigravity's command palette / settings to ensure the `agy` CLI is installed in `PATH` (typically `~/.local/bin/agy` on Linux/macOS), then verify in a terminal:
  ```bash
  agy --version
  agy usage --json
  ```
  *(If `agy` is missing from `PATH`, the plugin still runs Codex and Gemini subagents, but 0-token quota probing degrades gracefully.)*

#### 2. Python 3.10+
- **Linux (Debian/Ubuntu)**: `sudo apt update && sudo apt install -y python3`
- **macOS (Homebrew)**: `brew install python@3.12`
- **Windows (winget)**: `winget install -e --id Python.Python.3.12` *(check "Add python.exe to PATH" if using the official installer)*
- **Verify**: `python3 --version` (Linux/macOS) or `python --version` / `py -3 --version` (Windows).

#### 3. Git
- **Linux (Debian/Ubuntu)**: `sudo apt update && sudo apt install -y git`
- **macOS**: `xcode-select --install` (or `brew install git`)
- **Windows (winget)**: `winget install -e --id Git.Git`
- **Verify**: `git --version`

#### 4. OpenAI Codex CLI & Sign-In
- **Install** (requires Node.js 18+ / `npm`):
  - **Linux / macOS / Windows**:
    ```bash
    npm install -g @openai/codex
    ```
  - **macOS (Homebrew alternative)**: `brew install --cask codex`
- **Sign in to Codex**:
  - **ChatGPT account (OAuth, recommended)**:
    ```bash
    codex login
    ```
    Follow the browser prompt to authenticate.
  - **API key (headless / CI)**:
    ```bash
    printenv OPENAI_API_KEY | codex login --with-api-key
    ```
- **Verify login & model cache**:
  ```bash
  codex login status
  ```
  Running `codex` once (or `codex_runner.py doctor --json` after installing the plugin) populates `~/.codex/models_cache.json` for dynamic preset resolution.

</details>

---

## 3. Plugin Installation (Linux / macOS / Windows)

Choose any of the three installation methods below (the installer automatically runs a **0-token health check** at the end to warn if `git`, `codex`, or `agy` is missing):

### Option 1: One-Line Remote Install (Recommended — No Clone Needed)

Automatically downloads the latest GitHub Release (verifying `SHA256SUMS.txt` and falling back to the `main` branch archive if no release exists yet), installs atomically, and prints a **0-token offline health check & preset resolution report**:

#### macOS / Linux (`curl`)

```bash
# Global install (~/.gemini/config/plugins/antigravity-codex-delegate) + 0-token check
curl -fsSL https://raw.githubusercontent.com/Plexora-Systems-Inc/antigravity-codex-delegate/main/scripts/install.sh | bash

# Install into a project workspace or pin a release tag
curl -fsSL https://raw.githubusercontent.com/Plexora-Systems-Inc/antigravity-codex-delegate/main/scripts/install.sh | bash -s -- --workspace /path/to/your/project --version v0.1.0
```

#### Windows PowerShell (`irm | iex`)

```powershell
# Global install ($HOME\.gemini\config\plugins\antigravity-codex-delegate) + 0-token check
irm https://raw.githubusercontent.com/Plexora-Systems-Inc/antigravity-codex-delegate/main/scripts/install.ps1 | iex

# Install into a project workspace or pin a release tag
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/Plexora-Systems-Inc/antigravity-codex-delegate/main/scripts/install.ps1))) -Workspace C:\path\to\your\project -Version v0.1.0
```

> Pass `--no-check` (`-NoCheck` on Windows) to skip the post-install summary, or `--dry-run` (`-DryRun`) to preview without downloading or modifying disk.

### Option 2: Install from a Local Checkout (Antigravity CLI or Installer Script)

From the repository root:

```bash
# Via Antigravity CLI
agy plugin install ./plugin

# Or via local installer script (supports --dry-run, --workspace, --no-check, --uninstall)
./scripts/install.sh
```

```powershell
# Windows local installer script (works with built-in powershell or pwsh)
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\install.ps1
```

### Option 3: Install from a GitHub Release Archive

Download `antigravity-codex-delegate-v<version>.zip` and `SHA256SUMS.txt` from [Releases](../../releases), verify the SHA-256 checksum, and extract into your plugin directory:

- **Global install path**:
  - Linux / macOS: `~/.gemini/config/plugins/antigravity-codex-delegate`
  - Windows: `%USERPROFILE%\.gemini\config\plugins\antigravity-codex-delegate`
- **Workspace install path**: `<workspace>/.agents/plugins/antigravity-codex-delegate`

### Manual 0-Token Health Check

#### macOS / Linux (`python3`)

```bash
python3 ~/.gemini/config/plugins/antigravity-codex-delegate/skills/antigravity-codex-delegate/scripts/codex_runner.py doctor --json
```

#### Windows PowerShell (`python` or `py -3`)

```powershell
python "$HOME\.gemini\config\plugins\antigravity-codex-delegate\skills\antigravity-codex-delegate\scripts\codex_runner.py" doctor --json
```

---

## 4. Core Mechanisms & Orchestration Policy

### 4.1 Dynamic Preset Model Routing (Zero Hardcoded Model Slugs)

`codex_runner.py` never hardcodes concrete Codex model slugs in source code. Instead, it reads `~/.codex/models_cache.json` at runtime (filtering out hidden or deprecated models) and resolves `--preset` to the best currently available model:

| Preset | Resolution Target | Default `--effort` | Typical Use Cases |
| :--- | :--- | :--- | :--- |
| `fast` | Lightweight active model | `medium` | Light edits, small refactors, and unit tests (pure boilerplate/schemas/docs go directly to Gemini `flash_lite`/`flash`) |
| `standard` (default) | Primary coding model | `high` | Everyday module development, bugfixes, and standard read-only code reviews |
| `deep` | Flagship complex-coding model | `high` (`--effort xhigh` for extreme cases) | Complex architecture, concurrency/security boundaries, adversarial audits, and escalated rework |

> If a review rejects changes or tests fail repeatedly, the orchestrator re-evaluates the root cause and dynamically escalates `--preset` or `--effort` before calling `resume`, rather than retrying blindly at the same tier.

### 4.2 Flat Parallelism vs. `--allow-codex-subagents`

- **Flat parallelism enabled by default**: The Gemini orchestrator can launch multiple sibling `codex-worker --worktree` instances in parallel for independent modules. Each writer works in its own isolated Git worktree; two writers never edit the same working tree concurrently.
- **Codex internal nested subagents disabled by default**: `codex_runner.py` injects `-c features.multi_agent=false -c features.multi_agent_v2=false` by default to prevent multiplicative "Gemini multi-agent × Codex multi-agent" token blowups. Only for extraordinarily complex subsystems—and **with explicit user approval**—may `--allow-codex-subagents` be passed to enable `features.multi_agent_v2=true`.

### 4.3 Scoped Read-Only Review & 2-Round Convergence Gate

- `codex-reviewer` must scope every review via `--base <branch>`, `--uncommitted`, or explicit file paths (and line ranges) in `--prompt`—never unbounded whole-repo scans.
- Findings are severity-ranked `P0`–`P3` with an `approve` / `request_changes` / `blocked` verdict:
  - Only **`P0` / `P1`** findings trigger mandatory rework (fixed via the original writer's `resume` session);
  - At most **2 cross-model rework rounds** are allowed before the orchestrator resolves against the design contract/tests or escalates to the user.

### 4.4 3-Pool Quota Sensing, `medium+` Claude Floor & Silent Coordinator Failover

- **Default-on 3-pool routing (`quota_router.py`)**: Combines `agy usage --json` and `agy models` (0 API tokens) with `~/.codex/models_cache.json`.
  - **Green** (`5h > 25%`, `weekly > 20%`): Balanced delegation across Gemini, built-in Claude/GPT (via `swarm`), and local Codex CLI.
  - **Yellow** (`5h <= 25%` or `weekly <= 20%`): Offloads heavy coding/reviews to built-in Claude/GPT and Codex CLI while preserving Gemini for orchestration.
  - **Red** (`5h <= 10%` or `weekly <= 10%`, with 3P headroom `> 15%`): Syncs `.agents/state.md` and silently fails the Coordinator over via `swarm(action="model", model="<resolved-top-3p>")`, reporting the switch afterward.
- **Claude `medium+` minimum effort**: All `*-low` / `(Low)` built-in Claude models are filtered out automatically; routine 3P tasks use Sonnet `medium`/`high` while reserving Opus `medium`/`high` for complex architecture or failover.

### 4.5 5-Layer Cross-Agent Context Sharing (Unified Across All 3 Pools)

1. **Lean Root `AGENTS.md` (≤ 100 lines)**: Repository layout, conventions, and build/test commands only.
2. **Single-Writer Hot Handoff `.agents/state.md` (≤ 60 lines)**: Maintained solely by the orchestrator with current milestones, interface contracts, and modified files.
3. **Scoped Task Packets**: Explicit target file lists and verification commands so subagents do not wander the entire repository.
4. **Sticky Session Reuse (Warm Prefix Cache)**: Codex side continues via `resume`; Gemini side continues via `send_message`.
5. **Summary-Only Returns**: Full JSONL event streams and verbose logs remain in temp files; only structured JSON + concise summaries return to the orchestrator.

### 4.6 General-Domain 3-Pool Structured Deliberation (Council / Debate Mode)

Beyond code review, `antigravity-codex-delegate` includes a **read-only structured deliberation engine** for high-stakes decisions such as **investing/trading**, **psychology & behavioral analysis**, **engineering architecture**, and **general strategy**:
- **Round 0 (Shared Fact Pack)**: Gemini verifies current/external facts first via `debate_ledger.py add-fact`, preventing offline models (Codex) from debating stale assumptions.
- **Round 1 (Blind Drafts)**: Parallel independent drafts across opposing domain personas (`debate-personas.md`) — no peer visibility before all Round 1 turns are recorded.
- **Round 2–3 (Delta Cross-Exam & Evidence Gate)**: Only ledger deltas (`debate_ledger.py delta`) are sent to warm sessions (`codex-debater` / `resume --read-only`, `swarm`, Gemini). Oral debate halts automatically on `blocking` `factual` challenges or `needs_evidence` votes (`trigger_evidence_gate`), and pure value conflicts escalate directly to the user (`value_tradeoff_for_user`).
- **4-Layer Synthesis (`debate_ledger.py render`)**: Outputs (1) Consensus Actions & Guardrails, (2) Conditional Decision Tree & Kill-Switches, (3) Cognitive Bias & Blind-Spot Audit, and (4) Unreconciled Value Trade-offs for User.

---

## 5. Local Visual Demo & Testing Guide

The self-contained visual demo (`visual_demo.py` + `sample-app/`) is **packaged directly inside the installed plugin** (`skills/antigravity-codex-delegate/scripts/visual_demo.py`) and is also exposed at the repository root via `demo/visual_demo.py`, letting you test in **zero-token `--mock` mode** or **end-to-end `--live` mode** even after a one-line remote install without cloning the repo.

### 5.1 Run in `agy` CLI

#### macOS / Linux (`python3`)

```bash
# Run directly from the globally installed plugin (no repo clone required)
python3 ~/.gemini/config/plugins/antigravity-codex-delegate/skills/antigravity-codex-delegate/scripts/visual_demo.py --mock

# Or from a repository checkout:
# 1. Offline Mock mode: colored terminal dashboard for doctor, presets, parallel worktrees & review loop
python3 demo/visual_demo.py --mock

# 2. Live mode: invokes local Codex CLI end-to-end inside a disposable temporary repository
python3 demo/visual_demo.py --live
```

#### Windows PowerShell (`python` or `py -3`)

```powershell
# Run directly from the globally installed plugin (no repo clone required)
python "$HOME\.gemini\config\plugins\antigravity-codex-delegate\skills\antigravity-codex-delegate\scripts\visual_demo.py" --mock

# Or from a repository checkout:
# 1. Offline Mock mode
python demo\visual_demo.py --mock

# 2. Live mode
python demo\visual_demo.py --live
```

### 5.2 Live Telemetry & Visual Reports in Antigravity Desktop App

- **Built-in 0-Token Live MCP App Dashboard (`Codex Delegate`)**: Included via `mcp_config.json` + zero-dependency `plugin/mcp/dashboard_server.py`. Tracks live running, waiting, completed, interrupted, and errored tasks across **all 3 pools** (active/finished `codex_runner.py` runs + local Antigravity native subagents + `swarm` workers) with `Pool / Plugin` badges and local system timezone formatting. Open **Codex Delegate** directly from the Antigravity App side pane **`+` menu** or **left sidebar** (or ask the agent to run `open_dashboard`) — auto-refreshes every 5s using **0 LLM tokens**.
- **Static HTML & Markdown / Mermaid Artifacts (`visual_demo.py`)**: `visual_demo.py` also exports a self-contained **interactive HTML dashboard** and a **Markdown + Mermaid report** suitable for Antigravity Artifacts:

```bash
# macOS / Linux
python3 demo/visual_demo.py --mock \
  --html-report demo/reports/demo_report.html \
  --markdown-report demo/reports/demo_report.md
```

```powershell
# Windows PowerShell
python demo\visual_demo.py --mock `
  --html-report demo\reports\demo_report.html `
  --markdown-report demo\reports\demo_report.md
```

- **HTML Dashboard (`--html-report`)**: Self-contained responsive dashboard showing environment health, preset mappings, worktree isolation, token/cache-hit bars, and `P0`–`P3` review findings.
- **Markdown / Mermaid Artifact (`--markdown-report`)**: Generates a Mermaid `flowchart LR` timeline plus structured tables ready for Antigravity Artifact preview.
- **One-Click Starter Prompt Chip**: Once installed, Antigravity Desktop App exposes `suggestedPrompts` from `plugin.json` so you can trigger the local visual check and report with a single click.

---

## 6. CI/CD Workflows

Two GitHub Actions workflows are configured under `.github/workflows/`:

- **[`ci.yml`](.github/workflows/ci.yml)** (with `concurrency` cancellation):
  - **`test-fast`** (runs on every `push` to `main` and `pull_request` across `ubuntu-latest` Python `3.10` / `3.13` and `windows-latest` Python `3.13`):
    - `python -m unittest discover -s tests -v`
    - `python -m unittest discover -s demo/sample-app -v`
    - `python scripts/check_release.py`
    - `python demo/visual_demo.py --mock --no-color --html-report demo_report.html --markdown-report demo_report.md`
    - End-to-end installer dry-run, piped remote dry-run, and temp-workspace install / upgrade / uninstall verification (`scripts/install.sh` on Unix, `scripts/install.ps1` on Windows)
  - **`test-macos-offpeak`** (`macos-15` Python `3.13`, runs on daily off-peak `schedule` and manual `workflow_dispatch`) to keep PR checks fast without blocking on macOS runner queues
- **[`release.yml`](.github/workflows/release.yml)** (runs on pushing a `v*` tag):
  - Validates SemVer tag format, runs unit tests and `python scripts/check_release.py --tag "$TAG_NAME"` in a read-only `validate` job
  - Packages the clean `plugin/` directory into `dist/antigravity-codex-delegate-<tag>.zip` (preserving executable bits) alongside `dist/SHA256SUMS.txt`
  - Publishes the GitHub Release via `softprops/action-gh-release@v2` in a separate `publish` job

---

## 7. License

Released under the [Apache License 2.0](LICENSE) (`Apache-2.0`). For detailed runner flags and task templates inside the plugin bundle, see [plugin/README.md](plugin/README.md).
