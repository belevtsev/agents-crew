"""Exercise the release installer in disposable profiles without network access."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
import hashlib
import io
import os
from pathlib import Path
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest


ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "installer" / "install.sh.in"
BUILD = ROOT / "tools" / "build.py"
SYSTEM_PATH = "/usr/bin:/bin:/usr/sbin:/sbin"
SH = "/bin/sh"
FIRST = "v1.0.0"
SECOND = "v1.1.0"
SKILLS = ("coding-team", "coding-teams", "team-audit")
PREDECESSOR_SKILLS = ("coding-team", "coding-teams", "team-audit", "test-first", "clarify", "archify")
ARCHIFY_RESOURCE = Path("agent-crew/archify")
REPOSITORY = "https://github.com/belevtsev/agent-crew"
LATEST = f"{REPOSITORY}/releases/latest/download/install.sh"
NATIVE_VARIANTS = {"codex": ".toml", "claude": ".md"}
# Only a guard against a hang. One complete install has taken more than 20 seconds on hosted macOS runners.
INSTALLER_TIMEOUT = 120


def digest(contents: bytes) -> str:
    return hashlib.sha256(contents).hexdigest()


def path_snapshot(root: Path) -> dict[str, tuple[str, bytes | str, int]]:
    """Include regular files, links, and empty directories without following links."""
    snapshot = {}
    for path in sorted(root.rglob("*")):
        if path.is_symlink():
            node = ("link", os.readlink(path), 0)
        elif path.is_dir():
            node = ("directory", "", stat.S_IMODE(path.stat().st_mode))
        elif path.is_file():
            node = ("file", path.read_bytes(), stat.S_IMODE(path.stat().st_mode))
        else:
            raise AssertionError(f"Unexpected profile entry at {path}")
        snapshot[path.relative_to(root).as_posix()] = node
    return snapshot


def executable(path: Path, source: str) -> None:
    path.write_text(source, encoding="utf-8")
    path.chmod(0o755)


def kill_group(process: subprocess.Popen[str]) -> None:
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


class InstallerTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory(prefix="agent-crew installer test ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.home = self.root / "home profile"
        self.codex_home = self.home / "custom codex"
        self.claude_home = self.home / "custom claude"
        self.state = self.root / "state profile"
        self.commands = self.root / "commands"
        self.checkout = self.root / "fixture checkout"
        for directory in (self.home, self.state, self.commands, self.checkout):
            directory.mkdir()
        self.env = {
            "HOME": str(self.home),
            "CODEX_HOME": str(self.codex_home),
            "CLAUDE_CONFIG_DIR": str(self.claude_home),
            "XDG_STATE_HOME": str(self.state),
            "PATH": f"{self.commands}:{SYSTEM_PATH}",
            "LANG": "C",
            "LC_ALL": "C",
            "TMPDIR": str(self.root),
        }
        blocked_network = self.root / "unexpected network attempt"
        self.env["AGENTS_TEST_BLOCKED_NETWORK"] = str(blocked_network)
        executable(
            self.commands / "curl",
            '#!/bin/sh\nprintf "unexpected curl invocation\\n" > "$AGENTS_TEST_BLOCKED_NETWORK"\nexit 43\n',
        )

    def tearDown(self) -> None:
        self.assertFalse(
            Path(self.env["AGENTS_TEST_BLOCKED_NETWORK"]).exists(),
            "A local installer test unexpectedly attempted a network download",
        )

    def put(self, path: Path, text: str) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def run_command(
        self, command: list[str], *, cwd: Path | None = None, timeout: float = INSTALLER_TIMEOUT,
    ) -> subprocess.CompletedProcess[str]:
        with subprocess.Popen(
            command, cwd=self.checkout if cwd is None else cwd, env=self.env,
            text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True,
        ) as process:
            try:
                stdout, stderr = process.communicate(timeout=timeout)
            except subprocess.TimeoutExpired:
                kill_group(process)
                stdout, stderr = process.communicate(timeout=5)
                self.fail(f"Command timed out: {command!r}\n{stdout}{stderr}")
            return subprocess.CompletedProcess(command, process.returncode, stdout, stderr)

    def payload(self, version: str, skills: tuple[str, ...]) -> dict[str, bytes]:
        files = {}
        rows = []
        for target, extension in NATIVE_VARIANTS.items():
            role = "code_worker" if target == "codex" else "code-worker"
            model = "gpt-6.2-sol" if target == "codex" else "claude-opus-5-6"
            effort = "high" if target == "codex" else "medium"
            for skill in skills:
                instruction = (
                    f"---\nname: {skill}\ndescription: Installer fixture\n---\n"
                    f"# {skill}\n\nFixture {version}.\n"
                )
                files[f"{target}/skills/{skill}/SKILL.md"] = instruction.encode()
            if "coding-team" in skills:
                files[f"{target}/skills/coding-team/references/roles.tsv"] = (
                    f"{target}\t{role}\t{model}\t{effort}\tFixture worker\n".encode()
                )
            if target == "codex":
                definition = (
                    f'name = "{role}"\n'
                    f'description = "Fixture worker"\n'
                    f'model = "{model}"\n'
                    f'model_reasoning_effort = "{effort}"\n'
                    f'developer_instructions = "Fixture {version}."\n'
                )
            else:
                definition = (
                    f"---\nname: {role}\ndescription: Fixture worker\n"
                    f"model: {model}\neffort: {effort}\n---\n\n"
                    f"Fixture {version}.\n"
                )
            rows.append(f"{target}\t{role}\t{model}\t{effort}\tFixture worker\n")
            files[f"{target}/agents/{role}{extension}"] = definition.encode()
        files["roles.tsv"] = "".join(rows).encode()
        files["LICENSE"] = (ROOT / "LICENSE").read_bytes()
        return files

    def fixture(
        self,
        version: str,
        *,
        skills: tuple[str, ...] = SKILLS,
        omit: str | None = None,
        duplicate: str | None = None,
        corrupt: str | None = None,
        extra: dict[str, bytes] | None = None,
        label: str = "",
    ) -> tuple[Path, Path, dict[str, bytes]]:
        files = self.payload(version, skills)
        files.update(extra or {})
        if omit:
            del files[omit]
        manifest = "".join(f"{digest(data)}\t{name}\n" for name, data in sorted(files.items()))
        files["manifest.tsv"] = manifest.encode()
        if corrupt:
            files[corrupt] += b"changed"
        directory = self.root / f"release {version} {label}"
        directory.mkdir()
        bundle = directory / "agent-crew.tar.gz"
        with tarfile.open(bundle, "w:gz", format=tarfile.USTAR_FORMAT) as archive:
            for name, data in sorted(files.items()):
                member = tarfile.TarInfo(name)
                member.mode = 0o644
                member.mtime = 0
                member.size = len(data)
                archive.addfile(member, io.BytesIO(data))
                if name == duplicate:
                    archive.addfile(member, io.BytesIO(data))
        installer = directory / "install.sh"
        source = TEMPLATE.read_text(encoding="utf-8")
        executable(
            installer,
            source.replace("@VERSION@", version).replace("@SHA256@", digest(bundle.read_bytes())),
        )
        return installer, bundle, files

    def skill_predecessor(self) -> tuple[Path, Path, dict[str, bytes]]:
        extra = {
            f"{target}/skills/archify/{name}": data
            for target in NATIVE_VARIANTS
            for name, data in (
                ("bin/archify.mjs", b"console.log('Earlier Archify fixture');\n"),
                ("runtime.tar.gz", b"Earlier Archify runtime fixture\n"),
                ("UPSTREAM.md", b"# Earlier Archify notice fixture\n"),
            )
        }
        for name in PREDECESSOR_SKILLS:
            extra[f"codex/skills/{name}/agents/openai.yaml"] = (
                f"interface:\n  display_name: {name}\n".encode()
            )
        return self.fixture(FIRST, skills=PREDECESSOR_SKILLS, extra=extra)

    def build_release(self, version: str, directory: str) -> tuple[Path, Path, dict[str, bytes]]:
        output = self.root / directory
        built = self.run_command(
            [sys.executable, str(BUILD), "--version", version, "--output", str(output)], cwd=ROOT,
        )
        self.assertEqual(built.returncode, 0, built.stdout + built.stderr)
        bundle = output / "agent-crew.tar.gz"
        with tarfile.open(bundle, "r:gz") as archive:
            files = {}
            for member in archive:
                self.assertTrue(member.isfile(), member.name)
                stream = archive.extractfile(member)
                self.assertIsNotNone(stream, member.name)
                files[member.name] = stream.read()
        return output / "install.sh", bundle, files

    def install(
        self,
        release: tuple[Path, Path, dict[str, bytes]],
        *arguments: str,
        target: str | None = "both",
        local_bundle: bool = True,
        success: bool = True,
    ) -> subprocess.CompletedProcess[str]:
        installer, bundle, _ = release
        cmd = [SH, str(installer)]
        if local_bundle:
            cmd.extend(("--bundle", str(bundle)))
        if target is not None:
            cmd.extend(("--target", target))
        cmd.extend(arguments)
        run = self.run_command(cmd)
        details = f"Exit {run.returncode}\nstdout:\n{run.stdout}\nstderr:\n{run.stderr}"
        if success:
            self.assertEqual(run.returncode, 0, details)
        else:
            self.assertNotEqual(run.returncode, 0, details)
        return run

    def skill_base(self, target: str, *, profile: bool = False) -> Path:
        if target == "claude":
            return self.claude_home / "skills"
        base = self.codex_home if profile else self.home / ".agents"
        return base / "skills"

    def role_base(self, target: str) -> Path:
        return (self.codex_home if target == "codex" else self.claude_home) / "agents"

    def staged_paths(
        self, files: dict[str, bytes], target: str,
    ) -> dict[Path, bytes]:
        paths = {}
        for archive_path, data in files.items():
            parts = archive_path.split("/", maxsplit=2)
            if len(parts) != 3 or parts[0] != target:
                continue
            _, group, rest = parts
            if group == "skills":
                paths[self.skill_base(target) / rest] = data
            elif group == "agents":
                paths[self.role_base(target) / rest] = data
        return paths

    def assert_installed(self, files: dict[str, bytes], target: str) -> None:
        expected = self.staged_paths(files, target)
        self.assertTrue(expected)
        for path, data in expected.items():
            with self.subTest(path=path):
                self.assertTrue(path.is_file() and not path.is_symlink())
                self.assertEqual(path.read_bytes(), data)
                self.assertFalse(path.stat().st_mode & 0o111, f"Expected data file at {path}")

    def protected_settings(self) -> dict[Path, bytes]:
        config = self.put(self.codex_home / "config.toml", 'model = "existing-codex-model"\n')
        settings = self.put(self.claude_home / "settings.json", '{"model":"existing-claude-model"}\n')
        repo_config = self.put(self.checkout / ".agents/skills/local-example/SKILL.md", "Project skill\n")
        references = self.put(self.root / "outside.txt", "Unrelated outside file\n")
        aliases = self.claude_home / "space-link"
        aliases.symlink_to(references)
        return {path: path.read_bytes() for path in (config, settings, repo_config, references)}

    def assert_protected(self, originals: dict[Path, bytes]) -> None:
        for path, content in originals.items():
            self.assertEqual(path.read_bytes(), content, f"Changed unrelated file at {path}")
        self.assertTrue((self.claude_home / "space-link").is_symlink())

    def test_clean_install_both_preserves_settings_and_repeating_preserves_file_mtime(self) -> None:
        originals = self.protected_settings()
        release = self.fixture(FIRST)
        self.install(release)
        for target in NATIVE_VARIANTS:
            self.assert_installed(release[2], target)
        before = path_snapshot(self.home)
        known_time = 1_650_000_000_000_000_000
        managed = set().union(*(self.staged_paths(release[2], target) for target in NATIVE_VARIANTS))
        for path in managed:
            os.utime(path, ns=(known_time, known_time))
        self.install(release)
        self.assertEqual(path_snapshot(self.home), before)
        for path in managed:
            self.assertEqual(path.stat().st_mtime_ns, known_time, f"Rewrote unchanged file at {path}")
        self.install(release, "--check")
        self.assert_protected(originals)

    def test_trailing_slash_in_xdg_state_home_resolves_to_the_same_receipts(self) -> None:
        release = self.fixture(FIRST)
        self.env["XDG_STATE_HOME"] += "/"
        self.install(release)
        heads = self.state / "agent-crew/heads.tsv"
        self.assertTrue(heads.is_file())
        before = path_snapshot(self.state)

        self.env["XDG_STATE_HOME"] = str(self.state)
        self.install(release, "--check")
        self.install(release)
        self.assertEqual(path_snapshot(self.state), before)

    def test_selection_and_default_cli_detection(self) -> None:
        release = self.fixture(FIRST)
        executable(self.commands / "codex", "#!/bin/sh\nprintf 'fake codex\n'\n")
        self.install(release, target=None)
        self.assert_installed(release[2], "codex")
        self.assertFalse(self.claude_home.exists())
        (self.commands / "codex").unlink()
        executable(self.commands / "claude", "#!/bin/sh\nprintf 'fake claude\n'\n")
        before = path_snapshot(self.codex_home)
        self.install(release, target="claude")
        self.assert_installed(release[2], "claude")
        self.assertEqual(path_snapshot(self.codex_home), before)

    def test_claude_only_with_default_paths_needs_no_codex_installation(self) -> None:
        self.env.pop("CLAUDE_CONFIG_DIR")
        self.env.pop("CODEX_HOME")
        self.claude_home = self.home / ".claude"
        self.codex_home = self.home / ".codex"
        release = self.fixture(FIRST)
        executable(self.commands / "claude", "#!/bin/sh\nprintf 'fake claude\\n'\n")
        self.install(release, target=None)
        self.assert_installed(release[2], "claude")
        self.assertFalse(self.codex_home.exists())
        self.assertFalse((self.home / ".agents").exists())

    def test_claude_only_ignores_unselected_relative_codex_home(self) -> None:
        self.env["CODEX_HOME"] = "unrelated codex path"
        release = self.fixture(FIRST)
        self.install(release, target="claude")
        self.assert_installed(release[2], "claude")
        self.assertEqual(path_snapshot(self.checkout), {})
        self.assertFalse(self.codex_home.exists())
        self.assertFalse((self.home / ".agents").exists())

    def test_codex_only_ignores_unselected_relative_claude_config_dir(self) -> None:
        self.env["CLAUDE_CONFIG_DIR"] = "unrelated claude path"
        release = self.fixture(FIRST)
        self.install(release, target="codex")
        self.assert_installed(release[2], "codex")
        self.assertEqual(path_snapshot(self.checkout), {})
        self.assertFalse(self.claude_home.exists())

    def test_no_detected_client_and_invalid_target_create_no_installation(self) -> None:
        release = self.fixture(FIRST)
        self.install(release, target=None, success=False)
        self.install(release, target="other", success=False)
        self.assertEqual(path_snapshot(self.home), {})

    def test_dry_run_and_list_roles_do_not_mutate_home(self) -> None:
        release = self.fixture(FIRST)
        self.protected_settings()
        before = path_snapshot(self.home)
        self.install(release, "--dry-run")
        listed = self.install(release, "--list-roles")
        self.assertIn("gpt-6.2-sol", listed.stdout)
        self.assertIn("claude-opus-5-6", listed.stdout)
        self.assertEqual(path_snapshot(self.home), before)

    def test_roles_only_uses_codex_without_discovering_loose_skills(self) -> None:
        release = self.fixture(FIRST)
        role = self.role_base("codex") / "code_worker.toml"
        self.put(self.codex_home / "config.toml", 'model = "custom"\n')
        # A plugin user can have a completely unrelated, linked skills root.
        self.skill_base("codex", profile=True).symlink_to(self.checkout, target_is_directory=True)
        before = path_snapshot(self.home)
        preview = self.install(release, "--roles-only", "--dry-run", target=None)
        self.assertEqual(preview.stdout.splitlines(), [f"install\t{role}"])
        self.assertEqual(path_snapshot(self.home), before)
        self.install(release, "--roles-only", target=None)
        self.assertEqual(role.read_bytes(), release[2]["codex/agents/code_worker.toml"])
        self.assertFalse(self.skill_base("codex").exists())
        self.assertFalse(self.claude_home.exists())
        self.assertEqual(path_snapshot(self.checkout), {})
        listed = self.install(release, "--roles-only", "--list-roles", target="codex")
        self.assertIn("codex\tcode_worker\tgpt-6.2-sol\thigh\tmatches-release", listed.stdout)
        self.assertNotIn("claude", listed.stdout)
        self.install(release, "--roles-only", "--check", target="codex")
        heads = self.committed_heads()
        self.install(release, "--roles-only", target="codex")
        self.assertEqual(self.committed_heads(), heads)
        self.install(release, "--rollback", target="codex", local_bundle=False)
        self.assertEqual(path_snapshot(self.home), before)

    def test_roles_only_retires_only_managed_skills_and_rollback_restores_them(self) -> None:
        release = self.fixture(FIRST)
        self.install(release)
        personal = self.put(self.skill_base("codex") / "coding-team/local.md", "personal\n")
        before, heads = path_snapshot(self.home), self.committed_heads()
        managed = self.staged_paths(release[2], "codex")
        skills = [path for path in managed if path.is_relative_to(self.skill_base("codex"))]
        self.assertTrue(skills)
        preview = self.install(release, "--roles-only", "--dry-run", target="codex")
        self.assertCountEqual(preview.stdout.splitlines(), [f"remove\t{path}" for path in skills])
        self.assertEqual(path_snapshot(self.home), before)
        self.install(release, "--roles-only", target="codex")
        self.install(release, "--roles-only", "--check", target="codex")
        self.assertTrue(all(not path.exists() for path in skills))
        self.assertEqual(personal.read_text(), "personal\n")
        self.assert_installed(release[2], "claude")
        self.install(release, "--check", target="codex", success=False)
        self.install(release, "--rollback", target="codex", local_bundle=False)
        self.assertEqual(path_snapshot(self.home), before)
        self.assertEqual(self.committed_heads(), heads)
        self.install(release, "--check")

    def test_roles_only_balanced_installs_all_codex_roles_and_optional_settings(self) -> None:
        output = self.root / "plugin companion"
        build = self.run_command(
            [sys.executable, str(BUILD), "--version", FIRST, "--output", str(output)], cwd=ROOT,
        )
        self.assertEqual(build.returncode, 0, build.stdout + build.stderr)
        release = (output / "install.sh", output / "agent-crew.tar.gz", {})
        self.install(release, "--roles-only", "--balanced", target="codex")
        listed = self.install(release, "--roles-only", "--balanced", "--check", target="codex")
        self.assertEqual(len(list(self.role_base("codex").glob("*.toml"))), 14)
        self.assertIn("codex\tmain\tgpt-6.1-terra\thigh\tmatches-release", listed.stdout)
        for role in ("coder", "coder_pro"):
            with self.subTest(role=role):
                self.assertIn(f"codex\t{role}\tgpt-6.2-sol\txhigh\tmatches-release", listed.stdout)
        for role in ("architect", "reviewer", "risk_reviewer"):
            with self.subTest(role=role):
                self.assertIn(f"codex\t{role}\tgpt-6.3-astra\txhigh\tmatches-release", listed.stdout)
        for role in ("context_explorer", "verifier", "github"):
            with self.subTest(role=role):
                self.assertIn(f"codex\t{role}\tgpt-6-luna\thigh\tmatches-release", listed.stdout)
        self.assertFalse(self.claude_home.exists())
        self.assertFalse(self.skill_base("codex").exists())
        self.assertFalse(self.skill_base("codex", profile=True).exists())
        self.install(release, "--rollback", target="codex", local_bundle=False)
        self.assertEqual(path_snapshot(self.home), {})

    def test_roles_only_protects_locally_edited_skills_on_migration(self) -> None:
        release = self.fixture(FIRST)
        self.install(release, target="codex")
        edited = self.put(self.skill_base("codex") / "coding-team/SKILL.md", "local edits\n")
        before, heads = path_snapshot(self.home), self.committed_heads()
        failed = self.install(release, "--roles-only", target="codex", success=False)
        self.assertIn(f"Managed file was changed locally at {edited}", failed.stderr)
        self.assertEqual(path_snapshot(self.home), before)
        self.assertEqual(self.committed_heads(), heads)
        self.install(release, "--roles-only", "--replace", target="codex")
        self.assertFalse(edited.exists())
        self.install(release, "--rollback", target="codex", local_bundle=False)
        self.assertEqual(path_snapshot(self.home), before)

    def test_roles_only_rejects_other_clients_and_requires_explicit_rollback_target(self) -> None:
        release = self.fixture(FIRST)
        for target in ("both", "claude"):
            result = self.install(release, "--roles-only", target=target, success=False)
            self.assertIn("--roles-only requires Codex", result.stderr)
        result = self.install(release, "--roles-only", "--rollback", target="codex",
                              local_bundle=False, success=False)
        self.assertIn("--target codex --rollback", result.stderr)
        self.assertEqual(path_snapshot(self.home), {})
        self.assertEqual(path_snapshot(self.state), {})

    def test_all_skill_names_can_change_and_personal_files_survive(self) -> None:
        previous_names = ("first-skill", "second-skill", "third-skill")
        prior = self.fixture(FIRST, skills=previous_names)
        current = self.fixture(SECOND)
        self.install(prior)
        extra = self.put(self.skill_base("codex") / "first-skill/personal.md", "Local notes\n")
        before, heads = path_snapshot(self.home), self.committed_heads()
        self.install(current)
        self.install(current, "--check")
        for target in NATIVE_VARIANTS:
            self.assert_installed(current[2], target)
            for name in previous_names:
                self.assertFalse((self.skill_base(target) / name / "SKILL.md").exists())
        self.assertEqual(extra.read_text(), "Local notes\n")
        self.install(current, "--rollback", local_bundle=False)
        self.assertEqual(path_snapshot(self.home), before)
        self.assertEqual(self.committed_heads(), heads)
        self.install(prior, "--check")

    def test_upgrade_to_one_skill_retires_only_managed_skills(self) -> None:
        previous = self.skill_predecessor()
        current = self.build_release(SECOND, "upgraded release")
        self.install(previous)
        self.install(previous, "--check")
        retired = [
            path
            for target in NATIVE_VARIANTS
            for path in self.staged_paths(previous[2], target)
            if path.is_relative_to(self.skill_base(target))
        ]
        notes = [self.put(self.skill_base(target) / name / "local.md", "Local notes\n")
                 for target in NATIVE_VARIANTS for name in PREDECESSOR_SKILLS]
        # Personal declarations of retired names in another discovery root are unmanaged.
        personal = [self.put(self.skill_base("codex", profile=True) / name / "SKILL.md",
                             f"---\nname: {name}\n---\nPersonal skill\n")
                    for name in PREDECESSOR_SKILLS]
        unmanaged = {path: path.read_bytes() for path in (*notes, *personal)}
        home, state = path_snapshot(self.home), path_snapshot(self.state)
        heads = self.committed_heads()
        preview = self.install(current, "--dry-run")
        roots = [self.skill_base(target) for target in NATIVE_VARIANTS]
        self.assertCountEqual(
            [path for action, path in (line.split("\t", 1) for line in preview.stdout.splitlines())
             if action == "remove" and any(Path(path).is_relative_to(root) for root in roots)],
            [str(path) for path in retired],
        )
        expected_retired = "coding-team, coding-teams, team-audit, archify, test-first, clarify"
        self.assertIn(
            f"Breaking change: this update will retire separate v2 skills ({expected_retired}) "
            "in favor of the unified agent-crew skill.",
            preview.stderr,
        )
        self.assertEqual(path_snapshot(self.home), home)
        self.assertEqual(path_snapshot(self.state), state)

        upgraded = self.install(current)
        self.assertIn(
            f"Breaking change: retired separate v2 skills ({expected_retired}) "
            "in favor of the unified agent-crew skill.",
            upgraded.stderr,
        )
        self.install(current, "--check")
        for path in retired:
            self.assertFalse(path.exists(), f"Retired file remains at {path}")
        for path, content in unmanaged.items():
            self.assertEqual(path.read_bytes(), content)
        for target in NATIVE_VARIANTS:
            self.assertEqual(
                {entry.relative_to(self.skill_base(target)).as_posix()
                 for entry in self.skill_base(target).rglob("SKILL.md")},
                {"agent-crew/SKILL.md"},
            )
        upgraded_heads = self.committed_heads()
        repeat = self.install(current)
        self.assertNotIn("Breaking change:", repeat.stderr)
        self.assertEqual(self.committed_heads(), upgraded_heads)

        rolled_back = self.install(current, "--rollback", local_bundle=False)
        self.assertNotIn("Breaking change:", rolled_back.stderr)
        self.assertEqual(path_snapshot(self.home), home)
        self.assertEqual(self.committed_heads(), heads)
        for entry in personal:
            entry.unlink()
            entry.parent.rmdir()
        self.install(previous, "--check")

    def test_fresh_unified_install_does_not_emit_v2_retirement_notice(self) -> None:
        current = self.build_release(SECOND, "fresh unified release")
        preview = self.install(current, "--dry-run")
        self.assertNotIn("Breaking change:", preview.stderr)
        installed = self.install(current)
        self.assertNotIn("Breaking change:", installed.stderr)

    def test_roles_only_retirement_notice_names_the_plugin_as_the_skill_source(self) -> None:
        self.install(self.skill_predecessor(), target="codex")
        current = self.build_release(SECOND, "upgraded release")
        retired = "coding-team, coding-teams, team-audit, archify, test-first, clarify"
        for arguments, action in ((("--dry-run",), "this update will retire"), ((), "retired")):
            with self.subTest(arguments=arguments):
                result = self.install(current, "--roles-only", *arguments, target="codex")
                self.assertIn(f"Breaking change: {action} separate v2 skills ({retired})", result.stderr)
                self.assertIn(
                    "This --roles-only run does not install the unified agent-crew skill. "
                    "The Agent Crew plugin supplies it. "
                    "Add the plugin, or update it if it has no agent-crew skill.",
                    result.stderr,
                )
        self.assertFalse((self.skill_base("codex") / "agent-crew/SKILL.md").exists())
        repeat = self.install(current, "--roles-only", target="codex")
        self.assertNotIn("Breaking change:", repeat.stderr)

    def test_retiring_skills_protects_local_edits_and_rolls_back_replace(self) -> None:
        previous = self.skill_predecessor()
        current = self.build_release(SECOND, "upgraded release")
        self.install(previous)
        edited = [self.put(self.skill_base("codex") / "clarify/SKILL.md", "Local skill instructions\n"),
                  self.put(self.skill_base("claude") / "archify/bin/archify.mjs",
                           "// Local launcher edit\n")]
        home, heads = path_snapshot(self.home), self.committed_heads()
        refused = self.install(current, success=False)
        for path in edited:
            self.assertIn(f"Managed file was changed locally at {path}", refused.stderr)
        self.assertEqual(path_snapshot(self.home), home)
        self.assertEqual(self.committed_heads(), heads)

        self.install(current, "--replace")
        self.install(current, "--check")
        for path in edited:
            self.assertFalse(path.exists(), f"Retired file remains at {path}")
        self.install(current, "--rollback", local_bundle=False)
        self.assertEqual(path_snapshot(self.home), home)
        self.assertEqual(self.committed_heads(), heads)

    def test_edited_retired_skill_is_reported_as_removed_with_its_backup(self) -> None:
        previous = self.skill_predecessor()
        current = self.build_release(SECOND, "upgraded release")
        self.install(previous)
        text = "Local skill instructions\n"
        edited = self.put(self.skill_base("claude") / "clarify/SKILL.md", text)
        kept = self.put(self.role_base("claude") / "architect.md", "Unmanaged role\n")
        refused = self.install(current, success=False)
        state = self.state / "agent-crew"
        self.assertIn(f"Managed file was changed locally at {edited}. "
                      f"Use --replace to back up this file under {state} and remove it.", refused.stderr)
        self.assertIn(f"Unmanaged file differs at {kept}. Use --replace to back up and replace this file.",
                      refused.stderr)

        replaced = self.install(current, "--replace")
        self.assertFalse(edited.exists())
        reports = [line for line in replaced.stderr.splitlines() if "backed up and removed" in line]
        self.assertEqual(len(reports), 1, replaced.stderr)
        prefix = f"Locally changed file backed up and removed: {edited}. Backup: "
        self.assertTrue(reports[0].startswith(prefix), reports[0])
        backup = Path(reports[0].removeprefix(prefix))
        self.assertTrue(backup.is_relative_to(state))
        self.assertEqual(backup.read_text(), text)

    def test_repeated_claude_rollback_ends_when_nothing_is_managed(self) -> None:
        # The move to the plugin repeats the previewed rollback until this message appears.
        original = path_snapshot(self.home)
        self.install(self.fixture(FIRST), target="claude")
        current = self.fixture(SECOND)
        self.install(current, target="claude")
        for managed in (True, False):
            preview = self.install(current, "--rollback", "--dry-run", target="claude", local_bundle=False)
            self.assertIn("No files updated.", preview.stderr)
            self.install(current, "--rollback", target="claude", local_bundle=False)
            self.assertEqual((self.skill_base("claude") / "coding-team/SKILL.md").exists(), managed)
        for arguments in (("--rollback", "--dry-run"), ("--rollback",)):
            stopped = self.install(current, *arguments, target="claude", local_bundle=False, success=False)
            self.assertIn("There is no managed claude installation to roll back", stopped.stderr)
        self.assertEqual(path_snapshot(self.home), original)

    def test_upgrade_refuses_a_personal_declaration_of_agent_crew(self) -> None:
        previous = self.skill_predecessor()
        current = self.build_release(SECOND, "upgraded release")
        self.install(previous)
        copy = self.put(self.skill_base("codex", profile=True) / "personal/SKILL.md",
                        "---\nname: agent-crew\n---\nPersonal skill\n")
        # Decline the conflict in every mode, including a preview and explicit replacement.
        for arguments in (("--dry-run",), (), ("--replace",)):
            self.assertIn(f"Duplicate skills name agent-crew at {copy}",
                          self.refused(current, *arguments))

    def refused(self, release: tuple[Path, Path, dict[str, bytes]], *arguments: str,
                target: str = "both") -> str:
        """Require a refusal that leaves the profiles and every recorded installation alone."""
        def protected():
            state = {name: node for name, node in path_snapshot(self.state).items()
                     if name.endswith(("/heads.tsv", "/pending"))}
            return path_snapshot(self.home), state

        before = protected()
        result = self.install(release, *arguments, target=target, success=False,
                              local_bundle="--rollback" not in arguments)
        self.assertEqual(protected(), before)
        return result.stderr

    def test_files_recorded_in_another_state_directory_need_replace(self) -> None:
        older, newer = self.fixture(FIRST), self.fixture(SECOND)
        self.install(older)
        moved = self.state / "moved records"
        (self.state / "agent-crew").rename(moved)
        before, records = path_snapshot(self.home), path_snapshot(moved)
        updated = {path: data for target in NATIVE_VARIANTS
                   for path, data in self.staged_paths(newer[2], target).items()}
        differing = {path: path.read_bytes() for path, data in updated.items() if path.read_bytes() != data}
        self.assertTrue(differing)
        refused = self.refused(newer)
        for path in differing:
            self.assertIn(f"Unmanaged file differs at {path}", refused)

        self.install(newer, "--replace")
        for target in NATIVE_VARIANTS:
            self.assert_installed(newer[2], target)
        backups = [path.read_bytes() for path in (self.state / "agent-crew").glob("*/backup/*")]
        self.assertCountEqual(backups, differing.values())
        self.install(newer, "--rollback", local_bundle=False)
        self.assertEqual(path_snapshot(self.home), before)
        self.assertEqual(path_snapshot(moved), records)

    def test_records_of_skills_in_the_codex_profile_are_refused_without_changes(self) -> None:
        older = self.fixture(FIRST)
        self.install(older)
        current, profile = self.skill_base("codex"), self.skill_base("codex", profile=True)
        moves = {path: profile / path.relative_to(current)
                 for path in self.staged_paths(older[2], "codex") if path.is_relative_to(current)}
        self.record_at_other_paths(moves)
        before = path_snapshot(self.home), path_snapshot(self.state)
        for arguments in ((), ("--replace",), ("--rollback",), ("--rollback", "--replace")):
            with self.subTest(arguments=arguments):
                message = self.refused(self.fixture(SECOND, label=" ".join(arguments)), *arguments, target="codex")
                self.assertIn(f"Managed path is outside the current Codex profile: {profile}", message)
                self.assertEqual((path_snapshot(self.home), path_snapshot(self.state)), before)

    def record_at_other_paths(self, moves: dict[Path, Path]) -> None:
        """Turn the Codex receipt into one that recorded its files at other paths."""
        state = self.state / "agent-crew"
        head, = [line.split("\t")[1] for line in (state / "heads.tsv").read_text().splitlines()
                 if line.startswith("codex\t")]
        for current, other in moves.items():
            other.parent.mkdir(parents=True, exist_ok=True)
            current.rename(other)
        for name in ("managed.tsv", "operations.tsv"):
            receipt = state / head / name
            text = receipt.read_text()
            for current, other in moves.items():
                self.assertIn(f"\t{current}\t", text)
                text = text.replace(f"\t{current}\t", f"\t{other}\t")
            receipt.write_text(text)

    def test_identical_unrecorded_files_are_adopted_without_replace(self) -> None:
        older, newer = self.fixture(FIRST), self.fixture(SECOND)
        for target in NATIVE_VARIANTS:
            for path, data in self.staged_paths(older[2], target).items():
                self.put(path, data.decode())
        before = path_snapshot(self.home)
        self.install(older)
        self.assertEqual(path_snapshot(self.home), before)
        self.install(older, "--check")
        heads = self.committed_heads()
        self.install(newer)
        for target in NATIVE_VARIANTS:
            self.assert_installed(newer[2], target)
        self.install(newer, "--rollback", local_bundle=False)
        self.assertEqual(path_snapshot(self.home), before)
        self.assertEqual(self.committed_heads(), heads)

    def test_second_codex_profile_adopts_skills_the_first_one_updated(self) -> None:
        older, newer, latest = self.fixture(FIRST), self.fixture(SECOND), self.fixture("v1.2.0")
        profiles = []
        for name in ("first", "second"):
            self.codex_home, self.state = self.home / f"{name} codex", self.root / f"{name} state"
            self.env.update(CODEX_HOME=str(self.codex_home), XDG_STATE_HOME=str(self.state))
            self.install(older, target="codex")
            profiles.append((self.codex_home, self.state))
        for codex, state in profiles:
            self.codex_home, self.state = codex, state
            self.env.update(CODEX_HOME=str(codex), XDG_STATE_HOME=str(state))
            before, heads = path_snapshot(self.home), self.committed_heads()
            self.install(newer, target="codex")
            self.install(newer, "--check", target="codex")
        # The second profile found the shared files in place and recorded them.
        adopted, adopted_heads = path_snapshot(self.home), self.committed_heads()
        self.install(latest, target="codex")
        self.assert_installed(latest[2], "codex")
        self.install(latest, "--rollback", target="codex", local_bundle=False)
        self.assertEqual(path_snapshot(self.home), adopted)
        self.assertEqual(self.committed_heads(), adopted_heads)
        self.install(newer, "--rollback", target="codex", local_bundle=False)
        self.assertEqual(path_snapshot(self.home), before)
        self.assertEqual(self.committed_heads(), heads)

    def test_interruption_midway_through_retirement_recovers_and_rolls_back(self) -> None:
        older = self.fixture(FIRST, skills=("first-skill", "second-skill", "third-skill"))
        newer = self.fixture(SECOND)
        self.install(older)
        before, heads = path_snapshot(self.home), self.committed_heads()
        ordered = sorted(path for path in self.staged_paths(older[2], "codex")
                         if path.is_relative_to(self.skill_base("codex")))
        middle = ordered[len(ordered) // 2]
        with self.paused_install(newer, self.pause_after_removal(middle)):
            remaining = [path for path in ordered if path.exists()]
            self.assertFalse(middle.exists())
            self.assertTrue(0 < len(remaining) < len(ordered), remaining)
            self.assertEqual(self.committed_heads(), heads)
        recovered = self.install(newer, target="codex")
        self.assertIn("Recovered pending installation", recovered.stderr)
        self.install(newer, "--check", target="codex")
        self.assertFalse([path for path in ordered if path.exists()])
        self.install(newer, "--rollback", target="codex", local_bundle=False)
        self.assertEqual(path_snapshot(self.home), before)
        self.assertEqual(self.committed_heads(), heads)

    def test_recovery_covers_a_client_the_next_run_does_not_select(self) -> None:
        newer = self.fixture(SECOND)
        self.install(self.fixture(FIRST))
        before = path_snapshot(self.home)
        role = self.role_base("codex") / "code_worker.toml"
        with self.paused_install(newer, self.mock_move(role, fault="block")):
            self.assertEqual(role.read_bytes(), newer[2]["codex/agents/code_worker.toml"])
        # Recovery must first restore Codex, whatever is installed next.
        recovered = self.install(newer, "--rollback", target="claude", local_bundle=False)
        self.assertIn("Recovered pending installation", recovered.stderr)
        codex = {name: node for name, node in before.items() if not name.startswith("custom claude")}
        self.assertEqual({name: node for name, node in path_snapshot(self.home).items()
                          if not name.startswith("custom claude")}, codex)
        self.install(newer, target="codex")
        self.install(newer, "--check", target="codex")

    def test_unmanaged_skill_in_the_codex_profile_is_a_named_conflict(self) -> None:
        release = self.fixture(FIRST)
        copy = self.put(self.skill_base("codex", profile=True) / "coding-team/SKILL.md",
                        "---\nname: coding-team\n---\nPersonal copy\n")
        for arguments in ((), ("--replace",)):
            message = self.refused(release, *arguments, target="codex")
            self.assertIn(f"Duplicate skills name coding-team at {copy}", message)
        copy.unlink()  # An empty leftover directory declares nothing.
        self.install(release, target="codex")
        self.assert_installed(release[2], "codex")
        self.assertEqual(list(self.skill_base("codex", profile=True).rglob("*.md")), [])

    def test_nameless_skill_counts_under_its_directory_name(self) -> None:
        release = self.fixture(FIRST)
        root = self.skill_base("codex", profile=True)
        unrelated = self.put(root / "my-notes/SKILL.md", "No frontmatter here\n")
        for text in ("Old copy without frontmatter\n", "---\ndescription: No name\n---\nOld copy\n"):
            with self.subTest(text=text):
                copy = self.put(root / "coding-team/SKILL.md", text)
                for arguments in ((), ("--replace",)):
                    message = self.refused(release, *arguments, target="codex")
                    self.assertIn(f"Duplicate skills name coding-team at {copy}", message)
                    self.assertNotIn("my-notes", message)
                copy.unlink()
        self.put(root / "coding-team/SKILL.md", "---\nname: My notes\n---\n")
        self.install(release, target="codex")
        self.assertEqual(unrelated.read_text(), "No frontmatter here\n")

    def explorer_fixture(self, version: str) -> tuple[Path, Path, dict[str, bytes]]:
        role = f'name = "context_explorer"\nmodel = "gpt-6-luna"\n# {version}\n'
        row = b"codex\tcontext_explorer\tgpt-6-luna\tmedium\tExplore context\n"
        return self.fixture(version, extra={
            "roles.tsv": self.payload(version, SKILLS)["roles.tsv"] + row,
            "codex/agents/context_explorer.toml": role.encode(),
        })

    def test_recorded_role_under_another_filename_is_replaced(self) -> None:
        self.install(self.explorer_fixture(FIRST), target="codex")
        current = self.role_base("codex") / "context_explorer.toml"
        other = current.with_name("renamed.toml")
        self.record_at_other_paths({current: other})
        before = path_snapshot(self.home)
        newer = self.explorer_fixture(SECOND)
        for scope in ((), ("--roles-only",)):
            with self.subTest(scope=scope):
                self.install(newer, *scope, target="codex")
                self.install(newer, "--check", *scope, target="codex")
                self.assertFalse(other.exists())
                self.assertEqual(current.read_bytes(), newer[2]["codex/agents/context_explorer.toml"])
                self.install(newer, "--rollback", target="codex", local_bundle=False)
                self.assertEqual(path_snapshot(self.home), before)

    def test_unmanaged_role_under_another_filename_is_a_named_conflict(self) -> None:
        release = self.explorer_fixture(FIRST)
        other = self.put(self.role_base("codex") / "renamed.toml",
                         release[2]["codex/agents/context_explorer.toml"].decode())
        for scope in ((), ("--roles-only",), ("--replace",)):
            with self.subTest(scope=scope):
                message = self.refused(release, *scope, target="codex")
                self.assertIn(f"Duplicate agents name context_explorer at {other}", message)

    def test_update_refuses_local_managed_edits_and_rollback_preserves_later_edits(self) -> None:
        older = self.fixture(FIRST)
        newer = self.fixture(SECOND)
        self.install(older, target="codex")
        role = self.role_base("codex") / "code_worker.toml"
        original = role.read_text()
        role.write_text(original + "\n# local model settings\n", encoding="utf-8")
        before = path_snapshot(self.home)
        self.install(older, "--check", target="codex", success=False)
        self.install(newer, target="codex", success=False)
        self.assertEqual(path_snapshot(self.home), before)
        role.write_text(original, encoding="utf-8")
        self.install(newer, target="codex")
        role.write_text(role.read_text() + "\n# another local edit\n", encoding="utf-8")
        before = path_snapshot(self.home)
        self.install(newer, "--rollback", target="codex", local_bundle=False, success=False)
        self.assertEqual(path_snapshot(self.home), before)

    def test_rollback_preserves_unmanaged_files_in_a_new_skill_directory(self) -> None:
        older = self.fixture(FIRST, skills=SKILLS[:2])
        newer = self.fixture(SECOND)
        self.install(older, target="claude")
        self.install(newer, target="claude")
        skill = self.skill_base("claude") / "team-audit"
        user_file = self.put(skill / "local-study.md", "User-owned notes\n")
        self.install(newer, "--rollback", target="claude", local_bundle=False)
        self.assert_installed(older[2], "claude")
        self.assertEqual(list(skill.iterdir()), [user_file])
        self.assertEqual(user_file.read_text(), "User-owned notes\n")

    def test_rollback_restores_the_saved_edit_from_before_a_managed_upgrade(self) -> None:
        older = self.fixture(FIRST)
        newer = self.fixture(SECOND)
        self.install(older, target="codex")
        heads = self.committed_heads()
        role = self.role_base("codex") / "code_worker.toml"
        saved = role.read_bytes() + b"\n# Local settings saved before upgrading\n"
        role.write_bytes(saved)
        before = path_snapshot(self.home)

        self.install(newer, "--replace", target="codex")
        self.assert_installed(newer[2], "codex")
        self.install(newer, "--rollback", target="codex", local_bundle=False)
        self.assertEqual(role.read_bytes(), saved)
        self.assertEqual(path_snapshot(self.home), before)
        self.assertEqual(self.committed_heads(), heads)
        self.install(older, "--check", target="codex", success=False)

    def test_rollback_restores_the_absence_of_a_managed_file_deleted_before_upgrade(self) -> None:
        older = self.fixture(FIRST)
        newer = self.fixture(SECOND)
        self.install(older, target="codex")
        heads = self.committed_heads()
        role = self.role_base("codex") / "code_worker.toml"
        role.unlink()
        before = path_snapshot(self.home)

        self.install(newer, target="codex")
        self.assert_installed(newer[2], "codex")
        self.install(newer, "--rollback", target="codex", local_bundle=False)
        self.assertFalse(role.exists())
        self.assertEqual(path_snapshot(self.home), before)
        self.assertEqual(self.committed_heads(), heads)
        self.install(older, "--check", target="codex", success=False)

    def assert_rollback_preserves_untouched_role(self, *, delete: bool) -> None:
        older = self.fixture(FIRST)
        member = "codex/agents/code_worker.toml"
        newer = self.fixture(SECOND, extra={member: older[2][member]})
        self.install(older, target="codex")
        heads = self.committed_heads()
        original = path_snapshot(self.home)
        self.install(newer, target="codex")
        self.assert_installed(newer[2], "codex")
        role = self.role_base("codex") / "code_worker.toml"
        role_key = role.relative_to(self.home).as_posix()
        edited = older[2][member] + b"\n# Local settings saved after the upgrade\n"
        if delete:
            role.unlink()
            original.pop(role_key)
        else:
            role.write_bytes(edited)
            original[role_key] = ("file", edited, stat.S_IMODE(role.stat().st_mode))

        before_preview = path_snapshot(self.home)
        self.install(newer, "--rollback", "--replace", "--dry-run", target="codex", local_bundle=False)
        self.assertEqual(path_snapshot(self.home), before_preview)
        self.install(newer, "--rollback", "--replace", target="codex", local_bundle=False)
        self.assertEqual(path_snapshot(self.home), original)
        self.assertEqual(self.committed_heads(), heads)
        self.install(older, "--check", target="codex", success=False)

    def test_rollback_preserves_an_edit_to_a_role_the_upgrade_did_not_change(self) -> None:
        self.assert_rollback_preserves_untouched_role(delete=False)

    def test_rollback_preserves_a_deletion_of_a_role_the_upgrade_did_not_change(self) -> None:
        self.assert_rollback_preserves_untouched_role(delete=True)

    def test_replace_acknowledges_exact_unmanaged_conflict_and_rollback_restores_it(self) -> None:
        release = self.fixture(FIRST)
        role = self.role_base("codex") / "code_worker.toml"
        before_text = 'name = "code_worker"\nmodel = "local-model"\n'
        self.put(role, before_text)
        protected = self.put(self.role_base("codex") / "local-operator.toml", 'name = "local_operator"\n')
        before = path_snapshot(self.home)
        self.install(release, target="codex", success=False)
        self.assertEqual(path_snapshot(self.home), before)
        self.install(release, "--replace", target="codex")
        self.assert_installed(release[2], "codex")
        self.install(release, "--rollback", target="codex", local_bundle=False)
        self.assertEqual(role.read_text(), before_text)
        self.assertEqual(protected.read_text(), 'name = "local_operator"\n')
        self.assertFalse((self.skill_base("codex") / "coding-team/SKILL.md").exists())

    def mock_move(self, path: Path, *, fault: str) -> Path:
        real_move = shutil.which("mv", path=SYSTEM_PATH)
        self.assertIsNotNone(real_move)
        marker = self.root / "move fault reached"
        self.env.update(
            {
                "AGENTS_TEST_REAL_MOVE": real_move,
                "AGENTS_TEST_MOVE_FAULT_PATH": str(path),
                "AGENTS_TEST_MOVE_FAULT": fault,
                "AGENTS_TEST_MOVE_MARKER": str(marker),
            }
        )
        executable(
            self.commands / "mv",
            """#!/bin/sh
