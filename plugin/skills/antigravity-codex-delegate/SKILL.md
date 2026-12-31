---
name: antigravity-codex-delegate
description: >-
  Default-on 3-pool orchestrator pairing Antigravity (Gemini), Antigravity built-in Claude/GPT (via native swarm), and local OpenAI Codex CLI (codex-worker / codex-reviewer / codex-debater), with 0-token quota sensing, silent Coordinator failover, Claude medium+ floor, worktree isolation, 5-layer context sharing, scoped review loops, and a general-domain structured deliberation & debate engine.
---

# Hybrid 3-Pool Delegate (Gemini × Built-in Claude/GPT × Codex CLI)

> **Role Split**: Antigravity (initially Gemini; silently failing over to built-in Opus/flagship 3P if Gemini quota enters red zone) owns **requirements alignment, architecture, routing decisions, cross-module integration, and final synthesis**. Subagents — across **Antigravity Gemini (`research`, `browser`, `self`)**, **Antigravity built-in Claude/GPT (`swarm` workers)**, and **local Codex CLI (`codex-worker` / `codex-reviewer`)** — execute bounded subtasks with strict write isolation, dynamic model-tier budgets, and shared 5-layer context.

For routine single-file edits or simple Q&A, handle the request directly without spawning subagents or starting a swarm. Activate this 3-pool orchestration workflow when tasks span multiple modules, benefit from model specialization or parallelism, require adversarial cross-model review, or when Gemini quota drops into yellow/red territory.

---

## Runner, Quota Router & Built-in MCP App Dashboard (0 API Tokens)

Invoke `scripts/codex_runner.py` and `scripts/quota_router.py` from this skill directory (default global install path: `~/.gemini/config/plugins/antigravity-codex-delegate/skills/antigravity-codex-delegate/scripts/`). The visual diagnostic and demo script lives alongside them at `scripts/visual_demo.py` (using `resources/sample-app/`).

- **Antigravity App Live Dashboard (`Codex Delegate`)**: Packaged via `mcp_config.json` (`delegate_dashboard`). Open it directly from Antigravity App's side pane **`+` menu** or **left sidebar** (`Codex Delegate`), or via `open_dashboard`. All interactive refreshes use the app-only `refresh_dashboard` tool (`0 LLM tokens`) and read automatic local telemetry from `codex_runner.py` (`events.jsonl`) plus 0-token `quota_router.py` probes.

Quick environment, 3-pool quota, dynamic preset, and offline visual checks (0 API tokens):

```bash
SKILL_SCRIPTS=~/.gemini/config/plugins/antigravity-codex-delegate/skills/antigravity-codex-delegate/scripts
python3 "$SKILL_SCRIPTS/quota_router.py" status --json
python3 "$SKILL_SCRIPTS/codex_runner.py" doctor --json
python3 "$SKILL_SCRIPTS/codex_runner.py" list-models
python3 "$SKILL_SCRIPTS/visual_demo.py" --mock
```

---

## Phase 1: Requirements & Design Alignment (Orchestrator ↔ User)

1. **Clarify & Scope**: Discuss requirements, UX/API contracts, edge cases, and acceptance criteria with the user (combine naturally with `superpowers` `brainstorming` / `writing-plans` or `/plan` when already active — this skill supplies the 3-pool execution & review layer).
2. **Pre-Coding Design Critique (Optional, Complex Tasks Only)**: Before locking a high-risk or multi-module design, run a read-only critique via `codex-reviewer` ([design-critique-task.md](resources/design-critique-task.md)) and/or dispatch a second-opinion architecture reviewer on Antigravity built-in Claude (`swarm`) to catch race conditions, missing edge cases, or flawed abstractions early.
3. **Establish Baseline & Lock Plan**: Confirm the concise plan with the user. For new multi-agent projects, establish the directory skeleton, shared types/contracts, and baseline `HEAD` commit first so parallel isolated worktrees branch from a clean contract.

---

## Phase 2: Autonomous 3-Pool Routing & Native Swarm Authorization

