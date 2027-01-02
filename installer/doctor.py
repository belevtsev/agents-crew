"""Offline profile checks embedded in the release installer. Only report trusted labels."""

from collections import Counter
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import tomllib


@contextmanager
def _directory(path):
    # Resolve every component relative to the open parent. Never traverse a
    # symlink, even if a directory changes between discovery and inspection.
    flags = os.O_DIRECTORY | os.O_NOFOLLOW
    # Parents such as /home can be searchable without being listable.
    parent = flags | getattr(os, "O_PATH", os.O_RDONLY)
    fd = os.open(path.anchor, parent)
    try:
        for index, part in enumerate(path.parts[1:], 2):
            last = index == len(path.parts)
            child = os.open(part, flags | os.O_RDONLY if last else parent, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


def _read_profile_bytes(path, limit=16 * 1024 * 1024):
    with _directory(path.parent) as parent:
        if not stat.S_ISREG(os.stat(path.name, dir_fd=parent, follow_symlinks=False).st_mode):
            raise ValueError
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_NOCTTY
        with os.fdopen(os.open(path.name, flags, dir_fd=parent), "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise ValueError
            data = stream.read(limit + 1)
            if len(data) > limit:
                raise ValueError
            return data


def _read_profile_file(path):
    return _read_profile_bytes(path).decode()


def _mapping(value):
    if not isinstance(value, dict):
        raise ValueError
    return value


def _flag(data, key, default):
    value = _mapping(data).get(key, default)
    if not isinstance(value, bool):
        raise ValueError
    return value


def _setting(data, key):
    if key not in data:
        return None
    value = data[key]
    if not isinstance(value, str) or not value.strip():
        raise ValueError
    return value


def _settings(path):
    def unique(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError
        return result

    def invalid(_):
        raise ValueError

    try:
        source = _read_profile_file(path)
    except FileNotFoundError:
        return {}
    if path.suffix == ".toml":
        return tomllib.loads(source)
    if not source:
        return {}  # The installer accepts an empty file too, but no blank lines.
    return _mapping(json.loads(source, object_pairs_hook=unique, parse_constant=invalid))


def _codex_settings(data, expected, balanced, report):
    profile = _setting(data, "profile")
    profiles = _mapping(data.get("profiles", {}))
    active = _mapping(profiles.get(profile, {}))
    if profile and profile not in profiles:
        report("WARN", "MODEL_OVERRIDE", "The selected profile is missing from config.toml.")
    for section in (data, active):
        if "experimental_use_rmcp_client" in section:
            report("WARN", "LEGACY_SETTING", "Review obsolete experimental_use_rmcp_client.")
        if "multi_agent" in _mapping(section.get("features", {})):
            report("WARN", "LEGACY_SETTING", "Review obsolete features.multi_agent.")
        enabled = _mapping(section.get("agents", {})).get("enabled", True)
        if not isinstance(enabled, bool):
            raise ValueError
        if not enabled:
            report("WARN", "AGENTS_DISABLED", "Check agents.enabled before delegating.")
    for field, wanted in zip(("model", "model_reasoning_effort"), expected):
        if _setting(active, field) not in (None, wanted):
            report("WARN" if balanced else "INFO", "MODEL_OVERRIDE", f"The selected profile sets {field}.")
    return _setting(data, "model"), _setting(data, "model_reasoning_effort")


def _claude_settings(data):
    model = _setting(data, "model")
    settings = _mapping(data.get("modelSettings", {}))
    per_model = _mapping(settings.get(model, {}))
    effort = _setting(per_model, "effortLevel") or _setting(data, "effortLevel")
    return model, effort


def _claude_overrides(env, source, expected, balanced, report):
    for key in (
        "ANTHROPIC_MODEL", "CLAUDE_CODE_SUBAGENT_MODEL", "CLAUDE_CODE_EFFORT_LEVEL",
        "ANTHROPIC_DEFAULT_HAIKU_MODEL", "ANTHROPIC_DEFAULT_SONNET_MODEL",
        "ANTHROPIC_DEFAULT_OPUS_MODEL",
    ):
        value = str(env.get(key, "")).strip()
        main = key == "ANTHROPIC_MODEL"  # The other variables can change specialists too.
        if value and not (main and value == expected[0]):
            report("INFO" if main and not balanced else "WARN", "MODEL_OVERRIDE", f"Check {key} in {source} for a model or effort override.")


def _gemini_settings(data):
    model_section = _mapping(data.get("model", {}))
    return _setting(model_section, "name"), ""


def _gemini_overrides(env, source, expected, balanced, report):
    value = str(env.get("GEMINI_MODEL", "")).strip()
    if value and value != expected[0]:
        report("INFO" if not balanced else "WARN", "MODEL_OVERRIDE",
               f"Check GEMINI_MODEL in {source} for a model override.")


def _check_main(client, data, expected, balanced, report, has_main_settings=True):
    if not has_main_settings:
        report("INFO", "MAIN_SETTINGS",
               "Main session model is configured in the client UI; specialist roles define per-role assignments.")
        return
    if client == "codex":
        actual = _codex_settings(data, expected, balanced, report)
    elif client == "claude":
        _claude_overrides(_mapping(data.get("env", {})), "settings.json env", expected, balanced, report)
        actual = _claude_settings(data)
    elif client == "gemini":
        actual = _gemini_settings(data)
        if actual[0] == expected[0]:
            report("PASS", "MAIN_SETTINGS", f"Main defaults match {expected[0]}.")
            return
        if actual[0] is None:
            report("WARN" if balanced else "INFO", "MAIN_SETTINGS",
                   "Main model is unset. Use --balanced to install the default.")
        else:
            report("WARN" if balanced else "INFO", "MAIN_MODEL",
                   f"Configured main model differs from {expected[0]}.")
        return
    else:
        raise ValueError
    if list(actual) == expected:
        report("PASS", "MAIN_SETTINGS", f"Main defaults match {expected[0]} at {expected[1]} effort.")
        return
    if None in actual:
        report("WARN" if balanced else "INFO", "MAIN_SETTINGS",
               "Main model or effort is unset. Use --balanced to install both defaults.")
    for field, current, wanted in zip(("MODEL", "EFFORT"), actual, expected):
        if current is not None and current != wanted:
            # Only --balanced asks for the release defaults.
            report("WARN" if balanced else "INFO", "MAIN_" + field, f"Configured main {field.lower()} differs from {wanted}.")


def _check_mcp(client, home, root, data, report):
    if client == "codex":
        servers = _mapping(data.get("mcp_servers", {}))
    elif client == "claude":
        # Claude keeps user MCP servers separately from settings.json.
        directory = root if os.environ.get("CLAUDE_CONFIG_DIR") else home
        user = _settings(directory / ".claude.json")
        servers = _mapping(user.get("mcpServers", {}))
    elif client == "gemini":
        servers = _mapping((data or {}).get("mcpServers", {}))
    elif client == "cursor":
        user = _settings(root / "mcp.json")
        servers = _mapping(user.get("mcpServers", {}))
    elif client == "antigravity":
        user = _settings(root / "mcp_config.json")
        servers = _mapping(user.get("mcpServers", {}))
    else:
        raise ValueError
    enabled_names = set()
    missing = deprecated = 0
    for name, server in servers.items():
        # Antigravity marks a server as disabled. The other clients mark it as enabled.
        if client == "antigravity":
            enabled = not _flag(server, "disabled", False)
        else:
            enabled = _flag(server, "enabled", True)
        if not enabled:
            continue
        enabled_names.add(name)
        if client == "codex":
            key = _setting(server, "bearer_token_env_var")
            if key and not os.environ.get(key, "").strip():
                missing += 1
        elif server.get("type") == "sse":
            deprecated += 1
    disabled = len(servers) - len(enabled_names)
    if disabled:
        report("INFO", "MCP_DISABLED", f"Skipped {disabled} disabled MCP server(s).")
    if missing:
        report("WARN", "MCP_TOKEN", f"Check bearer_token_env_var for {missing} unset or empty token(s).")
    if deprecated:
        report("WARN", "LEGACY_SETTING", "MCP over SSE is deprecated. Check for an HTTP endpoint.")
    report("INFO", "MCP_CONFIG", f"Found {len(servers)} user MCP server definition(s).")
    return enabled_names


def _check_claude_rule(root, expected, report):
    try:
        text = _read_profile_file(root / "rules/agent-crew.md")
    except FileNotFoundError:
        report("WARN", "CLAUDE_RULE", "The balanced delegation rule is missing.")
    except (OSError, ValueError):
        report("ERROR", "CLAUDE_RULE", "Cannot safely read rules/agent-crew.md.")
    else:
        if hashlib.sha256(text.encode()).hexdigest() != expected:
            report("WARN", "CLAUDE_RULE", "Review changes to rules/agent-crew.md.")
        else:
            report("PASS", "CLAUDE_RULE", "The delegation rule matches this release.")


def _frontmatter(source, name_only=False):
    """Read the release's flat YAML scalars without parsing instructions or nested fields."""
    lines = iter(source.splitlines())
    if next(lines, "").rstrip() != "---":
        if name_only:
            return {}  # An unrelated Markdown document.
        raise ValueError
    fields = {}
    for line in lines:
        if line.rstrip() == "---":
            return fields
        if not line or line.startswith((" ", "#", "\t", "-")):
            continue  # Nested values, including unindented lists.
        key, colon, value = line.partition(":")
        if not colon and not name_only:
            raise ValueError
        match = re.fullmatch(r"""(['"]?)(name|model|effort)\1""", key.rstrip())
        if match and (not name_only or match[2] == "name"):
            key = match[2]
            if name_only:
                # Read any spelling as the installer does, so both report the same duplicates.
                declared = re.fullmatch(r"""(["'])(.*?)\1.*|([^"'#].*?)\s*(?:#.*)?""", value.strip())
                name = (declared[2] or declared[3]) if declared else None
                return {"name": name} if name else {}
            scalar = re.fullmatch(r"""(['"]?)([][a-zA-Z0-9_.:/-]+)\1(?:\s+#.*)?""", value.strip())
            if not scalar or key in fields:
                raise ValueError
            fields[key] = scalar[2]
    if name_only:
        return {}  # Text after a horizontal rule, not metadata.
    raise ValueError


def _entries(root, kind, client, expected):
    """Match the installer's discovery scopes. For Claude roles, also enter linked directories."""
    pending = [root]
    seen = {root}
    budget = 20000
    role_suffix = ".toml" if client == "codex" else ".md"
    while pending:
        directory = pending.pop()
        try:
            with _directory(directory) as fd, os.scandir(fd) as entries:
                for entry in entries:
                    budget -= 1
                    if budget < 0:
                        raise OSError  # A link can lead to a huge tree.
                    path = directory / entry.name
                    if kind == "SKILL":
                        if entry.name in expected or (not entry.name.startswith(".") and
                                (entry.is_symlink() or entry.is_dir(follow_symlinks=False))):
                            yield path / "SKILL.md", entry.name
                    elif client == "claude" and entry.is_dir():
                        # A linked directory can hold role declarations too. Visit each once.
                        target = Path(os.path.realpath(path))
                        if target not in seen:
                            seen.add(target)
                            pending.append(target)
                    elif client == "antigravity" and directory == root and entry.is_dir():
                        yield path / "agent.md", None
                    elif path.suffix == role_suffix:
                        yield path, path.stem if directory == root else None
        except FileNotFoundError:
            continue


def _check_install(client, roots, kind, expected, report, has_effort=True):
    """Check the managed first root. Scan any other root only for duplicate names."""
    declarations = Counter()
    present = set()
    clean = scanned = True
    for root in roots:
        try:
            for path, slot in _entries(root, kind, client, expected):
                managed = root == roots[0] and slot in expected
                try:
                    # Personal definitions may be links. Read only their name, as the installer does.
                    source = _read_profile_file(path if managed else Path(os.path.realpath(path)))
                    if path.suffix == ".toml":
                        fields = tomllib.loads(source)
                    else:
                        fields = _frontmatter(source, name_only=not managed)
                    name = _setting(fields, "name")
                    if name is None and kind == "SKILL" and not managed:
                        name = path.parent.name  # As in the installer's scan.
                except FileNotFoundError:
                    continue
                except (OSError, ValueError, RecursionError) as error:
                    if not managed:
                        if isinstance(error, NotADirectoryError):
                            continue  # A link to a file is not a skill directory.
                        report("ERROR", "SCAN_INCOMPLETE",
                               f"Cannot safely check a possible duplicate {kind.lower()} declaration.")
                        clean = False
                        continue
                    name = None
                if name in expected:
                    declarations[name] += 1
                if not managed:
                    continue
                present.add(slot)
                if name != slot:
                    report("ERROR", kind + "_INVALID", f"{slot} is unreadable or has an invalid declaration.")
                    clean = False
                elif kind == "ROLE":
                    checks = [("model", "MODEL", expected[slot][0])]
                    if has_effort:
                        effort_key = "model_reasoning_effort" if client == "codex" else "effort"
                        checks.append((effort_key, "EFFORT", expected[slot][1]))
                    for key, label, value in checks:
                        if fields.get(key) != value:
                            report("WARN", "ROLE_" + label, f"{slot} should set {key} to {value}.")
                            clean = False
        except OSError:
            report("ERROR", "SCAN_INCOMPLETE",
                   f"Cannot safely scan a {kind.lower()} directory. Check permissions and symbolic links.")
            clean = scanned = False
    for name in expected:
        if declarations[name] > 1:
            report("ERROR", kind + "_DUPLICATE", f"{name} is declared more than once.")
            clean = False
    missing = sorted(set(expected) - present)
    if missing and scanned:
        report("WARN", kind + "_MISSING", ", ".join(missing) + " missing from managed locations.")
    elif clean:
        count = len(expected)
        if kind == "ROLE":
            label = "role assignments match"
        elif count == 1:
            label = "skill entry point found"
        else:
            label = "skill entry points found"
        report("PASS", kind + "S", f"{count} {label}.")


def _check_shared_skills(client, home, roots, expected, report):
    """Report an Agent Crew copy for another client or release in a folder that this client also reads."""
    hashes = expected.get("shared_sha256")
    if not hashes:
        return
    root = Path(roots[client])
    both = "Install both clients with one --target list."
    move = "Move that copy out of the skills directory."

    def remedy_for(other):
        """Installing both helps only when that client's installation writes to its default folder."""
        return both if roots[other] == str(home / f".{other}") else move

    # Codex writes only to the home folder, and GEMINI_CLI_HOME can name another one.
    gemini_folder = ("~/.agents/skills", both) if root.parent == home else ("$GEMINI_CLI_HOME/.agents/skills", move)
    folders = {
        "gemini": [(root.parent / ".agents/skills", *gemini_folder)],
        "cursor": [(home / ".agents/skills", "~/.agents/skills", both),
                   (home / ".claude/skills", "~/.claude/skills", remedy_for("claude")),
                   (home / ".codex/skills", "~/.codex/skills", move)],
        "antigravity": [(home / ".gemini/skills", "~/.gemini/skills", remedy_for("gemini")),
                        (home / ".gemini/antigravity-cli/skills", "~/.gemini/antigravity-cli/skills", move)],
    }[client]

    def read(path):
        return _read_profile_file(Path(os.path.realpath(path)))

    for folder, label, remedy in folders:
        try:
            for entry, slot in _entries(Path(os.path.realpath(folder)), "SKILL", client, expected["skills"]):
                try:
                    name = _setting(_frontmatter(read(entry), name_only=True), "name") or slot
                except (FileNotFoundError, NotADirectoryError):
                    continue
                if name not in expected["skills"]:
                    continue
                try:
                    current = all(
                        hashlib.sha256(read(entry.parent / "references" / file).encode()).hexdigest() == wanted
                        for file, wanted in hashes.items()
                    )
                except FileNotFoundError:
                    current = False
                if not current:
                    report("WARN", "SKILL_SHARED", f"{label}, which this client also reads, has an Agent Crew "
                                                   f"copy for another client or release. {remedy}")
                    break
        except (OSError, ValueError, RecursionError):
            report("WARN", "SKILL_SHARED", f"Cannot check {label}, which this client also reads.")


def diagnose(client, home, roots, expected, balanced, report):
    root = Path(roots[client])
    failed = False

    def emit(level, code, message):
        nonlocal failed
        if level == "ERROR":
            failed = True
        report(level, code, message)

    has_main = expected.get("has_main_settings", client in ("codex", "claude", "gemini"))
    has_effort = expected.get("has_effort", client in ("codex", "claude"))

    if client == "claude":
        _claude_overrides(os.environ, "the environment", expected["main"], balanced, emit)
    elif client == "gemini":
        _gemini_overrides(os.environ, "the environment", expected["main"], balanced, emit)

    data = None
    if has_main:
        filename = "config.toml" if client == "codex" else "settings.json"
        try:
            data = _settings(root / filename)
            _check_main(client, data, expected["main"], balanced, emit, has_main_settings=True)
        except (OSError, ValueError, RecursionError):
            emit("ERROR", "MAIN_SETTINGS",
                 f"Cannot safely read {filename}. Check syntax, permissions and symbolic links."
                 + (" Comments are not supported." if client == "gemini" else ""))
    else:
        _check_main(client, {}, expected["main"], balanced, emit, has_main_settings=False)

    if client == "claude" and balanced:
        _check_claude_rule(root, expected["rule_sha256"], emit)
    enabled = set()
    if data is not None or client not in ("codex", "gemini"):
        try:
            enabled = _check_mcp(client, home, root, data, emit)
        except (OSError, ValueError, RecursionError):
            emit("ERROR", "MCP_CONFIG", "Cannot safely read the user MCP configuration.")
    skills = [root / "skills"]
    if client == "codex" and home / ".agents/skills" not in skills:
        skills.insert(0, home / ".agents/skills")  # Codex also reads its own root.
    _check_install(client, skills, "SKILL", expected["skills"], emit, has_effort=has_effort)
    _check_shared_skills(client, home, roots, expected, emit)
    _check_install(client, [root / "agents"], "ROLE", expected["roles"], emit, has_effort=has_effort)
    return set() if failed else enabled


def diagnose_addons(home, report):
    root = Path(os.environ.get("XDG_DATA_HOME") or str(home / ".local/share")) / "agent-crew/addons"
    try:
        with _directory(root) as fd, os.scandir(fd) as entries:
            names = sorted(e.name for e in entries if not e.name.startswith("."))
    except FileNotFoundError:
        report("addons", "INFO", "ADDONS_NONE", "No optional addons installed.")
        return
    except OSError:
        report("addons", "ERROR", "ADDONS_DIR", "Cannot safely inspect the installed addons directory.")
        return
    if not names:
        report("addons", "INFO", "ADDONS_NONE", "No optional addons installed.")
        return
    for aid in names:
        tag, adir = f"addon:{aid}", root / aid
        try:
            meta = tomllib.loads(_read_profile_file(adir / "addon.toml"))
            if meta.get("api_version") != 1 or meta.get("id") != aid:
                raise ValueError
            rows = _read_profile_file(adir / "manifest.tsv").splitlines()
        except (OSError, ValueError):
            report(tag, "ERROR", "ADDON_MANIFEST", f"Invalid or unreadable manifest for {aid}.")
            continue
        bad = False
        for row in rows:
            parts = row.split("\t")
            if len(parts) != 2 or not re.fullmatch(r"[0-9a-f]{64}", parts[0]) or parts[1].startswith("/") or ".." in Path(parts[1]).parts:
                bad = True
                break
            try:
                if hashlib.sha256(_read_profile_bytes(adir / parts[1])).hexdigest() != parts[0]:
                    bad = True
                    break
            except (OSError, ValueError):
                bad = True
                break
        if bad:
            report(tag, "ERROR", "ADDON_CORRUPT", f"Installed files for {aid} failed checksum verification.")
        elif aid == "archify" and shutil.which("node") is None:
            report(tag, "WARN", "NODE_MISSING", "Node.js 18+ is required to run the Archify addon.")
        else:
            report(tag, "PASS", "ADDON_OK", f"{aid} addon verified.")