set -eu
destination=
for arg do
    destination=$arg
done
if [ "$destination" != "$AGENTS_TEST_MOVE_FAULT_PATH" ] ||
    [ -e "$AGENTS_TEST_MOVE_MARKER" ]; then
    exec "$AGENTS_TEST_REAL_MOVE" "$@"
fi
case "$AGENTS_TEST_MOVE_FAULT" in
    fail)
        printf '%s\n' "$destination" > "$AGENTS_TEST_MOVE_MARKER"
        exit 42
        ;;
    block)
        "$AGENTS_TEST_REAL_MOVE" "$@"
        printf '%s\n' "$destination" > "$AGENTS_TEST_MOVE_MARKER"
        while [ ! -f "$AGENTS_TEST_RESUME" ]; do sleep 1; done
        ;;
esac
""",
        )
        return marker

    def pause_stage_copy(self, path: Path) -> Path:
        real_copy = shutil.which("cp", path=SYSTEM_PATH)
        self.assertIsNotNone(real_copy)
        marker = self.root / "copy fault reached"
        self.env.update(
            {
                "AGENTS_TEST_REAL_COPY": real_copy,
                "AGENTS_TEST_STAGE_DIR": str(path.parent),
                "AGENTS_TEST_COPY_MARKER": str(marker),
            }
        )
        executable(
            self.commands / "cp",
            """#!/bin/sh
