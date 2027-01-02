# Releasing the skills

A maintainer authorizes a release of one reviewed commit on `main`. The deliverables are `install.sh` and `agent-crew.tar.gz`. The script pins the versioned archive URL and its SHA-256 digest. Keep the verification records and the tested pair together until public verification succeeds. Release validation runs without model calls or evaluation reports.

## 1. Review the candidate

1. Set `VERSION` to a new stable tag such as `v2.3.1`, higher than `PUBLISHED_VERSION`. Leave `PUBLISHED_VERSION` and the public examples unchanged until the new release passes public verification. Inspect the role table from `python3 tools/build.py --roster`.
2. Review the source, publishable paths and history. Check for private paths, accounts, transcripts, issue content, credentials and build output. Use separate correctness and failure-mode reviewers for changes affecting installation, publication, permissions or shared contracts. Both assess the same final tree. Record findings and resolutions.
3. Use a reviewed pull request. Require the **Validate** workflow to pass for the final pull request revision and the exact release commit on `main`. Its eight `test` jobs cover macOS and Linux, and its `webkit` job runs the browser office scenarios on macOS. A pull request into `main` that changes only `README.md`, `PRIVACY.md`, `PUBLISHED_VERSION` and `docs/*.md` runs a reduced selection in the `test` jobs and skips the WebKit scenarios. Every other pull request and every push to `main` runs everything.
4. Confirm public visibility and immutable releases, and that private vulnerability reporting is enabled for [SECURITY.md](../SECURITY.md). Check the repository, workflow logs and artifacts for private data. If a tag or asset points elsewhere, preserve it and investigate.

For an Archify addon update, verify the [pinned upstream source](../addons/archify/UPSTREAM.md), licenses, launcher digest, and clean installation on all five clients. Check the output with the addon renderer and a supported browser. Verify that custom skills, locally changed files, and rollback remain safe.

## 2. Verify the release candidate

Use a clean checkout of the reviewed commit and a Python environment outside that checkout. Install the development requirements and keep all build output outside the checkout. Run the offline suite and obtain independent verification and the applicable correctness and risk reviews on the final candidate. Resolve material findings and repeat the affected checks and reviews after changes.

```sh
python3 -m unittest discover -s tests -v
```

Run these commands in the same shell from the repository root. Confirm that the full commit SHA matches the approved candidate and that the latest push run of **Validate** passed for that SHA on `main`.

```sh
commit=$(git rev-parse HEAD)
```

```sh
version=$(cat VERSION)
```

```sh
out=$(mktemp -d)
```

```sh
python3 tools/build.py --version "$version" --output "$out/dist"
```

```sh
python3 tools/build.py --version "$version" --profile premium --output "$out/control"
```

```sh
python3 tools/release_gate.py preflight --commit "$commit" \
  --candidate "$out/dist" --baseline "$out/control"
```

Preflight requires the exact repository root and full SHA. It checks the index, working tree, untracked files and ignored evaluator inputs. It rebuilds both profiles from a clean export of that revision using its `VERSION`. Every Core member name and byte must match, including the license, role table, manifest and skill files. Installer and archive SHA-256 digests must match too. The optional Archify runtime is packaged separately as `agent-crew-addon-archify.tar.gz` and pinned in `install.sh`.

Each Core archive may contain at most 500 regular members, 2,000,000 compressed bytes and 8,000,000 expanded bytes. Duplicate entries are rejected. The installer and ordinary files each have a 1,000,000-byte limit and the role table 100,000 bytes.

The integrated visualizer plugin is not part of the release, but its browser office is part of **Validate**. If the `webkit` job fails, the workflow fails and the release workflow rejects the commit. Read the log first. After a runner outage, rerun the failed job in the same run. To reproduce a failure, run the scenarios on a Mac with an unlocked GUI session.

```sh
AGENT_CREW_WEBKIT_TEST=1 go -C visualizer test -timeout 20m -count=1 ./internal/viewer
```

CI does not cover real `launchd`. When the candidate changes `visualizer/`, run one cycle on a real Mac before approval, with the maintainer's approval and an unmodified build in the maintainer's own profile: turn recording on, record a session, wait for one scheduled cleanup run, turn recording off, and confirm that the job and recording folder are gone. Also uninstall with recording on and no saved recordings, and confirm that the job removes itself. Turning off deletes that client's recordings. Record what was not run as unverified.

