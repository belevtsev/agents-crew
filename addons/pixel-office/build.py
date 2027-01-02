#!/usr/bin/env python3
"""Build the Pixel Office addon marketplace plugins for macOS arm64."""

from __future__ import annotations

import argparse
import io
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[2]
TOOLS_DIR = ROOT / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import addons as addon_registry
import build as release


ADDON_ID = "pixel-office"
MARKETPLACE = "agent-crew-integrated-macos-arm64"
RELEASE_MARKETPLACE = "agent-crew-marketplace/"
# Maps neutral addon lifecycle events declared in addon.toml to client MCP tools.
LIFECYCLE_TOOLS = {
    "workflow.enrolled": {
        "codex": "mcp__agent_crew__begin",
        "claude": "mcp__plugin_agent-crew_agent_crew__begin",
    },
    "plan.published": {
        "codex": "mcp__agent_crew__plan",
        "claude": "mcp__plugin_agent-crew_agent_crew__plan",
    },
}
BEGIN_TOOL = LIFECYCLE_TOOLS["workflow.enrolled"]
PLAN_TOOL = LIFECYCLE_TOOLS["plan.published"]
COMMON_HOOKS = ("SessionStart", "SessionEnd", "PreToolUse", "PostToolUse", "SubagentStart",
                "SubagentStop", "Stop")
HOOKS = {
    "codex": (*COMMON_HOOKS, "PostModelRequest"),
    "claude": (*COMMON_HOOKS, "PostToolUseFailure"),
}
NATIVE_ONLY_ROLE = "jira_writer"
OFFICE_SETUP = {
    "codex": (
        "Open Agent Crew's plugin settings, turn on Visualization, and choose Open pixel office. "
        "Start a fresh Agent Crew chat after turning on Visualization. "
        "If Codex requests hook approval, review Agent Crew's hooks with `/hooks`."
    ),
    "claude": (
        "Run `/agent-crew-office` to manage Visualization and open the pixel office. "
        "Start a fresh Agent Crew chat after turning on Visualization."
    ),
}
WORKFLOW_SETUP = {
    "codex": f"Choose **Agent Crew** in the `$` menu or enter `${release.PLUGIN_SKILL}` with your request.",
    "claude": f"Run `/agent-crew` or `/{release.PLUGIN_SKILL}` with your request.",
}
CODEX_DISPATCH = """Use Codex `spawn_agent`. Prefer the exact named native role when it is available. Pass
the handoff with `fork_turns="none"`. Omit `model` and `reasoning_effort` to use the
role's native settings. Confirm the tools and settings required for the assignment.

If the named native role is unavailable, use the built-in agent for eligible roles. Pass
`fork_turns="none"`, the role's `model` and `reasoning_effort` from the [role table](roles.tsv)
and, if the tool offers them, `agent_type="default"` and
`task_name="agent_crew_<canonical_role>__<label>"`. Use a new label of 1–40 lowercase
letters, digits or underscores each time. Start the message with the exact line
`Agent Crew role: <canonical_role>`. Replace each placeholder with the canonical role ID.
Then give the absolute path of `roles/<canonical_role>.md` beside this reference, to be read
in full before any work, and the scoped handoff. Paste the full text only if the agent cannot
read the file. If the client refuses or lacks the model or effort setting, hold `architect`,
`reviewer` and `risk_reviewer` until the user approves the settings that would apply.
Tell the user which assignment used the built-in fallback. Report its actual model and effort
when confirmed by the client and mark unknown values as unavailable.
Keep the permissions and action limits in the role and handoff.
Hold the assignment if the built-in agent cannot meet a required boundary. For
`jira_writer`, hold when the named role is unavailable because the assignment requires
shell, apps and plugins to be disabled.

Await each final result before dependent work, without duplicates. If the client
cannot wait, end the turn and continue on its completion notice. On timeout check
status and wait again while it runs. If stuck, stop it. If it ended without a result,
inspect partial work and start one replacement. Free finished slots and retry capacity
refusals once."""