set -eu
destination=
for arg do
    destination=$arg
done
case "$destination" in
    "$AGENTS_TEST_STAGE_DIR"/.*.txn.*)
        if [ ! -e "$AGENTS_TEST_COPY_MARKER" ]; then
            "$AGENTS_TEST_REAL_COPY" "$@"
            printf '%s\n' "$destination" > "$AGENTS_TEST_COPY_MARKER"
            while [ ! -f "$AGENTS_TEST_RESUME" ]; do sleep 1; done
            exit 0
        fi
        ;;
esac
exec "$AGENTS_TEST_REAL_COPY" "$@"
""",
        )
        return marker

    def pause_after_removal(self, path: Path) -> Path:
        real_remove = shutil.which("rm", path=SYSTEM_PATH)
        self.assertIsNotNone(real_remove)
        marker = self.root / "removal reached"
        self.env.update({
            "AGENTS_TEST_REAL_REMOVE": real_remove,
            "AGENTS_TEST_REMOVED_PATH": str(path),
            "AGENTS_TEST_REMOVE_MARKER": str(marker),
        })
        executable(
            self.commands / "rm",
            """#!/bin/sh
set -eu
"$AGENTS_TEST_REAL_REMOVE" "$@"
for last do :; done
if [ "$last" = "$AGENTS_TEST_REMOVED_PATH" ] && [ ! -e "$AGENTS_TEST_REMOVE_MARKER" ]; then
    : > "$AGENTS_TEST_REMOVE_MARKER"
    while [ ! -f "$AGENTS_TEST_RESUME" ]; do sleep 1; done
