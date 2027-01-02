#!/usr/bin/env python3
"""Build the standalone installer and local plugin marketplace from reviewed inputs."""

from __future__ import annotations

import argparse
import gzip
import hashlib
import importlib.util
import io
import json
import posixpath
import re
import tarfile
import tomllib
from pathlib import Path
from typing import NamedTuple
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

import yaml

ROOT = Path(__file__).resolve().parents[1]


class PlatformSpec(NamedTuple):
    directory: str
    label: str
    role_style: str
    role_ext: str
    model_pattern: str
    has_effort: bool
    has_main_settings: bool


PLATFORM_SPECS: dict[str, PlatformSpec] = {
    "codex": PlatformSpec("codex", "Codex", "snake", ".toml", r"gpt-[a-z0-9.-]+", True, True),
    "claude": PlatformSpec("claude-code", "Claude Code", "kebab", ".md", r"claude-[a-z0-9.-]+", True, True),
    "gemini": PlatformSpec("gemini-cli", "Gemini CLI", "kebab", ".md", r"(?:gemini-[a-z0-9.-]+|inherit|auto)", False, True),
    "cursor": PlatformSpec("cursor", "Cursor", "kebab", ".md", r"inherit", False, False),
    "antigravity": PlatformSpec("antigravity", "Antigravity", "kebab", ".md", r"(?:inherit|pro|flash)", False, False),
}
PLATFORMS = {name: spec.directory for name, spec in PLATFORM_SPECS.items()}
SKILL_NAME = "agent-crew"
SKILLS = {SKILL_NAME}
SKILL_DIR = f"skills/{SKILL_NAME}"
PLUGIN_SKILL = f"agent-crew:{SKILL_NAME}"
ARCHIFY_DIR = f"{SKILL_DIR}/archify"
ARCHIFY_ADDON_DIR = "addons/archify"
ARCHIFY_SHA256 = "5a50e2d3e0dff35dda30d6926e6fbb7439e30546ab9a8088fee0c3edc514febd"
EFFORTS = {"low", "medium", "high", "xhigh", "max"}
ANTIGRAVITY_EXEC_POLICIES = {"off", "auto", "eager", "sandbox"}
VERSION = re.compile(r"v(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)")
ROLE_ID = re.compile(r"[a-z][a-z0-9_]*")
CAPABILITIES = ("inspect", "execute", "edit", "draft")
DISPATCH_SENTENCE = "Use Codex `spawn_agent` or Claude Code `Agent`."
# Gemini CLI, Cursor and Antigravity can load a skill copy installed for another client.
# They and that copy share one version of the two files that name a client's tools and roles.
SHARED_CLIENTS = ("gemini", "cursor", "antigravity")
SHARED_FILES = ("assignments.md", "roles.tsv")
SHARED_DISPATCH = (
    "Use your client's tool: Codex `spawn_agent`, Claude Code `Agent`, Antigravity `invoke_subagent` "
    "with the role's model, or the installed Gemini CLI subagent or Cursor subagent. "
    "Role names use underscores in Codex and hyphens elsewhere. "
    "Antigravity read-only roles cannot search, so give them exact file paths or use `context-explorer`."
)


