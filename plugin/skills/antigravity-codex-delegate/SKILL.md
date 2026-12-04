---
name: antigravity-codex-delegate
description: >-
  Orchestrates complex engineering tasks with Antigravity (Gemini) as lead architect and coordinator, delegating bounded subtasks across OpenAI Codex CLI (codex-worker / codex-reviewer) and tiered Gemini subagents (flash_lite, flash, pro, research, browser), enforcing write isolation, dynamic preset model tiering, 5-layer context sharing, and adaptive cross-model review loops.
---

# Hybrid Gemini × Codex Delegate

> **Role Split**: Antigravity (Gemini) owns **requirements alignment, architecture, routing decisions, cross-module integration, and final synthesis**. Subagents — both **Codex (`codex-worker` / `codex-reviewer`)** and **Gemini (`research`, `browser`, `self` via `invoke_subagent` or `run_workflow`)** — execute bounded subtasks with strict write isolation, dynamic model-tier budgets, and minimal redundant context reads.

For routine single-file edits or simple Q&A, handle the request directly without spawning subagents. Activate this orchestration workflow when tasks span multiple modules, require parallel execution, or benefit from an independent second opinion / adversarial review.

---

## Runner Path & Pre-flight

Invoke `scripts/codex_runner.py` from this skill directory (default global install path: `~/.gemini/config/plugins/antigravity-codex-delegate/skills/antigravity-codex-delegate/scripts/codex_runner.py`). The self-contained visual diagnostic and demo script lives alongside it at `scripts/visual_demo.py` (using `resources/sample-app/`). When delegating to `codex-worker` or `codex-reviewer`, pass the resolved runner path in the prompt if running from a non-default location.

Quick environment, dynamic preset, and offline visual checks (0 API tokens):

```bash
SKILL_SCRIPTS=~/.gemini/config/plugins/antigravity-codex-delegate/skills/antigravity-codex-delegate/scripts
RUNNER="$SKILL_SCRIPTS/codex_runner.py"
python3 "$RUNNER" doctor --json
python3 "$RUNNER" list-models
python3 "$SKILL_SCRIPTS/visual_demo.py" --mock
```

---

## Phase 1: Requirements & Design Alignment (Orchestrator ↔ User)

1. **Clarify & Scope**: Discuss requirements, UX/API contracts, edge cases, and acceptance criteria with the user (combine naturally with `superpowers` `brainstorming` / `writing-plans` or `/plan` when already active — this skill does not override `superpowers`, it supplies the cross-model execution & review layer).
2. **Pre-Coding Design Critique (Optional, Complex Tasks Only)**: Before locking a high-risk or multi-module design, run a read-only critique via `codex-reviewer` using [design-critique-task.md](resources/design-critique-task.md) to catch race conditions, missing edge cases, or flawed abstractions early.
3. **Establish Baseline & Lock Plan**: Confirm the concise plan with the user. For new multi-agent projects, establish the directory skeleton, shared types/contracts, and baseline `HEAD` commit first so parallel isolated worktrees branch from a clean contract.

---

## Phase 2: Autonomous Routing & Dynamic Model-Tiering

Never hardcode specific Codex model slugs or Gemini marketing codenames.
- **Gemini side**: Use Antigravity's platform tier aliases (`flash_lite`, `flash`, `pro`, `inherit`), which automatically track the latest generation models.
- **Codex side**: Use `codex_runner.py`'s dynamic `--preset` tiers (`fast`, `standard`, `deep`), resolved at runtime from `~/.codex/models_cache.json` (filtering out hidden and retiring models) unless an explicit `--model` is needed.

| Subtask Type | Recommended Executor | Tier / Preset & Effort | Why |
| :--- | :--- | :--- | :--- |
| Pure mechanical edits, schemas, templates, docs, config fan-out | Gemini `self` (`invoke_subagent` / `run_workflow`) | Gemini `flash_lite` / `flash` | Fast, avoids Codex CLI startup overhead |
| Codebase exploration, multi-file lookup, dependency tracing | Gemini `research` subagent | `flash` (or `inherit` for deep trace) | Built-in read-only repo tools + long context |
| UI rendering, live app verification, screenshots | Gemini `browser` subagent | `flash` (default) | Built-in webview interaction |
| Light coding / simple unit tests assigned to Codex | `codex-worker` (`execute`) | `--preset fast` (auto lightweight model, default `medium` effort) | `medium` reasoning protects correctness without over-spending |
| Mainstream module implementation, refactoring, bugfix, standard review | `codex-worker` / `codex-reviewer` | `--preset standard` (auto go-to coding model, default `high` effort) | Reliable engineering quality on first pass |
| Complex architecture, concurrency/locking, security audits, or rework escalation | Gemini `pro`/`inherit` or `codex-worker`/`codex-reviewer` | `--preset deep` (auto flagship model, default `high` effort; `--effort xhigh` for extreme cases) | Deep reasoning reserved for hard problems |

### Flat Parallelism vs. Nested Codex Subagents

- **Parallel sibling workers (Default ON)**: Gemini Orchestrator may launch multiple `codex-worker --worktree` instances (and parallel Gemini subagents) concurrently for independent, non-overlapping subtasks.
- **Codex internal subagents (Default OFF)**: `codex_runner.py` explicitly sets `-c features.multi_agent=false -c features.multi_agent_v2=false` by default to prevent uncontrolled nested subagent spawning and token burn.
- **When to escalate**: Only if a single subsystem is extraordinarily large/complex and clearly benefits from Codex managing internal subagents, **ask the user first**; once approved, pass `--allow-codex-subagents` (which enables `features.multi_agent_v2=true`).

