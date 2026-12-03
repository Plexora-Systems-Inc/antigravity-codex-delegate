# Adversarial Red-Team Review Task Packet (Read-Only)

## Mode & Guardrails
- **Strict Read-Only Red-Team Audit**: Do **NOT** edit files, write patches, or mutate repository state.
- **Workspace Root**: `<ABSOLUTE_WORKSPACE_PATH>`
- **Target Scope**: `<files, diff, or subsystem under scrutiny>`

## Adversarial Attack Vectors
Actively try to **break** the implementation rather than confirming happy paths:
1. **Broken Assumptions**: What happens on malformed, empty, adversarial, concurrent, duplicate, or out-of-order inputs? Which implicit preconditions can callers violate?
2. **Concurrency & Locking Failures**: TOCTOU races, lock ordering/deadlocks, stale caches, shared temp/worktree collisions, partial writes on crash or `SIGTERM`.
3. **Security & Trust Boundaries**: Path traversal (`../`, symlinks), shell/argument injection, untrusted prompt/data escaping, credential or PII leakage into stdout/logs/artifacts.
4. **Silent Failure Modes**: Swallowed exceptions, unchecked subprocess exit codes, truncated outputs, timeout hangs, fallback paths that mask errors and report false success.

## Output Requirements
- Report only concrete, reproducible or code-evidenced failure scenarios with exact `file:line` citations.
- Classify severity strictly (`P0` exploitable/data-corrupting/silent corruption, `P1` realistic failure under load or edge inputs, `P2` defensive hardening gap, `P3` minor).
- For every finding, explain *how it breaks* and give the minimal hardening fix. Record any attack surface you could not test or verify in `verification_gaps`.
