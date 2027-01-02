"""Exercise multi-client build emission, installer lifecycle, and doctor checks."""

from __future__ import annotations

import functools
import json
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import yaml

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from test_installer import INSTALLER_TIMEOUT, path_snapshot
from tools import build

NEW_CLIENTS = ("gemini", "cursor", "antigravity")
SHARED_FILES = ("assignments.md", "roles.tsv")
ALL_CLIENTS = ("codex", "claude", "gemini", "cursor", "antigravity")
SYSTEM_PATH = "/usr/bin:/bin:/usr/sbin:/sbin"
NEW_ROOTS = {"gemini": ".gemini", "cursor": ".cursor", "antigravity": ".gemini/config"}
# The installer's time grows with the number of files, so most tests install a few real ones.
SHORT_ROLES = ("architect", "context-explorer", "reviewer")
SHORT_SKILL = ("SKILL.md", "scripts/candidate.sh", *(f"references/{name}" for name in SHARED_FILES))


def short_payload() -> dict[str, bytes]:
    files = {}
    for path, data in build.payload("balanced").items():
        client, _, name = path.partition("/")
        if client in ALL_CLIENTS:
            if name.startswith("agents/"):
                keep = Path(name).stem.replace("_", "-") in SHORT_ROLES
            else:
                keep = name.removeprefix("skills/agent-crew/") in SHORT_SKILL
            if not keep:
                continue
        if path.endswith("roles.tsv"):
            data = b"".join(row for row in data.splitlines(keepends=True)
                            if row.split(b"\t")[1].decode().replace("_", "-") in SHORT_ROLES)
        files[path] = data
    files["manifest.tsv"] = "".join(f"{build.digest(data)}\t{path}\n" for path, data in sorted(files.items())
                                    if path != "manifest.tsv").encode()
    return files


@functools.cache
def release(short: bool) -> tuple[dict[str, bytes], bytes, bytes]:
    files = short_payload() if short else build.payload("balanced")
    return files, *build.render("v3.0.0", files)


def parse_frontmatter(text: str) -> tuple[dict, str]:
    assert text.startswith("---\n"), "expected YAML frontmatter"
    raw, body = text[4:].split("\n---\n", 1)
    return yaml.safe_load(raw), body


class MultiClientBuildTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.files = build.payload("balanced")
        cls.catalog = build.roles()

    def test_all_five_clients_emit_fourteen_roles_and_skill_tree(self) -> None:
        self.assertEqual(tuple(build.PLATFORMS), ALL_CLIENTS)
        for client in ALL_CLIENTS:
            ext = build.role_ext(client)
            agents = [p for p in self.files if p.startswith(f"{client}/agents/") and p.endswith(ext)]
            self.assertEqual(len(agents), 14, client)
            self.assertIn(f"{client}/skills/agent-crew/SKILL.md", self.files)
            self.assertIn(f"{client}/skills/agent-crew/references/roles.tsv", self.files)
            self.assertNotIn(f"{client}/skills/agent-crew/archify/runtime.tar.gz", self.files)
        archify_files = build._addons_module().addon_payload("archify")
        self.assertEqual(build.digest(archify_files["runtime.tar.gz"]), build.ARCHIFY_SHA256)

    def test_gemini_agent_frontmatter_and_tool_isolation(self) -> None:
        settings = build.platform("gemini")
        for role, spec in self.catalog.items():
            name = build.native("gemini", role)
            meta, body = parse_frontmatter(self.files[f"gemini/agents/{name}.md"].decode())
            self.assertEqual(meta["name"], name)
            self.assertEqual(meta["description"], spec["description"])
            self.assertEqual(meta["kind"], "local")
            self.assertEqual(meta["model"], settings["assignments"][role][0])
            self.assertNotIn("effort", meta)
            self.assertEqual(meta["tools"], settings["tools"][spec["capability"]])
            for field in ("max_turns", "timeout_mins"):
                self.assertIs(type(meta.get(field)), int, f"{role} {field}")
                self.assertEqual(meta[field], settings[field][spec["capability"]])
            if spec["capability"] in {"edit", "execute"}:
                # The client stops a role at 30 turns or 10 minutes by default.
                self.assertGreater(meta["max_turns"], 30)
                self.assertGreater(meta["timeout_mins"], 10)
            if spec["capability"] in {"inspect", "draft"}:
                self.assertNotIn("run_shell_command", meta["tools"])
                self.assertNotIn("write_file", meta["tools"])
                self.assertNotIn("replace", meta["tools"])
            if spec["capability"] == "execute":
                self.assertIn("run_shell_command", meta["tools"])
                self.assertNotIn("write_file", meta["tools"])
                self.assertNotIn("replace", meta["tools"])
            if spec["capability"] == "edit":
                self.assertLessEqual({"run_shell_command", "write_file", "replace"}, set(meta["tools"]))
            self.assertTrue(body.strip())

    def test_payload_has_no_retired_gemini_model(self) -> None:
        for path, data in self.files.items():
            self.assertNotIn(b"gemini-3-pro-preview", data, path)

    def test_gemini_limits_must_be_positive_integers(self) -> None:
        for field in ("max_turns", "timeout_mins"):
            for value in (0, -1, True, "30", None):
                with self.subTest(field=field, value=value):
                    settings = build.platform("gemini")
                    if value is None:
                        settings.setdefault(field, {}).pop("inspect", None)
                    else:
                        settings.setdefault(field, {})["inspect"] = value
                    with self.assertRaisesRegex(ValueError, f"invalid {field} table for gemini"):
                        build._validate_capability_config("gemini", settings)

    def test_invalid_platform_configuration_names_the_client(self) -> None:
        def without(table: str):
            return lambda settings: settings[table].pop("inspect")

        def with_value(table: str, key: str, value: object):
            return lambda settings: settings[table].update({key: value})

        cases = [
            *((client, "invalid assignment for {} coder: ", with_value("assignments", "coder", value))
              for client in ALL_CLIENTS for value in ([], ["pro"], ["pro", "", ""], ["?", ""])),
            *((client, "invalid assignment for {} coder: ", with_value("assignments", "coder", ["inherit", "high"]))
              for client in NEW_CLIENTS),
            *((client, "invalid tools table for {}", change)
              for client in ("claude", "gemini", "antigravity")
              for change in (without("tools"), with_value("tools", "inspect", []))),
            *(("antigravity", "invalid command_execution_policy table for {}", change)
              for change in (without("command_execution_policy"),
                             with_value("command_execution_policy", "inspect", "always"))),
            *(("cursor", "invalid readonly table for {}", change)
              for change in (without("readonly"), with_value("readonly", "inspect", "true"))),
        ]
        for client, message, change in cases:
            settings = build.platform(client)
            change(settings)
            with self.subTest(client=client, message=message, settings=settings["assignments"]["coder"]):
                with patch.object(build.tomllib, "loads", side_effect=[settings, self.catalog]):
                    with self.assertRaisesRegex(ValueError, message.format(client)):
                        build.platform(client)

    def test_cursor_agent_frontmatter_and_readonly_boundaries(self) -> None:
        settings = build.platform("cursor")
        for role, spec in self.catalog.items():
            name = build.native("cursor", role)
            meta, body = parse_frontmatter(self.files[f"cursor/agents/{name}.md"].decode())
            self.assertEqual(meta["name"], name)
            self.assertEqual(meta["description"], spec["description"])
            self.assertEqual(meta["model"], settings["assignments"][role][0])
            self.assertEqual(meta["model"], "inherit")
            self.assertIs(meta["readonly"], spec["capability"] in {"inspect", "draft"})
            self.assertIs(meta["is_background"], False)
            self.assertNotIn("effort", meta)
            self.assertNotIn("tools", meta)
            self.assertTrue(body.strip())

    def test_antigravity_agent_frontmatter_tiers_and_policies(self) -> None:
        settings = build.platform("antigravity")
        for role, spec in self.catalog.items():
            name = build.native("antigravity", role)
            meta, body = parse_frontmatter(self.files[f"antigravity/agents/{name}.md"].decode())
            self.assertEqual(meta["name"], name)
            self.assertEqual(meta["description"], spec["description"])
            self.assertIs(meta["subagent"], True)
            self.assertIs(meta["mainAgent"], False)
            self.assertIn(meta["model"], {"pro", "flash"})
            self.assertEqual(meta["model"], settings["assignments"][role][0])
            self.assertEqual(meta["tools"], settings["tools"][spec["capability"]])
            runs_commands = spec["capability"] in {"execute", "edit"}
            self.assertEqual(meta["commandExecutionPolicy"], "sandbox" if runs_commands else "off")
            for tool in ("run_command", "manage_task"):
                self.assertEqual(tool in meta["tools"], runs_commands, f"{role} {tool}")
            for tool in ("edit_file", "write_file"):
                self.assertEqual(tool in meta["tools"], spec["capability"] == "edit", f"{role} {tool}")
            self.assertTrue(body.strip())

    def test_native_dispatch_instructions_match_each_client(self) -> None:
        def shared(client: str, name: str) -> bytes:
            return self.files[f"{client}/skills/agent-crew/references/{name}"]

        for client in ("codex", "claude"):
            handoff = shared(client, "assignments.md").decode()
            self.assertIn("Use Codex `spawn_agent` or Claude Code `Agent`.", handoff, client)
            self.assertNotIn("Antigravity", handoff, client)
        # Each new client can load another client's copy, so the text must name every tool.
        for client in NEW_CLIENTS:
            handoff = shared(client, "assignments.md").decode()
            self.assertEqual(handoff.count(build.SHARED_DISPATCH), 1, client)
            for tool in ("`spawn_agent`", "`Agent`", "`invoke_subagent`", "Gemini CLI subagent", "Cursor subagent"):
                self.assertIn(tool, handoff, client)
            self.assertIn("Antigravity read-only roles cannot search, so give them exact file paths or use "
                          "`context-explorer`.", handoff, client)
            self.assertEqual(shared(client, "assignments.md"), shared("gemini", "assignments.md"), client)
            self.assertEqual(shared(client, "roles.tsv"), self.files["roles.tsv"], client)

    def test_gemini_default_settings_template(self) -> None:
        gemini_json = json.loads(self.files["settings/gemini.json"].decode())
        self.assertEqual(gemini_json, {"model": {"name": build.platform("gemini")["main"][0]}})

    def test_premium_profile_builds_cleanly_for_all_five_clients(self) -> None:
        premium = build.payload("premium")
        self.assertEqual(len(premium["roles.tsv"].decode().splitlines()), 5 * 14)
        self.assertEqual(
            json.loads(premium["settings/gemini.json"].decode()),
            {"model": {"name": build.platform("gemini", "balanced")["main"][0]}},
        )