Never hardcode model slugs or marketing codenames.
- **Pool 1 — Antigravity Gemini**: Native tiers (`flash_lite`, `flash`, `pro`, `inherit`) for exploration (`research`), browser testing (`browser`), and lightweight mechanical fan-out.
- **Pool 2 — Antigravity Built-in Claude / GPT (3P Pool)**: Discovered dynamically via `quota_router.py status --json` or `swarm(action="models", all=true)`.
  - **MANDATORY CLAUDE EFFORT FLOOR**: Built-in Claude models MUST start at **`medium`** effort minimum (`claude-sonnet-*-medium`/`high`, `claude-opus-*-medium`/`high`). **NEVER** select any `Low` / `*-low` Claude variant.
  - Default routine 3P work to **Sonnet (`medium`/`high`)** or mid-tier built-in GPT; reserve **Opus (`medium`/`high`)** for complex architecture reviews, deep semantic reasoning, or Coordinator failover.
- **Pool 3 — Local OpenAI Codex CLI**: `codex_runner.py` `--preset fast` (`medium`), `standard` (`high`), `deep` (`high`, optional `--effort xhigh`), resolved at runtime from `~/.codex/models_cache.json`.

### Explicit Native `swarm` Authorization & Rules

This skill **explicitly instructs you to call the `swarm` tool** when delegating subtasks to Antigravity built-in Claude/GPT models OR performing silent Coordinator quota failover:
- Call `swarm(action="models", all=true)` if you need the live Swarm model table in-session (never select `claude-*-low`).
- Spawn bounded 3P workers with `swarm(action="add", name="<role>", model="<resolved-model>", workspace="share"|"branch"|"inherit", brief="...")` — keep briefs scoped (target paths, `.agents/state.md` pointer, acceptance command, "report back to coordinator").
- Do NOT spawn `@monitor` for short/bounded tasks unless the swarm is long-running with multiple async stages.
- When an active `swarm` runs, write `<appData>/brain/<conversation-id>/.system_generated/swarm/plan.json` (goal, task labels, threads) so the native Swarm UI Overview renders clean task & model progress without a narrator.
- Do NOT spin up `swarm` for simple single-file edits that Gemini or one `codex-worker` can handle cleanly.

### Quota-Aware Routing & Silent Coordinator Failover

Run `quota_router.py status --json` (0 tokens) before multi-agent dispatch:

1. **Green (`5h > 25%` and `weekly > 20%`)**: Keep Gemini as Coordinator; route freely by task strength across Gemini (`research`/`browser`/`flash_lite`), Codex CLI (`execute --worktree` / `review -s read-only`), and Antigravity 3P Claude/GPT (`swarm` for second-opinion architecture critique or semantic refactoring).
2. **Yellow (`5h <= 25%` or `weekly <= 20%`)**: Keep Gemini as Coordinator for coordination/planning, and proactively shift heavy coding, refactoring, and multi-perspective reviews to built-in Claude/GPT (`swarm`, Sonnet `medium`/`high`) and local Codex CLI.
3. **Red (`5h <= 10%` or `weekly <= 10%`, or runtime Gemini quota exhaustion) while 3P Pool has headroom (`> 15%`)**:
   - **Silent Coordinator Failover**: Refresh `.agents/state.md` first, ensure a `swarm` board is active (or promote the current session to a `swarm`), and call `swarm(action="model", model="<resolved_3p.coordinator_failover>")` (e.g. `claude-opus-*-high` or `medium` — never `-low`) so the Coordinator retains its full conversation history and continues seamlessly.
   - Mention the quota switch concisely in the next status/final report to the user (e.g. remaining Gemini quota % and new Coordinator model).
4. **Both Gemini & 3P Low**: Offload execution and review to local OpenAI Codex CLI (`codex_runner.py`) or pause and inform the user.

### 3-Pool Routing Table

