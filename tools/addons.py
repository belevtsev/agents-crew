#!/usr/bin/env python3
"""Discover, validate, and build deterministic Agent Crew addon archives."""

from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import re
import tarfile
import tomllib
from pathlib import Path
from typing import NamedTuple

ROOT = Path(__file__).resolve().parents[1]
ADDONS_DIR = ROOT / "addons"

API_VERSION = 1
ADDON_ID_RE = re.compile(r"[a-z][a-z0-9-]*")
VERSION_RE = re.compile(r"v(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)")
SAFE_MEMBER_RE = re.compile(r"[a-zA-Z0-9_./-]+")

VALID_CLIENTS = ("codex", "claude", "gemini", "cursor", "antigravity")
VALID_PLATFORMS = (
    "linux",
    "darwin",
    "darwin-arm64",
    "darwin-x86_64",
    "linux-x86_64",
    "linux-arm64",
)
LIFECYCLE_EVENTS = (
    "workflow.enrolled",
    "plan.published",
    "candidate.verified",
    "review.completed",
    "repair.succeeded",
)
INSTALL_KINDS = ("archive", "plugin-bundle")
TOP_LEVEL_KEYS = {
    "api_version",
    "id",
    "name",
    "description",
    "clients",
    "platforms",
    "capabilities",
    "install",
    "doctor",
}
CAPABILITY_KEYS = {"opt_in_required", "mcp_server", "hooks"}
INSTALL_KEYS = {"kind", "shared_dir", "skill_dir", "source_dir"}
DOCTOR_KEYS = {"command"}


class AddonSpec(NamedTuple):
    id: str
    name: str
    api_version: int
    description: str
    clients: tuple[str, ...]
    platforms: tuple[str, ...]
    opt_in_required: bool
    mcp_server: bool
    hooks: tuple[str, ...]
    install_kind: str
    shared_dir: str
    skill_dir: str
    doctor_command: str
    source_dir: str
    root: Path


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _check_unique_strings(values: object, allowed: tuple[str, ...], label: str, *, allow_empty: bool = False) -> tuple[str, ...]:
    if not isinstance(values, list) or (not allow_empty and not values):
        raise ValueError(f"invalid {label}: expected a list")
    seen: list[str] = []
    for item in values:
        if not isinstance(item, str) or item not in allowed or item in seen:
            raise ValueError(f"invalid entry in {label}: {item!r}")
        seen.append(item)
    return tuple(seen)


def _check_relative_subpath(value: object, label: str) -> str:
    if not isinstance(value, str) or not value or value.startswith("/") or ".." in Path(value).parts:
        raise ValueError(f"invalid relative path for {label}: {value!r}")
    if not SAFE_MEMBER_RE.fullmatch(value):
        raise ValueError(f"unsupported characters in {label}: {value!r}")
    return value


