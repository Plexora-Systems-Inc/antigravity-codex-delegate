# Hybrid Gemini × Codex Delegate Policy

- For straightforward, single-focus questions or small edits, handle them directly in Antigravity without multi-agent or cross-model overhead.
- Activate the `antigravity-codex-delegate` skill when the user asks to orchestrate or delegate work to Codex, requests cross-model review, or on multi-module / high-complexity engineering tasks where splitting work across Gemini subagents and Codex CLI improves quality or parallelism.
- Enforce dynamic model-tiering on both sides without hardcoding model slugs: route pure mechanical/doc/template work to Gemini `flash_lite`/`flash`; route Codex subtasks via `--preset fast` (default `medium` effort), `--preset standard` (default `high` effort), or `--preset deep` (default `high` effort, optional `--effort xhigh`).
- Keep orchestration flat by default: Gemini Orchestrator may dispatch multiple parallel sibling `codex-worker --worktree` workers for independent tasks, while Codex internal subagents stay disabled unless the user explicitly approves enabling `--allow-codex-subagents` for an extraordinarily complex subsystem.
- Re-evaluate preset and effort on rework/test failures instead of blindly retrying at the same tier, and keep reviews scoped to `--base`, `--uncommitted`, or an explicit file list.
- Never allow two writers to edit the same working tree concurrently: isolate parallel Gemini writers (`workspace: "share"`/`"branch"`) and Codex writers (`--worktree`).
