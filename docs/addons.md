# Agent Crew Addons

Agent Crew ships a small, self-contained **Core** (`agent-crew.tar.gz`) containing only the coordinator skill, specialist role prompts, client settings, and offline scripts. Heavy runtimes, platform-specific desktop integrations, and opt-in learning capabilities are packaged as separate **addons** under `addons/<id>/`.

## Core vs. Addons

| Layer | Purpose | Default install |
| --- | --- | --- |
| **Core** | Coordinator skill, specialist roles, review/verification workflow, multi-client installers, offline doctor | Always installed (`agent-crew.tar.gz`) |
| **Addons** (`addons/<id>/`) | Optional capabilities with independent runtimes, UIs, or opt-in state | Installed only when requested (`--addon <id>`) |

Installed addons live in a single shared directory across all clients so heavy runtimes are never duplicated per client:

- **Installed addon files:** `${XDG_DATA_HOME:-$HOME/.local/share}/agent-crew/addons/<id>/`
- **Addon receipts, backups, and locks:** `${XDG_STATE_HOME:-$HOME/.local/state}/agent-crew/addons/<id>/`

Addon receipts and rollback snapshots are isolated from Core. Rolling back an addon (`--addon <id> --rollback`) never modifies Core roles, skills, or client settings, and rolling back Core never deletes addon data.

## Addon Manifest (`addon.toml` v1)

Every addon declares its metadata and boundaries in `addons/<id>/addon.toml`:

```toml
api_version = 1
id = "example"
name = "Example Addon"
description = "Short one-line summary of the optional capability."
clients = ["codex", "claude"]
platforms = ["linux", "darwin"]

[capabilities]
opt_in_required = false
mcp_server = false
hooks = []

[install]
kind = "archive"
shared_dir = "addons/example"
# Optional companion skill directory inside the addon root:
# skill_dir = "skills/agent-crew-example"
# Optional external source directory for compiled/plugin-bundle addons:
# source_dir = "visualizer"

[doctor]
# Optional offline check script relative to the addon root:
command = "bin/doctor.sh"
```

### Schema rules

- `api_version`: Must be `1`.
- `id`: Lowercase identifier (`[a-z][a-z0-9-]*`) matching the directory name under `addons/`.
- `clients`: Non-empty list from `codex`, `claude`, `gemini`, `cursor`, `antigravity`.
- `platforms`: Non-empty list from `linux`, `darwin`, `darwin-arm64`, `darwin-x86_64`, `linux-x86_64`, `linux-arm64`.
- `[capabilities]`:
  - `opt_in_required`: Boolean. When `true`, the addon must stay inactive until the user or repository explicitly enables it.
  - `mcp_server`: Boolean. Declares whether the addon exposes a local MCP server.
  - `hooks`: List of neutral lifecycle events this addon consumes.
- `[install]`:
  - `kind`: `"archive"` (built into `agent-crew-addon-<id>.tar.gz` and installed via `install.sh --addon <id>`) or `"plugin-bundle"` (packaged with client plugin bundles, such as macOS desktop binaries).
  - `shared_dir`: Must equal `"addons/<id>"`.
  - `skill_dir`: Optional companion skill directory (`skills/<skill-name>`) containing `SKILL.md`, installed into selected target clients alongside the shared addon directory.
  - `source_dir`: Optional repository-relative source path when the addon wraps a compiled module (for example `visualizer`).
- `[doctor]`:
  - `command`: Optional relative path to an offline check script inside the addon root.

## Neutral Lifecycle Events

Addons integrate with Core through a small set of client-neutral lifecycle events rather than hardcoding client-specific prose into Core prompts:

| Event | When it fires |
| --- | --- |
| `workflow.enrolled` | A session enters the Agent Crew workflow or updates its live task roster. |
| `plan.published` | A workflow plan or task breakdown is published for execution. |
| `candidate.verified` | An independent verification pass finishes on a candidate change. |
| `review.completed` | An independent review pass completes with findings or approval. |
| `repair.succeeded` | A failure or review finding is repaired and re-verified. |

## Privacy & Safety Guarantees

- Core never executes, downloads, or requires any addon unless the user explicitly installs it.
- Opt-in addons (`opt_in_required = true`) perform zero writes and stay inactive on read-only tasks until explicitly enabled.
- Addon archives are deterministic (`manifest.tsv` with SHA-256 digests for every member) and verified before extraction.
- Addon diagnostics run offline without contacting external services or printing private configuration values.

## Installing and Managing Addons

List available addons in a release or local build:

```sh
sh install.sh --list-addons
```

Install an addon alongside Core (or onto an existing Core installation) using a local addon archive:

```sh
sh install.sh --target claude --addon archify --addon-bundle dist/agent-crew-addon-archify.tar.gz
```

Check installed Core and addons offline:

```sh
sh install.sh --target claude --doctor
```

Roll back a single addon without touching Core:

```sh
sh install.sh --target claude --addon archify --rollback
```

## Available Addons

- **`archify`** (`addons/archify/`): Bundled Node.js runtime and launcher for rendering rich Excalidraw and PNG architecture diagrams. Core defaults to lightweight editable Mermaid diagrams when `archify` is not installed.
- **`pixel-office`** (`addons/pixel-office/`): Optional macOS (`darwin-arm64`) local MCP server and desktop visualizer packaged as integrated Codex and Claude Code plugins.
- **`learning`** (`addons/learning/`): Opt-in, governed per-project lesson store with immutable versioned drafts, executable verification binding, risk-tiered approval, and outcome tracking. Never mutates Core prompts.
