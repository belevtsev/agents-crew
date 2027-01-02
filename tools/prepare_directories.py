"""Prepare public directory packages from the balanced Agent Crew marketplace build."""

import argparse
import json
from pathlib import Path, PurePosixPath
import re
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

if __package__:
    from . import build, claude_directory
else:
    import build
    import claude_directory

ROOT = Path(__file__).resolve().parents[1]
REPOSITORY = "https://github.com/belevtsev/agent-crew"
DISPLAY_NAME = "Agent Crew"
DESCRIPTION = (
    "Coordinate software changes with specialist agents. Plan and implement a change, "
    "run independent verification and code review, coordinate multiple stories in Git "
    "worktrees, or run a read-only audit."
)
SERVICE_DATA = (
    "The GitHub and Jira workflows use your existing client connections or command-line "
    "tools when requested, and those actions can send relevant data to those services. "
    "Agent Crew includes no hosted backend, MCP server, or telemetry collector."
)
LOCAL_TOOLS = (
    "The workflows can use Git, the local shell, Node.js, and your project's tests. "
    f"{SERVICE_DATA}\n\n"
    "Diagram Writer drafts editable Mermaid by default. Optional Archify 3.4.0 rendering "
    "is available through the `archify` addon (`install.sh --addon archify`). "
    f"See the [addon guide]({REPOSITORY}/blob/main/docs/addons.md)."
)


def marketplace_files(archive: ZipFile, client: str) -> dict[str, bytes]:
    prefix = f"agent-crew-marketplace/plugins/{client}/"
    files = {}
    for entry in archive.infolist():
        if not entry.filename.startswith(prefix):
            continue
        name = entry.filename.removeprefix(prefix)
        path = PurePosixPath(name)
        if (
            path.is_absolute() or path.as_posix() != name or ".." in path.parts
            or any(part == ".git" for part in path.parts)
            or name in files or entry.external_attr >> 16 != 0o100644
        ):
            raise ValueError(f"unexpected marketplace entry: {entry.filename}")
        files[name] = archive.read(entry)
    return files