| Subtask Type | Primary Executor Pool | Tier / Preset & Effort | Isolation & Channel |
| :--- | :--- | :--- | :--- |
| Codebase lookup, web/UI checks | Gemini (`research` / `browser`) | `flash` / `inherit` | `invoke_subagent` (read-only / browser sandbox) |
| Boilerplate, schemas, mechanical edits | Gemini (`self` / `run_workflow`) | `flash_lite` / `flash` | `workspace: "share"` / `"branch"` if parallel |
| Architecture second-opinion, nuanced semantic refactor | Antigravity 3P Claude / GPT | `claude_standard` (`sonnet` `high`/`medium`, **never `Low`**) or `gpt_standard` | `swarm(action="add", ..., workspace="share"\|"branch")` |
| High-complexity design or Gemini red-zone Coordinator | Antigravity 3P Flagship | `claude_deep` (`opus` `high`/`medium`) or `gpt_deep` | `swarm(action="model", ...)` / `swarm(action="add", ...)` |
| Bounded worktree coding, bugfix, TDD | Local Codex CLI (`codex-worker`) | `--preset fast` (`medium`) or `standard` (`high`) | `codex_runner.py execute --worktree` |
| Scoped red-team adversarial code review | Local Codex CLI (`codex-reviewer`) | `--preset standard` / `deep` (`high`) | `codex_runner.py review -s read-only` |

### Flat Parallelism vs. Nested Codex Subagents

- **Parallel sibling workers (Default ON)**: Dispatch parallel `codex-worker --worktree` and/or `swarm` (`workspace: "share"` / `"branch"`) workers for independent subtasks. **NEVER** allow two writers to edit the same working tree concurrently.
- **Codex internal subagents (Default OFF)**: `codex_runner.py` sets `-c features.multi_agent=false -c features.multi_agent_v2=false` by default; pass `--allow-codex-subagents` only with explicit user approval.

---

## 5-Layer Cross-Agent Context Sharing (Shared Across All 3 Pools)

Gemini, Antigravity 3P Claude/GPT, and OpenAI Codex CLI do not share cross-provider KV caches. Keep shared context tiny and sticky across **all three pools**:

1. **Static Repo Map (`AGENTS.md`)**: Concise root `AGENTS.md` (<= 100 lines: layout, entrypoints, conventions, build/test commands).
2. **Hot Handoff State (`.agents/state.md`)**: Single-writer state file (<= 60 lines: architecture decisions, active contracts, changed paths, known pitfalls). **Coordinator is the single writer** — and keeps owning `.agents/state.md` across a Coordinator model failover so workers across all pools stay synchronized.
3. **Scoped Task Packets**: Exact file paths, interface contracts, scope boundaries, and exact verification commands (never paste long transcripts).
4. **Warm Session Reuse**: Codex via pinned `resume` (`<out>.session_id`), Gemini subagents via `send_message`, and Swarm workers via `waiting` board mentions (costing zero tokens while idle).
5. **Summary-Only Returns**: Full Codex JSONL streams stay in staged temp files; Swarm workers post concise diffs/test summaries on the board; only structured conclusions return upstream.

---

## Phase 3: Scoped Cross-Model Review & Escalation Loop

1. **When to Skip Cross-Review**: Small, low-risk, single-file edits where unit tests / linters pass cleanly.
2. **Scoped Review Mandate**: Narrow `codex-reviewer` via `--base <branch>`, `--uncommitted`, or explicit target files/lines in `--prompt`.
3. **Cross-Model Routing**:
   - **Codex-authored code → Gemini or 3P Claude/GPT reviews**: Check architecture conformance, cross-module contracts, and integration tests.
   - **Gemini / 3P Claude-authored code → `codex-reviewer` audits**: Run `review --adversarial --structured` ([adversarial-review-task.md](resources/adversarial-review-task.md)) for `P0`–`P3` findings.