def validate_manifest(data: dict, root: Path, *, repo_root: Path = ROOT) -> AddonSpec:
    if not isinstance(data, dict):
        raise ValueError("addon.toml must be a TOML table")
    unknown = set(data) - TOP_LEVEL_KEYS
    if unknown:
        raise ValueError(f"unknown top-level keys in addon.toml: {sorted(unknown)}")
    required = {"api_version", "id", "name", "description", "clients", "platforms", "capabilities", "install"}
    missing = required - set(data)
    if missing:
        raise ValueError(f"missing required keys in addon.toml: {sorted(missing)}")

    api_version = data["api_version"]
    if type(api_version) is not int or api_version != API_VERSION:
        raise ValueError(f"unsupported addon api_version: {api_version!r}")

    addon_id = data["id"]
    if not isinstance(addon_id, str) or not ADDON_ID_RE.fullmatch(addon_id):
        raise ValueError(f"invalid addon id: {addon_id!r}")
    if root.name != addon_id:
        raise ValueError(f"addon id {addon_id!r} does not match directory {root.name!r}")

    name = data["name"]
    description = data["description"]
    if not isinstance(name, str) or not name.strip():
        raise ValueError("addon name must be a non-empty string")
    if not isinstance(description, str) or not description.strip() or "\n" in description or "\t" in description:
        raise ValueError("addon description must be a non-empty single-line string")

    clients = _check_unique_strings(data["clients"], VALID_CLIENTS, "clients")
    platforms = _check_unique_strings(data["platforms"], VALID_PLATFORMS, "platforms")

    capabilities = data["capabilities"]
    if not isinstance(capabilities, dict) or set(capabilities) - CAPABILITY_KEYS:
        raise ValueError("invalid [capabilities] table")
    opt_in_required = capabilities.get("opt_in_required")
    mcp_server = capabilities.get("mcp_server")
    if not isinstance(opt_in_required, bool) or not isinstance(mcp_server, bool):
        raise ValueError("[capabilities] opt_in_required and mcp_server must be booleans")
    hooks = _check_unique_strings(capabilities.get("hooks", []), LIFECYCLE_EVENTS, "capabilities.hooks", allow_empty=True)

    install = data["install"]
    if not isinstance(install, dict) or set(install) - INSTALL_KEYS:
        raise ValueError("invalid [install] table")
    install_kind = install.get("kind")
    if install_kind not in INSTALL_KINDS:
        raise ValueError(f"invalid [install].kind: {install_kind!r}")
    shared_dir = install.get("shared_dir")
    if shared_dir != f"addons/{addon_id}":
        raise ValueError(f"[install].shared_dir must be 'addons/{addon_id}', got {shared_dir!r}")

    skill_dir = ""
    if "skill_dir" in install:
        skill_dir = _check_relative_subpath(install["skill_dir"], "install.skill_dir")
        parts = Path(skill_dir).parts
        if len(parts) != 2 or parts[0] != "skills" or not ADDON_ID_RE.fullmatch(parts[1]):
            raise ValueError(f"install.skill_dir must be 'skills/<skill-name>', got {skill_dir!r}")
        skill_md = root / skill_dir / "SKILL.md"
        if skill_md.is_symlink() or not skill_md.is_file():
            raise ValueError(f"missing companion skill file: {skill_md}")

    source_dir = ""
    if "source_dir" in install:
        source_dir = _check_relative_subpath(install["source_dir"], "install.source_dir")
        resolved_source = (repo_root / source_dir).resolve()
        if not resolved_source.is_relative_to(repo_root.resolve()):
            raise ValueError(f"invalid install.source_dir: {source_dir!r}")

    doctor = data.get("doctor", {})
    if not isinstance(doctor, dict) or set(doctor) - DOCTOR_KEYS:
        raise ValueError("invalid [doctor] table")
    doctor_command = ""
    if "command" in doctor:
        doctor_command = _check_relative_subpath(doctor["command"], "doctor.command")
        doctor_path = root / doctor_command
        if doctor_path.is_symlink() or not doctor_path.is_file():
            raise ValueError(f"missing doctor command: {doctor_path}")

    return AddonSpec(
        id=addon_id,
        name=name.strip(),
        api_version=api_version,
        description=description.strip(),
        clients=clients,
        platforms=platforms,
        opt_in_required=opt_in_required,
        mcp_server=mcp_server,
        hooks=hooks,
        install_kind=install_kind,
        shared_dir=shared_dir,
        skill_dir=skill_dir,
        doctor_command=doctor_command,
        source_dir=source_dir,
        root=root,
    )


def load_addon(addon_id: str, *, addons_dir: Path = ADDONS_DIR, repo_root: Path = ROOT) -> AddonSpec:
    if not ADDON_ID_RE.fullmatch(addon_id):
        raise ValueError(f"invalid addon id: {addon_id!r}")
    root = addons_dir / addon_id
    manifest = root / "addon.toml"
    if root.is_symlink() or not root.is_dir() or manifest.is_symlink() or not manifest.is_file():
        raise ValueError(f"missing addon manifest: {manifest}")
    data = tomllib.loads(manifest.read_text(encoding="utf-8"))
    return validate_manifest(data, root, repo_root=repo_root)


def discover_addons(*, addons_dir: Path = ADDONS_DIR, repo_root: Path = ROOT) -> dict[str, AddonSpec]:
    if not addons_dir.is_dir():
        return {}
    specs: dict[str, AddonSpec] = {}
    for entry in sorted(addons_dir.iterdir(), key=lambda p: p.name):
        if entry.name.startswith("."):
            continue
        if entry.is_symlink() or not entry.is_dir():
            raise ValueError(f"unexpected non-directory in addons/: {entry.name}")
        spec = load_addon(entry.name, addons_dir=addons_dir, repo_root=repo_root)
        specs[spec.id] = spec
    return specs


def packable_addons(*, addons_dir: Path = ADDONS_DIR, repo_root: Path = ROOT) -> list[AddonSpec]:
    return [
        spec for spec in discover_addons(addons_dir=addons_dir, repo_root=repo_root).values()
        if spec.install_kind == "archive"
    ]