fi
""",
        )
        return marker

    @contextmanager
    def paused_install(
        self, release: tuple[Path, Path, dict[str, bytes]], marker: Path, *, rollback: bool = False
    ) -> Iterator[tuple[subprocess.Popen[str], Path]]:
        installer, bundle, _ = release
        resume = self.root / "resume install"
        self.env["AGENTS_TEST_RESUME"] = str(resume)
        args = ["--rollback"] if rollback else ["--bundle", str(bundle)]
        interrupted = subprocess.Popen(
            [SH, str(installer), "--target", "codex", *args],
            cwd=self.checkout, env=self.env, start_new_session=True,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        try:
            deadline = time.monotonic() + 10
            while not marker.is_file() and interrupted.poll() is None and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertTrue(marker.is_file(), "The installer did not reach the expected transaction step")
            yield interrupted, resume
        finally:
            if interrupted.poll() is None:
                kill_group(interrupted)
            interrupted.communicate(timeout=5)

    def committed_heads(self) -> bytes:
        return (self.state / "agent-crew" / "heads.tsv").read_bytes()

    def test_failed_write_restores_an_existing_installation(self) -> None:
        older = self.fixture(FIRST)
        newer = self.fixture(SECOND)
        self.install(older, target="codex")
        before = path_snapshot(self.home)
        changed_skills = self.skill_base("codex")
        marker = self.mock_move(changed_skills / "team-audit/SKILL.md", fault="fail")
        self.install(newer, target="codex", success=False)
        self.assertTrue(marker.is_file(), "The update failed before exercising the injected write error")
        self.assertEqual(path_snapshot(self.home), before)
        self.install(older, "--check", target="codex")

    def test_live_lock_excludes_second_writer_and_crash_recovers(self) -> None:
        older = self.fixture(FIRST)
        newer = self.fixture(SECOND)
        self.install(older, target="codex")
        before = path_snapshot(self.home)
        changed_role = self.role_base("codex") / "code_worker.toml"
        marker = self.mock_move(changed_role, fault="block")
        files = newer[2]
        with self.paused_install(newer, marker):
            self.assertEqual(changed_role.read_bytes(), files["codex/agents/code_worker.toml"])
            in_flight = path_snapshot(self.home)
            self.install(older, target="codex", success=False)
            self.assertEqual(path_snapshot(self.home), in_flight)
        self.install(older, target="codex")
        self.assertEqual(path_snapshot(self.home), before)
        self.install(newer, target="codex")
        self.assert_installed(files, "codex")

    def test_rerun_of_committed_rollback_keeps_the_restored_release(self) -> None:
        self.assert_interrupted_rollback_retry(terminate=False)

    def test_terminated_rollback_after_commit_keeps_retry_journal(self) -> None:
        self.assert_interrupted_rollback_retry(terminate=True)

    def assert_interrupted_rollback_retry(self, terminate: bool) -> None:
        older = self.fixture(FIRST)
        newer = self.fixture(SECOND)
        self.install(older, target="codex")
        original_heads = self.committed_heads()
        original_home = path_snapshot(self.home)
        self.install(newer, target="codex")
        self.assertNotEqual(self.committed_heads(), original_heads)
        state = self.state / "agent-crew"
        journal = state / "pending"
        marker = self.mock_move(state / "heads.tsv", fault="block")
        with self.paused_install(newer, marker, rollback=True) as (process, resume):
            self.assertTrue(journal.is_file(), "The rollback journal must still be pending")
            self.assertEqual(self.committed_heads(), original_heads)
            self.assert_installed(older[2], "codex")
            if terminate:
                os.kill(process.pid, signal.SIGTERM)
                resume.touch()
                self.assertEqual(process.wait(timeout=10), 143)
        self.assertTrue(journal.is_file(), "The interrupted rollback must leave a journal to recover")
        self.install(newer, "--rollback", target="codex", local_bundle=False)
        self.assertFalse(journal.exists())
        self.assertEqual(path_snapshot(self.home), original_home)
        self.assertEqual(self.committed_heads(), original_heads)
        self.install(older, "--check", target="codex")

    def test_edit_arriving_during_staging_survives_and_prevents_commit(self) -> None:
        older = self.fixture(FIRST)
        newer = self.fixture(SECOND)
        self.install(older, target="codex")
        heads = self.committed_heads()
        role = self.role_base("codex") / "code_worker.toml"
        original = role.read_bytes()
        edited = original + b"\n# Saved while installer was preparing this file\n"
        with self.paused_install(newer, self.pause_stage_copy(role)) as (process, resume):
            self.assertEqual(role.read_bytes(), original)
            role.write_bytes(edited)
            resume.touch()
            stdout, stderr = process.communicate(timeout=INSTALLER_TIMEOUT)
        self.assertEqual(role.read_bytes(), edited, stdout + stderr)
        self.assertNotEqual(process.returncode, 0, stdout + stderr)
        self.assertEqual(self.committed_heads(), heads)

    def test_edit_to_an_earlier_write_prevents_commit_and_restores_unaffected_files(self) -> None:
        older = self.fixture(FIRST)
        newer = self.fixture(SECOND)
        self.install(older, target="codex")
        heads = self.committed_heads()
        first_skill = self.skill_base("codex") / "coding-team/SKILL.md"
        later_skill = self.skill_base("codex") / "coding-teams/SKILL.md"
        earlier_write = newer[2]["codex/skills/coding-team/SKILL.md"]
        edited = earlier_write + b"\n# Saved after installer applied this file\n"
        with self.paused_install(newer, self.mock_move(later_skill, fault="block")) as (process, resume):
            self.assertEqual(first_skill.read_bytes(), earlier_write)
            first_skill.write_bytes(edited)
            resume.touch()
            stdout, stderr = process.communicate(timeout=INSTALLER_TIMEOUT)
        self.assertEqual(first_skill.read_bytes(), edited)
        self.assertEqual(self.committed_heads(), heads, stdout + stderr)
        self.assertNotEqual(process.returncode, 0, stdout + stderr)
        self.assertEqual(later_skill.read_bytes(), older[2]["codex/skills/coding-teams/SKILL.md"])

    def test_edit_to_an_unchanged_managed_file_prevents_commit(self) -> None:
        older = self.fixture(FIRST)
        newer = self.fixture(SECOND)
        self.install(older, target="codex")
        heads = self.committed_heads()
        catalog = "coding-team/references/roles.tsv"
        member = f"codex/skills/{catalog}"
        self.assertEqual(older[2][member], newer[2][member])
        installed_catalog = self.skill_base("codex") / catalog
        edited = older[2][member] + b"User-owned audit notes\n"
        later_role = self.role_base("codex") / "code_worker.toml"
        with self.paused_install(newer, self.mock_move(later_role, fault="block")) as (process, resume):
            installed_catalog.write_bytes(edited)
            resume.touch()
            stdout, stderr = process.communicate(timeout=INSTALLER_TIMEOUT)
        self.assertEqual(installed_catalog.read_bytes(), edited)
        self.assertEqual(self.committed_heads(), heads, stdout + stderr)
        self.assertNotEqual(process.returncode, 0, stdout + stderr)
        self.assertEqual(later_role.read_bytes(), older[2]["codex/agents/code_worker.toml"])

    def test_staging_refuses_an_ancestor_symlink_replaced_during_copy(self) -> None:
        older = self.fixture(FIRST)
        newer = self.fixture(SECOND)
        self.install(older, target="codex")
        heads = self.committed_heads()
        role = self.role_base("codex") / "code_worker.toml"
        with self.paused_install(newer, self.pause_stage_copy(role)) as (process, resume):
            relocated = self.root / "relocated staging directory"
            role.parent.rename(relocated)
            role.parent.symlink_to(relocated, target_is_directory=True)
            before = path_snapshot(relocated)
            resume.touch()
            stdout, stderr = process.communicate(timeout=INSTALLER_TIMEOUT)
        self.assertEqual(path_snapshot(relocated), before, stdout + stderr)
        self.assertNotEqual(process.returncode, 0, stdout + stderr)
        self.assertEqual(self.committed_heads(), heads)

    def test_recovery_refuses_an_ancestor_symlink_and_preserves_relocated_files(self) -> None:
        older = self.fixture(FIRST)
        newer = self.fixture(SECOND)
        self.install(older, target="codex")
        heads = self.committed_heads()
        role = self.role_base("codex") / "code_worker.toml"
        with self.paused_install(newer, self.mock_move(role, fault="block")):
            self.assertEqual(role.read_bytes(), newer[2]["codex/agents/code_worker.toml"])
        relocated = self.root / "relocated user roles"
        role.parent.rename(relocated)
        role.parent.symlink_to(relocated, target_is_directory=True)
        before = path_snapshot(relocated)
        self.install(older, target="codex", success=False)
        self.assertEqual(path_snapshot(relocated), before)
        self.assertEqual(self.committed_heads(), heads)
        self.assertTrue(role.parent.is_symlink())

    def mock_awk_failure(self, *, argument: str, input_name: str, exit_code: int) -> Path:
        awk_path = shutil.which("awk", path=SYSTEM_PATH)
        self.assertIsNotNone(awk_path)
        marker = self.root / "awk producer fault"
        self.env.update(
            {
                "AGENTS_TEST_REAL_AWK": awk_path,
                "AGENTS_TEST_AWK_ARGUMENT": argument,
                "AGENTS_TEST_AWK_INPUT": input_name,
                "AGENTS_TEST_AWK_EXIT": str(exit_code),
                "AGENTS_TEST_AWK_MARKER": str(marker),
            }
        )
        executable(
            self.commands / "awk",
            """#!/bin/sh
