# Code Review Task Packet (Read-Only)

## Mode & Guardrails
- **Strict Read-Only Review**: Do **NOT** modify files, apply patches, or run `git commit` / `git push`.
- **Workspace Root**: `<ABSOLUTE_WORKSPACE_PATH>`
- **Review Target**: `<diff / branch / commit range / file list>`
- **Context / Intent**: `<Brief summary of what the change is supposed to achieve>`

## Review Checklist
1. **Correctness & Logic**: Off-by-one errors, state transitions, null/error handling, boundary conditions.
2. **Security & Safety**: Input validation, injection/traversal risks, credential exposure, unsafe subprocess/shell usage.
3. **Contracts & Maintainability**: API/schema compatibility, resource cleanup, duplicated logic, missing docstrings/comments on non-obvious invariants.
4. **Tests & Verification**: Missing test cases for new branches, flaky timing assumptions, or relaxed/mocked assertions hiding real failures.

## Output Format (Grouped P0–P3)
Return structured findings ordered from highest to lowest severity:
- **P0 (Critical)**: Data loss, security vulnerability, crash, or hard correctness blocker.
- **P1 (Major)**: Functional bug, regression, race condition, or broken contract.
- **P2 (Moderate)**: Edge case gap, maintainability issue, or suboptimal error handling.
- **P3 (Minor)**: Clarity, naming, or non-blocking polish.

Every finding MUST include exact `file:line` (`file` + integer `line`), a concise statement of the observed defect, and a concrete recommendation. Note any untested paths or unrun checks in `verification_gaps`.
