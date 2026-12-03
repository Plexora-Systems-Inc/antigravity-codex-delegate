# Bugfix Task Packet

## Symptom & Reproduction
- **Observed Symptom**: `<Exact error message, failing test, or incorrect runtime behavior>`
- **Reproduction Steps / Command**:
  - `<exact command or minimal repro steps>`
- **Expected Behavior**: `<What should happen instead>`

## Suspected Root Cause
- **Suspected Location**: `<file:line or symbol>`
- **Hypothesis**: `<Why the bug occurs — e.g., off-by-one, stale state, race, unhandled null/timeout>`
- **Verification Instruction**: Confirm the root cause in code before editing; if evidence disproves the hypothesis, trace the real cause without broadening scope unnecessarily.

## Narrow Scope Boundaries
- **Workspace Root**: `<ABSOLUTE_WORKSPACE_PATH>`
- **Allowed Scope (Minimal Patch)**:
  - `<path/to/buggy_file>`
  - `<path/to/regression_test_file>`
- **Do NOT Touch**:
  - No opportunistic refactors, formatting sweeps, or unrelated modules.
  - Do **NOT** run `git commit` or `git push`.

## Regression Test Requirement
- **Write First / Fail-Then-Pass**: Add or update a targeted test that reproduces the exact bug and fails before the fix, then passes after the fix.
- **Verification Commands**:
  - `<targeted regression test command>`
  - `<adjacent test suite command to confirm no regressions>`
- **Acceptance Criteria**: Report the confirmed root cause, minimal diff files, exact test commands run, and any residual edge cases in `open_issues`.