set -eu
selected=
last=
for arg do
    if [ "$arg" = "$AGENTS_TEST_AWK_ARGUMENT" ]; then selected=yes; fi
    last=$arg
done
case "$selected:$last" in
    yes:*/"$AGENTS_TEST_AWK_INPUT")
        printf '%s\n' "$last" > "$AGENTS_TEST_AWK_MARKER"
        exit "$AGENTS_TEST_AWK_EXIT"
        ;;
esac
exec "$AGENTS_TEST_REAL_AWK" "$@"
""",
        )
        return marker

    def test_filtered_wanted_failure_cannot_remove_installed_files(self) -> None:
        older = self.fixture(FIRST)
        newer = self.fixture(SECOND)
        self.install(older, target="codex")
        heads = self.committed_heads()
        before = path_snapshot(self.home)
        marker = self.mock_awk_failure(argument="selected=codex", input_name="wanted", exit_code=31)
        run = self.run_command([SH, str(newer[0]), "--bundle", str(newer[1]), "--target", "codex"])
        self.assertTrue(marker.is_file(), run.stdout + run.stderr)
        self.assertEqual(path_snapshot(self.home), before, run.stdout + run.stderr)
        self.assertEqual(self.committed_heads(), heads)
        self.assertNotEqual(run.returncode, 0, run.stdout + run.stderr)

    def test_changed_target_detection_error_cannot_commit_an_install(self) -> None:
        release = self.fixture(FIRST)
        marker = self.mock_awk_failure(argument="name=codex", input_name="changed", exit_code=42)
        heads = self.state / "agent-crew" / "heads.tsv"
        run = self.run_command([SH, str(release[0]), "--bundle", str(release[1]), "--target", "codex"])
        self.assertTrue(marker.is_file(), run.stdout + run.stderr)
        self.assertEqual(path_snapshot(self.home), {}, run.stdout + run.stderr)
        self.assertFalse(heads.exists())
        self.assertNotEqual(run.returncode, 0, run.stdout + run.stderr)

    def test_duplicate_names_and_symlink_destinations_are_refused(self) -> None:
        release = self.fixture(FIRST)
        declarations = (
            ("codex", "renamed.toml", 'name = "code_worker"\nmodel = "existing-model"\n'),
            ("codex", "renamed.toml", '"name" = "code_worker"\nmodel = "existing-model"\n'),
            ("codex", "renamed.toml", "'name' = 'code_worker'\nmodel = 'existing-model'\n"),
            ("claude", "renamed.md", '---\n"name": "code-worker"\nmodel: existing-model\n---\n'),
            ("claude", "renamed.md", "---\n'name': 'code-worker'\nmodel: existing-model\n---\n"),
        )
        for target, filename, definition in declarations:
            with self.subTest(target=target, definition=definition):
                declared_role = self.put(self.role_base(target) / filename, definition)
                try:
                    before = path_snapshot(self.home)
                    self.install(release, "--replace", target=target, success=False)
                    self.assertEqual(path_snapshot(self.home), before)
                finally:
                    declared_role.unlink()

        native_skill = "coding-team/SKILL.md"
        copy = self.put(self.skill_base("codex", profile=True) / native_skill,
                        "---\nname: coding-team\n---\nCopy in the Codex profile\n")
        self.put(self.skill_base("codex") / native_skill, "Additional copy\n")
        self.assertIn(f"Duplicate skills name coding-team at {copy}",
                      self.refused(release, "--replace", target="codex"))

        outside = self.root / "unmanaged destination"
        outside.mkdir()
        sentinel = self.put(outside / "SKILL.md", "Protected by existing symlink\n")
        desired = self.skill_base("claude") / "coding-team"
        desired.parent.mkdir(parents=True)
        desired.symlink_to(outside, target_is_directory=True)
        before = path_snapshot(self.home)
        self.install(release, "--replace", target="claude", success=False)
        self.assertEqual(path_snapshot(self.home), before)
        self.assertEqual(sentinel.read_text(), "Protected by existing symlink\n")

    def test_bundle_mixup_corruption_missing_role_and_unexpected_path(self) -> None:
        older = self.fixture(FIRST)
        newer = self.fixture(SECOND)
        self.install(older)
        before = path_snapshot(self.home)
        single_role = "claude/agents/code-worker.md"
        broken_bundles = (
            (newer[0], older[1], older[2]),
            self.fixture(SECOND, omit=single_role, label="missing"),
            self.fixture(SECOND, extra={"unmanaged/readme.txt": b"Unexpected"}, label="extra"),
        )
        for broken in broken_bundles:
            with self.subTest(bundle=broken[1]):
                self.install(broken, success=False)
                self.assertEqual(path_snapshot(self.home), before)
        truncated = self.root / "truncated agent-crew.tar.gz"
        content = newer[1].read_bytes()
        truncated.write_bytes(content[:len(content) // 2])
        self.install((newer[0], truncated, newer[2]), success=False)
        self.assertEqual(path_snapshot(self.home), before)

    def test_only_one_manifest_checked_root_license_is_accepted_as_metadata(self) -> None:
        for label, options in (
            ("missing", {"omit": "LICENSE"}),
            ("duplicate", {"duplicate": "LICENSE"}),
            ("sibling", {"extra": {"LICENSE.txt": b"extra"}}),
            ("invalid digest", {"corrupt": "LICENSE"}),
        ):
            with self.subTest(label=label):
                release = self.fixture(FIRST, label=label, **options)
                result = self.install(release, success=False)
                if label == "invalid digest":
                    self.assertIn("Invalid payload checksum: LICENSE", result.stderr)
                self.assertEqual(path_snapshot(self.home), {})
                self.assertEqual(path_snapshot(self.state), {})
        release = self.fixture(FIRST)
        self.install(release)
        self.assertFalse(list(self.home.rglob("LICENSE")))
        for target in NATIVE_VARIANTS:
            self.assert_installed(release[2], target)

    def fake_curl(
        self,
        release: tuple[Path, Path, dict[str, bytes]],
        *,
        version: str = FIRST,
        previous: tuple[Path, Path, dict[str, bytes]] | None = None,
        previous_version: str = FIRST,
    ) -> Path:
        installer, bundle, _ = release
        log = self.root / "curl calls.log"
        self.env["AGENTS_TEST_CURL_LOG"] = str(log)
        urls = {
            LATEST: installer,
            f"{REPOSITORY}/releases/download/{version}/install.sh": installer,
            f"{REPOSITORY}/releases/download/{version}/agent-crew.tar.gz": bundle,
        }
        if previous is not None:
            urls[f"{REPOSITORY}/releases/download/{previous_version}/install.sh"] = previous[0]
            urls[f"{REPOSITORY}/releases/download/{previous_version}/agent-crew.tar.gz"] = previous[1]
        cases = "\n".join(
            f"    {shlex.quote(url)}) file={shlex.quote(str(path))} ;;" for url, path in urls.items()
        )
        executable(
            self.commands / "curl",
            f"""#!/bin/sh
