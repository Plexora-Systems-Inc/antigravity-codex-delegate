<p align="center">
  <img src="plugin/assets/logo.svg" width="96" height="96" alt="antigravity-codex-delegate logo" />
</p>

# antigravity-codex-delegate

<p align="center">
  <strong>English</strong> | <a href="README.zh-CN.md">简体中文</a>
</p>

**Hybrid Gemini × OpenAI Codex CLI Orchestration Plugin for Google Antigravity (v0.1.0)**

`antigravity-codex-delegate` puts **Antigravity (Gemini)** in the role of Lead Architect and Orchestrator, dynamically delegating bounded implementation, refactoring, bugfix, and read-only review subtasks to the local **OpenAI Codex CLI** (`codex-worker` / `codex-reviewer`) alongside native **Antigravity subagents** (`flash_lite` / `flash` / `pro` / `research` / `browser`). Through dynamic preset routing, Git worktree write isolation, 5-layer context sharing, and scoped cross-model review loops, it maintains high engineering rigor while minimizing unnecessary frontier-model token usage.

---

## 1. Architecture Overview

```text
User ──▶ Antigravity Gemini (Lead Orchestrator: requirements / architecture / routing / integration)
           ├──▶ invoke_subagent("codex-worker")    ──▶ codex_runner.py execute / resume / fork (--worktree)
           ├──▶ invoke_subagent("codex-reviewer")  ──▶ codex_runner.py review (-s read-only, P0-P3)
           └──▶ Antigravity native subagents / run_workflow (research / browser / flash_lite / flash / pro)
```

Core responsibilities:
- **Gemini (Lead Orchestrator)**: Owns requirement alignment, technical design, task decomposition, parallel scheduling, cross-module integration, and final acceptance.
- **`codex-worker` (Bounded Write Agent)**: Executes well-scoped implementation, refactoring, and bugfix tasks inside a `workspace-write` sandbox or an isolated Git worktree (`--worktree`), returning structured JSON execution reports.
- **`codex-reviewer` (Strict Read-Only Review Agent)**: Runs design critiques, code reviews, and adversarial red-team audits (`--adversarial`) with `-s read-only`, scoped strictly to changed files/diffs and returning severity-ranked `P0`–`P3` findings.
- **`codex_runner.py`**: Zero-dependency Python standard-library runner exposing `doctor`, `list-models`, `execute`, `review`, `resume`, `fork`, and `cleanup-worktree`.

---

## 2. Cross-Platform Installation (Linux / macOS / Windows)

Prerequisites:
1. **Python 3.10+** (standard library only; no third-party `pip` packages required)
2. **Git** (required when using `--worktree` isolation)
3. **OpenAI Codex CLI** (if not installed yet, run `npm install -g @openai/codex` and sign in)

Choose any of the three installation methods below:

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

## 3. Core Mechanisms & Orchestration Policy

### 3.1 Dynamic Preset Model Routing (Zero Hardcoded Model Slugs)

`codex_runner.py` never hardcodes concrete Codex model slugs in source code. Instead, it reads `~/.codex/models_cache.json` at runtime (filtering out hidden or deprecated models) and resolves `--preset` to the best currently available model:

| Preset | Resolution Target | Default `--effort` | Typical Use Cases |
| :--- | :--- | :--- | :--- |
| `fast` | Lightweight active model | `medium` | Light edits, small refactors, and unit tests (pure boilerplate/schemas/docs go directly to Gemini `flash_lite`/`flash`) |
| `standard` (default) | Primary coding model | `high` | Everyday module development, bugfixes, and standard read-only code reviews |
| `deep` | Flagship complex-coding model | `high` (`--effort xhigh` for extreme cases) | Complex architecture, concurrency/security boundaries, adversarial audits, and escalated rework |

> If a review rejects changes or tests fail repeatedly, the orchestrator re-evaluates the root cause and dynamically escalates `--preset` or `--effort` before calling `resume`, rather than retrying blindly at the same tier.

### 3.2 Flat Parallelism vs. `--allow-codex-subagents`

- **Flat parallelism enabled by default**: The Gemini orchestrator can launch multiple sibling `codex-worker --worktree` instances in parallel for independent modules. Each writer works in its own isolated Git worktree; two writers never edit the same working tree concurrently.
- **Codex internal nested subagents disabled by default**: `codex_runner.py` injects `-c features.multi_agent=false -c features.multi_agent_v2=false` by default to prevent multiplicative "Gemini multi-agent × Codex multi-agent" token blowups. Only for extraordinarily complex subsystems—and **with explicit user approval**—may `--allow-codex-subagents` be passed to enable `features.multi_agent_v2=true`.

### 3.3 Scoped Read-Only Review & 2-Round Convergence Gate

- `codex-reviewer` must scope every review via `--base <branch>`, `--uncommitted`, or explicit file paths (and line ranges) in `--prompt`—never unbounded whole-repo scans.
- Findings are severity-ranked `P0`–`P3` with an `approve` / `request_changes` / `blocked` verdict:
  - Only **`P0` / `P1`** findings trigger mandatory rework (fixed via the original writer's `resume` session);
  - At most **2 cross-model rework rounds** are allowed before the orchestrator resolves against the design contract/tests or escalates to the user.

### 3.4 5-Layer Cross-Agent Context Sharing

1. **Lean Root `AGENTS.md` (≤ 100 lines)**: Repository layout, conventions, and build/test commands only.
2. **Single-Writer Hot Handoff `.agents/state.md` (≤ 60 lines)**: Maintained solely by the orchestrator with current milestones, interface contracts, and modified files.
3. **Scoped Task Packets**: Explicit target file lists and verification commands so subagents do not wander the entire repository.
4. **Sticky Session Reuse (Warm Prefix Cache)**: Codex side continues via `resume`; Gemini side continues via `send_message`.
5. **Summary-Only Returns**: Full JSONL event streams and verbose logs remain in temp files; only structured JSON + concise summaries return to the orchestrator.

---

## 4. Local Visual Demo & Testing Guide

The self-contained visual demo (`visual_demo.py` + `sample-app/`) is **packaged directly inside the installed plugin** (`skills/antigravity-codex-delegate/scripts/visual_demo.py`) and is also exposed at the repository root via `demo/visual_demo.py`, letting you test in **zero-token `--mock` mode** or **end-to-end `--live` mode** even after a one-line remote install without cloning the repo.

### 4.1 Run in `agy` CLI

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

### 4.2 Inspect Visual Reports in Antigravity Desktop App

`visual_demo.py` exports both a self-contained **interactive HTML dashboard** and a **Markdown + Mermaid report** suitable for Antigravity Artifacts:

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

## 5. CI/CD Workflows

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

## 6. License

Released under the [Apache License 2.0](LICENSE) (`Apache-2.0`). For detailed runner flags and task templates inside the plugin bundle, see [plugin/README.md](plugin/README.md).