### Strict Write Isolation & Runner Reference

- **NEVER** allow two writers to modify the same working directory concurrently.
- Parallel Gemini writers MUST use `workspace: "share"` or `workspace: "branch"`.
- Parallel Codex writers MUST pass `--worktree` (creating a runner-managed linked Git worktree and returning `effective_workspace`, `worktree_path`, `worktree_branch`, and `base_commit`) or run inside separate isolated worktree directories (`--workspace <worktree_path>`).

```bash
RUNNER=~/.gemini/config/plugins/antigravity-codex-delegate/skills/antigravity-codex-delegate/scripts/codex_runner.py

# 1. Implement / Refactor / Fix (workspace-write sandbox; add --worktree for parallel writes)
python3 "$RUNNER" execute \
  --workspace /abs/path/to/workspace \
  --prompt-file /abs/path/to/task_packet.md \
  --out /abs/path/to/codex_out.md \
  --preset standard --structured --json-result

# 2. Scoped Read-Only Review or Red-Team Adversarial Audit (strict -s read-only)
python3 "$RUNNER" review \
  --workspace /abs/path/to/workspace \
  --uncommitted --adversarial \
  --preset standard --structured --json-result

# 3. Follow-up Fix / Escalated Rework in Pinned Codex Session
python3 "$RUNNER" resume \
  --workspace /abs/path/to/workspace \
  --prompt-file /abs/path/to/fix_instructions.md \
  --out /abs/path/to/codex_out.md \
  --preset deep --effort high --structured --json-result

# 4. Safe Worktree Cleanup After Merging
python3 "$RUNNER" cleanup-worktree /abs/path/to/worktree --delete-branch
```

---

## 5-Layer Cross-Agent Context Sharing (Minimize Re-reading & Token Waste)

Gemini and Codex do not share KV caches across providers, so keep shared context compact and reuse per-agent sessions to maximize each provider's prefix cache:

1. **Static Repo Map (`AGENTS.md`)**: Keep a concise root `AGENTS.md` (<= 100 lines: directory layout, entrypoints, conventions, build/test commands) read naturally by both Gemini and Codex.
2. **Hot Handoff State (`.agents/state.md`)**: For multi-module projects, maintain a short `.agents/state.md` (<= 60 lines: active architecture decisions, interface paths, completed modules, known pitfalls; optionally listed in `.git/info/exclude`). **Orchestrator is the single writer**; workers read it once at start instead of re-exploring.
3. **Scoped Task Packets**: Never paste long chat transcripts into Codex prompts. Provide exact target file paths, interface files, scope boundaries, and exact verification commands.
4. **Session Reuse (Warm Prefix Cache)**: For follow-ups or rework on the same module, reuse the existing Codex thread via pinned `resume` (bound to `<out>.session.json`) and reuse existing Gemini subagents via `send_message`.
5. **Summary-Only Returns**: Keep full JSONL streams and verbose logs in staged temp files; pass only structured JSON reports and capped diff previews back to the orchestrator.

---

## Phase 3: Scoped Cross-Model Review & Escalation Loop

1. **When to Skip Cross-Review**: Small, low-risk, single-file edits where unit tests / linters already pass cleanly.
2. **Scoped Review Mandate (Token Discipline)**: Always narrow `codex-reviewer` scope using `--base <branch>`, `--uncommitted`, or an explicit list of target file paths (and line ranges) in `--prompt`. Never run blind whole-repo scans unless explicitly requested.
3. **Cross-Model Routing**:
   - **Codex-authored code → Gemini reviews**: Check architecture conformance, cross-module contracts, and integration tests.
   - **Gemini-authored code → `codex-reviewer` audits**: Run `review --adversarial --structured` (using [adversarial-review-task.md](resources/adversarial-review-task.md)) to surface P0–P3 findings.
4. **Convergence Gate & Escalation Ladder**:
   - Require `ok: true`, valid schema output, and a non-`blocked` verdict before applying the severity gate (if a review returns `blocked` or invalid schema output, retry once or escalate to the user).
   - Only **`P0`** and **`P1`** findings trigger mandatory rework. `P2`/`P3` items are logged for user awareness unless trivial to fix.
   - Route rework back to the **original author** (Codex via pinned `resume`; Gemini subagent via `send_message` or next turn in `run_workflow`).
   - **Re-evaluate Model & Effort on Rework**: Before dispatching rework after a P0/P1 rejection or repeated test failure, re-assess root cause and upgrade `--preset` / `--effort` as needed (e.g., `fast` → `standard`, or `standard` → `deep`, or `high` → `xhigh`).
   - **Hard cap of 2 rework rounds**. If disagreement persists after 2 rounds, break ties using the approved design spec, automated test results, and escalate remaining tradeoffs to the user.

---

## Phase 4: Merge, Final Verification & Human-Readable Delivery

1. Integrate verified changes from any isolated Gemini `share`/`branch` workspaces or Codex `--worktree` checkouts, then clean up temporary worktrees with `cleanup-worktree`.
2. Run final repository-wide build, lint, and test verification on the merged state.
3. Deliver a concise synthesis to the user covering:
   - **What was built** (functional outcome + clickable `file://` links to key files)
   - **Who handled what** (Gemini orchestrator / subagents vs. Codex worker/reviewer + preset/model/effort tiers used)
   - **What cross-review caught & resolved** (key P0/P1 fixes or remaining P2/P3 notes)
   - **Verification status** (exact commands run and observed results)
