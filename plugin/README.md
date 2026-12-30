# antigravity-codex-delegate (v0.3.0)

**English** | [简体中文](README.zh-CN.md)

`antigravity-codex-delegate` is a **default-on 3-pool orchestrator plugin** for Antigravity (Gemini x Antigravity built-in Claude/GPT x local OpenAI Codex CLI). The Coordinator (led by Gemini, with automatic silent failover to built-in Opus / flagship 3P models when Gemini quota enters the red zone) dynamically dispatches subtasks based on task characteristics and live quota headroom—minimizing token cost and quota collisions while enforcing write isolation and 5-layer context sharing.

---

## 1. Architecture Overview

```text
User ──▶ Antigravity Coordinator (Gemini lead; auto-failover to built-in Claude Opus / flagship GPT in red zone)
           ├──▶ invoke_subagent("codex-worker")   ──▶ codex_runner.py execute / resume / fork (--worktree)
           ├──▶ invoke_subagent("codex-reviewer") ──▶ codex_runner.py review (strict read-only)
           ├──▶ native swarm (built-in 3P pool)   ──▶ Claude Sonnet/Opus (medium+ floor, never Low) & GPT
           └──▶ native Gemini subagents / workflow ──▶ research / browser / flash_lite / flash / pro
```

Core components:
- **Antigravity Coordinator**: Owns requirements alignment, architecture design, quota-aware routing, cross-module integration, and final verification; uses `quota_router.py` for 0-token quota probing and lossless failover.
- **`quota_router.py`**: Pure-stdlib 0-token router that parses `agy usage --json` and `agy models` (automatically excluding all `*-low` Claude models), emitting green/yellow/red subtask routing and silent Coordinator failover plans.
- **`codex-worker` / `codex-reviewer` & `codex_runner.py`**: Codex CLI dispatch layer for isolated Git worktree implementation and strict read-only (`-s read-only`) red-team reviews (automatically logging each run to local `events.jsonl`).
- **Built-in Claude/GPT via native `swarm`**: For semantic refactoring, second-opinion reviews, or Gemini quota offloading via `swarm(action="add")` / `swarm(action="model")` while sharing `.agents/state.md`.
- **Built-in 0-Token MCP App Live Dashboard (`Codex Delegate`)**: Packaged via `mcp_config.json` and pure-stdlib `mcp/dashboard_server.py`, accessible from the aux pane `+` menu and left sidebar. Refreshes and clears telemetry through `open_dashboard` at **0 LLM tokens** to display 3-pool quotas, assigned models, and token usage.

---

## 2. Dynamic Model Preset Routing & Token-Saving Tiers

The plugin uses **zero hardcoded model slugs**: `codex_runner.py` exposes `--preset fast | standard | deep` (default `standard`) and resolves active models dynamically at runtime from `~/.codex/models_cache.json` so new Codex models work automatically without plugin edits; Gemini subagents use Antigravity native tier aliases (`flash_lite` / `flash` / `pro` / `inherit`).

### Gemini Subagent Tiers (Antigravity `invoke_subagent`)
| Tier | Best For | Typical Use Cases |
| :--- | :--- | :--- |
| `flash_lite` | Ultra-lightweight, high-fan-out mechanical work | Boilerplate, schemas/docs, format extraction, mechanical batch fan-out |
| `flash` | Routine research and orchestration relay | `research` / `browser`, driving `codex-worker` and `codex-reviewer` |
| `pro` | Complex architecture and deep synthesis | Multi-module design, tricky root-cause diagnosis, security & concurrency decisions |
| `inherit` | Same model as Coordinator | Subtasks requiring identical context comprehension or policy alignment |