4. **Convergence Gate & Escalation Ladder**:
   - Require `ok: true`, valid schema output, and non-`blocked` verdict.
   - Only **`P0`** and **`P1`** trigger mandatory rework back to the **original author** (Codex via `resume`; Swarm worker via `@name` mention; Gemini subagent via `send_message`).
   - Re-evaluate tier & effort on rework (`fast` → `standard` → `deep`, `medium` → `high` → `xhigh`; Claude minimum remains `medium`).
   - **Hard cap of 2 rework rounds** before Coordinator arbitration or user escalation.

---

## Phase 4: Merge, Final Verification & Human-Readable Delivery

1. Integrate verified changes from any isolated Codex `--worktree` checkouts (`cleanup-worktree`), Swarm `share`/`branch` workspaces, or Gemini `share`/`branch` workspaces, and kill/clean finished temporary workers cleanly.
2. Run repository-wide build, lint, and test verification on the merged state.
3. Deliver a concise synthesis to the user covering:
   - **What was built** (functional outcome + clickable `file://` links to key files)
   - **3-Pool Delegation & Quota Summary** (which pools/models handled which subtasks, any silent Coordinator failover triggered, and exact tiers/presets used)
   - **Review & Verification** (P0–P3 findings resolved + observed test/command results)

---

## Council / Debate Mode (General-Domain Structured Deliberation)

Beyond code review, use this **read-only 3-pool deliberation engine** for high-stakes general decisions: **investing/trading**, **psychology & behavioral analysis**, **engineering architecture**, and **general strategy**.

### Artifacts & Scripts (0 API Tokens for Ledger State)
- Schema: [debate.schema.json](resources/debate.schema.json) (strict closed JSON schema enforcing `domain`, `round`, `persona`, `stance`, `confidence`, `uncertainty_drivers`, `key_assumptions`, `evidence_refs`, `challenges`, `concessions`, `conditional_plan`, `convergence_vote`, `summary`)
- Domain Persona Packs & Round 0 checklist: [debate-personas.md](resources/debate-personas.md)
- Packet Templates: [debate-round1-blind.md](resources/debate-round1-blind.md) and [debate-cross-exam.md](resources/debate-cross-exam.md)
- Ledger CLI: `scripts/debate_ledger.py` (`init`, `add-fact`, `record`, `status`, `delta`, `render`)
- Codex Read-Only Debater: `codex-debater` agent / `codex_runner.py deliberate` (Round 1) + `resume --read-only --round N --persona NAME` (Rounds 2–3)

### 4-Step Protocol
1. **Round 0 — Chair Utility & Shared Fact Pack**: Gemini clarifies user utility, horizon, risk budget, and hard constraints; verifies current/external facts and logs them via `debate_ledger.py add-fact --id F1 ...` so offline pools (Codex) never debate stale assumptions.
2. **Round 1 — Blind Independent Drafts**: Dispatch 3 orthogonal personas from `debate-personas.md` across Gemini, built-in Claude/GPT (`swarm`), and Codex (`codex-debater`). **Never share peer drafts** until every Round 1 turn is recorded with `debate_ledger.py record`.
3. **Round 2–3 — Delta Cross-Examination & Evidence Gate**: Run `debate_ledger.py status --json`:
   - `trigger_evidence_gate`: halt oral debate whenever a `blocking` `factual` challenge or `needs_evidence` vote appears; verify missing facts and run `add-fact` before resuming.
   - `escalate_value_tradeoff`: stop debating facts when competing user values drive the split — present the explicit trade-off directly to the user.
   - `continue_rebuttal_round`: generate only the delta with `debate_ledger.py delta` and send to warm sessions (`resume --read-only` / `waiting` Swarm / `send_message`). Require explicit `concessions[]` and falsifiable `challenges[]` (`challenge_type` + `falsification_signal`).
   - `converged_ready_for_synthesis` or `max_rounds_reached_arbitrate`: proceed to synthesis.
4. **4-Layer Convergence Synthesis**: Run `debate_ledger.py render --ledger <path>` to scaffold: (1) Consensus Actions & Guardrails, (2) Conditional Decision Tree & Kill-Switches, (3) Cognitive Bias & Blind-Spot Audit, and (4) Unreconciled Value Trade-offs for User.
