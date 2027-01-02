<p align="center">
  <img src="docs/brand/agent-crew-workflow.png" width="620" alt="A coordinator uses the project configuration to assign work to an architect, a coder, and a reviewer.">
</p>

# Agent Crew for Codex, Claude Code, Gemini CLI, Cursor and Antigravity

**Build, verify, and review changes with a team of specialist agents.**

| Version | Clients | What you get |
| --- | --- | --- |
| **v2.3.0**, the latest release | Codex and Claude Code | 6 skills and 14 roles. The download below installs this version. |
| **3.0.0**, not released yet | Codex and Claude Code. Experimental: Gemini CLI, Cursor (now Grok Build) and Antigravity | 1 skill and 14 roles. [Build it from a checkout](docs/install.md#try-a-checkout). |

Experimental means that we have not yet confirmed the package in a live session of that client. This page describes 3.0.0 unless it names v2.3.0.

Use the main session to coordinate a single change, run several Jira stories in separate worktrees, or audit a repository in read-only mode.

[When to use it](#when-to-use-it) · [Install](#install-or-update) · [Try a command](#try-it-in-a-repository) · [How the team works](#how-the-team-works) · [Models and roles](#balanced-role-catalog) · [Latest release](https://github.com/belevtsev/agent-crew/releases/latest)

[![Validate](https://github.com/belevtsev/agent-crew/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/belevtsev/agent-crew/actions/workflows/ci.yml)

## Start with [Agent Crew](skills/agent-crew/SKILL.md)

Describe what you want the team to do. The coordinator chooses the workflow and assigns specialists for a change, a review, several stories, a read-only audit, requirements clarification, test-first work, or a diagram.

Builds from this checkout include **1 skill and 14 roles** per client. Checkout builds support Codex and Claude Code, with experimental support for Gemini CLI, Cursor, and Antigravity. Core drafts diagrams in Mermaid by default; optional [addons](docs/addons.md) add the shared Archify 3.4.0 renderer (`--addon archify`), the macOS pixel office (`addons/pixel-office`), and opt-in project learning (`--addon learning`). The published [v2.3.0 release](https://github.com/belevtsev/agent-crew/releases/tag/v2.3.0) includes **6 skills and 14 roles** per client.

## When to use it

Your client alone is enough for a small fix, a quick plan or a single look at a diff. Claude Code has `/plan` and `/code-review`, and Codex has `/plan` and `/review`.

Consider Agent Crew when a mistake would be costly or the work spans several stories. Its instructions add these steps:

- An agent that did not write the change reruns the checks.
- Each check and approval belongs to one exact version of the files. Any later edit needs new ones.
- Critical changes get two independent reviews, one for correctness and one for risk.
- Project rules and skills are matched to each step.

This takes [several model sessions per change](#verification-and-review). We have not yet measured whether the result is better than the client alone.

## Install or update

On an Apple silicon Mac, [build and install the local Agent Crew plugin with optional visualization](docs/install.md#agent-crew-with-visualization) for Codex or Claude Code. No release includes a prebuilt plugin. Follow the [local replacement instructions](docs/install.md#replace-or-remove-the-plugin) to update it.

On macOS or Linux, download the latest published installer from an empty directory. If the release assets are still being verified, or to install for Gemini CLI, Cursor, or Antigravity, use the [checkout instructions](docs/install.md#try-a-checkout).

If you use the Agent Crew plugin in Codex, use `--target claude` for a standalone Claude Code setup to avoid duplicate skills in Codex. Update the published Codex plugin through the [Codex release marketplace](docs/install.md#codex-release-marketplace) instead.

```sh
curl -fsSL https://github.com/belevtsev/agent-crew/releases/latest/download/install.sh -o install.sh
```

Before you run it, you can [check that it belongs to the release](docs/install.md#verify-the-download).

Run the installer to set up Codex and Claude Code with the balanced profile. Without `--target`, the installer selects only Codex and Claude Code, when it finds their executables.

```sh
sh install.sh --target both --balanced
```

For one client, use `--target codex` or `--target claude`. Checkout builds also accept `--target gemini`, `--target cursor`, `--target antigravity`, `--target all`, or a comma-separated list (such as `--target claude,cursor,antigravity`). In the published v2.3.0 installer, `--balanced` sets the main session to **Terra 6.1 High** in Codex and **Sonnet 5.6 High** in Claude Code. Omit it to keep your current main session settings. It takes Python 3.11 or newer to merge existing custom settings.

Gemini CLI needs a Gemini Code Assist Standard or Enterprise license or a paid API key. Google [stopped serving](https://developers.googleblog.com/an-important-update-transitioning-gemini-cli-to-antigravity-cli/) individual accounts there on 18 June 2026, so with such an account choose `antigravity`. The `cursor` target covers the desktop app. It does not cover the `grok` terminal client, which reads other folders.

Start a fresh session after installing. The [install guide](docs/install.md) covers [which setup to choose](docs/install.md#choose-a-setup), pinned downloads, dry runs, rollback, [uninstalling](docs/install.md#uninstall-a-standalone-setup), [installing from a checkout](docs/install.md#try-a-checkout), and how the [Codex marketplace](docs/install.md#codex-release-marketplace) tracks verified releases.

Use [`--doctor`](docs/install.md#diagnose-a-local-setup) to inspect settings, skills, roles, and MCP configuration. Use [`--roles-only`](docs/install.md#match-the-native-roles-to-the-plugin) to install the named Codex specialists alongside the release marketplace plugin.

## Try it in a repository

Open a fresh chat in your repository and select Agent Crew for the package you installed.

| Package | Codex | Claude Code | Gemini CLI | Cursor | Antigravity |
| --- | --- | --- | --- | --- | --- |
| Published v2.3.0 installer, for one change | `$coding-team` | `/coding-team` | | | |
| Checkout: standalone installer | `$agent-crew` | `/agent-crew` | `/agent-crew` (or auto-discovered skill) | `/agent-crew` (or auto-discovered skill) | `/agent-crew` |
| Checkout: local marketplace or integrated plugin | Select **Agent Crew** in the `$` picker, or use `$agent-crew:agent-crew` | `/agent-crew` (qualified `/agent-crew:agent-crew`) | | | |
| Checkout: lightweight directory plugin | | `/agent-crew` | | | |

Then describe the work in your own words. Replace the sample Jira keys with your own.

| Request | Example |
| --- | --- |
| Fix a bug | Fix the CSV parser so it accepts quoted headers. Add a regression test and review the diff. |
| Plan a change | Plan the CSV export and list its required checks. Keep the checkout read-only. |
| Review a change | Review the staged CSV parser change for correctness. Report findings only. |
| Work through several stories | Implement EX-11 and EX-12 in separate worktrees. Report dependencies and verification per story. |
| Audit CI | Compare the last ten comparable CI runs and identify bottlenecks. Report only. |
| Clarify a request | Clarify the CSV export requirements. Read the API and ask about unresolved decisions. |
| Start with a test | Reproduce the duplicate order on retry with a failing test, then fix it and rerun the order tests. |
| Propose a test | Draft a failing retry test and its passing control. Leave both unrun. |
| Draw a workflow | Draw the order retry flow. Show the lost reply and include the editable source. |

The [published v2.3.0 installer and Codex marketplace](docs/install.md#published-v230-workflows) use the earlier workflow shortcuts. For checkout builds, carry the same request over to Agent Crew.

## How the team works

The main session coordinates work and reads evidence. It assigns edits, implementation checks, reviews and authorized delivery to native specialists. Where the client supports it, each has its own model and reasoning effort. Cursor roles use the session's model. Claude Code, Gemini CLI and Antigravity limit the tools of each role. Cursor makes only the inspect and draft roles read-only. Codex specialists share the permissions of the main session, so there a read-only role is [read-only by instruction](docs/tools.md#native-tool-access). Each file has one writer at a time. Up to six specialists can be open across the batch, subject to your client’s limit. [Native delegation](docs/workflows.md#native-delegation)

**Understand → Plan → Implement → Verify → Review → Deliver → Report**

You authorize external actions separately, including opening a pull request, merging it, or publishing a release. Audits stay read-only.

[Follow an order retry fix](docs/workflows.md#one-change) · [Coordinate three Jira stories](docs/workflows.md#several-stories) · [Walk through a CI audit](docs/workflows.md#read-only-audit)

<details>
<summary>See the team of 14 specialist roles</summary>

![The main session coordinates specialists in investigation, implementation, verification, collaboration, and documentation.](docs/diagrams/team-map.svg)

</details>

### Verification and review

The coordinator selects the [highest applicable level](skills/agent-crew/references/review-policy.md) and reassesses it if scope changes. `architect` writes every plan. Simple edits can skip planning. Plan-only and review-only requests stay read-only. The skill instructions guide the clients, and you can check agent compliance against the evidence each run returns.

| Level | Example | Checks | Specialists |
| --- | --- | --- | --- |
| **Simple** | Fix a broken link | The assigned writer checks the link. | 1 |
| **Standard** | Correct a local count | A fresh verifier reruns the test. Eligible low-risk changes can use the same specialist for review. | 3, or 4 with a separate reviewer |
| **Complex** | Fix a bug across modules | A verifier reruns the checks, then a reviewer examines the diff. | 4 |
| **Critical** | Prevent duplicate orders on retry | A verifier reruns the checks, then the reviewer and risk reviewer assess the diff independently. | 5 |

The last column counts the planner, writer, verifier and reviewers for one change without repairs. Research, documentation, delivery and each repair round add more. Each specialist is a separate model session, so expect more tokens and time than with one agent. We have not measured how much, or how much the result improves. Offline tests check the instructions, the scripts and simulated reports. They do not show what a model does. See [what has not been evaluated](docs/live-evaluation.md#what-has-not-been-evaluated).

- **Behavior changes need evidence.** The test-first workflow records a failing assertion, a passing rerun, and independent verification on the final candidate. A permitted red exception still needs independent evidence.
- **A waiver is narrow.** Only you can waive the independent rerun for a bounded, low-risk change outside an implemented Jira story. Real red, green, and a fresh review are still required. The result is **Self-verified**.
- **Review follows risk.** Material user-visible changes, implemented Jira stories, and red exceptions require separate verification and review assignments. Follow stricter project rules where they apply. A changed candidate needs fresh checks and approvals.

[From request to report](docs/workflows.md#from-request-to-report) · [Git candidate and delivery checks](docs/tools.md#candidate-and-commit-checks) · [Evidence and exceptions](docs/workflows.md#test-first-evidence)

### How skills follow the work

The coordinator looks for project instructions, READMEs, and architecture decisions along affected paths before matching skills for each planned stage. It checks again when the paths, revision, guidance, or available skills change. If a required skill is missing, the coordinator holds the affected step.

[Set project rules](docs/custom-skills.md#automatic-routing) · [Browse 12 routing examples](docs/skill-routing.md) · [Open the interactive viewer](docs/skill-routing.html)

<details>
<summary>See skill routing on an order retry fix</summary>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/diagrams/skill-routing-dark.png">
  <img alt="The order retry workflow shows the role, skill, and project guidance at each step, from discovery through independent verification and review." src="docs/diagrams/skill-routing-light.png" width="960">
</picture>

</details>

### Balanced role catalog

The Codex and Claude Code columns show the Balanced model and reasoning effort for the published v2.3.0 release and builds from this checkout. The Gemini CLI, Cursor and Antigravity columns are experimental, apply only to builds from this checkout and show a model or tier without a reasoning effort. The Codex roles `context_explorer`, `verifier` and `github` use high effort. Claude Code, Gemini CLI, Cursor, and Antigravity use hyphens in compound role names, such as `coder-pro`.

<details>
<summary>Show model assignments for all clients</summary>

| Assignment | Codex | Claude Code | Gemini CLI | Cursor | Antigravity |
| --- | --- | --- | --- | --- | --- |
| Main session (`--balanced`) | `gpt-6.1-terra` · high | `claude-sonnet-5-6` · high | `gemini-3.1-pro-preview` | Client UI | Client UI |
| `architect` | `gpt-6.3-astra` · xhigh | `claude-opus-5-6` · xhigh | `gemini-3.1-pro-preview` | `inherit` | `pro` |
| `coder` | `gpt-6.2-sol` · xhigh | `claude-opus-5-6` · medium | `gemini-3.1-pro-preview` | `inherit` | `pro` |
| `coder_pro` | `gpt-6.2-sol` · xhigh | `claude-opus-5-6` · medium | `gemini-3.1-pro-preview` | `inherit` | `pro` |
| `debugger` | `gpt-6.3-astra` · high | `claude-opus-5-6` · high | `gemini-3.1-pro-preview` | `inherit` | `pro` |
| `reviewer` | `gpt-6.3-astra` · xhigh | `claude-opus-5-6` · xhigh | `gemini-3.1-pro-preview` | `inherit` | `pro` |
| `risk_reviewer` | `gpt-6.3-astra` · xhigh | `claude-opus-5-6` · xhigh | `gemini-3.1-pro-preview` | `inherit` | `pro` |
| `lookup` | `gpt-6-luna` · low | `claude-haiku-5-5` · low | `gemini-3-flash-preview` | `inherit` | `flash` |
| `context_explorer` | `gpt-6-luna` · high | `claude-haiku-5-5` · medium | `gemini-3-flash-preview` | `inherit` | `flash` |
| `verifier` | `gpt-6-luna` · high | `claude-haiku-5-5` · medium | `gemini-3-flash-preview` | `inherit` | `flash` |
| `jira` | `gpt-6-luna` · medium | `claude-haiku-5-5` · medium | `gemini-3-flash-preview` | `inherit` | `flash` |
| `jira_writer` | `gpt-6.2-sol` · high | `claude-sonnet-5-6` · high | `gemini-3.1-pro-preview` | `inherit` | `pro` |
| `github` | `gpt-6-luna` · high | `claude-haiku-5-5` · low | `gemini-3-flash-preview` | `inherit` | `flash` |
| `docs_writer` | `gpt-6.2-sol` · medium | `claude-sonnet-5-6` · medium | `gemini-3.1-pro-preview` | `inherit` | `pro` |
| `diagram_writer` | `gpt-6.2-sol` · high | `claude-sonnet-5-6` · high | `gemini-3.1-pro-preview` | `inherit` | `pro` |

</details>

[What each specialist does](docs/roles.md) · [Verify your active settings](docs/install.md#verify-in-fresh-sessions) · Optional OpenSpec writer for [Codex](docs/roles.md#optional-openspec-writer-for-codex) or [Claude Code](docs/roles.md#optional-openspec-writer-for-claude-code)

### Tools

Use a signed-in client with access to the configured models, Git, and your project’s build and test tools. Add integrations as needed. The [tools guide](docs/tools.md) covers GitHub, Jira, semantic search, permissions, and the Node.js requirements for the bundled [Archify renderer](docs/tools.md#archify-diagrams).

## Development

<details>
<summary>Set up, test, and build locally with Python 3.11+</summary>

**Create a virtual environment**

```sh
python3 -m venv .venv
```

**Activate it in your current shell**

```sh
. .venv/bin/activate
```

**Install development dependencies**

```sh
python3 -m pip install -r requirements-dev.txt
```

**Run the offline suite**

```sh
python3 -m unittest discover -s tests -v
```

The offline suite runs the integrated plugin fixture tests, even with an empty Go module cache. The two tests that compile the real plugin are opt-in. With Go installed, run these commands from the repository root to prepare the cache and run the compiler tests. Only `mod download` fetches modules during preparation.

```sh
go -C visualizer mod download
go -C visualizer mod verify
GOPROXY=off GOTOOLCHAIN=local AGENT_CREW_TEST_REAL_PLUGIN_BUILD=1 PYTHONPATH=tests python3 -m unittest -v test_integrated_plugins.IntegratedPlugins
```

**Build the package**

```sh
python3 tools/build.py --version "$(cat VERSION)" --output dist
```

**Print the README role table**

```sh
python3 tools/build.py --roster
```

CI checks the role table against the [role catalog](roles/catalog.toml) and the [Codex](platforms/codex/config.toml), [Claude Code](platforms/claude-code/config.toml), [Gemini CLI](platforms/gemini-cli/config.toml), [Cursor](platforms/cursor/config.toml), and [Antigravity](platforms/antigravity/config.toml) assignments.

</details>

[Offline scenarios](evals/README.md) · [Optional live evaluation](docs/live-evaluation.md) · [Release procedure](docs/release.md)

## Privacy and security

See how the [plugins handle project data](PRIVACY.md) and how to [report a vulnerability](SECURITY.md).

## License

The [MIT License](LICENSE) covers this project’s own source, prompts, skills, documentation and Archify launcher, including the project-owned material in the original Agents v1.1.0 release. The v1.1.0 tag and release archive omitted the `LICENSE` file. The v1.2.0 tag and release archive include it. The optional Archify addon runtime retains its [upstream licenses and notices](addons/archify/UPSTREAM.md).