### Codex Dynamic Presets & Default Reasoning Effort (`--preset`)
| Preset | Dynamic Resolution Target | Default `--effort` | Best For |
| :--- | :--- | :--- | :--- |
| `fast` | Lightweight active model | `medium` | Light coding and unit tests (pure boilerplate/schemas/docs go to Gemini `flash_lite` / `flash`) |
| `standard` (default) | Go-to coding model | `high` | Feature implementation, refactoring, bug fixes, and standard read-only reviews |
| `deep` | Flagship complex coding model | `high` | Complex architecture, concurrency locks, security boundaries, or adversarial audits (add `--effort xhigh` for extreme cases) |

> [!NOTE]
> **Overrides & Rework Escalation**: Passing `--model`, `--effort`, or `--use-config-effort` explicitly overrides Preset defaults. On review rejection or test failure, the Coordinator re-evaluates complexity and escalates `--preset` or `--effort` during `resume`.

---

## 3. Flat Parallelism & Codex Internal Subagent Controls

- **Flat Parallelism (Recommended Default)**: The Coordinator fans out independent, non-overlapping subtasks across parallel `codex-worker --worktree` instances, each editing in its own isolated Git worktree before the Coordinator merges and verifies.
- **Nested Subagents Disabled by Default**: Codex internal multi-agent features (`features.multi_agent` / `features.multi_agent_v2`) are **disabled by default** to prevent double-nested token blowups ("Gemini multi-agent x Codex multi-agent"). Enable `--allow-codex-subagents` only for massive subsystems after **explicit user confirmation**.

---

## 4. 5-Layer Cross-Agent Context Sharing

To prevent redundant repo scanning and maximize Prefix Cache hit rates, the orchestrator follows a 5-layer context protocol:
1. **Lean Root `AGENTS.md` (<= 100 lines)**: Repository-wide invariants, directory map, and build/test entrypoints only.
2. **Single-Writer Handoff `.agents/state.md` (<= 60 lines)**: Maintained solely by the Coordinator with current milestones, modified files, and interface contracts.
3. **Scoped Task Packets**: Every packet specifies exact target file paths and verification commands—no open-ended repo crawling.
4. **Pinned Session Reuse (`resume` / `send_message`)**: Rework continues existing sessions via `resume` (Codex) or `send_message` (Gemini) to keep the Prefix Cache warm.
5. **Summary-Only Returns**: Subagents return compact structured conclusions (Schema JSON / bullet points) upstream while leaving verbose terminal logs and JSONL event streams in temporary files for on-demand inspection.

---

## 5. `codex_runner.py` Command Examples

Default global install script path:
```bash
RUNNER=~/.gemini/config/plugins/antigravity-codex-delegate/skills/antigravity-codex-delegate/scripts/codex_runner.py
```

### 5.1 `doctor`: Environment & Auth Check
```bash
python3 "$RUNNER" doctor --json
```

### 5.2 `list-models`: Inspect Cached Models & Preset Mapping
```bash
python3 "$RUNNER" list-models --json
```

### 5.3 `execute`: Structured Coding & Fixes (with `--worktree` Isolation)
Single-writer routine tasks using default `--preset standard`:
```bash
python3 "$RUNNER" execute \
  --workspace /abs/path/to/repo \
  --prompt-file /abs/path/to/implementation-task.md \
  --out /abs/path/to/codex_out.md \
  --preset standard --structured --json-result
```

Light coding / unit tests with `--preset fast`, adding `--worktree` for parallel writers (fails closed outside Git repositories):
```bash
python3 "$RUNNER" execute \
  --workspace /abs/path/to/repo \
  --worktree \
  --prompt-file /abs/path/to/unit-test-task.md \
  --out /abs/path/to/codex_out.md \
  --preset fast --structured --json-result
```

### 5.4 `review`: Scoped Strict Read-Only Review
> [!IMPORTANT]
> **Mandatory Scoped Review Constraint**: `codex-reviewer` / `codex_runner.py review` MUST scope every review with `--base <branch>`, `--uncommitted`, or explicit target file paths in `--prompt`. Unbounded full-repo scans are forbidden.

