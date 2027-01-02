# Editable diagrams and optional Archify rendering

For draft-only or read-only work, return a draft in the response without writing files or running a renderer.

Core Agent Crew drafts readable Mermaid diagrams by default and bundles no renderer runtime. When the optional **Archify addon** is installed (`install.sh --addon archify`), its launcher lives at `${XDG_DATA_HOME:-$HOME/.local/share}/agent-crew/addons/archify/bin/archify.mjs` with its detailed guide at `${XDG_DATA_HOME:-$HOME/.local/share}/agent-crew/addons/archify/references/archify.md`.

1. Confirm the question, audience, evidence and allowed outputs. Read existing diagram sources and project conventions.
2. For a new diagram, draft Mermaid unless the user requests Archify or another format. Preserve existing `.archify.json` sources and never overwrite them with Mermaid.
3. For Archify rendering when the addon is installed, pass the absolute path to the addon launcher in place of `<cli>` and run it from the assigned checkout with Node.js 18 or newer and `tar`. Use `node "<cli>" guide --draft <type>` for schema/examples and `node "<cli>" --reference references/repository-authoring.md` for repository-backed diagrams.
4. Keep an editable `.archify.json` in scope, along with its outputs and sidecars. Check the main and failure paths, arrow directions and labels. Preserve existing user edits.
5. For showcase HTML, run `node "<cli>" finalize <type> <source.archify.json> <output.html> --quality showcase --json` (add `--repo-root <checkout>` for repository-backed evidence). For SVG, run `node "<cli>" export-svg <type> <source.archify.json> <output.svg> --theme light --quality showcase --json` (`--theme dark` for dark). The launcher has no native PNG export.
6. Inspect rendered output at its intended size. If the addon or browser is unavailable, deliver the editable draft and report rendering or visual checks as unverified. Never install, download, or update a renderer implicitly.
