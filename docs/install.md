# Install and verify

[Overview](../README.md) · [Tools and permissions](tools.md) · [Release downloads](https://github.com/belevtsev/agent-crew/releases/latest)

Install for Codex, Claude Code, or both on macOS or Linux. Builds from a checkout add experimental support for [Gemini CLI, Cursor (now Grok Build) and Antigravity](#additional-clients-in-checkout-builds). The public downloads require no repository clone, GitHub token, or administrator access. You need a signed-in client with access to the selected models to run the skills. Codex users can also install the skills from the [release marketplace](#codex-release-marketplace). A checkout can be installed through [a local marketplace](#install-from-a-local-marketplace) for either client.

The latest release is **v2.3.0**, for Codex and Claude Code, with 6 skills. This checkout holds **3.0.0**, which is not released yet and has 1 skill. Sections that say "checkout" describe 3.0.0.

## Choose a setup

Most people need only the first row.

| You want | Use | Version |
| --- | --- | --- |
| Codex, Claude Code or both | [Standalone installer](#inspect-and-install) | v2.3.0 |
| Codex, with updates through the plugin manager | [Codex release marketplace](#codex-release-marketplace) and its [matching roles](#match-the-native-roles-to-the-plugin) | v2.3.0 |
| To try 3.0.0 in Codex or Claude Code | [Checkout build](#try-a-checkout) | 3.0.0 |
| Gemini CLI, Cursor or Antigravity | [Checkout build for additional clients](#additional-clients-in-checkout-builds) | 3.0.0 |
| The plugin with the pixel office, on an Apple silicon Mac | [Agent Crew with visualization](#agent-crew-with-visualization) | 3.0.0 |
| To test the plugin packages from a checkout | [Local marketplace](#install-from-a-local-marketplace) | 3.0.0 |

Use one setup per client. Two at once give the client duplicate skills. The [Claude directory plugin](#lightweight-claude-directory-plugin) is not listed yet.

## Inspect and install

Download the published v2.3.0 installer to an empty directory. The [release page](https://github.com/belevtsev/agent-crew/releases/tag/v2.3.0) contains the matching archive. Use the [checkout instructions](#try-a-checkout) to try a branch or pull request.

```sh
curl -fsSL https://github.com/belevtsev/agent-crew/releases/download/v2.3.0/install.sh -o install.sh
```

Read it, and optionally [check where it came from](#verify-the-download), before you run it.

```sh
less install.sh
```

```sh
sh install.sh --target both --balanced --dry-run
```

Apply the plan and check the result. To set up a single client, replace `both` with `codex` or `claude` throughout.

```sh
sh install.sh --target both --balanced
```

```sh
sh install.sh --target both --balanced --check
```

```sh
sh install.sh --target both --balanced --list-roles
```

The script verifies the SHA-256 digest of its versioned `agent-crew.tar.gz` before installation. Use [the latest release command](../README.md#install-or-update) to track updates, or keep this script and its matching archive to reproduce a specific setup.

### Verify the download

The installer checks the archive, but not itself. To check that `install.sh` belongs to the v2.3.0 release, before you run it, use a recent [GitHub CLI](https://cli.github.com/manual/gh_release_verify-asset) that is signed in.

```sh
gh release verify v2.3.0 --repo belevtsev/agent-crew
```

```sh
gh release verify-asset v2.3.0 install.sh --repo belevtsev/agent-crew
```

Both commands exit `0` on success. If the second one fails, do not run the file. The check shows that the file is unchanged since the release. It cannot show that the release account was not misused.

### Update a standalone setup

An older installer can downgrade a newer installation without warning. Before applying it to an existing profile, compare its `--version` with the version you previously installed.

To update a standalone installation, run the install command above with the v2.3.0 installer and the same targets and options. One [rollback](#backups-and-recovery) then returns you to the version you had. For a Codex plugin, see [Codex release marketplace](#codex-release-marketplace).

### Diagnose a local setup

Run the downloaded installer with `--doctor` to inspect your user profiles before or after installation. It runs offline with Python 3.11 or newer and its standard library. It needs no archive, creates no installer transaction and leaves your settings alone.

```sh
sh install.sh --doctor --target both --balanced
```

```sh
sh install.sh --doctor --target claude
```

Choose `--target both`, `--target codex` or `--target claude`. A checkout build also accepts `gemini`, `cursor`, `antigravity`, `all` and comma-separated lists. Without a target, the installer checks Codex and Claude Code if it finds their executables on `PATH`. It respects `CODEX_HOME`, `CLAUDE_CONFIG_DIR` and, in a checkout build, `GEMINI_CLI_HOME`. It compares configured models and effort with the assignments in this build. Add `--balanced` to flag missing coordinator defaults and check the Claude delegation rule. Without it, a custom main model is reported as information only, including one set by a Codex profile or `ANTHROPIC_MODEL`. The report cannot confirm which model a running session selected.

| Finding | What to check |
| --- | --- |
| `LEGACY_SETTING` | Review Codex’s obsolete `experimental_use_rmcp_client` or `features.multi_agent` keys. For Claude Code, check whether an [SSE server supports HTTP](https://code.claude.com/docs/en/mcp) before changing transport. |
| `MODEL_OVERRIDE` or `ROLE_MODEL` | Review the active profile, environment and the named role’s model assignment. |
| `SKILL_DUPLICATE` | Check the declared name in each `SKILL.md`. The installer and doctor count one of your own skills that declares no name under its directory name. Codex reads both `~/.agents/skills` and `$CODEX_HOME/skills`. The doctor expects the packaged skills in `~/.agents/skills` and checks the other directory only for duplicate names. Back up customizations before resolving conflicts. |
| `SKILL_SHARED` | Checkout builds only. A folder that Gemini CLI, Cursor or Antigravity also reads holds an `agent-crew` copy for another client or release, or cannot be checked. Follow the finding: install both clients with one `--target` list, or move that copy out of the skills directory. See [shared skill folders](#clients-that-read-each-others-skills). |
| `CLAUDE_RULE` | With `--balanced`, review the delegation rule. |
| `MCP_OFFLINE` | The local scan can flag missing token environment variables. Authentication remains unverified until a native probe runs. |
| `MCP_AUTH` or `MCP_UNCHECKED` | Use the client’s sign-in or approval controls. A pending approval or an unfamiliar response can leave status unknown. Claude Code starts local servers only in a trusted folder, so the probe cannot check them. Run `claude mcp list` in a project you trust. |

Use `--check` to compare installed files with the matching package and `--list-roles` to see the role roster and each role’s file status. Use `--roles-only --check` for a plugin-based Codex role setup. The standalone `--doctor` command runs separately from `--check`, `--list-roles`, `--roles-only`, `--dry-run`, `--replace`, `--rollback`, and `--bundle`.

For MCP status from the native clients, use the optional probe only with client configuration you trust.

```sh
sh install.sh --doctor --target both --probe-mcp
```

The probe starts the selected clients in a temporary directory. They may contact remote services, launch configured MCP programs, use existing authentication, or update client caches. It requests MCP status through an ephemeral Codex session and `claude mcp list`. It never starts a model turn, logs in or repairs a profile. Project-specific connections may differ. A profile error skips that client’s probe.

Each probe has a 20-second timeout, then stops the client and the processes in its group. A server that moved itself to another process group can keep running. The report warns if an enabled user server is missing from the client’s response. It masks unfamiliar server names and omits raw responses, URLs and credential values. The local scan reads the package’s flat Markdown metadata and limits each file to 16 MiB. It never follows links to your settings or to files this package manages. For your own linked roles and skills it reads only the declared name to find duplicates. A skill without one counts under its directory name. For Gemini CLI, Cursor and Antigravity, it also follows links in the other skill folders that the client reads, and compares the handoff guide and role list of an Agent Crew copy there. If it cannot read them, it reports `SKILL_SHARED`. It also looks inside linked folders of Claude Code roles, which `--check` does not. It reports an incomplete check when it cannot read one.

The doctor command exits `0` when it reports no warnings or errors. Findings, unavailable checks, or invalid flags result in exit status `1`.

### What the installer uses

- A POSIX shell, `curl` for downloads, `tar` for unpacking, and `sha256sum` or `shasum` for integrity checks. The script also uses standard Unix utilities such as `awk`, `cmp`, `find`, `mktemp`, and `sort`.
- Python 3.11 or newer on `PATH` when `--balanced` needs to parse existing nonempty custom settings. This includes previews and checks. The merger uses only the standard library. A clean installation or a skills-only install runs without Python.
- Writable user configuration and state directories. Use physical paths if you have a symlinked home directory or if any configuration or state path passes through a symlink. Invalid or ambiguous settings stop the operation before changes are applied.

## Try a checkout

From the checked-out branch, use Python 3.11 or newer to build and inspect the local package. The `--bundle` option keeps Core installation offline; pass `--addon archify --addon-bundle dist/agent-crew-addon-archify.tar.gz` to install the optional Archify renderer offline as well. The commands below install for Codex and Claude Code. For other clients, replace `both` with their [target names](#additional-clients-in-checkout-builds), for example `antigravity`.

```sh
python3 -m venv .venv
```

```sh
. .venv/bin/activate
```

```sh
python3 -m pip install -r requirements-dev.txt
```

```sh
python3 tools/build.py --version "$(cat VERSION)" --output dist
```

```sh
sh dist/install.sh --target both --balanced --bundle dist/agent-crew.tar.gz --dry-run
```

After reviewing the preview, run the same command without `--dry-run`. Append `--check` to verify the installation. Start fresh client sessions. Use `$agent-crew` in Codex or `/agent-crew` in Claude Code, Gemini CLI, Cursor, or Antigravity and describe the work.

### Additional clients in checkout builds

Checkout builds also support standalone installations for **Gemini CLI** (`gemini`), **Cursor**, now named Grok Build, (`cursor`) and **Antigravity** (`antigravity`). Build the package as shown above, then use the target in the preview, install and check commands. This support is experimental. We have not yet confirmed it in live sessions of these clients. Name each one you want, alone or in a comma-separated list such as `--target claude,cursor`, or use `--target all`. Without `--target`, the installer does not select them, even when their executables are on `PATH`. The published v2.3.0 installer supports only Codex and Claude Code.

| Target | Profile folder | Managed paths | With `--balanced` |
| --- | --- | --- | --- |
| `gemini` | `~/.gemini`, or `$GEMINI_CLI_HOME/.gemini` | `skills/agent-crew/`, `agents/*.md` | Sets `model.name` in `settings.json` |
| `cursor` | `~/.cursor` | `skills/agent-crew/`, `agents/*.md` | No change. Choose the main model in Cursor. Each role uses `inherit`. |
| `antigravity` | `~/.gemini/config` | `skills/agent-crew/`, `agents/*.md` | No change. Choose the main model in Antigravity. Each role uses `pro` or `flash`. |

`GEMINI_CLI_HOME` is the only variable that moves one of these three folders, because it is the only one we found that the client itself reads.

#### Clients that read each other's skills

Some clients also load skills from another client's folder.

- Gemini CLI also reads `~/.agents/skills`, where Codex skills are installed, and prefers it to `~/.gemini/skills`. It can print its own warning about the two copies.
- Antigravity CLI prefers `~/.gemini/antigravity-cli/skills` and `~/.gemini/skills` to `~/.gemini/config/skills`. The Antigravity app does not read those two folders.
- Cursor also reads `~/.agents/skills`, `~/.claude/skills` and `~/.codex/skills`. Its documentation does not say which copy wins.

The Gemini CLI, Cursor and Antigravity copies share one handoff guide and role list. The Codex copy gets the same two files when Gemini CLI or Cursor is selected or already installed. The Claude Code copy gets them when Cursor is. Each of these copies then works whichever one loads. An installation for Codex or Claude Code alone is unchanged on a profile that never had such a client.

The installer stops, in a preview too, when a selected client also reads a folder that holds an `agent-crew` copy for another client or release. It names the folder and says what to do. For example, if Codex is already installed and you add only `gemini`, repeat the command with `--target codex,gemini`. When no `--target` choice writes to that folder, move it out of the skills directory. `--replace` does not override this check.

The check recognizes only a skill named `agent-crew`. It does not report the separate v2.3.0 skills. If Codex or Claude Code still has v2.3.0, update it in the same `--target` list, for example `--target codex,gemini`. The check compares only the handoff guide and the role list, so an older copy with the same two files is not reported. Update clients that share a folder together in one `--target` list.

If you roll back only one of the clients, the installer tells you when another can now load an `agent-crew` copy for another client or release. `--check` and `--doctor` for that other client report it too. Roll back the other client alone too, or install both again. Until then, if you rolled back Codex or Claude Code, `--check` for it also reports `assignments.md` and `roles.tsv` as different.

The installer also tells you when a client that you just rolled back is still installed and can still load such a copy. Repeat its rollback to go back further, or install it together with the client that owns the folder, using the `--target` list in the message. If no client's installation writes to that folder, the message says to move it out of the skills directory instead.

#### Client limits

Gemini CLI needs a Gemini Code Assist Standard or Enterprise license or a paid API key. Google [stopped serving](https://developers.googleblog.com/an-important-update-transitioning-gemini-cli-to-antigravity-cli/) individual accounts there on 18 June 2026, so with such an account choose `antigravity`.

Cursor was [renamed Grok Build](https://grok.com/news/cursor-is-now-grok-build) on 30 November 2026. The `cursor` target covers the desktop app. The new `grok` terminal client reads [its own role folder](https://docs.grok.com/build/agents-window/subagents), `~/.grok/agents`, which the installer does not write. It also reads `~/.agents/skills`, so it can show the Codex copy of the skill without its specialists.

The Cursor roles load in the editor and on self-hosted workers. The `cursor-agent` command line and hosted Cloud Agents do not read roles from your home folder. To use the roles there, commit them to `.cursor/agents/` in your repository.

With `--balanced`, the installer cannot merge a Gemini `settings.json` that contains comments, although Gemini CLI accepts them. It stops without changing anything, and `--doctor` reports an error. Remove the comments, or install without `--balanced` and set `model.name` yourself.

With `--balanced`, a Gemini `settings.json` that has no owner write permission also stops the installer before any change, in a preview too. The message is "Gemini settings.json is read-only. Make it writable, or install without --balanced and set model.name yourself." `--replace` does not override it. When the installer changes a writable `settings.json`, it leaves the file readable and writable only by you (mode 600).

`--doctor` checks settings, roles, skills and MCP configuration offline for all five clients. `--probe-mcp` works only with Codex and Claude Code. These client rules come from each vendor's documentation or source. We have not yet confirmed them in live Gemini CLI, Cursor or Antigravity sessions.

## Codex release marketplace

The [release marketplace branch](https://github.com/belevtsev/agent-crew/tree/codex-marketplace) tracks verified releases. The marketplace and its plugin are both named `agent-crew`, as is the local marketplace built from a checkout. Enable only one source per profile.

Register the release marketplace and install the published plugin.

```sh
codex plugin marketplace add belevtsev/agent-crew --ref codex-marketplace
```

```sh
codex plugin add agent-crew@agent-crew
```

A refresh installs the latest verified release. To go back to an earlier release, remove the `agent-crew` plugin and marketplace, then run that release’s installer with `--target codex`. The oldest release that works is v2.0.0.

To update the installed skills to a new release, refresh the marketplace.

```sh
codex plugin marketplace upgrade agent-crew
```

After the plugin moves to 2.3.0, [install the matching native roles](#match-the-native-roles-to-the-plugin) again from release v2.3.0.

Check the installed version after installation or refresh.

```sh
codex plugin list --marketplace agent-crew
```

### Match the native roles to the plugin

The plugin supplies the skills. Use `--roles-only` to install the 14 named specialists for Codex. Download `install.sh` and `agent-crew.tar.gz` from the [release matching your installed plugin version](https://github.com/belevtsev/agent-crew/releases). For plugin version 2.3.0, use [release v2.3.0](https://github.com/belevtsev/agent-crew/releases/tag/v2.3.0). Repeat the role setup when upgrading the plugin. If the standalone installer previously managed loose skills, the preview shows which files it will back up and remove.

```sh
sh install.sh --target codex --roles-only --bundle agent-crew.tar.gz --dry-run
```

```sh
sh install.sh --target codex --roles-only --bundle agent-crew.tar.gz
```

```sh
sh install.sh --target codex --roles-only --bundle agent-crew.tar.gz --check
```

Include `--balanced` in all three commands to set and verify the coordinator model and effort. Start a new Codex session and select the `agent-crew:coding-team` skill.

`architect` writes every plan in `coding-team` and `coding-teams`. Without the installed roles or access to its model, plan requests and changes at Standard or above in those skills stop before any edit. To continue, install the matching roles, restore access to the model or explicitly approve a substitute, then ask again.

In a build from this checkout, Agent Crew needs `architect` for every plan, including a focused test-first fix, because a behavior change is at least Standard. If the native role is missing, the local Codex plugin with visualization first tries the built-in agent with `architect`'s model and effort. If the client refuses or cannot set them, it holds the request until you approve the settings that would apply. Every other build holds the request before any edit.

### Published v2.3.0 workflows

The [published v2.3.0 release](https://github.com/belevtsev/agent-crew/releases/tag/v2.3.0) uses separate shortcuts. Start with `$coding-team` in standalone Codex or `/coding-team` in standalone Claude Code for one change. In the Codex marketplace plugin, select `agent-crew:coding-team`. The same package exposes `coding-teams` for batches, `team-audit` for audits, `clarify` for requirements, `test-first` for test-first work, and `archify` for diagrams.

A build from this checkout takes the same requests through Agent Crew. Replace saved references to the earlier shortcuts with the Agent Crew entry point for the package you use.

## Agent Crew with visualization

Build the local plugin for an Apple silicon Mac and install it in Codex, Claude Code, or both. No release includes a prebuilt plugin or a checksum for one. Each plugin coordinates Agent Crew workflows and includes an optional pixel office. Visualization starts off in each client.

### Build the local package

Use Python 3.11 or newer with the [development dependencies](../README.md#development) and the Go version in [visualizer/go.mod](../visualizer/go.mod). The build uses the version in [VERSION](../VERSION) and may download Go modules if they are missing from your cache. From the repository root, use a new output directory.

```sh
python3 tools/build_integrated_plugins.py --output "$PWD/dist-integrated"
```

The builder writes `agent-crew-integrated-macos-arm64.zip` and an `agent-crew-integrated-macos-arm64` marketplace folder. Use the folder directly, or extract the ZIP and register its marketplace folder on another Apple silicon Mac. Keep the registered folder at a persistent path. Both plugins include the Go executable and embedded viewer assets. Claude Code runs a small JavaScript adapter in its own mod runtime. The office needs neither Node.js nor npm. Archify diagram rendering has [its own optional runtime requirements](tools.md#archify-diagrams).

### Register the marketplace and install the plugin

The marketplace is registered as `agent-crew` in each client, and the plugin ID is `agent-crew@agent-crew`. If that marketplace is already registered, check its source and follow [Replace or remove the plugin](#replace-or-remove-the-plugin) before registering this folder. Use one source of Agent Crew skills per client. If you have a standalone install, save custom settings and skill edits before switching. For Claude Code, use the standalone install's [rollback preview and recovery instructions](#backups-and-recovery). Each rollback undoes one install or update, so after an upgrade one rollback returns the older standalone version. Preview with `sh install.sh --target claude --rollback --dry-run`, apply with `sh install.sh --target claude --rollback`, and repeat both until the installer reports "There is no managed claude installation to roll back". If you edited an earlier skill and upgraded with `--replace`, one rollback restores your edit and the next one refuses until you add `--replace`. Save a copy of the edit first, because `--replace` removes the file after backing it up. For Codex, the [matching roles-only installer](#install-matching-codex-roles-from-this-checkout) previews which installer-managed loose skills it will back up and remove.

Set the absolute path to the marketplace folder. The example uses the output directory above.

```sh
marketplace_dir="$PWD/dist-integrated/agent-crew-integrated-macos-arm64"
```

For Codex, use the CLI for the profile you open in the app.

```sh
codex plugin marketplace add "$marketplace_dir"
codex plugin add agent-crew@agent-crew
codex plugin list --marketplace agent-crew
```

If you use native Codex roles, [install matching roles from this checkout](#install-matching-codex-roles-from-this-checkout) before starting a fresh session and selecting **Agent Crew** in the `$` picker (or typing `$agent-crew:agent-crew`). Codex prefers named native roles when available. If you plan to use the built-in fallback for eligible roles, you can skip native role setup. The fallback subagent's model, effort and appearance can differ from the native role. Jira drafting requires the native `jira_writer` role with its tool restrictions. [Codex subagents](https://learn.chatgpt.com/docs/agent-configuration/subagents)

For Claude Code, install the plugin in your user scope.

```sh
claude plugin marketplace add "$marketplace_dir" --scope user
claude plugin install agent-crew@agent-crew --scope user
claude plugin list --json
```

Start a fresh interactive session and use `/agent-crew`. The plugin includes all 14 named Claude Code specialists. In either client, try a read-only request such as “Ask lookup to find the README title and report its file and line.” The native plugin commands leave your coordinator model and effort settings in place. For recording controls, see the [visualization guide](visualizer.md).

### Install matching Codex roles from this checkout

For an integrated plugin install or upgrade that uses native Codex roles, build the roles from the same checkout as the plugin, even when the displayed versions match. From the repository root, build the matching installer and bundle. If you built the integrated plugin in a different output directory, use that directory in place of `dist-integrated`.

```sh
python3 tools/build.py --version "$(cat VERSION)" --output "$PWD/dist-integrated/codex-roles"
```

In the same shell, preview which roles and installer-managed loose skills the installer will change. The roles-only setup keeps your existing coordinator model and effort settings.

```sh
roles_dir="$PWD/dist-integrated/codex-roles"
sh "$roles_dir/install.sh" --target codex --roles-only --bundle "$roles_dir/agent-crew.tar.gz" --dry-run
```

After reviewing the preview, install the roles and check the result.

```sh
sh "$roles_dir/install.sh" --target codex --roles-only --bundle "$roles_dir/agent-crew.tar.gz"
```

```sh
sh "$roles_dir/install.sh" --target codex --roles-only --bundle "$roles_dir/agent-crew.tar.gz" --check
```

### Replace or remove the plugin

If the installed plugin includes an office, decide whether to keep its recordings. To delete them, [turn visualization off and confirm cleanup](visualizer.md#turn-off-visualization) before replacing, disabling, or uninstalling the plugin. Repeat for each client you are changing. Keep the old marketplace folder or its original source, and save any installer and bundle that supplied its native Codex roles.

If you updated native Codex roles and want to return to the previous plugin, restore the previous role setup before removing the current plugin or marketplace. Use the role installer from the build you are undoing. Set `roles_dir` to that build's role installer directory and use the same Codex profile and installer state directory as the upgrade.

```sh
sh "$roles_dir/install.sh" --target codex --rollback --dry-run
```

Confirm the preview identifies the role update you intend to undo and restores the expected files. Stop if the transaction differs or if the preview flags unexpected changes. Preserve your current settings and follow [Backups and recovery](#backups-and-recovery) if the installer reports configuration drift.

```sh
sh "$roles_dir/install.sh" --target codex --rollback
```

If you used the plugin without updating native roles, skip the role rollback. For a first-time installation, you can remove the plugin without restoring an older marketplace. If you also want to undo its role setup, preview the matching transaction and apply its rollback before removing the plugin.

For Codex, remove the plugin before removing its marketplace registration.

```sh
codex plugin remove agent-crew@agent-crew
codex plugin marketplace remove agent-crew
```

For a user-scoped Claude Code installation, use the same scope for removal. Match the original scope if it was installed for a project instead.

```sh
claude plugin uninstall agent-crew@agent-crew --scope user
claude plugin marketplace remove agent-crew --scope user
```

To upgrade, build into a new directory, then register that folder and install it using the same client steps. Recording pauses if the client treats the new plugin as a new installation. Choose Resume to keep using the saved recordings. Claude Code does this after an uninstall and a new install. Codex does it after `codex plugin remove`, and when you add the same version again. To upgrade Codex to a different version without pausing, skip `plugin remove`: run `codex plugin marketplace remove agent-crew`, `codex plugin marketplace add "$marketplace_dir"` with the new folder, and `codex plugin add agent-crew@agent-crew`. Codex asks you to approve the hooks again after every update. If you use native Codex roles, [install matching roles from the same checkout](#install-matching-codex-roles-from-this-checkout) even when the displayed versions match. To go back, register the saved marketplace source and reinstall its plugin. If the saved Codex setup used native roles, confirm that the restored roles match that plugin build and that the GitHub role can use the push-scope helper in that plugin. Keep a single active copy of Agent Crew in each client. Start a fresh session after either change.

If you already uninstalled with recording on, saved recordings expire after 30 days of inactivity and the hourly job then removes itself, unless the recording switch or database is damaged or macOS does not run the job. To delete them now, run this with `<client>` replaced by `codex` or `claude`.

```sh
"$HOME/.local/state/agent-crew-office/<client>/crew" disable --client <client> --delete-recordings
```

If the job stays loaded after its files are gone, stop it with `launchctl bootout gui/$(id -u)/com.belevtsev.agent-crew.office.<client>`. See [After uninstalling the plugin](visualizer.md#after-uninstalling-the-plugin).

## Install from a local marketplace

The checkout build creates `agent-crew-plugins.zip` alongside `install.sh` and `agent-crew.tar.gz`. The ZIP contains a local marketplace for both clients. Build it from the repository root with Python 3.11 or newer and the [development dependencies installed](#try-a-checkout). Use the [standalone installer](#inspect-and-install) or the [Codex release marketplace](#codex-release-marketplace) for a published release.

```sh
python3 tools/build.py --version "$(cat VERSION)" --output dist
```

Extract the ZIP into a fresh, persistent directory. Run these commands in the same shell from the repository root. Keep the extracted directory in place while either client uses the marketplace.

```sh
mkdir -p "$HOME/.local/share/agent-crew/marketplaces"
```

```sh
marketplace_dir=$(mktemp -d "$HOME/.local/share/agent-crew/marketplaces/agent-crew.XXXXXX")
```

```sh
unzip -q dist/agent-crew-plugins.zip -d "$marketplace_dir"
```

### Codex plugin and native roles

The plugin supplies the skills. The matching installer supplies the TOML definitions for the 14 named specialists. Preview the role setup first. On a profile installed with the standalone installer, the plan includes removal of previously managed loose skills so the plugin can take over. The installer backs up those files, leaves unmanaged skills alone, and reports modified managed files as conflicts unless you explicitly use `--replace`.

```sh
sh dist/install.sh --target codex --roles-only --bundle dist/agent-crew.tar.gz --dry-run
```

Register the marketplace and install the skills through Codex.

```sh
codex plugin marketplace add "$marketplace_dir/agent-crew-marketplace"
```

```sh
codex plugin add agent-crew@agent-crew
```

Apply the role setup with the installer and archive from the same build.

```sh
sh dist/install.sh --target codex --roles-only --bundle dist/agent-crew.tar.gz
```

```sh
sh dist/install.sh --target codex --roles-only --bundle dist/agent-crew.tar.gz --check
```

Add `--balanced` to the preview, install, and check commands if you want the installer to set and verify the coordinator's model and effort too. Start a fresh Codex session in a Git checkout, select **Agent Crew** in the `$` picker (or type `$agent-crew:agent-crew`), and try a read-only handoff.

```text
Ask lookup to find the README title. Return its file and line without editing.
```

Check the child session for the `lookup` role and compare its observed model and effort with the [role catalog](../README.md#balanced-role-catalog).

### Claude Code plugin

The plugin supplies the skills and all 14 named specialists. Start with a clean profile or [remove a previous standalone installation](#register-the-marketplace-and-install-the-plugin) before switching. The plugin's specialist definitions carry their own assignments.

```sh
claude plugin marketplace add "$marketplace_dir/agent-crew-marketplace"
```

```sh
claude plugin install agent-crew@agent-crew
```

From the target Git checkout, start a fresh session with Sonnet 5.6 High to coordinate the work.

```sh
claude --model claude-sonnet-5-6 --effort high
```

Start Agent Crew with `/agent-crew` (qualified `/agent-crew:agent-crew`). The coordinator assigns work to named specialists and reads their results. Each specialist uses the model and effort from its own definition.

```text
/agent-crew Ask agent-crew:lookup to find the README title. Return its file and line without editing.
```

Check the child session for the scoped role `agent-crew:lookup` on Haiku 5.5 at low effort.

### Undo plugin and role setup

For Codex, undo any native role setup before removing the plugin. Plugin removal can edit `config.toml`, which the installer checks against the configuration saved by `--balanced`. Use the installer from the role build you are undoing and the same profile and state directory. If you edited the configuration after installation, follow [the recovery instructions](#backups-and-recovery) before continuing.

```sh
sh dist/install.sh --target codex --rollback --dry-run
```

Confirm the preview shows the intended role transaction and expected files. Stop on unexpected changes.

```sh
sh dist/install.sh --target codex --rollback
```

When the matching rollback finishes, remove the plugin. If you installed only the plugin, start here.

```sh
codex plugin remove agent-crew@agent-crew
```

If you are restoring a previous marketplace plugin with native roles, use the roles restored for that build and confirm its GitHub role can use that plugin's push-scope helper before starting a fresh session.

For Claude Code, uninstall the plugin through the client.

```sh
claude plugin uninstall agent-crew@agent-crew
```

## Lightweight Claude directory plugin

The lightweight directory build from this checkout supplies one Agent Crew skill and 14 specialists. The [`claude-directory` branch](https://github.com/belevtsev/agent-crew/tree/claude-directory) tracks verified releases. Availability through the Claude directory depends on Anthropic’s review.

The directory package contains no scripts, hooks, mods, MCP servers, archives, or automatic downloads. [Launch Claude Code with Sonnet 5.6 High](#claude-code-plugin) to coordinate work through `/agent-crew`. The workflows use Claude’s native tools and your project’s existing checks. Git delivery pauses if the session cannot verify the exact candidate and the required Git safeguards. GitHub and Jira tasks use your existing tools and permissions and may send relevant project data to those services when authorized.

The directory listing is not live yet. The package is named `agent-crew`. The directory plugin and the local Claude Code plugin share the `agent-crew` name, so enable only one.

After installing the package from the Claude directory, try a read-only handoff in a new Claude Code session.

```text
/agent-crew Ask agent-crew:lookup to find the README title. Return its file and line without editing.
```

Ask `/agent-crew` to draw a diagram. The coordinator assigns `agent-crew:diagram-writer`. The specialist drafts Mermaid by default. On explicit request, it can update editable sources or use an already installed, trusted Archify renderer when available. For the bundled Archify runtime and Git and routing helpers, use the [offline installer](#try-a-checkout) or the [local Claude Code plugin](#claude-code-plugin).

## What changes

The standalone installer built from this checkout installs `agent-crew` plus 14 native specialist roles per selected client. The coordinator routes requests for a change, batch, audit, clarification, test-first work, or a diagram. Core drafts Mermaid diagrams by default; install the optional [addons](addons.md) (such as `--addon archify` for Archify 3.4.0) into `${XDG_DATA_HOME:-$HOME/.local/share}/agent-crew/addons/` when needed.

The public v2.3.0 release installs `coding-team`, `coding-teams`, `team-audit`, `archify`, `test-first`, and `clarify` plus 14 native specialist roles for each selected client. Its standalone installer places the renderer under the `archify` skill directory. The v2.3.0 Codex marketplace plugin supplies the six skills. Install its native specialists separately with the [matching roles-only installer](#match-the-native-roles-to-the-plugin). See the [diagram quick check](tools.md#archify-diagrams) for both standalone layouts and the rendering requirements.

If you already manage any of these skills, inspect the preview before installing. Differing files at managed paths require explicit replacement. Keep a separate copy of customizations you want to preserve. Rollback restores files the installer replaced.

The optional `--balanced` flag sets the main model and effort for Codex and Claude Code, and the main model for Gemini CLI. It changes no main setting in Cursor or Antigravity. Omit it to keep your current main session settings.

| Client | Skills | Specialists | With `--balanced` |
| --- | --- | --- | --- |
| Codex | `~/.agents/skills/` | `~/.codex/agents/*.toml` | `~/.codex/config.toml` gets `model = "gpt-6.1-terra"` and `model_reasoning_effort = "high"` |
| Claude Code | `~/.claude/skills/` | `~/.claude/agents/*.md` | `~/.claude/settings.json` gets `model` set to `claude-sonnet-5-6` and `modelSettings["claude-sonnet-5-6"].effortLevel` set to `high` |
| Gemini CLI (checkout build) | `~/.gemini/skills/` | `~/.gemini/agents/*.md` | `~/.gemini/settings.json` gets `model.name` set to `gemini-3.1-pro-preview` |
| Cursor (checkout build) | `~/.cursor/skills/` | `~/.cursor/agents/*.md` | No change |
| Antigravity (checkout build) | `~/.gemini/config/skills/` | `~/.gemini/config/agents/*.md` | No change |

The table shows default paths. The installer respects `CODEX_HOME`, `CLAUDE_CONFIG_DIR` and, in a checkout build, `GEMINI_CLI_HOME`. The installer always installs Codex skills in `~/.agents/skills/`. Codex also reads `$CODEX_HOME/skills`, so your own copy of a packaged skill there is a duplicate, which `--replace` does not override. Move the whole skill folder, not only `SKILL.md`, out of the skills directory and preview again. Preview to see the actual destinations. Resolve duplicate definitions in other discovery paths before installing.

For Claude Code, `--balanced` adds [a user rule](https://code.claude.com/docs/en/memory#organize-rules-with-clauderules) in the Claude configuration directory. The installer writes `rules/agent-crew.md`, which tells the coordinator to use each installed role’s own assignment, even if a general instruction favors one model. It leaves `CLAUDE.md` and unrelated agents alone. The main model uses [per-model effort](https://code.claude.com/docs/en/model-config#adjust-effort-level).

## Verify in fresh sessions

1. Run `--check` and `--list-roles` as shown above. Include `--balanced` to check the coordinator settings too. These commands inspect local files without invoking models.
2. Open a new session in each installed client. Check the model and effort in the client’s status or model controls. With `--balanced` in v2.3.0, expect **Terra 6.1 High** in Codex and **Sonnet 5.6 High** in Claude Code.
3. In a Git checkout, start Agent Crew and ask “Find the README title and return its file and line without editing.” For the checkout standalone build use `$agent-crew` in Codex or `/agent-crew` in Claude Code, Gemini CLI, Cursor or Antigravity. Use the [version-specific shortcuts](#published-v230-workflows) for v2.3.0. Check the child’s role and model in the client’s execution details where available.
4. Compare the observed settings with the role catalog for your installation. Project configuration, organization policy, environment variables, and explicit launch options can override user defaults. A missing observation leaves that setting unverified. [Role catalog](../README.md#balanced-role-catalog)

## Use the team by default

Select Agent Crew explicitly when you want it to coordinate the request. Use `$agent-crew` for standalone Codex, **Agent Crew** in the `$` picker for Codex plugins, and `/agent-crew` in Claude Code, Gemini CLI, Cursor or Antigravity. [Codex CLI 0.176.0 and later](https://learn.chatgpt.com/docs/build-skills) gives the model skill names and locations without descriptions, so it can miss a skill whose name does not match your request.

To avoid typing it, add this line to the project’s `AGENTS.md` for Codex or `CLAUDE.md` for Claude Code. For the other clients, use the instruction file named in the vendor's documentation.

```markdown
In the main session, use the Agent Crew skill for any change to behavior. Specialists follow their assignment and do not start it again.
```

You can also restore the descriptions in Codex. This is optional and affects every skill you have installed. Descriptions count toward the context budget of the skill list, and Codex shortens them first when the list is too long. Add it to `~/.codex/config.toml` and restart Codex. If you installed with `--balanced`, the installer recorded that file, and [rollback](#backups-and-recovery) stops until you undo the later edit.

```toml
[features]
omit_skill_descriptions = false
```

In interactive sessions Claude Code starts specialists in the background and continues when each one finishes. While fork mode is on, the coordinator cannot wait for one. To let the coordinator wait for a named specialist, [turn off fork mode](https://code.claude.com/docs/en/sub-agents#let-claude-wait-for-a-subagent) by setting `CLAUDE_CODE_FORK_SUBAGENT=0` before starting a new session. That allows waiting but does not force it, so ask for it when you need a result first. The setting also stops Claude Code from starting forks by itself. A `claude -p` run can wait already. It stops a background specialist ten minutes after the coordinator’s last turn unless you raise [`CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS`](https://code.claude.com/docs/en/headless#background-tasks-at-exit).

These settings come from the client documentation. They have not been tested with this package.

Optional [local live evaluation](live-evaluation.md) requires separate explicit approval and consumes model quota.

## Options

| Flag | Effect |
| --- | --- |
| `--target codex`, `--target claude`, `--target both` | Choose clients explicitly. `both` means Codex and Claude Code. Checkout builds also accept `gemini`, `cursor`, `antigravity`, `all` and comma-separated lists. The published v2.3.0 installer does not. Omit the flag to select the `codex` and `claude` executables found on `PATH`. |
| `--roles-only` | Install or check Codex roles for use with the plugin. Selects Codex when the target is omitted. |
| `--balanced` | Include the selected main settings and the Claude rule when applicable. |
| `--dry-run` | Preview installation or rollback and report conflicts. |
| `--list-roles` | Show native names, model, effort, purpose, file status, and dependency hints. |
| `--check` | Compare installed files with this release. |
| `--doctor` | Diagnose local client configuration and installed skills and roles. |
| `--probe-mcp` | With `--doctor`, start selected clients to query MCP status. |
| `--bundle PATH` | Use the matching local archive with the same digest check. |
| `--replace` | Back up and replace conflicting files at the resolved destinations. Review conflicts first. |
| `--rollback` | Restore each selected client to the state before its own latest installation or update. |
| `--version`, `--help` | Print the installer version or usage. |

## Backups and recovery

Receipts and backups are kept under `$XDG_STATE_HOME/agent-crew`, normally `~/.local/state/agent-crew`. **Keep this directory private.** Backups can contain sensitive settings and remain on disk after rollback. If installation is interrupted, repeat the same command to recover.

To undo an installation, use the same target selection, profile directories and state directory. Review the preview before applying the restore.

Each client goes back by its own last transaction, even if those came from different runs, so select only the clients you want to undo. If one of them has nothing to roll back, the command stops without changes.

```sh
sh install.sh --target both --rollback --dry-run
```

```sh
sh install.sh --target both --rollback
```

Rollback includes the settings changed by that transaction. If you later edited Codex’s `config.toml`, Claude Code’s `settings.json` or its managed delegation rule, or Gemini CLI’s `settings.json`, rollback stops before changing any selected client. Even `--replace` cannot override this protection.

For this conflict, the installer names the affected file and identifies the verified pre-install backup under the transaction’s `backup/` directory when one exists. The backup contains the preferences from **before installation**. The **installed state** is how the file looked immediately after installation. If the installer created the file, there is no prior copy and rollback removes it. If the backup is missing or damaged, preserve your edits and recover the original backup before retrying.

1. Save a separate, private copy of the edited file.
2. Undo only your later edits in place so the file matches its installed state. Keep the pre-install backup untouched. If you cannot reconstruct the installed state, stop and keep both copies.
3. Retry the rollback preview and then the rollback with the same targets and state directory.
4. Selectively reapply the changes you still want from your private copy.

### Uninstall a standalone setup

A rollback undoes one installation or update. After a single installation, one rollback removes everything the installer added and restores the files it replaced. Do this for each client, here with `claude`. Use the installer version you installed last, with the same profile and state directories.

```sh
sh install.sh --target claude --rollback --dry-run
```

```sh
sh install.sh --target claude --rollback
```

If you also installed updates, repeat both commands until the installer reports "There is no managed claude installation to roll back". For Codex, use `--target codex`. If a rollback stops at a settings file or the Claude delegation rule, follow the steps above. If it stops at a skill or role file that you edited, save a copy of that file and repeat the command with `--replace`.

The receipts and backups stay in the state directory, normally `~/.local/state/agent-crew`. They can hold copies of your earlier settings. Once every client that uses this directory is rolled back and you have checked your settings, you can delete it. Plugins have [their own removal steps](#replace-or-remove-the-plugin).

### Multiple profiles

The installer keeps one receipt history per client in each state directory. For independent installations of the same client, pair each configuration directory with a distinct `XDG_STATE_HOME`. Reuse the same pair for preview, installation, update, `--check` and rollback. Each state directory can hold one history for each client, so a fixed set of client profiles can share it when you use `--target both`, `--target all` or a list.

To set up a separate Claude Code work profile, run these commands in the same shell.

```sh
export CLAUDE_CONFIG_DIR="$HOME/.claude-work"
```

```sh
export XDG_STATE_HOME="$HOME/.local/state/agent-crew-work"
```

```sh
sh install.sh --target claude --balanced --dry-run
```

Review the plan, then apply it.

```sh
sh install.sh --target claude --balanced
```

For rollback, run `sh install.sh --target claude --rollback --dry-run` and then `sh install.sh --target claude --rollback` with the same two exports. Keep the state directory from every profile you still need to restore.

The same pairing applies to `CODEX_HOME` receipts. It does not separate skills, which always use `~/.agents/skills/`, so Codex profiles under one `HOME` share them. `--rollback` or `--roles-only` in one profile can remove those skills for every profile. Run the standalone installer for a profile that still needs them to restore them. If Gemini CLI or Cursor also uses this home folder, include it in `--target` for every Codex profile, for example `--target codex,gemini`. Otherwise the installer stops on the two shared files, and only `--replace` puts the Codex-only text back.
