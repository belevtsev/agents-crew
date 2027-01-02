# Integration and writing roles

- Use `jira` for lookups, field discovery and explicitly authorized writes followed by readback. Use `jira_writer` only to draft tickets and comments from supplied facts. Skip it for exact text supplied for posting.
- Use `github` to gather pull request data, base and head revisions, the diff or the read-only command that prints it, and CI evidence. If it lacks `gh` and an approved integration, use the coordinator's authorized read-only integration and pass sourced facts and gaps to the reviewer.
- For diagrams, assign `diagram_writer` the reader's question, evidence and requested formats. Draft in Mermaid by default. For Archify rendering, follow the [guide](archify.md) and pass the absolute path to the installed Archify addon launcher (`${XDG_DATA_HOME:-$HOME/.local/share}/agent-crew/addons/archify/bin/archify.mjs`) when available, or trusted project tooling when explicitly required. For read-only work, request a draft in the response.
- Use `docs_writer` for repository Markdown, architecture decisions and specifications. Supply verified source material and the audience.

## Local Git operations

Assign `github` the permitted worktree, import or ref operation, checkout, base, branch and exact paths. Follow the [candidate guide](review.md) and its [isolation procedure](isolated-git.md). For a requested commit, also supply the approved frozen inputs, message and guard. Require readback of the resulting state. The coordinator inspects evidence and holds drift or failure for reassessment.

## GitHub publication

The commit must exist. Confirm repository, fork, single credential-free push URL, branch and full head ID. From the checkout run `sh "$helper" "$remote" "$url" "$branch" "$head"` using the absolute path to the [installed helper](../scripts/push-scope.sh). Never use a project copy. For a new branch on a nonempty destination, append `"$base_branch"`, the confirmed PR base branch there. Use short branch names.

The helper reads the push destination directly. It lists full IDs since the live target tip or, for a new branch, the commit where it left the base, including merged ancestors. An existing target's tip must be an ancestor. A base may have moved ahead or been rewritten. For a new branch with a base, show the user the subject of every listed commit the task did not create, because it may have been removed from the base on purpose. If the helper reports a live tip unavailable locally, assign `github` to fetch that branch from the approved URL and list again. An identical scope keeps its approval until the helper starts `git push`. An earlier hold does not use it up. After a rejected or uncertain push, read the destination back and ask again. An empty destination requires approval of all history. Hold on errors or uncertainty. Never infer scope from tracking refs or expose credentials.

Give `github` the helper path, arguments, exact approved scope in `approved_scope` (target, base and every full ID, without the trailing newline) and any authorized PR title and body. Never substitute a fresh listing for approval. Hold for user approval on any unapproved commit or drift.

For a new branch on a nonempty destination, obtain separate user approval to make the listed base commit and all its ancestors reachable even if the base branch is concurrently deleted or rewound. Pass the full ID from that approval as `approved_base_history`. Never infer approval from the listing. For an existing branch or empty destination, unset both `base_branch` and `approved_base_history`.

Only for an authorized push, `github` runs `sh "$helper" --publish "$approved_scope" "$remote" "$url" "$branch" "$head" ${base_branch:+"$base_branch"} ${base_branch:+"$approved_base_history"}`. The helper rechecks scope immediately before pushing and uses an exact lease on the approved target tip for a proven fast-forward, or on absence for branch creation. Hold if the guard is unavailable. Never rewrite history, push extra refs or retry automatically. Read back the destination head, PR URL and checks. For a failed check apply the [review policy](review-policy.md) to the fix. Push the fix only if the user asked to keep the PR updated or approves this push.

Hold writes and report an unavailable tool or guard or missing permission. For a denied, refused or blocked call, hold the write and ask the user before any retry. Never try another route.