def addon_spec() -> addon_registry.AddonSpec:
    spec = addon_registry.load_addon(ADDON_ID, addons_dir=ROOT / "addons", repo_root=ROOT)
    required_hooks = set(LIFECYCLE_TOOLS)
    if not required_hooks.issubset(spec.hooks):
        raise ValueError(f"{ADDON_ID} addon.toml must declare hooks {sorted(required_hooks)}")
    if not spec.source_dir:
        raise ValueError(f"{ADDON_ID} addon.toml must declare install.source_dir")
    return spec


def json_file(value: dict) -> bytes:
    return (json.dumps(value, indent=2) + "\n").encode()


def add_enrollment(contents: bytes, client: str) -> bytes:
    text = contents.decode()
    heading = re.search(r"^# .+\n", text, re.MULTILINE)
    if heading is None:
        raise ValueError("expected a skill heading before adding workflow enrollment")
    enrollment = (
        "\nWhen the top-level coordinator selects an Agent Crew workflow for the request, "
        f"call `{BEGIN_TOOL[client]}` with `{{}}` once if the tool is available. "
        "Reuse that enrollment on later turns and when switching guides in the same workflow. "
        "Skip enrollment in delegated agents and unrelated tasks. "
        "Continue the workflow if the tool is missing, recording is disabled, or the call fails.\n"
    )
    plan = (
        "\nOnly the top-level Coordinator publishes an actual workflow plan. "
        "After `begin` returns an `agent-crew:enrollment-accepted:v1:` receipt "
        "or says this session is already recorded, "
        "publish the first snapshot as soon as a plan is available, including when it is created after enrollment. "
        f"Use `{PLAN_TOOL[client]}` if available. "
        "Send only `revision`, a positive, increasing safe integer for the enrolled thread, "
        "and `steps`, the complete ordered snapshot of 1–12 steps. "
        "Each step has a single-line `title` of at most 80 Unicode characters and a `status` "
        "of `pending`, `in_progress`, `completed`, `blocked`, or `skipped`. "
        "Write short titles without commands, excerpts, or private details. "
        "Use the receipt or reported revision only to recognize enrollment. "
        "Always send a revision higher than the last accepted one. "
        "Send the complete snapshot again on step status changes, other meaningful changes and completion. "
        "Skip publishing in delegated agents, when recording is disabled, after failed enrollment, "
        "or when there is no plan or the plan cannot fit safely. "
        "Continue the workflow if publishing is unavailable or fails.\n"
    )
    return (text[:heading.end()] + enrollment + plan + text[heading.end():]).encode()


def replace_text(files: dict[str, bytes], path: str, original: str, replacement: str) -> None:
    text = files[path].decode()
    if text.count(original) != 1:
        raise ValueError(f"expected one matching section in {path}")
    files[path] = text.replace(original, replacement).encode()


def package_codex_routing(files: dict[str, bytes], payload: dict[str, bytes]) -> None:
    skill = f"plugins/codex/{release.SKILL_DIR}"
    references = f"{skill}/references"
    handoff = f"{references}/assignments.md"
    dispatch = [paragraph for paragraph in files[handoff].decode().split("\n\n")
                if paragraph.startswith("Use Codex `spawn_agent`")]
    if len(dispatch) != 1:
        raise ValueError(f"expected one shared dispatch section in {handoff}")
    replace_text(files, handoff, dispatch[0], CODEX_DISPATCH)
    for role in release.roles():
        if role != NATIVE_ONLY_ROLE:
            spec = tomllib.loads(payload[f"codex/agents/{role}.toml"].decode())
            files[f"{references}/roles/{role}.md"] = spec["developer_instructions"].encode()
    replace_text(
        files, f"{skill}/SKILL.md", "[Dispatch native subagents]", "[Dispatch specialists]",
    )
    replace_text(
        files, f"{skill}/SKILL.md", "If unavailable, report it and hold.",
        "If neither dispatch route can perform the assignment, report it and hold.",
    )
    replace_text(
        files, f"{references}/audit.md",
        "Keep the role's configured model and effort. Report a substitution or unavailable role "
        "and hold the affected work unless the user approves a substitute.",
        "Use the [assignment rules](assignments.md) for each role. "
        "Report the actual model and effort and hold when the required boundaries cannot be met.",
    )
    replace_text(
        files, f"{references}/review-policy.md",
        "Hold model or effort substitutions until rerun as configured or granted specific user approval.",
        "Apply the [assignment rules](assignments.md) when a native role is "
        "unavailable. Preserve the policy's role and separation requirements when using fallback. Hold native model "
        "or effort substitutions until rerun as configured or granted specific user approval.",
    )
    replace_text(
        files, f"{references}/review-policy.md", "Hold if the required writer is unavailable.",
        "If the required writer is unavailable, apply the [assignment rules](assignments.md) "
        "and hold only when they require it.",
    )
    replace_text(
        files, f"{references}/findings.md", "Hold the affected repair when its required writer is unavailable.",
        "If the required writer is unavailable, apply the [assignment rules](assignments.md) "
        "and hold the affected repair only when they require it.",
    )