set -eu
out=
url=
while [ "$#" -gt 0 ]; do
    case "$1" in
        -o|--output) out=$2; shift ;;
        --output=*) out=${{1#*=}} ;;
        https://*) url=$1 ;;
    esac
    shift
done
printf '%s\n' "$url" >> "$AGENTS_TEST_CURL_LOG"
case "$url" in
{cases}
    *) exit 22 ;;
esac
if [ -n "$out" ]; then
    cat "$file" > "$out"
else
    cat "$file"
fi
""",
        )
        return log

    def test_public_bootstrap_runs_only_versioned_download_and_passes_flags(self) -> None:
        release = self.fixture(FIRST)
        calls = self.fake_curl(release)
        command = (
            f'installer=$(curl -fsSL {LATEST}) && '
            'sh -c "$installer" install.sh --target claude'
        )
        run = self.run_command([SH, "-c", command])
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assert_installed(release[2], "claude")
        self.assertFalse(self.codex_home.exists())
        self.assertEqual(
            calls.read_text().splitlines(),
            [LATEST, f"{REPOSITORY}/releases/download/{FIRST}/agent-crew.tar.gz"],
        )

    def test_public_bootstrap_honors_download_failure_after_partial_output(self) -> None:
        action_marker = self.root / "must-not-execute"
        executable(
            self.commands / "curl",
            "#!/bin/sh\nprintf '%s\\n' " + shlex.quote(f"touch {shlex.quote(str(action_marker))}")
            + "\nexit 18\n",
        )
        command = f'installer=$(curl -fsSL {LATEST}) && sh -c "$installer" install.sh --target codex'
        run = self.run_command([SH, "-c", command])
        self.assertNotEqual(run.returncode, 0)
        self.assertFalse(action_marker.exists())
        self.assertEqual(path_snapshot(self.home), {})

    def test_anonymous_workflow_checks_hashes_repeats_install_and_upgrades(self) -> None:
        output = self.root / "published"
        built = self.run_command([sys.executable, str(BUILD), "--version", SECOND,
                                  "--output", str(output)], cwd=ROOT)
        self.assertEqual(built.returncode, 0, built.stderr)
        script, bundle = output / "install.sh", output / "agent-crew.tar.gz"
        previous = self.skill_predecessor()
        calls = self.fake_curl((script, bundle, {}), version=SECOND, previous=previous)
        check = [SH, str(ROOT / "tools" / "verify_public.sh"), SECOND]
        expected_script, expected_bundle = digest(script.read_bytes()), digest(bundle.read_bytes())
        previous_hashes = [digest(path.read_bytes()) for path in previous[:2]]
        for wrong in ((expected_script, "0" * 64), ("0" * 64, expected_bundle)):
            invalid = self.run_command([*check, *wrong, FIRST, *previous_hashes])
            self.assertNotEqual(invalid.returncode, 0)
        calls.write_text("")
        current_hashes = [expected_script, expected_bundle]
        # The host's other clients and Gemini profile must not change the result.
        for client in ("gemini", "cursor", "agy"):
            executable(self.commands / client, "#!/bin/sh\nexit 47\n")
        host_gemini = self.root / "host gemini"
        self.env["GEMINI_CLI_HOME"] = str(host_gemini)
        # Each install unpacks a bundle with five Archify runtimes, and the run includes
        # a five-client install. It exceeded 90 seconds on a hosted macOS runner.
        run = self.run_command([*check, *current_hashes, FIRST, *previous_hashes], timeout=300)
        self.assertFalse(host_gemini.exists())
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertIn(f"Verified upgrade from {FIRST} to {SECOND}", run.stdout)
        self.assertIn(f"Verified rollback to {FIRST}", run.stdout)
        urls = calls.read_text().splitlines()
        self.assertEqual(urls.count(LATEST), 1)
        self.assertEqual(urls.count(f"{REPOSITORY}/releases/download/{SECOND}/install.sh"), 1)
        self.assertEqual(urls.count(f"{REPOSITORY}/releases/download/{SECOND}/agent-crew.tar.gz"), 6)
        self.assertEqual(urls.count(f"{REPOSITORY}/releases/download/{FIRST}/install.sh"), 1)
        self.assertEqual(urls.count(f"{REPOSITORY}/releases/download/{FIRST}/agent-crew.tar.gz"), 1)
        bad_upgrade = self.run_command([*check, *current_hashes, FIRST, previous_hashes[0], "0" * 64])
        self.assertNotEqual(bad_upgrade.returncode, 0)
        self.assertNotIn(f"Verified upgrade from {FIRST} to {SECOND}", bad_upgrade.stdout)
        self.assertEqual(path_snapshot(self.home), {})

    def test_real_builder_output_installs_one_skill_and_native_role_definitions(self) -> None:
        script, bundle, files = release = self.build_release(FIRST, "actual built release")
        repeated_script, repeated_bundle, _ = self.build_release(FIRST, "repeated built release")
        for first, repeat in ((script, repeated_script), (bundle, repeated_bundle)):
            self.assertEqual(
                first.read_bytes(), repeat.read_bytes(), f"Building the same release changed {first.name}",
            )
        self.install(release)
        for target in NATIVE_VARIANTS:
            self.assert_installed(files, target)
            self.assertEqual(
                {entry.relative_to(self.skill_base(target)).as_posix()
                 for entry in self.skill_base(target).rglob("SKILL.md")},
                {"agent-crew/SKILL.md"},
            )
            for script in ("candidate.sh", "push-scope.sh"):
                relative = f"agent-crew/scripts/{script}"
                installed = self.skill_base(target) / relative
                self.assertEqual(installed.read_bytes(), (ROOT / "skills" / relative).read_bytes())
            for guide in ("direct-git.md", "isolated-git.md", "batch.md", "clarify.md", "audit.md", "test-first.md"):
                self.assertTrue((self.skill_base(target) / "agent-crew/references" / guide).is_file(), target)
            self.assertFalse((self.skill_base(target) / ARCHIFY_RESOURCE).exists(), target)
            self.assertEqual(len(list(self.role_base(target).glob("*"))), 14)
        self.install(release, "--check")
        listed = self.install(release, "--list-roles")
        all_targets = {"codex", "claude", "gemini", "cursor", "antigravity"}
        for row in files["roles.tsv"].decode().splitlines():
            target, name, model, effort, _ = row.split("\t")
            self.assertIn(target, all_targets)
            if target in NATIVE_VARIANTS:
                self.assertTrue(
                    any(
                        all(value in line for value in (name, model, effort))
                        for line in listed.stdout.splitlines()
                    ),
                    f"No role listing for {target} {name} {model} {effort}",
                )


if __name__ == "__main__":
    unittest.main()
