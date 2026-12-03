# Implementation Task Packet

## Goal & Behavior
- **Objective**: `<One-sentence summary of the feature or module to implement>`
- **Expected Inputs / Outputs**: `<Exact API signatures, CLI flags, schemas, or UI behaviors>`
- **Integration Points**: `<Files, interfaces, or callers this implementation must connect to>`

## Edge Cases & Guardrails
- **Boundary & Error Handling**: `<Empty inputs, timeouts, invalid states, retries, resource cleanup>`
- **Invariants & Conventions**: `<Existing repo helpers to reuse, naming/typing rules, backward compatibility>`
- **Do Not Guess**: If a required contract or external dependency is missing or ambiguous, stop and report `status: "blocked"` with the exact gap in `open_issues`.

## Workspace Root & Scope Boundaries
- **Workspace Root**: `<ABSOLUTE_WORKSPACE_PATH>`
- **Allowed Scope (Touch Only)**:
  - `<path/to/target_file_or_dir>`
  - `<path/to/test_file>`
- **Do NOT Touch**:
  - Unrelated modules, shared configs, or lockfiles outside the allowed scope.
  - Existing comments/docstrings unrelated to this change.
- **Git Policy**: Do **NOT** run `git commit`, `git push`, `git reset --hard`, or modify git history/remotes. Leave changes cleanly in the working tree (or assigned worktree).

## Self-Test & Acceptance Criteria
- **Required Commands**:
  - `<exact unit/integration test command>`
  - `<optional lint/typecheck command>`
- **Acceptance Criteria**:
  - All listed behaviors work end-to-end and edge cases are covered by automated tests.
  - All verification commands pass after the final edit with zero skipped assertions.
  - Report changed files, exact commands run, test results, and any remaining `open_issues` in the structured output.
