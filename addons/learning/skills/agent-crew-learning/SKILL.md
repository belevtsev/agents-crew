---
name: agent-crew-learning
description: Opt-in governed project lesson retrieval and post-repair lesson drafting for Agent Crew. Never edits Core prompts or writes during read-only tasks.
---

# Governed Project Learning (Addon)

This companion skill connects an opted-in repository to the installed `learning` addon CLI at `${XDG_DATA_HOME:-$HOME/.local/share}/agent-crew/addons/learning/bin/crew-lessons.py`.

## Rules

1. **Opt-in only:** Learning is disabled by default. Never run `enable` without explicit user authorization. If `.agent-crew/learning.toml` is missing or disabled, skip all learning steps and continue the normal Agent Crew workflow.
2. **Read-only intake:** At task intake, run `python3 "$CLI" retrieve --repo <checkout> --risk <routine|complex|critical> --path <affected-path>` to read approved lessons only. Never write drafts, outcomes, or state during read-only workflows (`audit`, `clarify`, plan-only, review-only).
3. **Post-repair drafting (`repair.succeeded` / `review.completed`):** After a verified repair in an opted-in repository, draft a concise, scoped lesson (`draft`), bind the passing executable verification result (`verify`), and follow risk-tiered approval (`approve`):
   - **Routine:** Passing executable verification + 1 independent reviewer.
   - **Complex:** Passing executable verification + 2 distinct independent reviewers.
   - **Critical:** Passing executable verification + 2 distinct independent reviewers + explicit human approval.
4. **Outcome tracking & withdrawal:** Record whether retrieved lessons helped or caused harm (`record-outcome`), and immediately withdraw or supersede harmful or outdated advice (`withdraw`).
5. **Core prompt immutability:** Never modify Core `skills/agent-crew/SKILL.md` or `roles/*.md`. Lessons live strictly in the project's isolated addon store.
