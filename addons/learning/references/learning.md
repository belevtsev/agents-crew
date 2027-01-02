# Governed Project Learning Reference

The `learning` addon provides an isolated, opt-in per-project lesson store without adding any weight or prompt mutation risk to Core Agent Crew.

## Storage & Privacy

- Opt-in marker: `<repo>/.agent-crew/learning.toml` (`enabled = true`, `project_id = "<32-hex>"`).
- Private SQLite database: `${XDG_STATE_HOME:-$HOME/.local/state}/agent-crew/addons/learning/projects/<project_id>/lessons.sqlite3` (mode `0600` in a `0700` directory).
- Unrelated clones or repositories with the same folder name have no access.
- Disable and wipe independently at any time with `crew-lessons.py disable --repo <dir> --delete-data`.

## Governance Lifecycle

1. **Enable:** `crew-lessons.py enable --repo <dir>`
2. **Draft:** `crew-lessons.py draft --repo <dir> --title ... --risk routine|complex|critical --scope <path> --summary ... --guidance ... --check-cmd ...`
   - Deduplicated by `incident_key`.
   - Unapproved drafts expire after 30 days (`prune-expired`).
3. **Verify:** `crew-lessons.py verify --repo <dir> --id <id> --exit-code 0 --evidence ...`
   - Binds executable verification evidence to the draft's immutable `content_sha256`.
4. **Approve:** `crew-lessons.py approve --repo <dir> --id <id> --reviewer <r1> [--second-reviewer <r2>] [--human-approver <name>]`
   - `routine`: 1 independent reviewer distinct from author.
   - `complex`: 2 distinct independent reviewers.
   - `critical`: 2 distinct independent reviewers + explicit human approver.
5. **Retrieve (read-only):** `crew-lessons.py retrieve --repo <dir> --risk <level> --path <path>`
   - Opens the store read-only; returns only verified, approved, non-withdrawn lessons ranked by scope specificity and net helpfulness.
6. **Track & Withdraw:** `record-outcome --result helped|harmed|neutral` and `withdraw --reason ... [--superseded-by <new-id>]`.