def _addons_module():
    path = ROOT / "tools/addons.py"
    spec = importlib.util.spec_from_file_location("_agent_crew_addons", path)
    if spec is None or spec.loader is None:
        raise ValueError(f"cannot load addon helper: {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read(path: Path) -> str:
    if path.is_symlink() or not path.resolve().is_relative_to(ROOT):
        raise ValueError(f"not a local source file: {path}")
    return path.read_text(encoding="utf-8")


def native(client: str, name: str) -> str:
    return name if PLATFORM_SPECS[client].role_style == "snake" else name.replace("_", "-")


def role_ext(client: str) -> str:
    return PLATFORM_SPECS[client].role_ext


def roles() -> dict:
    catalog = tomllib.loads(read(ROOT / "roles/catalog.toml"))
    for name, spec in catalog.items():
        if (not ROLE_ID.fullmatch(name) or name in {"common", "main"}
                or not isinstance(spec, dict) or spec.keys() != {"description", "capability"}):
            raise ValueError(f"invalid role metadata for {name}")
        description = spec["description"]
        if (not isinstance(description, str) or not description.strip()
                or re.search(r"[\t\r\n]", description) or spec["capability"] not in CAPABILITIES):
            raise ValueError(f"invalid role metadata for {name}")
    return catalog


def _validate_capability_config(client: str, settings: dict) -> None:
    if client == "claude":
        tools = settings.get("tools")
        if (not isinstance(tools, dict) or set(tools) != set(CAPABILITIES)
                or any(not isinstance(value, str) or not value.strip() for value in tools.values())):
            raise ValueError(f"invalid tools table for {client}")
    elif client in {"gemini", "antigravity"}:
        tools = settings.get("tools")
        if (not isinstance(tools, dict) or set(tools) != set(CAPABILITIES)
                or any(not isinstance(items, list) or not items
                       or any(not isinstance(tool, str) or not tool.strip() for tool in items)
                       for items in tools.values())):
            raise ValueError(f"invalid tools table for {client}")
        if client == "gemini":
            for field in ("max_turns", "timeout_mins"):
                limits = settings.get(field)
                if (not isinstance(limits, dict) or set(limits) != set(CAPABILITIES)
                        or any(type(value) is not int or value <= 0 for value in limits.values())):
                    raise ValueError(f"invalid {field} table for {client}")
        if client == "antigravity":
            policies = settings.get("command_execution_policy")
            if (not isinstance(policies, dict) or set(policies) != set(CAPABILITIES)
                    or any(value not in ANTIGRAVITY_EXEC_POLICIES for value in policies.values())):
                raise ValueError(f"invalid command_execution_policy table for {client}")
    elif client == "cursor":
        readonly = settings.get("readonly")
        if (not isinstance(readonly, dict) or set(readonly) != set(CAPABILITIES)
                or any(not isinstance(value, bool) for value in readonly.values())):
            raise ValueError(f"invalid readonly table for {client}")


def platform(client: str, profile: str = "balanced") -> dict:
    spec = PLATFORM_SPECS[client]
    settings = tomllib.loads(read(ROOT / "platforms" / spec.directory / "config.toml"))
    if profile == "premium":
        premium = tomllib.loads(read(ROOT / "evals/premium.toml"))
        if client in premium:
            baseline = dict(premium[client])
            settings["main"] = baseline.pop("main")
            settings["assignments"].update(baseline)
    elif profile != "balanced":
        raise ValueError(f"unknown profile {profile}")
    catalog = roles()
    if settings["assignments"].keys() != catalog.keys():
        raise ValueError(f"missing or unknown {client} role assignment")
    for role, pair in {"main": settings["main"], **settings["assignments"]}.items():
        efforts = EFFORTS if spec.has_effort else {""}
        if (not ROLE_ID.fullmatch(role) or len(pair) != 2 or pair[1] not in efforts
                or not isinstance(pair[0], str) or not re.fullmatch(spec.model_pattern, pair[0])):
            raise ValueError(f"invalid assignment for {client} {role}: {pair}")
    _validate_capability_config(client, settings)
    return settings


def render_text(text: str, client: str, names: dict) -> str:
    for role in names:
        text = text.replace(f"`{role}`", f"`{native(client, role)}`")
    return text


def frontmatter(data: dict, body: str) -> str:
    fields = yaml.safe_dump(data, sort_keys=False, width=1024, allow_unicode=True)
    return f"---\n{fields}---\n\n{body.strip()}\n"


def role_prompts(catalog: dict) -> dict[str, str]:
    prompts, sources = {}, {}
    for name in ("common", *catalog):
        path = ROOT / "roles" / f"{name}.md"
        if not path.is_file():
            raise ValueError(f"missing role prompt: {name}")
        body = read(path).strip()
        if not body:
            raise ValueError(f"empty role prompt: {name}")
        if body in sources:
            raise ValueError(f"duplicate role prompt: {name} and {sources[body]}")
        prompts[name] = body
        sources[body] = name
    return prompts


def _emit_role(client: str, name: str, purpose: str, model: str, effort: str,
               capability: str, settings: dict, body: str) -> tuple[str, str]:
    if client == "codex":
        values = {
            "name": name, "description": purpose, "model": model,
            "model_reasoning_effort": effort, "developer_instructions": body,
        }
        config = "".join(f"{k} = {json.dumps(v, ensure_ascii=False)}\n" for k, v in values.items())
        if capability == "draft":
            config += "\n[features]\nshell_tool = false\napps = false\nplugins = false\n"
        if tomllib.loads(config)["developer_instructions"] != body:
            raise ValueError(f"role failed to round-trip: {name}")
        return f"{client}/agents/{name}.toml", config
    if client == "claude":
        values = {
            "name": name, "description": purpose, "model": model,
            "effort": effort, "tools": settings["tools"][capability],
        }
        return f"{client}/agents/{name}.md", frontmatter(values, body)
    if client == "gemini":
        values = {
            "name": name, "description": purpose, "kind": "local",
            "model": model, "tools": list(settings["tools"][capability]),
            "max_turns": settings["max_turns"][capability],
            "timeout_mins": settings["timeout_mins"][capability],
        }
        return f"{client}/agents/{name}.md", frontmatter(values, body)
    if client == "cursor":
        values = {
            "name": name, "description": purpose, "model": model,
            "readonly": settings["readonly"][capability], "is_background": False,
        }
        return f"{client}/agents/{name}.md", frontmatter(values, body)
    if client == "antigravity":
        values = {
            "name": name, "description": purpose, "subagent": True, "mainAgent": False,
            "model": model, "commandExecutionPolicy": settings["command_execution_policy"][capability],
            "tools": list(settings["tools"][capability]),
        }
        return f"{client}/agents/{name}.md", frontmatter(values, body)
    raise ValueError(f"unsupported client: {client}")


def role_files(client: str, settings: dict, catalog: dict, prompts: dict[str, str]) -> tuple[dict, str]:
    files, rows = {}, []
    for key, spec in catalog.items():
        name, purpose = native(client, key), spec["description"]
        model, effort = settings["assignments"][key]
        body = f"{prompts['common']}\n\n{prompts[key]}\n"
        body = render_text(body, client, catalog)
        path, content = _emit_role(client, name, purpose, model, effort, spec["capability"], settings, body)
        files[path] = content
        rows.append("\t".join((client, name, model, effort or "-", purpose)) + "\n")
    return files, "".join(rows)


def skill_files(client: str, catalog: dict) -> dict[str, str]:
    base = ROOT / SKILL_DIR
    dest = f"{client}/{SKILL_DIR}"
    entry = read(base / "SKILL.md")
    if not entry.startswith("---\n") or "\n---\n" not in entry[4:]:
        raise ValueError(f"missing frontmatter: {SKILL_NAME}")
    meta, body = entry[4:].split("\n---\n", 1)
    header = yaml.safe_load(meta)
    if (not isinstance(header, dict) or header.keys() != {"name", "description"}
            or header["name"] != SKILL_NAME or not isinstance(header["description"], str)
            or not 1 <= len(header["description"].strip()) <= 1024):
        raise ValueError(f"invalid skill metadata for {SKILL_NAME}")

    files = {f"{dest}/SKILL.md": frontmatter(header, render_text(body, client, catalog))}
    if client == "codex":
        files[f"{dest}/agents/openai.yaml"] = yaml.safe_dump({
            "interface": {"display_name": "Agent Crew",
                          "short_description": "Coordinate coding and review with specialist agents"},
            "policy": {"allow_implicit_invocation": True},
        }, sort_keys=False)
    for script in ("find-guidelines.mjs", "route-skills.mjs", "candidate.sh", "push-scope.sh"):
        files[f"{dest}/scripts/{script}"] = read(base / "scripts" / script)
    for path in sorted(base.glob("references/*.md")):
        rendered = render_text(read(path), client, catalog)
        if path.name == "assignments.md" and client in SHARED_CLIENTS:
            if DISPATCH_SENTENCE not in rendered:
                raise ValueError(f"expected shared dispatch sentence in {path}")
            rendered = rendered.replace(DISPATCH_SENTENCE, SHARED_DISPATCH, 1)
        files[f"{dest}/references/{path.name}"] = rendered
    for path, content in files.items():
        for link in re.findall(r"\]\(([^)#\s]+)(?:#[^)]*)?\)", content):
            resolved = posixpath.normpath(posixpath.join(posixpath.dirname(path), link))
            if not link.startswith("https://") and resolved not in files:
                raise ValueError(f"broken reference in {path}: {link}")
    return files


def defaults(settings: dict, catalog: dict) -> dict[str, str]:
    """Render public defaults from the same assignments as the native roles."""
    codex, codex_effort = settings["codex"]["main"]
    claude, claude_effort = settings["claude"]["main"]
    gemini, _ = settings["gemini"]["main"]
    config = {
        "model": claude,
        "modelSettings": {claude: {"effortLevel": claude_effort}},
    }
    gemini_config = {"model": {"name": gemini}}
    header = (
        "# Delegation for belevtsev/agent-crew\n\n"
        "For the following installed roles, the role definition takes precedence over any "
        "general preference to run all subagents on one model. When calling `Agent`, omit "
        "`model` and `effort` so Claude Code uses each role’s declared settings. "
        "If a required model is unavailable, ask before substituting. "
        "Leave all other agents under their existing rules.\n\n"
    )
    return {
        "settings/main.tsv": "".join(
            "\t".join((client, config_data["main"][0], config_data["main"][1] or "-")) + "\n"
            for client, config_data in settings.items()
        ),
        "settings/codex.toml": (
            f'model = "{codex}"\nmodel_reasoning_effort = "{codex_effort}"\n'
        ),
        "settings/claude.json": json.dumps(config, indent=2) + "\n",
        "settings/claude-rules.md": header + "".join(
            f"- `{native('claude', name)}`\n" for name in catalog
        ),
        "settings/gemini.json": json.dumps(gemini_config, indent=2) + "\n",
        "settings/merge_settings.py": read(ROOT / "installer/merge_settings.py"),
    }


def payload(profile: str = "balanced") -> dict[str, bytes]:
    catalog = roles()
    prompts = role_prompts(catalog)
    settings = {client: platform(client, profile) for client in PLATFORMS}
    files = defaults(settings, catalog)
    rows = []
    for client in PLATFORMS:
        agents, table = role_files(client, settings[client], catalog, prompts)
        files.update(agents)
        files.update(skill_files(client, catalog))
        files[f"{client}/{SKILL_DIR}/references/roles.tsv"] = table
        rows.append(table)
    files["roles.tsv"] = "".join(rows)
    for client in SHARED_CLIENTS:
        files[f"{client}/{SKILL_DIR}/references/roles.tsv"] = files["roles.tsv"]
    result = {path: content.encode() for path, content in files.items()}
    license_file = ROOT / "LICENSE"
    if license_file.is_symlink() or not license_file.is_file() or not license_file.stat().st_size:
        raise ValueError("expected a nonempty local LICENSE")
    result["LICENSE"] = license_file.read_bytes()
    result["manifest.tsv"] = "".join(
        f"{digest(result[path])}\t{path}\n" for path in sorted(result)
    ).encode()
    return result


def addon_assets() -> tuple[list[tuple[str, bytes, int]], str]:
    """Validate and build all discovered archive addons and format the installer catalog."""
    mod = _addons_module()
    addons_dir = ROOT / "addons"
    specs = mod.discover_addons(addons_dir=addons_dir, repo_root=ROOT)
    assets: list[tuple[str, bytes, int]] = []
    rows: list[str] = []
    for spec in specs.values():
        if spec.id == "archify":
            launcher = read(spec.root / "bin/archify.mjs")
            if f"const expected = '{ARCHIFY_SHA256}';" not in launcher:
                raise ValueError("Archify launcher does not match the pinned runtime")
            runtime = spec.root / "runtime.tar.gz"
            if runtime.is_symlink() or not runtime.resolve().is_relative_to(ROOT):
                raise ValueError("expected a local Archify runtime")
            if digest(runtime.read_bytes()) != ARCHIFY_SHA256:
                raise ValueError("Archify runtime checksum mismatch")
        if spec.install_kind == "archive":
            bundle = mod.archive(mod.addon_payload(spec.id, addons_dir=addons_dir, repo_root=ROOT))
            filename = f"agent-crew-addon-{spec.id}.tar.gz"
            assets.append((filename, bundle, 0o644))
            sha = digest(bundle)
        else:
            sha = "-"
        rows.append(
            "\t".join((
                spec.id,
                spec.install_kind,
                sha,
                ",".join(spec.clients),
                ",".join(spec.platforms),
                spec.description,
            )) + "\n"
        )
    return assets, "".join(rows)


def archive(files: dict[str, bytes]) -> bytes:
    # Fixed header, order, ownership, permissions and timestamps for identical builds.
    data = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", fileobj=data, mtime=0, compresslevel=9) as gz:
        with tarfile.open(mode="w|", fileobj=gz, format=tarfile.USTAR_FORMAT) as tar:
            for name, contents in sorted(files.items()):
                if not re.fullmatch(r"[a-zA-Z0-9_./-]+", name) or ".." in name or name.startswith("/"):
                    raise ValueError(f"unexpected payload path {name}")
                member = tarfile.TarInfo(name)
                member.size, member.mode = len(contents), 0o644
                tar.addfile(member, io.BytesIO(contents))
    return data.getvalue()


def roster() -> str:
    specs = list(PLATFORM_SPECS.items())
    clients = [(name, spec, platform(name)) for name, spec in specs]
    header_cells = ["Assignment", *(spec.label for _, spec, _ in clients)]
    lines = [
        "| " + " | ".join(header_cells) + " |",
        "| " + " | ".join("---" for _ in header_cells) + " |",
    ]
    for name in ["main", *roles()]:
        role = "Main session (`--balanced`)" if name == "main" else f"`{name}`"
        fields = [role]
        for _, spec, settings in clients:
            model, effort = settings["main"] if name == "main" else settings["assignments"][name]
            if name == "main" and not spec.has_main_settings:
                fields.append("Client UI")
            elif effort:
                fields.append(f"`{model}` · {effort}")
            else:
                fields.append(f"`{model}`")
        lines.append("| " + " | ".join(fields) + " |")
    return "\n".join(lines)


def doctor_catalog(files: dict[str, bytes]) -> dict:
    """Use the exact native assignments in this build, including premium controls."""
    clients = {}
    for row in files["settings/main.tsv"].decode().splitlines():
        client, model, effort = row.split("\t")
        spec = PLATFORM_SPECS[client]
        clients[client] = {
            "main": [model, "" if effort == "-" else effort],
            "roles": {},
            "skills": sorted(SKILLS),
            "role_ext": spec.role_ext,
            "has_effort": spec.has_effort,
            "has_main_settings": spec.has_main_settings,
        }
    for row in files["roles.tsv"].decode().splitlines():
        client, role, model, effort, _ = row.split("\t")
        clients[client]["roles"][role] = [model, "" if effort == "-" else effort]
    for client in SHARED_CLIENTS:
        clients[client]["shared_sha256"] = {
            name: digest(files[f"{client}/{SKILL_DIR}/references/{name}"]) for name in SHARED_FILES
        }
    clients["claude"]["rule_sha256"] = digest(files["settings/claude-rules.md"])
    return clients


def render(version: str, files: dict[str, bytes], addons_catalog: str | None = None) -> tuple[bytes, bytes]:
    if not VERSION.fullmatch(version):
        raise ValueError("expected vMAJOR.MINOR.PATCH")
    if addons_catalog is None:
        _, addons_catalog = addon_assets()
    bundle = archive(files)
    source = read(ROOT / "installer/install.sh.in")
    for marker in ("@VERSION@", "@SHA256@", "@DOCTOR@", "@DOCTOR_CATALOG@", "@ADDONS_CATALOG@"):
        if source.count(marker) != 1:
            raise ValueError(f"expected one {marker} marker in the installer")
    doctor = "\n".join(read(ROOT / "installer" / module) for module in ("doctor.py", "doctor_mcp.py"))
    if "AGENTS_DOCTOR" in doctor.splitlines():
        raise ValueError("doctor source collides with the installer heredoc")
    if "AGENTS_ADDONS" in addons_catalog.splitlines():
        raise ValueError("addon catalog collides with the installer heredoc")
    script = source.replace("@VERSION@", version).replace("@SHA256@", digest(bundle))
    script = script.replace("@DOCTOR_CATALOG@", repr(doctor_catalog(files))).replace("@DOCTOR@", doctor)
    script = script.replace("@ADDONS_CATALOG@", addons_catalog.rstrip("\n"))
    return script.encode(), bundle


def plugin_content(path: str, data: bytes, roles: set[str]) -> bytes:
    """Scope Claude's role references while retaining component names and file paths."""
    if path == f"claude/{SKILL_DIR}/references/roles.tsv":
        return b"".join(row.replace(b"claude\t", b"claude\tagent-crew:", 1)
                        for row in data.splitlines(keepends=True))
    if not path.endswith(".md") or path.endswith("/UPSTREAM.md"):
        return data
    text = data.decode()
    for name in roles:
        text = text.replace(f"`{name}`", f"`agent-crew:{name}`")
    if path == f"claude/{SKILL_DIR}/references/assignments.md":
        text += ("\nWhen calling `Agent`, use the full `agent-crew:` role name and omit `model` and `effort` "
                 "so the role’s declared settings apply.\n")
    return text.encode()


def plugin_archive(version: str, files: dict[str, bytes]) -> bytes:
    """Build one local marketplace with a separate component root for each host."""
    owner = {"name": "Pavlo Belevtsev", "url": "https://github.com/belevtsev"}
    repository = owner["url"] + "/agent-crew"
    description = "Coordinate coding, verification and independent review with specialist agents."
    manifest = {
        "name": "agent-crew", "version": version.removeprefix("v"), "description": description,
        "author": owner, "repository": repository, "license": "MIT",
    }
    marketplace = "agent-crew"
    metadata = {
        ".agents/plugins/marketplace.json": {
            "name": marketplace, "interface": {"displayName": "Agent Crew"},
            "plugins": [{
                "name": "agent-crew", "source": {"source": "local", "path": "./plugins/codex"},
                "policy": {"installation": "AVAILABLE", "authentication": "ON_INSTALL"},
                "category": "Developer Tools",
            }],
        },
        ".claude-plugin/marketplace.json": {
            "name": marketplace, "owner": owner,
            "metadata": {"description": description, "version": manifest["version"]},
            "plugins": [{"name": "agent-crew", "source": "./plugins/claude", "description": description}],
        },
        "plugins/codex/.codex-plugin/plugin.json": {**manifest, "skills": "./skills/"},
        "plugins/claude/.claude-plugin/plugin.json": manifest,
    }
    members = {name: (json.dumps(value, indent=2) + "\n").encode() for name, value in metadata.items()}
    setup = {
        "codex": "Use the matching installer and archive for the native roles. Preview the change with "
                 "`--dry-run` first, especially when replacing a standalone installation.\n\n"
                 "```sh\nsh install.sh --target codex --roles-only --bundle agent-crew.tar.gz\n```\n\n"
                 f"Start a new Codex session and choose **Agent Crew** in the `$` menu "
                 f"or enter `${PLUGIN_SKILL}` with your request.",
        "claude": f"Start a new Claude Code session and run `/agent-crew` or `/{PLUGIN_SKILL}` with your request. "
                  "The plugin supplies the specialist roles, including `agent-crew:reviewer`.",
    }
    for client, instructions in setup.items():
        root = "plugins/" + client
        members[f"{root}/LICENSE"] = files["LICENSE"]
        members[f"{root}/README.md"] = (
            f"# Agent Crew\n\n{description} Use one workflow for a feature or fix, coordinate several "
            f"stories, or run a read-only audit.\n\n{instructions}\n\n"
            f"[Installation and verification]({repository}/blob/main/docs/install.md#install-from-a-local-marketplace)\n"
        ).encode()
    claude_names = {native("claude", role) for role in roles()}
    for path, data in files.items():
        if path.startswith("codex/skills/"):
            members["plugins/" + path] = data
        elif path.startswith(("claude/agents/", "claude/skills/")):
            members["plugins/" + path] = plugin_content(path, data, claude_names)

    output = io.BytesIO()
    with ZipFile(output, "w") as package:
        for name, data in sorted(members.items()):
            member = ZipInfo("agent-crew-marketplace/" + name)
            member.create_system = 3
            member.external_attr = 0o100644 << 16
            package.writestr(member, data, compress_type=ZIP_DEFLATED)
    return output.getvalue()


def build(version: str, output: Path, profile: str) -> None:
    files = payload(profile)
    addons_built, addons_catalog = addon_assets()
    script, bundle = render(version, files, addons_catalog)
    assets = [("agent-crew.tar.gz", bundle, 0o644), ("install.sh", script, 0o755)]
    if profile == "balanced":
        assets.append(("agent-crew-plugins.zip", plugin_archive(version, files), 0o644))
        assets.extend(addons_built)
    output.mkdir(parents=True, exist_ok=True)
    for filename, _, _ in assets:
        path = output / filename
        if path.is_symlink():
            raise ValueError(f"refusing symlink: {path}")
    for filename, data, mode in assets:
        path = output / filename
        path.write_bytes(data)
        path.chmod(mode)
        print(f"{digest(data)}  {filename}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", default="v0.0.0")
    parser.add_argument("--output", type=Path, default=ROOT / "dist")
    parser.add_argument("--profile", choices=["balanced", "premium"], default="balanced",
                        help="premium is an evaluation-only comparison")
    parser.add_argument("--roster", action="store_true", help="print the README table only")
    args = parser.parse_args()
    if args.roster:
        print(roster())
    else:
        build(args.version, args.output, args.profile)


if __name__ == "__main__":
    main()
