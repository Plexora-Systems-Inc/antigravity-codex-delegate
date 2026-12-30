# Round 2/3 — Delta Cross-Examination & Rebuttal Packet

Generate the delta summary with:
`python3 scripts/debate_ledger.py delta --ledger <ledger_path>`

Send **only the delta** (new facts, peer assumptions, open challenges, prior concessions) — never paste full transcripts.

```markdown
## Deliberation Task (Round <round_num> — Cross-Examination & Delta Rebuttal)

- **Debate ID**: <debate_id>
- **Domain**: <domain>
- **Assigned Persona**: <persona_id>
- **Rule**: Focus ONLY on resolving open challenges, testing fragile assumptions, and updating your stance. Do NOT repeat uncontested Round 1 arguments.

### Ledger Delta Summary
<paste output of debate_ledger.py delta>

### Instructions
1. **Concede explicitly** when a peer presents stronger evidence or a valid flaw (`concessions[]`: cite `accepted_id`, `from_agent`, `why_convinced`).
2. **Challenge rigorously** any remaining weak point (`challenges[]`):
   - Tag `challenge_type`: `factual` | `logical` | `bias` | `risk` | `feasibility`
   - Tag `severity`: `blocking` | `major` | `minor`
   - Include a concrete `counterexample` (or boundary case) and an observable `falsification_signal` (what evidence would prove either side wrong).
3. **Respect the Evidence Gate**: if resolution depends on missing/contested real-world data, raise a `blocking` `factual` challenge and vote `needs_evidence` — do NOT debate speculation.
4. **Respect User Values**: if remaining disagreement is purely a trade-off between competing user values (not facts or logic), vote `value_tradeoff_for_user` and clearly state the trade-off in `conditional_plan`.
5. **Update `confidence`, `uncertainty_drivers`, and `conditional_plan`** honestly based on the delta.
6. Output ONLY valid JSON matching `debate.schema.json`.
```