class InstallerCase(unittest.TestCase):
    short = True

    @classmethod
    def setUpClass(cls) -> None:
        directory = tempfile.TemporaryDirectory(prefix="agent-crew-multi-build-")
        cls.addClassCleanup(directory.cleanup)
        cls.installer = Path(directory.name) / "install.sh"
        cls.bundle = Path(directory.name) / "agent-crew.tar.gz"
        cls.files, script, bundle = release(cls.short)
        cls.installer.write_bytes(script)
        cls.bundle.write_bytes(bundle)

    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory(prefix="agent-crew-multi-home-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.home = self.root / "home"
        self.state = self.root / "state"
        self.commands = self.root / "bin"
        for directory in (self.home, self.state, self.commands):
            directory.mkdir()
        # Provide real python3 so --balanced merge and --doctor work offline without network.
        python_link = self.commands / "python3"
        python_link.symlink_to(sys.executable)
        curl = self.commands / "curl"
        curl.write_text("#!/bin/sh\necho unexpected network >&2\nexit 43\n", encoding="utf-8")
        curl.chmod(0o755)
        self.env = {
            "HOME": str(self.home),
            "XDG_STATE_HOME": str(self.state),
            "PATH": f"{self.commands}:{SYSTEM_PATH}",
            "LANG": "C",
            "LC_ALL": "C",
            "TMPDIR": str(self.root),
        }

    def run_installer(self, *args: str, env: dict[str, str] | None = None,
                      expect_ok: bool = True) -> subprocess.CompletedProcess[str]:
        result = subprocess.run(
            ["/bin/sh", str(self.installer), *args],
            env=self.env if env is None else env,
            text=True, capture_output=True, timeout=INSTALLER_TIMEOUT,
        )
        if expect_ok:
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        else:
            self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        return result

    def stub(self, *names: str) -> None:
        for name in names:
            path = self.commands / name
            path.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            path.chmod(0o755)

    def skill(self, root: str) -> Path:
        return self.home / root / "skills/agent-crew"

    def act(self, target: str, *args: str, expect_ok: bool = True) -> subprocess.CompletedProcess[str]:
        bundle = () if {"--rollback", "--doctor"} & set(args) else ("--bundle", str(self.bundle))
        return self.run_installer("--target", target, *bundle, *args, expect_ok=expect_ok)

    def assert_plain(self, client: str, root: str) -> None:
        prefix = f"{client}/skills/agent-crew/"
        for path, data in self.files.items():
            if path.startswith(prefix):
                self.assertEqual((self.skill(root) / path.removeprefix(prefix)).read_bytes(), data, path)

    def assert_shared(self, client: str, root: str) -> None:
        """Only the two shared files may differ from the client's own members."""
        prefix = f"{client}/skills/agent-crew/"
        for path, data in self.files.items():
            if path.startswith(prefix):
                name = path.removeprefix(prefix)
                if name.removeprefix("references/") in SHARED_FILES:
                    data = self.files[f"gemini/skills/agent-crew/{name}"]
                self.assertEqual((self.skill(root) / name).read_bytes(), data, path)


class CompleteBundleTests(InstallerCase):
    """Install every file of the release."""
    short = False

    def test_single_client_install_matches_the_bundle(self) -> None:
        for client, root, agents in (("codex", ".agents", ".codex"), ("claude", ".claude", ".claude")):
            with self.subTest(client=client):
                self.act(client)
                self.assert_plain(client, root)
                for path, data in self.files.items():
                    if path.startswith(f"{client}/agents/"):
                        self.assertEqual((self.home / agents / path.split("/", 1)[1]).read_bytes(), data, path)
                self.act(client, "--check")
                self.act(client, "--rollback")

    def test_target_all_installs_checks_doctors_and_rolls_back_all_five_clients(self) -> None:
        self.act("all", "--balanced")
        for client, root in {"codex": ".agents", "claude": ".claude", **NEW_ROOTS}.items():
            (self.assert_plain if client in NEW_CLIENTS else self.assert_shared)(client, root)
            agents = self.home / (".codex" if client == "codex" else root) / "agents"
            self.assertEqual(len(list(agents.glob("*" + build.role_ext(client)))), 14, client)
        self.act("all", "--balanced", "--check")
        doctor = self.act("all", "--balanced", "--doctor")
        self.assertIn("Warnings 0 | Errors 0", doctor.stdout)
        for client in ALL_CLIENTS:
            self.assertIn(f"PASS [{client}] ROLES - 14 role assignments match.", doctor.stdout)
        self.act("all", "--rollback")
        self.assertEqual(path_snapshot(self.home), {})


class MultiClientInstallerAndDoctorTests(InstallerCase):
    def test_individual_install_check_doctor_and_rollback_for_new_clients(self) -> None:
        for client, folder in NEW_ROOTS.items():
            root = self.home / folder
            with self.subTest(client=client):
                preview = self.run_installer(
                    "--target", client, "--balanced", "--bundle", str(self.bundle), "--dry-run",
                )
                self.assertIn(f"install\t{root}/skills/agent-crew/SKILL.md", preview.stdout)
                self.assertFalse(root.exists())

                self.run_installer("--target", client, "--balanced", "--bundle", str(self.bundle))
                self.assertTrue((root / "skills/agent-crew/SKILL.md").is_file())
                self.assertEqual({path.stem for path in (root / "agents").iterdir()}, set(SHORT_ROLES))

                self.run_installer("--target", client, "--balanced", "--bundle", str(self.bundle), "--check")
                listed = self.run_installer(
                    "--target", client, "--balanced", "--bundle", str(self.bundle), "--list-roles",
                )
                self.assertIn(f"{client}\tmain\t", listed.stdout)
                if client in ("cursor", "antigravity"):
                    self.assertIn("\tclient-ui\t", listed.stdout)

                doctor = self.run_installer("--doctor", "--target", client, "--balanced")
                self.assertIn("Warnings 0 | Errors 0", doctor.stdout)
                self.assertIn(f"INFO [{client}] MCP_OFFLINE - Login status not tested. Check MCP servers directly in {client}.", doctor.stdout)
                self.assertNotIn("--probe-mcp", doctor.stdout)
                if client == "gemini":
                    self.assertIn("PASS [gemini] MAIN_SETTINGS", doctor.stdout)
                else:
                    self.assertIn(f"INFO [{client}] MAIN_SETTINGS", doctor.stdout)

                probe = self.run_installer("--doctor", "--target", client, "--probe-mcp")
                self.assertIn("MCP_PROBE_UNSUPPORTED", probe.stdout)

                # Rollback cleanly removes the installed files for that client.
                self.run_installer("--target", client, "--rollback")
                self.assertFalse((root / "skills/agent-crew/SKILL.md").exists())
                self.assertFalse((root / "agents/reviewer.md").exists())

    def test_gemini_and_antigravity_coinstall_without_path_collision(self) -> None:
        self.run_installer(
            "--target", "gemini,antigravity", "--balanced", "--bundle", str(self.bundle),
        )
        self.assertTrue((self.home / ".gemini/skills/agent-crew/SKILL.md").is_file())
        self.assertTrue((self.home / ".gemini/config/skills/agent-crew/SKILL.md").is_file())
        self.assertTrue((self.home / ".gemini/settings.json").is_file())
        self.assertFalse((self.home / ".gemini/config/settings.json").exists())

        doctor = self.run_installer("--doctor", "--target", "gemini,antigravity", "--balanced")
        self.assertIn("Warnings 0 | Errors 0", doctor.stdout)

    def test_claude_gemini_overlapping_profiles_refused(self) -> None:
        env = {**self.env, "CLAUDE_CONFIG_DIR": str(self.home / ".gemini")}
        refused = self.run_installer(
            "--target", "claude,gemini", "--bundle", str(self.bundle), env=env, expect_ok=False,
        )
        self.assertIn("Several files target the same destination", refused.stderr)
        self.assertEqual(path_snapshot(self.home), {})

    def test_gemini_balanced_merges_existing_settings_and_detects_env_override(self) -> None:
        gemini_dir = self.home / ".gemini"
        gemini_dir.mkdir(parents=True)
        settings_path = gemini_dir / "settings.json"
        settings_path.write_text(
            '{\n  "theme": "dark",\n  "model": {"maxSessionTurns": 50},\n  "mcpServers": {"github": {"command": "gh"}}\n}\n',
            encoding="utf-8",
        )
        self.run_installer("--target", "gemini", "--balanced", "--bundle", str(self.bundle))
        merged = json.loads(settings_path.read_text(encoding="utf-8"))
        self.assertEqual(merged["theme"], "dark")
        self.assertEqual(merged["model"]["maxSessionTurns"], 50)
        self.assertEqual(merged["model"]["name"], build.platform("gemini")["main"][0])
        self.assertIn("github", merged["mcpServers"])

        env_override = {**self.env, "GEMINI_MODEL": "gemini-2.5-flash"}
        warned = self.run_installer("--doctor", "--target", "gemini", "--balanced",
                                    env=env_override, expect_ok=False)
        self.assertIn("WARN [gemini] MODEL_OVERRIDE", warned.stdout)

    def test_gemini_malformed_settings_does_not_report_zero_mcp_servers(self) -> None:
        self.run_installer("--target", "gemini", "--bundle", str(self.bundle))
        (self.home / ".gemini/settings.json").write_text("{not valid json", encoding="utf-8")
        result = self.run_installer("--doctor", "--target", "gemini", expect_ok=False)
        self.assertIn("ERROR [gemini] MAIN_SETTINGS", result.stdout)
        self.assertNotIn("MCP_CONFIG", result.stdout)

    def test_gemini_cli_home_resolves_dot_gemini_profile(self) -> None:
        cli_home = self.root / "gemini-cli-home"
        cli_home.mkdir()
        env = {**self.env, "GEMINI_CLI_HOME": str(cli_home)}
        self.run_installer("--target", "gemini", "--balanced", "--bundle", str(self.bundle), env=env)
        self.assertTrue((cli_home / ".gemini/skills/agent-crew/SKILL.md").is_file())
        self.assertTrue((cli_home / ".gemini/settings.json").is_file())
        self.assertFalse((self.home / ".gemini").exists())
        doctor = self.run_installer("--doctor", "--target", "gemini", "--balanced", env=env)
        self.assertIn("Warnings 0 | Errors 0", doctor.stdout)

    def test_antigravity_check_recognizes_agy_executable(self) -> None:
        agy = self.commands / "agy"
        agy.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        agy.chmod(0o755)
        self.run_installer("--target", "antigravity", "--bundle", str(self.bundle))
        checked = self.run_installer("--target", "antigravity", "--bundle", str(self.bundle), "--check")
        self.assertNotIn("client executable unavailable", checked.stderr)

    def test_antigravity_nested_agent_md_duplicate_detected_by_install_and_doctor(self) -> None:
        nested = self.home / ".gemini/config/agents/architect"
        nested.mkdir(parents=True)
        (nested / "agent.md").write_text(
            "---\nname: architect\ndescription: Custom personal architect\n---\n\nCustom body\n",
            encoding="utf-8",
        )
        refused = self.run_installer(
            "--target", "antigravity", "--bundle", str(self.bundle), expect_ok=False,
        )
        self.assertIn("Duplicate agents name architect", refused.stderr)

        # Even if installed without the conflict first and a nested duplicate appears later,
        # --doctor must catch it.
        (nested / "agent.md").unlink()
        nested.rmdir()
        self.run_installer("--target", "antigravity", "--bundle", str(self.bundle))
        nested.mkdir(parents=True)
        (nested / "agent.md").write_text(
            "---\nname: architect\ndescription: Custom personal architect\n---\n\nCustom body\n",
            encoding="utf-8",
        )
        doctor = self.run_installer("--doctor", "--target", "antigravity", expect_ok=False)
        self.assertIn("ERROR [antigravity] ROLE_DUPLICATE", doctor.stdout)

    def test_personal_role_with_a_managed_name_is_refused_and_reported(self) -> None:
        for client in ("gemini", "cursor"):
            with self.subTest(client=client):
                personal = self.home / NEW_ROOTS[client] / "agents/my-review.md"
                personal.parent.mkdir(parents=True)
                source = "---\nname: reviewer\ndescription: My reviewer\n---\n\nMy text\n"
                personal.write_text(source, encoding="utf-8")
                refused = self.act(client, expect_ok=False)
                self.assertIn(f"Duplicate agents name reviewer at {personal}", refused.stderr)
                self.assertEqual(list(personal.parent.iterdir()), [personal])
                personal.unlink()
                self.act(client)
                personal.write_text(source, encoding="utf-8")
                doctor = self.act(client, "--doctor", expect_ok=False).stdout
                self.assertIn(f"ERROR [{client}] ROLE_DUPLICATE - reviewer is declared more than once.", doctor)

    def test_codex_gemini_overlapping_profile_skills_refused(self) -> None:
        env = {**self.env, "CODEX_HOME": str(self.home / ".gemini")}
        refused = self.run_installer(
            "--target", "codex,gemini", "--bundle", str(self.bundle), env=env, expect_ok=False,
        )
        self.assertIn("Destination overlaps Codex profile skills directory", refused.stderr)

    def test_new_clients_are_selected_only_by_name(self) -> None:
        self.stub("gemini", "cursor", "agy")
        refused = self.run_installer("--bundle", str(self.bundle), expect_ok=False)
        self.assertIn("No codex or claude executable found. Name the clients with --target, "
                      "for example --target gemini.", refused.stderr)
        self.assertEqual(path_snapshot(self.home), {})
        self.assertEqual(path_snapshot(self.state), {})
        self.stub("codex", "claude")
        preview = self.run_installer("--bundle", str(self.bundle), "--dry-run")
        self.assertIn("Dry run for install (v3.0.0): codex claude\n", preview.stderr)

    def test_unread_profile_variables_have_no_effect(self) -> None:
        names = ("GEMINI_HOME", "CURSOR_HOME", "ANTIGRAVITY_CONFIG_DIR")
        env = {**self.env, **{name: str(self.root / name) for name in names}}
        self.run_installer("--target", "gemini,cursor,antigravity", "--bundle", str(self.bundle), env=env)
        for root in (".gemini", ".cursor", ".gemini/config"):
            self.assertTrue((self.home / root / "skills/agent-crew/SKILL.md").is_file(), root)
        for name in names:
            self.assertFalse((self.root / name).exists(), name)

    def assert_refused(self, target: str, folder: Path, remedy: str,
                       modes: tuple[tuple[str, ...], ...] = ((),)) -> None:
        message = (f"{target} also reads {folder}, which holds Agent Crew text for another client "
                   f"or release. {remedy}")
        before = path_snapshot(self.home), (self.state / "agent-crew/heads.tsv").exists()
        for args in modes:
            with self.subTest(target=target, args=args):
                result = self.act(target, *args, expect_ok=False)
                self.assertIn(message, result.stderr)
                self.assertEqual((path_snapshot(self.home), (self.state / "agent-crew/heads.tsv").exists()), before)

    def test_codex_and_gemini_share_one_skill_text(self) -> None:
        self.act("codex,gemini", "--balanced")
        self.assert_shared("codex", ".agents")
        self.assert_plain("gemini", ".gemini")
        self.act("codex,gemini", "--balanced", "--check")
        self.assertIn("Already up to date", self.act("codex,gemini", "--balanced").stderr)
        doctor = self.act("codex,gemini", "--balanced", "--doctor")
        self.assertIn("Warnings 0 | Errors 0", doctor.stdout)

    def test_gemini_then_codex_in_separate_runs(self) -> None:
        self.act("gemini")
        self.act("codex")
        self.assert_shared("codex", ".agents")
        for client in ("codex", "gemini"):
            self.act(client, "--check")
            self.assertIn("Already up to date", self.act(client).stderr)

    def test_codex_then_gemini_is_refused(self) -> None:
        self.act("codex")
        self.assert_refused("gemini", self.skill(".agents"),
                            "Add codex to --target, or move that folder out of the skills directory.",
                            ((), ("--dry-run",), ("--check",), ("--replace",)))
        self.act("codex,gemini")
        self.assert_shared("codex", ".agents")

    def test_claude_and_cursor_share_one_skill_text(self) -> None:
        self.act("claude")
        self.assert_refused("cursor", self.skill(".claude"),
                            "Add claude to --target, or move that folder out of the skills directory.")
        self.act("claude,cursor")
        self.assert_shared("claude", ".claude")
        self.act("claude,cursor", "--check")

    def test_unrelated_linked_skills_do_not_stop_cursor(self) -> None:
        other = self.root / "my skills"
        (other / "notes").mkdir(parents=True)
        (other / "notes/SKILL.md").write_text("---\nname: notes\n---\n", encoding="utf-8")
        (self.home / ".claude").mkdir()
        (self.home / ".claude/skills").symlink_to(other)
        self.act("cursor")
        self.act("cursor", "--check")
        self.assertIn("Warnings 0 | Errors 0", self.act("cursor", "--doctor").stdout)

    def test_copy_in_a_folder_no_installer_writes_is_refused(self) -> None:
        for target, root in (("cursor", ".codex"), ("antigravity", ".gemini/antigravity-cli")):
            copy = self.skill(root)
            copy.mkdir(parents=True)
            (copy / "SKILL.md").write_text("---\nname: agent-crew\n---\n", encoding="utf-8")
            self.assert_refused(target, copy, "Move that folder out of the skills directory.")

    def test_copy_beside_a_custom_gemini_home_is_reported(self) -> None:
        cli_home = self.root / "gemini-cli-home"
        self.env["GEMINI_CLI_HOME"] = str(cli_home)
        self.act("gemini")
        copy = cli_home / ".agents/skills/agent-crew"
        copy.mkdir(parents=True)
        (copy / "SKILL.md").write_text("---\nname: agent-crew\n---\n", encoding="utf-8")
        self.assert_refused("gemini", copy, "Move that folder out of the skills directory.")
        doctor = self.act("gemini", "--doctor", expect_ok=False).stdout
        self.assertIn("WARN [gemini] SKILL_SHARED - $GEMINI_CLI_HOME/.agents/skills", doctor)

    def test_linked_copy_of_a_selected_client_is_not_a_conflict(self) -> None:
        self.act("cursor")
        (self.home / ".claude").mkdir()
        (self.home / ".claude/skills").symlink_to(self.home / ".cursor/skills")
        # An older release left different text, which this run is about to replace.
        (self.skill(".cursor") / "references/assignments.md").write_text("older\n", encoding="utf-8")
        self.act("cursor", "--replace")
        self.act("cursor", "--check")

    def test_gemini_and_antigravity_install_in_either_order(self) -> None:
        for order in (("gemini", "antigravity"), ("antigravity", "gemini")):
            with self.subTest(order=order):
                for client in order:
                    self.act(client)
                self.act("gemini,antigravity", "--check")
                for directory in (self.home, self.state):
                    shutil.rmtree(directory)
                    directory.mkdir()

    def test_invalid_variable_of_another_client_is_ignored(self) -> None:
        self.env["GEMINI_CLI_HOME"] = "relative"
        self.env["CLAUDE_CONFIG_DIR"] = "relative"
        for client in ("codex", "cursor", "antigravity"):
            result = self.act(client, "--dry-run")
            self.assertEqual(result.stderr, f"Dry run for install (v3.0.0): {client}\nNo files updated.\n")

    def test_rollback_of_the_reading_client_keeps_codex_verified(self) -> None:
        self.act("codex")
        self.act("codex,gemini")
        rolled = self.act("gemini", "--rollback")
        self.assertNotIn("also reads", rolled.stderr)
        self.act("codex", "--check")
        self.assertIn("Already up to date", self.act("codex").stderr)

    def test_rollback_of_codex_alone_reports_the_reading_client(self) -> None:
        self.act("codex")
        self.act("codex,gemini")
        folder = self.skill(".agents")
        rolled = self.act("codex", "--rollback")
        self.assert_plain("codex", ".agents")
        self.assertIn(f"gemini also reads {folder}, which now holds Agent Crew text for another client or "
                      "release. Install both with --target codex,gemini, or roll back gemini too with --target gemini "
                      "--rollback.", rolled.stderr)
        doctor = self.act("gemini", "--doctor", expect_ok=False)
        self.assertIn("WARN [gemini] SKILL_SHARED - ~/.agents/skills, which this client also reads, has an "
                      "Agent Crew copy for another client or release.", doctor.stdout)
        self.assertNotIn(str(self.home), doctor.stdout)
        checked = self.act("gemini", "--check", expect_ok=False)
        self.assertIn(f"gemini also reads {folder}", checked.stderr)
        for directory in (self.home, self.state):
            shutil.copytree(directory, self.root / f"saved-{directory.name}")
        self.act("codex,gemini")
        self.act("codex,gemini", "--check")
        # The joint run added a step for Gemini CLI, so one rollback returns to the installed older state.
        self.act("codex", "--rollback")
        rolled = self.act("gemini", "--rollback")
        self.assertIn(f"gemini is still installed and also reads {folder}, which holds Agent Crew text for another "
                      "client or release. Repeat --target gemini --rollback to go back further, or install them "
                      "together with --target codex,gemini.\n", rolled.stderr)
        self.assertTrue(self.skill(".gemini").exists())
        self.assertNotIn("also reads", self.act("gemini", "--rollback").stderr)
        self.assertFalse(self.skill(".gemini").exists())
        # From the same point, the other printed option leaves Codex at its first installation.
        for directory in (self.home, self.state):
            shutil.rmtree(directory)
            (self.root / f"saved-{directory.name}").rename(directory)
        self.act("gemini", "--rollback")
        self.assertFalse(self.skill(".gemini").exists())
        self.assert_plain("codex", ".agents")
        self.act("codex", "--check")

    def test_rollback_reports_every_shared_folder_of_a_client_that_stays_installed(self) -> None:
        self.act("cursor")
        (self.skill(".cursor") / "SKILL.md").unlink()
        self.act("cursor")
        for root in (".agents", ".claude", ".codex"):
            self.skill(root).mkdir(parents=True)
            (self.skill(root) / "SKILL.md").write_text("---\nname: agent-crew\n---\n", encoding="utf-8")
        rolled = self.act("cursor", "--rollback").stderr
        together = "install them together with --target codex,claude,cursor"
        for root, remedy in ((".agents", together), (".claude", together),
                             (".codex", "move that folder out of the skills directory")):
            self.assertIn(f"cursor is still installed and also reads {self.skill(root)}, which holds Agent Crew text "
                          "for another client or release. Repeat --target cursor --rollback to go back further, or "
                          f"{remedy}.\n", rolled)

    def test_doctor_reports_each_shared_folder(self) -> None:
        cases = (("gemini", ".agents", "~/.agents/skills", "codex"),
                 ("cursor", ".claude", "~/.claude/skills", "claude"),
                 ("antigravity", ".gemini", "~/.gemini/skills", "codex"))
        self.act("gemini,cursor,antigravity")
        for client, root, label, text in cases:
            with self.subTest(client=client):
                references = self.skill(root) / "references"
                references.mkdir(parents=True, exist_ok=True)
                (references.parent / "SKILL.md").write_bytes(self.files[f"{text}/skills/agent-crew/SKILL.md"])
                for name in SHARED_FILES:
                    (references / name).write_bytes(self.files[f"{text}/skills/agent-crew/references/{name}"])
                output = self.act(client, "--doctor", expect_ok=False).stdout
                self.assertIn(f"WARN [{client}] SKILL_SHARED - {label}, which this client also reads", output)
                for name in SHARED_FILES:
                    (references / name).write_bytes(self.files[f"gemini/skills/agent-crew/references/{name}"])
                self.assertIn("Warnings 0 | Errors 0", self.act(client, "--doctor").stdout)

    def test_doctor_names_an_installation_only_for_a_folder_it_writes(self) -> None:
        both, move = "Install both clients with one --target list.", "Move that copy out of the skills directory."
        for client, root, variable, default in (("cursor", ".claude", "CLAUDE_CONFIG_DIR", self.home / ".claude"),
                                                ("antigravity", ".gemini", "GEMINI_CLI_HOME", self.home)):
            self.skill(root).mkdir(parents=True)
            (self.skill(root) / "SKILL.md").write_bytes(self.files["codex/skills/agent-crew/SKILL.md"])
            # The installer compares path text, so a link to the default folder is another folder.
            link = self.root / f"{client}-link"
            link.symlink_to(default)
            for folder, remedy in ((default, both), (f"{default}/", both), (self.home / "other", move), (link, move)):
                with self.subTest(client=client, folder=folder):
                    self.env[variable] = str(folder)
                    output = self.act(client, "--doctor", expect_ok=False).stdout
                    self.assertIn(f"~/{root}/skills, which this client also reads, has an Agent Crew copy "
                                  f"for another client or release. {remedy}\n", output)

    def test_doctor_reports_an_unreadable_shared_folder(self) -> None:
        self.act("gemini")
        (self.home / ".agents").mkdir()
        (self.home / ".agents/skills").write_text("not a folder", encoding="utf-8")
        output = self.act("gemini", "--doctor", expect_ok=False).stdout
        self.assertIn("WARN [gemini] SKILL_SHARED - Cannot check ~/.agents/skills, "
                      "which this client also reads.", output)

    def test_doctor_reads_the_mcp_servers_of_each_new_client(self) -> None:
        self.act("gemini,cursor,antigravity")
        for client, name in (("gemini", "settings.json"), ("cursor", "mcp.json"),
                             ("antigravity", "mcp_config.json")):
            with self.subTest(client=client):
                config = self.home / NEW_ROOTS[client] / name
                config.write_text('{"mcpServers": {"mine": {"command": "mine"}}}', encoding="utf-8")
                output = self.act(client, "--doctor").stdout
                self.assertIn(f"INFO [{client}] MCP_CONFIG - Found 1 user MCP server definition(s).", output)
                config.write_text('{"mcpServers": []}', encoding="utf-8")
                output = self.act(client, "--doctor", expect_ok=False).stdout
                self.assertIn(f"ERROR [{client}] MCP_CONFIG", output)
                if client != "gemini":  # Its settings error is tested above.
                    config.write_text('{"mcpServers": {', encoding="utf-8")
                    output = self.act(client, "--doctor", expect_ok=False).stdout
                    self.assertIn(f"ERROR [{client}] MCP_CONFIG", output)

    def test_doctor_reports_role_drift_of_each_new_client(self) -> None:
        self.act("gemini,cursor,antigravity")
        for client, root in NEW_ROOTS.items():
            with self.subTest(client=client):
                role = self.home / root / "agents/reviewer.md"
                model = parse_frontmatter(role.read_text(encoding="utf-8"))[0]["model"]
                changed = role.read_text(encoding="utf-8").replace(f"\nmodel: {model}\n", "\nmodel: another\n")
                role.write_text(changed, encoding="utf-8")
                output = self.act(client, "--doctor", expect_ok=False).stdout
                self.assertIn(f"WARN [{client}] ROLE_MODEL - reviewer should set model to {model}.", output)
                role.unlink()
                output = self.act(client, "--doctor", expect_ok=False).stdout
                self.assertIn(f"WARN [{client}] ROLE_MISSING - reviewer missing from managed locations.", output)

    def test_doctor_reports_another_gemini_main_model(self) -> None:
        self.act("gemini", "--balanced")
        (self.home / ".gemini/settings.json").write_text('{"model": {"name": "another"}}', encoding="utf-8")
        output = self.act("gemini", "--balanced", "--doctor", expect_ok=False).stdout
        self.assertIn("WARN [gemini] MAIN_MODEL", output)
        self.assertNotIn("MAIN_SETTINGS", output)
        self.assertIn("INFO [gemini] MAIN_MODEL", self.act("gemini", "--doctor").stdout)

    def test_repair_of_one_client_rolls_back_without_the_others(self) -> None:
        self.act("all")
        (self.home / ".cursor/agents/reviewer.md").unlink()
        damaged = path_snapshot(self.home)
        self.act("all")
        self.assertTrue((self.home / ".cursor/agents/reviewer.md").is_file())
        self.assertNotIn("also reads", self.act("all", "--rollback").stderr)
        self.assertEqual(path_snapshot(self.home), damaged)

    def test_destination_of_another_installed_client_is_refused(self) -> None:
        self.act("gemini,cursor,antigravity")
        before = path_snapshot(self.home)
        for client, root in NEW_ROOTS.items():
            with self.subTest(client=client):
                folder = self.home / root
                self.env["CLAUDE_CONFIG_DIR"] = str(folder)
                refused = self.act("claude", "--replace", expect_ok=False)
                self.assertIn(f"Destination is managed by {client}: {folder}/agents/reviewer.md", refused.stderr)
                self.assertEqual(path_snapshot(self.home), before)

    def test_killed_install_is_recovered_by_the_next_run(self) -> None:
        # Stop the whole installer as a crash would, after the last client's first file is in place.
        real_move = shutil.which("mv", path=SYSTEM_PATH)
        moved = self.home / ".gemini/config/agents/architect.md"
        targets = "gemini,cursor,antigravity"
        pending = self.state / "agent-crew/pending"
        for following in (targets, "codex"):
            with self.subTest(following=following):
                stub = self.commands / "mv"
                stub.write_text(f"#!/bin/sh\nset -eu\n'{real_move}' \"$@\"\nfor last do :; done\n"
                                f"if [ \"$last\" = '{moved}' ]; then kill -9 0; fi\n", encoding="utf-8")
                stub.chmod(0o755)
                killed = subprocess.run(
                    ["/bin/sh", str(self.installer), "--target", targets, "--bundle", str(self.bundle)],
                    env=self.env, capture_output=True, text=True, timeout=INSTALLER_TIMEOUT, start_new_session=True,
                )
                stub.unlink()
                self.assertEqual(killed.returncode, -signal.SIGKILL, killed.stdout + killed.stderr)
                self.assertTrue(pending.is_file())
                self.assertTrue((self.home / ".cursor/agents/reviewer.md").is_file())
                self.assertTrue(moved.is_file())
                for mode in ("--check", "--dry-run"):
                    self.assertIn("A transaction is pending. Repeat the interrupted command to recover. A rollback "
                                  "after an interrupted installation also undoes the installation before it.",
                                  self.act(following, mode, expect_ok=False).stderr)
                self.assertIn("Recovered pending installation", self.act(following).stderr)
                self.assertFalse(pending.exists())
                self.act(following, "--check")
                if following == "codex":
                    for root in NEW_ROOTS.values():
                        self.assertFalse((self.home / root).exists(), root)
                for directory in (self.home, self.state):
                    shutil.rmtree(directory)
                    directory.mkdir()

    def test_read_only_gemini_settings_stop_a_balanced_install(self) -> None:
        settings = self.home / ".gemini/settings.json"
        settings.parent.mkdir()
        message = ("Gemini settings.json is read-only. Make it writable, or install without --balanced "
                   "and set model.name yourself.")
        for source in ('{"theme": "dark"}\n', ""):
            settings.write_text(source, encoding="utf-8")
            settings.chmod(0o444)
            before = path_snapshot(self.home)
            for target, args in (("gemini", ()), ("gemini", ("--dry-run",)), ("gemini", ("--replace",)),
                                 ("gemini", ("--replace", "--dry-run")), ("all", ())):
                with self.subTest(source=source, target=target, args=args):
                    refused = self.act(target, "--balanced", *args, expect_ok=False)
                    self.assertIn(message, refused.stderr)
                    self.assertEqual(refused.stdout, "")
                    self.assertEqual(path_snapshot(self.home), before)
                    self.assertFalse((self.state / "agent-crew/heads.tsv").exists())
            settings.chmod(0o644)
        settings.chmod(0o444)
        self.act("gemini")
        self.assertEqual(settings.stat().st_mode & 0o777, 0o444)
        # A check writes nothing, so a protected file can pass it.
        settings.chmod(0o644)
        self.act("gemini", "--balanced")
        settings.chmod(0o444)
        self.act("gemini", "--balanced", "--check")

    def test_merged_gemini_settings_become_private(self) -> None:
        settings = self.home / ".gemini/settings.json"
        settings.parent.mkdir()
        settings.write_text('{"theme": "dark"}\n', encoding="utf-8")
        settings.chmod(0o644)
        self.act("gemini", "--balanced")
        self.assertEqual(json.loads(settings.read_text(encoding="utf-8")),
                         {"theme": "dark", "model": {"name": build.platform("gemini")["main"][0]}})
        self.assertEqual(settings.stat().st_mode & 0o777, 0o600)
        self.act("gemini", "--rollback")
        self.assertEqual((settings.read_text(encoding="utf-8"), settings.stat().st_mode & 0o777),
                         ('{"theme": "dark"}\n', 0o644))

    def test_antigravity_disabled_mcp_servers_are_skipped(self) -> None:
        self.act("antigravity")
        config = self.home / ".gemini/config/mcp_config.json"
        config.write_text(json.dumps({"mcpServers": {
            "off": {"command": "a", "disabled": True}, "on": {"command": "b", "disabled": False},
            "default": {"command": "c"},
        }}), encoding="utf-8")
        output = self.act("antigravity", "--doctor").stdout
        self.assertIn("Skipped 1 disabled MCP server(s).", output)
        config.write_text('{"mcpServers": {"off": {"command": "a", "disabled": "yes"}}}', encoding="utf-8")
        self.assertIn("ERROR [antigravity] MCP_CONFIG",
                      self.act("antigravity", "--doctor", expect_ok=False).stdout)

    def test_commented_gemini_settings_are_refused_with_a_hint(self) -> None:
        settings = self.home / ".gemini/settings.json"
        settings.parent.mkdir()
        source = '{\n  // private note\n  "theme": "dark"\n}\n'
        settings.write_text(source, encoding="utf-8")
        refused = self.act("gemini", "--balanced", expect_ok=False)
        self.assertIn("Comments in Gemini settings.json are not supported. Remove them, or install without "
                      "--balanced and set model.name yourself.", refused.stderr)
        self.assertNotIn("private note", refused.stderr)
        self.assertEqual(settings.read_text(encoding="utf-8"), source)
        self.act("gemini")
        doctor = self.act("gemini", "--doctor", expect_ok=False).stdout
        self.assertRegex(doctor, r"ERROR \[gemini\] MAIN_SETTINGS .*Comments are not supported\.")


if __name__ == "__main__":
    unittest.main()
