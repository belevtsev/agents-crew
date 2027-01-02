# Rendering diagrams with the Archify addon

For draft-only or read-only work, return a draft in the response without writing files or running a renderer.

For rendering, use the absolute path to the [launcher](../bin/archify.mjs) installed under `${XDG_DATA_HOME:-$HOME/.local/share}/agent-crew/addons/archify/bin/archify.mjs` in place of `<cli>`. Run it from the assigned checkout with Node.js 18 or newer and `tar`. This addon bundles Archify 3.4.0 by tt-a1i. See the [distribution notes](../UPSTREAM.md) for source and notices.

1. Confirm the question, audience, evidence and allowed outputs. Read existing diagram sources and project conventions.
2. Choose the simplest diagram type that shows the relevant paths. Use `node "<cli>" guide --draft <type>` for its schema and examples. Use `node "<cli>" --reference references/repository-authoring.md` for repository-backed diagrams. Link to evidence from the confirmed source revision.
3. Keep an editable `.archify.json` in scope, along with its outputs and sidecars. Check the main and failure paths, arrow directions and labels. Preserve existing user edits.
4. For showcase HTML, run `node "<cli>" finalize <type> <source.archify.json> <output.html> --quality showcase --json`. Add `--repo-root <checkout>` for repository-backed evidence. Check the exit status and receipt.
5. For SVG, run `node "<cli>" export-svg <type> <source.archify.json> <output.svg> --theme light --quality showcase --json` with the same source. Use `--theme dark` for a dark export. The launcher has no native PNG export. Report a requested PNG as outstanding unless an available, authorized renderer produces it.
6. Inspect the output at its intended size. If the browser is unavailable, use `validate` and `render` when permitted and report the visual check as unverified. Return the source and requested exports with the evidence and remaining gaps.