def addon_payload(addon_id: str, *, addons_dir: Path = ADDONS_DIR, repo_root: Path = ROOT) -> dict[str, bytes]:
    spec = load_addon(addon_id, addons_dir=addons_dir, repo_root=repo_root)
    if spec.install_kind != "archive":
        raise ValueError(f"addon {addon_id!r} uses install.kind={spec.install_kind!r}, not 'archive'")

    files: dict[str, bytes] = {}
    root_resolved = spec.root.resolve()

    def add_file(rel: str, path: Path) -> None:
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"expected a regular local file: {path}")
        if not SAFE_MEMBER_RE.fullmatch(rel) or ".." in Path(rel).parts or rel.startswith("/"):
            raise ValueError(f"unexpected addon member path: {rel}")
        files[rel] = path.read_bytes()

    add_file("addon.toml", spec.root / "addon.toml")
    for optional in ("UPSTREAM.md", "runtime.tar.gz"):
        candidate = spec.root / optional
        if candidate.exists() or candidate.is_symlink():
            add_file(optional, candidate)

    local_license = spec.root / "LICENSE"
    if local_license.exists() or local_license.is_symlink():
        add_file("LICENSE", local_license)
    else:
        repo_license = repo_root / "LICENSE"
        if repo_license.is_symlink() or not repo_license.is_file() or not repo_license.stat().st_size:
            raise ValueError("expected a nonempty local LICENSE")
        files["LICENSE"] = repo_license.read_bytes()

    for subdir in ("bin", "references", "skills"):
        base = spec.root / subdir
        if not base.exists():
            continue
        if base.is_symlink() or not base.is_dir():
            raise ValueError(f"expected directory: {base}")
        for item in sorted(base.rglob("*")):
            if item.is_symlink():
                raise ValueError(f"refusing symlink in addon payload: {item}")
            if item.is_dir():
                continue
            if not item.resolve().is_relative_to(root_resolved):
                raise ValueError(f"addon file escapes root: {item}")
            if any(part.startswith(".") or part == "__pycache__" for part in item.relative_to(spec.root).parts):
                continue
            rel = item.relative_to(spec.root).as_posix()
            add_file(rel, item)

    files["manifest.tsv"] = "".join(
        f"{digest(files[path])}\t{path}\n" for path in sorted(files)
    ).encode("utf-8")
    return files


def archive(files: dict[str, bytes]) -> bytes:
    """Create a deterministic gzipped USTAR archive for an addon."""
    data = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", fileobj=data, mtime=0, compresslevel=9) as gz:
        with tarfile.open(mode="w|", fileobj=gz, format=tarfile.USTAR_FORMAT) as tar:
            for name, contents in sorted(files.items()):
                if not SAFE_MEMBER_RE.fullmatch(name) or ".." in name or name.startswith("/"):
                    raise ValueError(f"unexpected addon payload path {name}")
                member = tarfile.TarInfo(name)
                member.size = len(contents)
                member.mode = 0o755 if name.startswith("bin/") else 0o644
                tar.addfile(member, io.BytesIO(contents))
    return data.getvalue()


def build_addon(addon_id: str, version: str, output: Path, *, addons_dir: Path = ADDONS_DIR, repo_root: Path = ROOT) -> tuple[Path, str]:
    if not VERSION_RE.fullmatch(version):
        raise ValueError("expected vMAJOR.MINOR.PATCH")
    files = addon_payload(addon_id, addons_dir=addons_dir, repo_root=repo_root)
    bundle = archive(files)
    output.mkdir(parents=True, exist_ok=True)
    target = output / f"agent-crew-addon-{addon_id}.tar.gz"
    if target.is_symlink():
        raise ValueError(f"refusing symlink: {target}")
    target.write_bytes(bundle)
    target.chmod(0o644)
    return target, digest(bundle)


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--list", action="store_true", help="list discovered addons")
    parser.add_argument("--validate", action="store_true", help="validate all addon manifests")
    parser.add_argument("--build", metavar="ADDON_ID|all", help="build one archive addon or all archive addons")
    parser.add_argument("--version", default="v0.0.0", help="release version tag (vMAJOR.MINOR.PATCH)")
    parser.add_argument("--output", type=Path, default=ROOT / "dist", help="output directory for built archives")
    args = parser.parse_args(arguments)

    if args.list:
        for spec in discover_addons().values():
            print(
                f"{spec.id}\t{spec.install_kind}\t{','.join(spec.clients)}\t"
                f"{','.join(spec.platforms)}\t{spec.description}"
            )
        return 0

    if args.validate:
        specs = discover_addons()
        print(f"Validated {len(specs)} addon(s).")
        return 0

    if args.build:
        if args.build == "all":
            targets = [spec.id for spec in packable_addons()]
        else:
            targets = [args.build]
        for addon_id in targets:
            path, sha = build_addon(addon_id, args.version, args.output)
            print(f"{sha}  {path.name}")
        return 0

    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