def listing(archive: ZipFile, client: str, version: str, commit: str, icon: bytes) -> dict[str, bytes]:
    files = marketplace_files(archive, client)
    manifest_path = f".{client}-plugin/plugin.json"
    manifest = json.loads(files[manifest_path])
    if manifest["name"] != "agent-crew" or manifest["version"] != version.removeprefix("v"):
        raise ValueError(f"{client} manifest does not match {DISPLAY_NAME} {version}")
    if client == "claude":
        files = claude_directory.instructions(files, manifest)
    docs = f"{REPOSITORY}/blob/main/docs/install.md"
    support = f"{REPOSITORY}/issues"
    manifest.update(
        homepage=REPOSITORY,
        keywords=["coding", "review", "testing", "subagents", "orchestration"],
    )
    if client == "codex":
        local_tools = LOCAL_TOOLS
        setup = (
            "Use Agent Crew in a local Codex session with a Git checkout. The plugin installs "
            "one workflow entry. Workflows that dispatch named specialists also require the "
            "matching role-only setup and a fresh Codex session. Setup uses a POSIX shell "
            "on macOS or Linux."
        )
        manifest.update(
            requires_local_executor=True,
            interface={
                "displayName": DISPLAY_NAME,
                "shortDescription": "Coordinate coding teams",
                "longDescription": f"{DESCRIPTION} {setup}",
                "developerName": manifest["author"]["name"],
                "category": "Developer Tools",
                "capabilities": ["Coding workflows", "Independent review", "Read-only audits"],
                "websiteURL": REPOSITORY,
                "supportURL": support,
                "defaultPrompt": "Audit this repository's agent setup without editing.",
                "brandColor": "#BC451F",
                "composerIcon": "./icon.png",
                "logo": "./icon.png",
            },
        )
        quick_start = (
            f"Download `install.sh` and `agent-crew.tar.gz` from [{DISPLAY_NAME} {version}]"
            f"({REPOSITORY}/releases/tag/{version}). Preview the role setup first.\n\n"
            "```sh\n"
            "sh install.sh --target codex --roles-only --bundle agent-crew.tar.gz --dry-run\n"
            "```\n\n"
            "If the preview looks correct, install the roles and start a fresh session.\n\n"
            "```sh\n"
            "sh install.sh --target codex --roles-only --bundle agent-crew.tar.gz\n"
            "```\n\n"
            f"Choose **Agent Crew** in the `$` menu or enter `${build.PLUGIN_SKILL}` with your request.\n\n"
            f"[Setup and verification]({docs}#match-the-native-roles-to-the-plugin)"
        )
    else:
        local_tools = (
            "The plugin includes no hooks, executable helpers or automatic downloads. "
            "Diagrams default to editable Mermaid source and need no renderer. "
            "Archify rendering is optional and requires an existing, trusted installation "
            f"and your explicit authorization. See the [diagram guide]({build.SKILL_DIR}/references/archify.md).\n\n"
            "Workflows can use Git, the local shell and your project's tests. "
            f"{SERVICE_DATA}"
        )
        setup = (
            "The plugin supplies one workflow entry and fourteen named specialists. Use Claude Code "
            "in a Git checkout for the full coding, verification, and review workflows. "
            "Local tools and specialist roles depend on the Claude surface and session."
        )
        manifest.update(
            displayName=DISPLAY_NAME,
            icon="./icon.png",
            documentationUrl=f"{docs}#lightweight-claude-directory-plugin",
            supportUrl=support,
            privacyPolicyUrl=f"{REPOSITORY}/blob/main/PRIVACY.md",
        )
        quick_start = (
            "Start a fresh Claude Code session in a Git checkout and try a read-only handoff.\n\n"
            "```text\n"
            "/agent-crew Ask agent-crew:lookup to find the README title without editing.\n"
            "```\n\n"
            f"You can also use `/{build.PLUGIN_SKILL}`.\n\n"
            f"[Setup and verification]({manifest['documentationUrl']})"
        )
    files[manifest_path] = (json.dumps(manifest, indent=2) + "\n").encode()
    files["icon.png"] = icon
    files["README.md"] = (
        f"# {DISPLAY_NAME}\n\n{DESCRIPTION}\n\n{setup}\n\n"
        f"## Getting started\n\n{quick_start}\n\n"
        f"## Local tools and data\n\n{local_tools}\n\n"
        f"[Source]({REPOSITORY}/tree/{commit}) · [Support]({support})\n"
    ).encode()
    if client == "claude":
        claude_directory.validate(files)
    return files


def write_files(root: Path, files: dict[str, bytes]) -> None:
    for name, data in files.items():
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)


def prepare(package: Path, output: Path, version: str, commit: str) -> None:
    if not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", version):
        raise ValueError("expected vMAJOR.MINOR.PATCH")
    if not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", commit):
        raise ValueError("expected a full commit SHA")

    brand = ROOT / "docs/brand"
    codex_icon = (brand / "agent-crew-codex-icon.png").read_bytes()
    claude_icon = (brand / "agent-crew-icon.png").read_bytes()
    catalog_path = ".agents/plugins/marketplace.json"
    with ZipFile(package) as archive:
        codex = listing(archive, "codex", version, commit, codex_icon)
        claude = listing(archive, "claude", version, commit, claude_icon)
        catalog = archive.read("agent-crew-marketplace/" + catalog_path)
    marketplace = json.loads(catalog)
    plugin, = marketplace["plugins"]
    if (
        marketplace["name"] != "agent-crew"
        or plugin["name"] != "agent-crew"
        or plugin["source"] != {"source": "local", "path": "./plugins/codex"}
    ):
        raise ValueError("unexpected Codex marketplace entry")

    output.mkdir(parents=True, exist_ok=False)
    with ZipFile(output / f"agent-crew-codex-{version}.zip", "w") as archive:
        for name, data in sorted(codex.items()):
            entry = ZipInfo(name)
            entry.create_system = 3
            entry.external_attr = 0o100644 << 16
            archive.writestr(entry, data, compress_type=ZIP_DEFLATED)
    # The Git marketplace serves the same plugin files as the directory ZIP.
    write_files(output / "codex", {catalog_path: catalog})
    write_files(output / "codex/plugins/codex", codex)
    write_files(output / "claude", claude)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--commit", required=True)
    args = parser.parse_args()
    prepare(args.package, args.output, args.version, args.commit)


if __name__ == "__main__":
    main()