```bash
# Review uncommitted changes (add --adversarial for red-team mode, or use --preset deep)
python3 "$RUNNER" review \
  --workspace /abs/path/to/repo \
  --uncommitted --adversarial \
  --preset standard --structured --json-result

# Review against a base branch or specific file paths
python3 "$RUNNER" review \
  --workspace /abs/path/to/repo \
  --base main \
  --prompt "Review only concurrency and permission boundaries in src/auth/session.py and tests/test_session.py" \
  --preset standard --structured --json-result
```

### 5.5 `resume` & `fork`: Continue or Branch Existing Sessions
Reuses `<out>.session_id` alongside `--out` or accepts an explicit `--session <session_id>` (escalating `--preset` / `--effort` on rework when needed):
```bash
# Continue existing session to fix P0/P1 findings (escalate to --preset deep if needed)
python3 "$RUNNER" resume \
  --workspace /abs/path/to/repo \
  --prompt-file /abs/path/to/fix_instructions.md \
  --out /abs/path/to/codex_out.md \
  --preset standard --structured --json-result

# Losslessly fork an existing session to explore an alternative approach
python3 "$RUNNER" fork \
  --workspace /abs/path/to/repo \
  --session "<SESSION_ID>" \
  --prompt-file /abs/path/to/branch_task.md \
  --out /abs/path/to/fork_out.md \
  --preset fast --json-result
```

### 5.6 `cleanup-worktree`: Clean Up Merged Temporary Worktree
```bash
python3 "$RUNNER" cleanup-worktree /abs/path/to/worktree --delete-branch
```

---

## 6. Task Packet Templates (`resources/`)

All templates and schemas live under `skills/antigravity-codex-delegate/resources/`:
- `report.schema.json` / `review.schema.json` / `debate.schema.json`: JSON Schemas compliant with OpenAI Structured Outputs (Draft-07, `additionalProperties: false`, all fields in `required`).
- `debate-personas.md` / `debate-round1-blind.md` / `debate-cross-exam.md`: Domain persona packs (`investing`, `psychology-behavioral`, `engineering`, `general-strategy`), Round 1 blind-draft template, and Round 2–3 delta cross-examination template for `debate_ledger.py` & `codex-debater`.
- `implementation-task.md`: Feature implementation packet (goals & behavior, exact file list, boundaries & guardrails, no `git commit` or `push`, verification commands).
- `bugfix-task.md`: Bugfix packet (symptoms & repro, suspected root cause, minimal edit scope, regression test requirements).
- `design-critique-task.md`: Pre-implementation read-only architecture critique (race conditions, missed edge cases, wrong abstractions, security/permission flaws).
- `review-task.md`: Standard read-only code review (`P0`–`P3` severity rankings with exact `file:line` references and fixes).
- `adversarial-review-task.md`: Red-team adversarial read-only audit (actively attempts to break assumptions, concurrency locks, security boundaries, and silent failure paths).

---

## 7. Interoperating with `superpowers` & Native Antigravity Orchestration

`antigravity-codex-delegate` serves as a cross-model execution and independent review layer alongside existing workflows:
1. **With `superpowers`**: During `brainstorming`, `writing-plans`, or `/plan`, run `codex-reviewer` with `design-critique-task.md` to surface flaws early; during `executing-plans` / `subagent-driven-development`, route bounded tasks cleanly and enforce `verification-before-completion` before delivery.
2. **With `invoke_subagent`**: Prefer native `research` (`flash`) for codebase exploration, `browser` (`flash`) for UI checks, `flash_lite`/`flash` for boilerplate/schemas/docs, and `codex-worker` / `codex-reviewer` for bounded implementation or scoped read-only reviews.
3. **With `run_workflow`**: For high-fan-out or staged pipelines, compose `phase()`, `parallel()`, and `pipeline()` across isolated Gemini writers (`workspace: "share"` / `"branch"`) and Codex writers (`--worktree`), capped at 2 P0/P1 cross-model rework loops before final verification.
