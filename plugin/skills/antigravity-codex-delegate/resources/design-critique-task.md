# Design Critique Task Packet (Read-Only)

## Mode & Guardrails
- **Strict Read-Only Audit**: Do **NOT** edit, create, or delete any files, and do **NOT** run mutating commands or git writes.
- **Workspace Root**: `<ABSOLUTE_WORKSPACE_PATH>`
- **Target Design / Plan / Diff**: `<path/to/design_doc_or_files_to_inspect>`

## Audit Focus Areas
Inspect the proposed architecture and relevant codebase modules to hunt for:
1. **Hidden Race Conditions & Lifecycle Bugs**: Shared mutable state, non-atomic read-modify-write, missing locks/timeouts, orphan processes, or partial-failure cleanup gaps.
2. **Missing Edge Cases**: Empty/oversized inputs, encoding/path issues, network/subprocess failures, idempotency, and retry/backoff hazards.
3. **Wrong Abstractions & Coupling**: Leaky interfaces, duplicated logic, circular dependencies, premature generalization, or mismatches with existing repo conventions.
4. **Security & Permission Gaps**: Command injection, path traversal, privilege escalation, secret leakage in logs/args, or unsafe defaults.

## Output Requirements
- Group findings by severity (`P0` critical blocker, `P1` major design flaw, `P2` edge case/coupling issue, `P3` minor improvement).
- Cite exact `file:line` references from files actually inspected (`line: 0` if architectural/file-level).
- Provide concrete, minimal recommendations for each finding and list any unverified assumptions in `verification_gaps`.