def package_client(files: dict[str, bytes], client: str, binary: bytes, source_dir: str) -> None:
    root = f"plugins/{client}"
    manifest_path = f"{root}/.{client}-plugin/plugin.json"
    manifest = json.loads(files[manifest_path])
    manifest["mcpServers"] = "./.mcp.json"
    server = {"type": "stdio", "args": ["mcp", "--client", client]}
    if client == "codex":
        manifest.update(hooks="./hooks/hooks.json", requires_local_executor=True)
        server.update(command="./bin/crew", cwd=".")
        plugin_root = "${PLUGIN_ROOT}"
    else:
        plugin_root = "${CLAUDE_PLUGIN_ROOT}"
        server["command"] = f"{plugin_root}/bin/crew"
    command = f'"{plugin_root}/bin/crew" hook --client {client}'
    hooks = {"hooks": {}}
    for event in HOOKS[client]:
        timeout = 3 if client == "codex" and event == "SessionEnd" else 5
        hooks["hooks"][event] = [{"hooks": [{"type": "command", "command": command, "timeout": timeout}]}]
    if client == "claude":
        hooks["modules"] = ["./register.js"]
        files[f"{root}/hooks/register.js"] = release.read(
            release.ROOT / source_dir / "internal/claudemod/register.js",
        ).encode()
    package_listing(files, client, root, manifest)
    files[manifest_path] = json_file(manifest)
    files[f"{root}/.mcp.json"] = json_file({"mcpServers": {"agent_crew": server}})
    files[f"{root}/hooks/hooks.json"] = json_file(hooks)
    files[f"{root}/bin/crew"] = binary
    repository = manifest["repository"]
    files[f"{root}/README.md"] = (
        "# Agent Crew with visualization\n\n"
        f"{WORKFLOW_SETUP[client]} "
        "The macOS arm64 plugin bundles its workflow recording executable. "
        "Agent Crew workflows also run with recording off.\n\n"
        f"{OFFICE_SETUP[client]}\n\n"
        f"[Local installation]({repository}/blob/main/docs/install.md#agent-crew-with-visualization)\n"
        f"[Visualization guide]({repository}/blob/main/docs/visualizer.md)\n"
    ).encode()
    if client == "codex":
        files[f"{root}/README.md"] += (
            b"\nCodex uses the installed named roles when available. The bundled role instructions "
            b"let built-in agents perform eligible assignments with their actual model and effort. "
            b"Jira drafting requires the native `jira_writer` role with its tool restrictions.\n"
        )
    path = f"{root}/{release.SKILL_DIR}/SKILL.md"
    files[path] = add_enrollment(files[path], client)


