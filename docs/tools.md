# Tools and permissions

[Overview](../README.md) · [Install and verify](install.md) · [Models and reasoning](../README.md#balanced-role-catalog)

Start with a signed-in Codex or Claude Code session in a repository, or a Gemini CLI, Cursor or Antigravity session if you installed a checkout build, where support for these three is experimental. For a local review you can use the client’s own file reader and search. The standalone installer supplies the skills and role definitions in each selected client and bundles Archify for Diagram Writer. Global commands, service logins, and repository permissions come from your environment.

## Choose tools by task

| Task | What the team uses | What to do if it is missing |
| --- | --- | --- |
| Find a symbol | Native file search, `git grep`, or ripgrep (`rg`) | Give `lookup` the name or path. Direct reads work too. Antigravity read-only roles cannot search, so give them exact file paths or use `context-explorer`. |
| Trace an unfamiliar behavior | `jbcontext` searches an indexed project by meaning. The explorer verifies hits in the checkout. | Use targeted text search, callers, and tests. An index may be unavailable or out of date. |
| Separate several stories | [Git worktrees](https://git-scm.com/docs/git-worktree) give each story its own checkout and branch. | Plan dependencies from the supplied scope. Wait for a suitable checkout before implementation. |
| Build, test, or diagnose | The repository’s documented commands, toolchain, fixtures, and approved services | Report the missing prerequisite and affected checks. Keep independent checks running. |
| Read or update Jira | [Atlassian CLI](https://developer.atlassian.com/cloud/acli/) (`acli`) or the configured Jira CLI for the intended site | Supply issue details for planning or drafting. Live status and writes require authorized access. |
| Inspect a PR or CI run | [GitHub CLI](https://cli.github.com/manual/gh_auth_status) (`gh`) | The coordinator can read the requested records through an authorized GitHub integration and pass the evidence to the specialist. With neither source, use a local diff or supplied evidence and report remote checks as unverified. |
| Write repository docs | `docs_writer` edits Markdown, guides, decision records, and links to diagrams | Provide the intended audience and target path. Run the project’s documentation checks. |
| Draw a diagram | `diagram_writer` uses bundled [Archify](https://github.com/tt-a1i/archify) to create editable diagrams and check their exports | Without Node.js, request a source draft. Without a browser, render locally and leave browser verification pending. |

### Check your environment

Run the commands relevant to your task from the checkout. The authentication commands show the active account. Check the site or host before requesting an operation.

```sh
codex --version
```

```sh
claude --version
```

```sh
git worktree list
```

```sh
rg --version
```

```sh
jbcontext search --help
```

```sh
acli jira auth status
```

```sh
gh auth status
```

```sh
node --version
```

With the [downloaded installer](install.md#inspect-and-install), run `sh install.sh --target both --balanced --list-roles`. The dependency column checks whether `acli`, `gh`, `jbcontext`, and `node` are on `PATH`. A tool can be present while its login, project index, or permissions are missing.

### Project guideline candidates

The coordinator uses the client’s native search for [project guidelines](custom-skills.md#project-guidelines). The installed Agent Crew skill includes an optional read-only filename helper that requires Git and Node.js 18 or newer. Run it from the checkout root, replacing `<agent-crew>` with the installed skill directory for your client. Pass one literal checkout-relative directory, or `.` for the root.

```sh
node "<agent-crew>/scripts/find-guidelines.mjs" services/orders
```

The helper lists checkout-relative candidate paths from tracked and non-ignored untracked files, skipping symlinks. It reads no document contents and assumes no project language or toolchain. The coordinator uses native search when the helper is unavailable or its results are incomplete, then reads the relevant sections and determines status and scope.

Search each authorized submodule or nested checkout from its own root. If Git points to another checkout or warns about unreadable files, the helper requests native search and returns no partial list. Report any access gaps that remain.

Reuse discovery only for paths already covered. Search newly affected directory chains even inside the same module, including both the source and destination of a move.

### Candidate and commit checks

For both Codex and Claude Code, ordinary verification uses Git and the project’s existing check tools. If the checkout started clean and contains only unstaged task changes, including approved new files, run checks in place. Identify a clean commit by its full Git ID. For an uncommitted candidate, record the base and full Git tree using a private temporary index when needed. Verify the exact literal paths and recheck for drift before and after checks and review, and again at delivery.

Ignored dependencies such as `node_modules` can stay in place when they match the lockfile. Checking a candidate in place writes only to temporary storage, so it also works where the client’s sandbox makes `.git` read-only. Creating a worktree or a commit needs write access.

Local Git replacements and grafts can make two people see different files or parents for the same commit ID. The team stops when it detects them. Use a checkout of the original history and freeze a new candidate there. The team leaves your local history settings intact.

Use a clean Git worktree when the checkout has unrelated or staged edits that could affect the result. If you already staged `notes.md` and ask the team to change `count.py`, the coordinator routes the work to an isolated checkout. The original staging stays in place. If your edits and the task share a path, work pauses until ownership is resolved. The review level determines who checks the change. The checkout and test inputs determine where checks run.

Both clients run the installed [candidate script](../skills/agent-crew/scripts/candidate.sh) with POSIX `sh` and Git. The short [command guide](../skills/agent-crew/references/direct-git.md) covers intake, freezing, drift checks and commits. Use the copy in the installed skill. The coordinator needs the command and its result, so it can skip loading the script source into the conversation. Building the package and merging custom settings have separate Python requirements.

Isolated work stays in its worktree. A requested commit runs on a dedicated task branch you authorize, so Git hooks see the intended branch. The team reports the worktree location and commit, or the uncommitted files when no branch was authorized. You can still approve a new branch at that point, and the finished checks and reviews stay valid. It never moves the original branch or copies files back. Integrate the task branch through your normal review process. A merge or other unfinished Git operation in the original checkout stays intact. [See the isolation procedure](../skills/agent-crew/references/isolated-git.md).

### Archify diagrams

Core Agent Crew drafts editable Mermaid diagrams by default and bundles no renderer runtime. The optional **`archify` addon** ([Archify 3.4.0](../addons/archify/UPSTREAM.md)) installs a single shared copy of the renderer for all clients:

```sh
sh install.sh --target both --addon archify
```

Start [Agent Crew](install.md#use-the-team-by-default) and ask “Draw how a request moves through the cache. Include the cache miss, the response, and an editable source.” When the `archify` addon is installed, the coordinator gives the diagram writer the shared launcher path and passes the finished artifact paths to the documentation writer. If the addon is not installed, the specialist delivers an editable draft and reports rendering as unverified.

Rendering requires Node.js 18 or newer and `tar`. A local Chromium browser enables browser checks. When you only need a source draft, ask for that explicitly.

The launcher verifies the packaged runtime before every call, runs it from a temporary directory, and keeps the project as the working directory. It disables the upstream update check. Update the renderer by updating the addon. All clients share one launcher path:

```sh
archify="${XDG_DATA_HOME:-$HOME/.local/share}/agent-crew/addons/archify/bin/archify.mjs"
```

For the published v2.3.0 standalone installer, use `$HOME/.agents/skills/archify/bin/archify.mjs` in Codex or `${CLAUDE_CONFIG_DIR:-$HOME/.claude}/skills/archify/bin/archify.mjs` in Claude Code.

Run the launcher check in the same shell.

```sh
node "$archify" doctor
```

The installer's `--addon archify --check` verifies installed addon files, `--doctor` checks both Core and installed addons offline, and `--list-roles` checks for `node` on the shell's path. None of these commands start a renderer or browser.

The specialist maintains an editable `.archify.json` source and generates an HTML viewer and SVG exports on request. Use the installed launcher’s `export-svg` command. The internal scripts are available only while the launcher runs. It has no native PNG export. A requested PNG remains outstanding unless an already available, authorized renderer creates it.

Ask for a sequence to show ordering, a workflow for decisions, or an architecture diagram for system boundaries. The delivery report separates schema validation, browser checks, and visual inspection. Without a supported browser, use `validate` and `render` for local HTML and report visual checks as unverified.

#### Example output

In this synthetic example, a warehouse terminal requests a packing slip. The dispatch service reads the record and returns the slip. A [project skill](custom-skills.md) supplies the title and message spacing. The diagram writer turns the replay into an [editable sequence](diagrams/slip-lookup.archify.json).

![Archify preview of a packing slip request and both replies](diagrams/slip-lookup.png)

From a checkout, use the launcher selected above to reproduce the viewer and a light SVG in a temporary directory. Open the SVG to check labels and arrow directions. The exports and check results stay outside your working tree.

```sh
work=$(mktemp -d)
```

```sh
mkdir -p "$work/docs/diagrams"
```

```sh
cp docs/diagrams/slip-lookup.archify.json "$work/docs/diagrams/"
```

```sh
cd "$work"
```

```sh
node "$archify" finalize sequence \
  docs/diagrams/slip-lookup.archify.json docs/diagrams/slip-lookup.html --quality showcase --json
```

```sh
node "$archify" export-svg sequence \
  docs/diagrams/slip-lookup.archify.json docs/diagrams/slip-lookup.svg --theme light --quality showcase --json
```

The viewer and SVG are in `$work/docs/diagrams`.

### Jira has two roles

1. **`jira` reads and operates.** It checks the site, issue, fields, and current state. For an authorized change, it applies the exact approved text or transition and reads back the result.
2. **`jira_writer` drafts.** It turns supplied facts into a story, acceptance criteria, bug report, or status update. It can work entirely from the prompt. It never posts the draft.

For example, ask Agent Crew “Draft a Jira bug report from this reproduction. Mark missing facts and leave the draft here.” No Jira connection is needed for that request.

When a Jira issue or GitHub record supplies missing acceptance criteria, the coordinator reads the available metadata before implementation or substantive handoffs. Use the Jira or GitHub specialist, or authorized read access available to the coordinator. Report remaining gaps if access is unavailable. This intake is read-only.

### GitHub and reviews

The `github` role uses `gh` to gather the base, head, diff, and check results for the requested repository. If `gh` is unavailable or the specialist lacks access, report the gap to the coordinator. When the coordinator can read through an authorized GitHub integration, it confirms the repository and target, collects the base and head revisions and their evidence, then hands that evidence to the specialist and reviewers. If neither read path is available, report the status of live checks as unverified.

Reviewers assess the recorded revision independently. If the head moves, the coordinator refreshes the evidence. Plan-only and review-only requests use read-only tools and skip check reruns. A review-only verdict judges the diff and lists missing verification as a gap. For a write, the operator checks the exact target and separate authorization, then verifies what happened before considering a retry.

The coordinator assigns requested commits and pushes to `github`. The installed push scope script reads the live branch at the actual push destination. It lists full commit IDs, including merged history. The coordinator shows you any unapproved commits and waits for approval. [Push scope script](../skills/agent-crew/scripts/push-scope.sh)

The role rechecks that list immediately before pushing. For an existing branch the approved commit must descend from the approved tip. A Git lease requires the destination to still have that exact tip at the moment of the update. The team never rewrites remote history.

For a new branch the lease requires the target to be absent. On a populated remote, choose the base branch. The list starts at the commit where your branch left it, so unrelated merges into the base do not change what you approved. The team may need to fetch the base and list again. If the list differs, it asks you again. Look closely at commits you do not recognize, since someone may have removed them from the base on purpose. Explicitly approve keeping that base commit and its ancestors reachable through the new branch. Git cannot lock the separate base branch during creation. Someone could delete or rewind it while the push is in progress. Without this separate approval the team leaves the new branch unpublished.

When `github` lacks the required tool, permission or guard, it holds the write and reports the gap. A denied or blocked call holds the write until you decide.

## Native tool access

The [shared catalog](../roles/catalog.toml) assigns one capability to each role. These are the [Claude Code tool lists](../platforms/claude-code/config.toml). Names below follow Codex spelling. Claude Code replaces underscores with hyphens.

| Capability | Roles | Claude Code tools |
| --- | --- | --- |
| Inspect | `architect`, `lookup`, `reviewer`, `risk_reviewer` | `Read`, `Glob`, `Grep` |
| Execute | `context_explorer`, `debugger`, `verifier`, `jira`, `github` | `Read`, `Glob`, `Grep`, `Bash` |
| Edit | `coder`, `coder_pro`, `docs_writer`, `diagram_writer` | `Read`, `Glob`, `Grep`, `Bash`, `Write`, `Edit` |
| Draft | `jira_writer` | `Read` |

In Codex, roles follow the session’s available tools, sandbox, and approval settings. [A role file cannot override the session's permissions](https://learn.chatgpt.com/docs/agent-configuration/subagents). If the main session can write, so can `reviewer` and the other inspect roles. For a plan-only or review-only request, you can start Codex with `codex --sandbox read-only`, so that the client enforces the limit. The [builder](../tools/build.py) also disables the shell, apps, and plugins for the Jira writer. The other assignments rely on role instructions and the client’s permission controls. Shell access can change files or remote state. Only the requested action is in scope.

Checkout builds set these permissions for the other clients.

| Capability | Gemini CLI | Cursor | Antigravity |
| --- | --- | --- | --- |
| Inspect | `read_file`, `glob`, `grep_search`, `list_directory` | `readonly: true` | `read_file`, `send_message` |
| Execute | Inspect tools and `run_shell_command` | `readonly: false` | `read_file`, `run_command`, `manage_task`, `send_message` |
| Edit | Execute tools, `write_file` and `replace` | `readonly: false` | Execute tools, `edit_file` and `write_file` |
| Draft | `read_file` | `readonly: true` | `read_file`, `send_message` |

See [Role sources and native files](roles.md#role-sources-and-native-files) for the limits of each client.

Worktrees isolate files. They can still share databases, containers, ports, accounts, and service quotas. The coordinator queues checks that compete for these resources and uses disposable copies for audit experiments.
