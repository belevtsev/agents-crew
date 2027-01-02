"""Exercise the built installer's opt-in profile in disposable client homes."""

from __future__ import annotations

import shutil
import tarfile

from balanced_fixture import CODEX_MODEL, SECRET, BalancedFixture
from test_installer import ROOT, executable, path_snapshot


class BalancedInstallerTests(BalancedFixture):
    def test_archify_hints_do_not_invoke_external_tools_or_require_them_to_install(self):
        def hints():
            rows = (line.split("\t") for line in self.install("--list-roles").stdout.splitlines())
            return {row[1]: row[5] for row in rows if row[1] in ("diagram_writer", "diagram-writer")}

        self.install()
        self.install("--check")
        names = {"diagram_writer", "diagram-writer"}
        absent = hints()
        self.assertEqual(set(absent), names)
        expected = "-" if shutil.which("node", path=self.env["PATH"]) else "node unavailable (optional Archify addon)"
        self.assertEqual(absent, dict.fromkeys(names, expected))
        skill = self.root / "external skill"
        self.env["ARCHIFY_HOME"] = str(skill)
        self.put(skill / "bin/archify.mjs", "throw Error('must not run')\n")
        trap = '#!/bin/sh\ntouch "$AGENTS_TEST_BLOCKED_NETWORK"\nexit 55\n'
        executable(self.commands / "node", trap)
        executable(self.commands / "archify", trap)
        self.assertEqual(hints(), dict.fromkeys(names, "-"))
        del self.env["ARCHIFY_HOME"]
        self.assertEqual(hints(), dict.fromkeys(names, "-"))

    def test_custom_skills_survive_install_update_and_rollback(self) -> None:
        guide = (ROOT / "docs/custom-skills.md").read_text(encoding="utf-8")
        example = guide.split("```markdown\n", 1)[1].split("```", 1)[0]
        self.assertIn("name: api-review\n", example)
        roots = [self.home / ".agents", self.claude_home]
        for root in roots:
            self.put(root / "skills/api-review/SKILL.md", example)
            self.put(root / "skills/api-review/references/checklist.md", "Local checks\n")

        def personal_files():
            return [path_snapshot(root / "skills/api-review") for root in roots]

        original = personal_files()
        self.install()
        self.assertEqual(personal_files(), original)
        self.put(roots[0] / "skills/api-review/references/checklist.md", "Extra caller check\n")
        edited = personal_files()
        self.install(release=self.upgrade)
        self.assertEqual(personal_files(), edited)
        self.install("--rollback", release=self.upgrade)
        self.assertEqual(personal_files(), edited)
        self.install("--rollback")
        self.assertEqual(personal_files(), edited)

    def test_plain_expansion_rollback_preserves_prior_balanced_client(self) -> None:
        self.install(target="codex")
        prior, heads = path_snapshot(self.home), self.heads.read_bytes()
        self.install(balanced=False)
        self.assertTrue(self.claude_home.is_dir())
        self.install("--rollback", balanced=False)
        self.assertEqual(path_snapshot(self.home), prior)
        self.assertEqual(self.heads.read_bytes(), heads)
        self.install("--check", target="codex")

    def test_plain_version_upgrade_leaves_balanced_preferences_alone(self) -> None:
        self.install()
        self.put(self.codex_config, 'model = "user-selected"\n')
        self.put(self.claude_rule, "# Local edits to the delegation rule\n")
        self.claude_settings.unlink()
        before = path_snapshot(self.home)
        heads = self.heads.read_bytes()

        self.install(balanced=False, release=self.upgrade)
        self.install("--check", balanced=False, release=self.upgrade)
        self.assertNotEqual(self.heads.read_bytes(), heads)
        self.assertEqual(path_snapshot(self.home), before)
        self.install("--rollback", balanced=False, release=self.upgrade)
        self.assertEqual(self.heads.read_bytes(), heads)
        self.assertEqual(path_snapshot(self.home), before)

    def test_balanced_install_refuses_a_rule_it_has_never_written(self) -> None:
        release, _ = self.release_with_changed_rule()
        self.install(target="claude", balanced=False)
        with tarfile.open(self.release / "agent-crew.tar.gz") as bundle:
            original = bundle.extractfile("settings/claude-rules.md").read().decode()
        self.put(self.claude_rule, original)
        self.install(target="claude")
        before = path_snapshot(self.home), path_snapshot(self.state)

        refusal = self.install(target="claude", release=release, success=False)
        self.assertIn(f"Claude delegation rule differs at {self.claude_rule}", refusal.stderr)
        self.assertEqual((path_snapshot(self.home), path_snapshot(self.state)), before)

    def test_codex_only_does_not_access_unselected_claude_profile(self) -> None:
        self.env["CLAUDE_CONFIG_DIR"] = "unrelated relative Claude path"
        self.install(target="codex")
        self.install("--check", target="codex")
        self.assert_codex_settings()
        self.assertFalse(self.claude_home.exists())

    def test_check_reports_each_balanced_destination_drift_without_writes(self) -> None:
        self.use_python()
        self.install()
        for path, old, new in (
            (self.codex_config, f'"{CODEX_MODEL}"'.encode(), b'"personal-model"'),
            (self.claude_settings, b'"high"', b'"medium"'),
            (self.claude_rule, b"", b"\n# Appended local instructions\n"),
        ):
            with self.subTest(path=path.name):
                original = path.read_bytes()
                drifted = original.replace(old, new, 1) if old else original + new
                self.assertNotEqual(drifted, original)
                path.write_bytes(drifted)
                try:
                    before = path_snapshot(self.home), path_snapshot(self.state)
                    result = self.install("--check", success=False)
                    self.assertIn(path.name, result.stdout + result.stderr)
                    self.assertEqual((path_snapshot(self.home), path_snapshot(self.state)), before)
                finally:
                    path.write_bytes(original)
        self.install("--check")

    def test_rollback_refuses_later_edits_even_with_replace(self) -> None:
        self.custom_settings()
        for base in (self.home / ".agents", self.claude_home):
            self.put(base / "skills/local/SKILL.md", "Keep this local skill\n")
        self.install(balanced=False)
        plain_home = path_snapshot(self.home)
        self.install()
        for path, suffix in (
            (self.codex_config, f"\n# {SECRET}\n".encode()),
            (self.claude_settings, b"\n "),
            (self.claude_rule, b"\n# Appended local instructions\n"),
        ):
            with self.subTest(path=path.name):
                original = path.read_bytes()
                path.write_bytes(original + suffix)
                try:
                    backup = self.preference_backup(path)
                    for args in ((), ("--replace",)):
                        message = self.refused_rollback(*args)
                        self.assertIn(str(path), message)
                        if path == self.claude_rule:
                            self.assertFalse(backup.exists())
                            self.assertIn("no prior file was saved", message.lower())
                            self.assertNotIn(str(backup), message)
                        else:
                            self.assertEqual(backup.read_bytes(), plain_home[str(path.relative_to(self.home))][1])
                            self.assertIn("pre-install backup", message.lower())
                            self.assertIn(str(backup), message)
                        for step in ("separate copy", "undo only", "installed state", "retry", "reapply"):
                            self.assertIn(step, message.lower())
                finally:
                    path.write_bytes(original)
        self.install("--rollback")
        self.assertEqual(path_snapshot(self.home), plain_home)

    def test_rollback_cannot_recommend_or_use_an_invalid_preference_backup(self) -> None:
        self.custom_settings()
        self.put(self.claude_rule, f"Personal rule {SECRET}\n")
        before = path_snapshot(self.home)
        self.install("--replace")
        path = self.claude_rule
        installed = path.read_bytes()
        backup = self.preference_backup(path)
        saved = backup.read_bytes()
        for problem in ("missing", "damaged"):
            if problem == "missing":
                backup.unlink()
            else:
                backup.write_bytes(b"damaged")
            for suffix in (b"\nEdited\n", b""):
                with self.subTest(problem=problem, edited=bool(suffix)):
                    path.write_bytes(installed + suffix)
                    message = self.refused_rollback("--replace")
                    self.assertIn(str(path), message)
                    self.assertIn(str(backup), message)
                    self.assertIn("cannot verify", message.lower())
                    self.assertNotIn("undo only", message.lower())
        backup.write_bytes(saved)
        self.install("--rollback")
        self.assertEqual(path_snapshot(self.home), before)

    def test_malformed_settings_fail_without_partial_install_or_private_values_in_output(self) -> None:
        self.custom_settings()
        for path, malformed in (
            (self.codex_config, f'model = "broken\n# {SECRET}\n'),
            (self.claude_settings, f'{{"private": "{SECRET}", '),
            (self.claude_settings, f'{{"env": {{"SECRET": "{SECRET}"}}, "modelSettings": []}}'),
        ):
            with self.subTest(path=path.name, malformed_type=malformed[:10]):
                original = path.read_bytes()
                self.put(path, malformed)
                try:
                    before = path_snapshot(self.home)
                    self.install(success=False)
                    self.assertEqual(path_snapshot(self.home), before)
                    self.assertFalse(self.heads.exists())
                finally:
                    path.write_bytes(original)
        self.install()
        self.install("--check")

    def test_symlinked_settings_and_rule_paths_fail_without_partial_install(self) -> None:
        self.custom_settings()
        targets = (self.codex_config, self.claude_settings, self.claude_rule, self.claude_rule.parent)
        for path in targets:
            with self.subTest(path=path.name):
                source = self.root / "outside profile"
                original = path.is_file()
                if original:
                    path.rename(source)
                elif path == self.claude_rule.parent:
                    source.mkdir()
                else:
                    path.parent.mkdir(exist_ok=True)
                    self.put(source, "Outside the profile\n")
                outside = path_snapshot(source) if source.is_dir() else source.read_bytes()
                path.symlink_to(source, target_is_directory=source.is_dir())
                try:
                    before = path_snapshot(self.home)
                    self.install("--replace", success=False)
                    self.assertEqual(path_snapshot(self.home), before)
                    after = path_snapshot(source) if source.is_dir() else source.read_bytes()
                    self.assertEqual(after, outside)
                    self.assertFalse(self.heads.exists())
                finally:
                    path.unlink()
                    if original:
                        source.rename(path)
                    elif source.is_dir():
                        source.rmdir()
                    else:
                        source.unlink()
                        path.parent.rmdir()

    def test_commit_failure_restores_plain_profile_and_allows_retry(self) -> None:
        self.custom_settings()
        self.install(balanced=False)
        before = path_snapshot(self.home), self.heads.read_bytes()
        marker = self.intercept_head_publication(pause=False)
        self.install(success=False)
        self.assertTrue(marker.is_file(), "Installer did not exercise the injected commit failure")
        self.assertEqual((path_snapshot(self.home), self.heads.read_bytes()), before)
        self.install("--check", balanced=False)
        self.install()
        self.install("--check")