def package_listing(files: dict[str, bytes], client: str, root: str, manifest: dict) -> None:
    if client == "codex":
        source = "agent-crew-codex-icon.png"
        manifest["interface"] = {
            "displayName": "Agent Crew",
            "shortDescription": "Coordinate coding teams",
            "longDescription": (
                f"{manifest['description']} In a compatible desktop host, open Agent Crew's plugin "
                "settings, turn on Visualization, and choose Open pixel office."
            ),
            "developerName": manifest["author"]["name"],
            "category": "Developer Tools",
            "logo": "./icon.png",
            "composerIcon": "./icon.png",
            "brandColor": "#BC451F",
        }
    else:
        source = "agent-crew-icon.png"
        manifest.update(displayName="Agent Crew", icon="./icon.png")
        manifest["description"] += " Use /agent-crew-office to manage Visualization and see the pixel office."
        path = ".claude-plugin/marketplace.json"
        catalog = json.loads(files[path])
        catalog["plugins"][0]["description"] = manifest["description"]
        files[path] = json_file(catalog)
    icon = release.ROOT / "docs/brand" / source
    if icon.is_symlink() or not icon.resolve().is_relative_to(release.ROOT):
        raise ValueError(f"expected a local brand icon: {icon}")
    files[f"{root}/icon.png"] = icon.read_bytes()


def package_files(version: str, binary: bytes) -> dict[str, bytes]:
    spec = addon_spec()
    payload = release.payload()
    with ZipFile(io.BytesIO(release.plugin_archive(version, payload))) as base:
        files = {path.removeprefix(RELEASE_MARKETPLACE): base.read(path) for path in base.namelist()}
    package_codex_routing(files, payload)
    for client in spec.clients:
        package_client(files, client, binary, spec.source_dir)
    return files


def compile_crew(version: str, path: Path) -> None:
    spec = addon_spec()
    subprocess.run(
        ["go", "build", "-trimpath", "-buildvcs=false", "-mod=readonly",
         "-ldflags", f"-s -w -X main.version={version}", "-o", str(path), "./cmd/crew"],
        cwd=release.ROOT / spec.source_dir,
        env={**os.environ, "GOOS": "darwin", "GOARCH": "arm64", "CGO_ENABLED": "0",
             "GOARM64": "v8.0", "GOWORK": "off"},
        check=True,
    )


def write_artifacts(stage: Path, files: dict[str, bytes]) -> None:
    with ZipFile(stage / (MARKETPLACE + ".zip"), "w") as archive:
        for name, contents in sorted(files.items()):
            member = ZipInfo(f"{MARKETPLACE}/{name}")
            mode = 0o755 if name.endswith("/bin/crew") else 0o644
            member.create_system = 3
            member.external_attr = (stat.S_IFREG | mode) << 16
            archive.writestr(member, contents, compress_type=ZIP_DEFLATED)
            path = stage / member.filename
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(contents)
            path.chmod(mode)


def build(output: Path) -> None:
    version = release.read(release.ROOT / "VERSION").strip()
    if not release.VERSION.fullmatch(version):
        raise ValueError("VERSION must contain vMAJOR.MINOR.PATCH")
    output = output.absolute()
    folder = output / MARKETPLACE
    archive = output / (MARKETPLACE + ".zip")
    for path in (folder, archive):
        if path.exists() or path.is_symlink():
            raise ValueError(f"output already exists: {path}")
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".agent-crew-build-", dir=output) as temporary:
        stage = Path(temporary)
        binary = stage / "crew"
        compile_crew(version, binary)
        write_artifacts(stage, package_files(version, binary.read_bytes()))
        # Publish the full ZIP without overwriting an existing build. Competing
        # writers targeting the same names also stop at this exclusive step.
        os.link(stage / archive.name, archive)
        try:
            if folder.exists() or folder.is_symlink():
                raise ValueError(f"output already exists: {folder}")
            (stage / folder.name).rename(folder)
        except (OSError, ValueError):
            archive.unlink()
            raise
    print(f"Marketplace directory {folder}")
    print(f"{release.digest(archive.read_bytes())}  {archive}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=release.ROOT / "dist",
                        help="parent directory for the marketplace and its ZIP")
    args = parser.parse_args()
    try:
        build(args.output)
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        print(f"Agent Crew integrated build failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
