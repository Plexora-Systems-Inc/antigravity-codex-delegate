# Round 1 — Blind Independent Draft Packet

Fill in all bracketed fields. Do **not** include peer drafts or hints about other agents' stances.

```markdown
## Deliberation Task (Round 1 — Blind Draft)

- **Debate ID**: <debate_id>
- **Domain**: <investing | psychology-behavioral | engineering | general-strategy | other>
- **Assigned Persona**: <persona_id> — <1-line mandate>
- **Decision Question**: <exact decision to resolve>
- **User Utility & Hard Constraints**:
  - Objective: <what counts as success>
  - Horizon: <timeframe>
  - Reversibility / Risk Budget: <what downside is acceptable / unacceptable>
  - Non-negotiables: <values or constraints>

### Shared Fact Pack (Verified in Round 0)
- `F1`: <fact + source/date>
- `F2`: <fact + source/date>
(If a fact you need is missing, state it as an uncertainty driver and vote `needs_evidence` — do NOT fabricate fresh numbers.)

### Instructions
1. Work strictly independently using your assigned persona.
2. Separate `verified_fact`, `estimate`, `hypothesis`, and `value_judgment` in `key_assumptions`.
3. Assign every assumption a short unique ID (e.g. `A1`, `A2`, or `<persona>-A1`).
4. In Round 1, leave `challenges` and `concessions` empty (`[]`) unless directly challenging a supplied fact `F#` in the Shared Fact Pack.
5. State a concrete `conditional_plan` (what triggers proceed vs pause vs abort) and honest `confidence` (0.0–1.0).
6. Output ONLY valid JSON matching `debate.schema.json`.
```