## 3. Publish and verify

After release approval, confirm the working tree, reviewed commit and remote `main` tip still agree. Restrict dispatch and the `release` environment to trusted maintainers. Submit the full approved commit SHA.

Before dispatching a release that renames the Codex marketplace, check what a refresh does to an existing marketplace under the old name. Use a disposable `CODEX_HOME` and a local Git mirror of `codex-marketplace`. Add the current branch and install its plugin, then advance the mirror to the renamed catalog from the candidate build. First start Codex in that profile without running any marketplace command, and record whether the old plugin still loads. The client may refresh marketplaces by itself at startup, so record any warning. Then run `codex plugin marketplace upgrade` with the old marketplace name and record the result. Record which marketplace source type you tested, because a local mirror may not behave like the GitHub source. If the old plugin stops loading, do not dispatch until a maintainer accepts the impact and a migration notice is ready. The supported migration stays remove-then-add.

```sh
gh workflow run release.yml --repo belevtsev/agent-crew --ref main -f commit="$commit"
```

Validation pins the previous release tag from `PUBLISHED_VERSION` and both SHA-256 digests. It rejects missing, equal, newer or mismatched inputs. The draft records the previous installer source and digests in its release notes. When latest already names the candidate, a rerun must match the candidate tag commit and the previously recorded pins. Both public jobs receive the same pins and verify the previous downloads before running them.

The workflow matches the approved SHA to the dispatch SHA and current `main` tip, then checks the latest push validation for that commit. Validation rebuilds both profiles and runs deterministic preflight on that full SHA. Before uploading the candidate, it downloads and checks the pinned predecessor's installer and bundle. In disposable homes it rehearses default and balanced upgrades, repeat installs, preservation of custom preferences, missing Python, failed commit recovery, retry and rollback against the local candidate. After rollback it compares the restored inventory and checks the installation with the pinned predecessor installer. It also installs, checks and rolls back all five clients with `--target all`. [Predecessor rehearsal](../tools/verify_public.sh)

The publishing job checks the tag and uses the draft's release ID for uploads and readback. It allows time for GitHub to expose that ID, both server digests and the latest release. A rerun can finish an incomplete draft or recheck a matching release. The workflow preserves existing assets and requires both uploaded digests before publication. Immediately before making a draft public it rereads the latest stable release and checks its tag and both digests against the pinned predecessor. Resolve any drift before retrying. Use a single release path because GitHub reads and promotion are separate calls. Rerun all jobs together so each attempt uses its own validated artifact.

After promotion, GitHub must report `immutable: true` on the published release before the public checks can start. The workflow also requires this flag on the predecessor.

Separate macOS and Linux jobs check the latest and versioned URLs and both SHA-256 digests. In disposable profiles, they install Codex and Claude Code with and without `--balanced` and repeat both installs to verify idempotence. The balanced check verifies the native Codex and Claude Code model and reasoning settings, including the rule under `$CLAUDE_CONFIG_DIR/rules/agent-crew.md`. They also upgrade a disposable profile from the pinned predecessor. They also install all five clients with `--target all --balanced`, check them and roll them back. The jobs use stubs for client detection and fail if the installer starts a client or Python. [Public installation check](../tools/verify_public.sh)

Confirm both public jobs, the tag commit, release URL and download links before announcing a verified release. [Publication workflow](../.github/workflows/release.yml)

If public verification fails, identify the release as published with verification pending. Preserve the failed evidence and avoid further promotion. Changing which release is marked latest requires authorization. Publish a corrected version if the assets are wrong. Never move a published tag or silently replace its contents.

## 4. Update the public instructions

After both public jobs pass, use a separate documentation change to set `PUBLISHED_VERSION` to the verified tag. Wait for `directory-plugins` to finish before you merge that change. If it failed and a rerun can fix it, rerun the workflow first, because a full rerun is rejected once `main` has moved. If a rerun cannot fix it, merge the change anyway: a corrective release requires `PUBLISHED_VERSION` to name the latest release. Update every statement tied to the published version:

- In the [README](../README.md): the version table at the top, the published installer row in [Try it in a repository](../README.md#try-it-in-a-repository), the release link, skill count, the `--balanced` sentence about the published installer and the introduction to the role catalog.
- In the [install guide](install.md): the version paragraph at the top, the [setup table](install.md#choose-a-setup), the [verification commands](install.md#verify-the-download), the release page link, pinned curl command, and archive name in [Inspect and install](install.md#inspect-and-install), the [update paragraph](install.md#update-a-standalone-setup), the public skill inventory, the paths in [What changes](install.md#what-changes), the state directory in [Backups and recovery](install.md#backups-and-recovery) and the expected models in [Verify in fresh sessions](install.md#verify-in-fresh-sessions).
- In the [role reference](roles.md): the Balanced package sentence and the plugin role names.
- For each client the release now supports: remove the wording that limits it to checkout builds, in the [README](../README.md), [install guide](install.md) and [tools guide](tools.md). If you rename the [additional clients heading](install.md#additional-clients-in-checkout-builds), update the links to it here and at the top of the install guide.

Link role catalogs to the [current README catalog](../README.md#balanced-role-catalog), not to a tagged README, which is written before publication. Remove wording that calls the release unpublished. Keep the latest download link stable. Finally, search the README and `docs/` for the previous version and keep only historical references. Also search them for `checkout`, which finds limits that name no version.

Released packages link to three install guide headings on `main`: [Match the native roles to the plugin](install.md#match-the-native-roles-to-the-plugin), [Install from a local marketplace](install.md#install-from-a-local-marketplace) and [Lightweight Claude directory plugin](install.md#lightweight-claude-directory-plugin). Keep those headings.

Update the marketplace instructions only after `directory-plugins` passes, because they depend on the branch that job pushes. Update the commands for adding, installing, upgrading and listing, which use plugin `agent-crew@agent-crew` and marketplace `agent-crew`. In the same step, update the version and archive name in the [role setup](install.md#match-the-native-roles-to-the-plugin), which is `agent-crew.tar.gz`, and the instruction to reinstall the matching roles after a refresh, because they must match the plugin version that the branch serves. Also remove or update any path that depends on the branch still serving an earlier version.

Run the tests for [documentation-only changes](../AGENTS.md#documentation-only-changes) and check the public examples against the verified bundle. This change advances the instructions for the next checkout. Keep the published tag and evidence attached to their original commit.

## 5. Update the plugin directories

The `directory-plugins` job rebuilds the balanced packages after publication and both public installer checks pass. Before exposing the Codex ZIP and again before pushing the plugin branches, it verifies public visibility, the latest published stable version, its immutable status, the tag commit and both installer asset digests.

The job transforms only the Claude directory package into the [guidance-only variant](install.md#lightweight-claude-directory-plugin) named `agent-crew`. Keep text files below 256 KiB each and the PNG icon below 5 MiB. Review the package against Anthropic’s submission checklist and pass Claude Code’s `plugin validate --strict --profile directory` before pushing. Portal acceptance depends on Anthropic’s review. [Anthropic pre-submission checklist](https://claude.com/docs/plugins/pre-submission-checklist)

After Claude validation, one atomic push updates `codex-marketplace` and `claude-directory`. The workflow creates missing branches from the generated files and reuses the existing commit when a branch already matches. A rejected push leaves both branches at their previous versions. Resolve the cause and rerun the same verified release.

**Claude.** Set the submission source to `belevtsev/agent-crew` on branch `claude-directory` and leave the plugin path empty to select the branch root. If an existing submission tracks `main`, update the branch after the first verified release. Complete the portal's GitHub ownership and compliance steps. After first publication, Claude scans the tracked branch on a schedule. Only the manually dispatched release workflow advances the branch after confirming the new release is the current public stable version. Claude offers a separate opt-in to auto-publish passing updates. [Claude directory instructions](https://claude.com/docs/plugins/submit)

**Codex.** The [Git marketplace](install.md#codex-release-marketplace) serves the catalog at `.agents/plugins/marketplace.json` and the plugin at `plugins/codex/`. Users who register the branch can refresh it after each release under the same marketplace name. For the public OpenAI directory, upload the matching ZIP from the `codex-directory-<version>` workflow artifact through the Plugins dashboard. [OpenAI directory instructions](https://developers.openai.com/plugins/deploy/submission)
