"""Exercise the release marketplace as a consumer of the normal build output."""

import contextlib
import io
import json
from pathlib import Path
import posixpath
import re
import struct
import tempfile
import unittest
from zipfile import ZipFile

import yaml

from tools import build, prepare_directories


class PluginPackages(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.files = build.payload()
        cls.version = "v3.14.15"

    def package(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()):
            output = Path(tmp)
            build.build(self.version, output, "balanced")
            archive = output / "agent-crew-plugins.zip"
            self.assertTrue(archive.is_file(), "balanced build must produce agent-crew-plugins.zip")
            return archive.read_bytes()

    def test_marketplace_is_reproducible_and_uses_distinct_client_roots(self):
        package = self.package()
        self.assertEqual(package, self.package())
        with ZipFile(io.BytesIO(package)) as archive:
            root = "agent-crew-marketplace/"
            self.assertEqual(archive.namelist(), sorted(set(archive.namelist())))
            for item in archive.infolist():
                self.assertTrue(item.filename.startswith(root))
                self.assertEqual(posixpath.normpath(item.filename), item.filename)
                self.assertEqual(item.external_attr >> 16, 0o100644)
            for client, path in (("codex", ".agents/plugins"), ("claude", ".claude-plugin")):
                listing = json.loads(archive.read(root + path + "/marketplace.json"))
                self.assertEqual(listing["name"], "agent-crew")
                entry, = listing["plugins"]
                self.assertEqual(entry["name"], "agent-crew")
                source = entry["source"]
                if client == "codex":
                    self.assertEqual(source["source"], "local")
                    source = source["path"]
                self.assertEqual(source, "./plugins/" + client)
                plugin = root + source[2:] + "/"
                manifest = json.loads(archive.read(plugin + f".{client}-plugin/plugin.json"))
                self.assertEqual(manifest["name"], "agent-crew")
                self.assertEqual(manifest["version"], self.version[1:])
                self.assertEqual(archive.read(plugin + "LICENSE"), self.files["LICENSE"])
                self.assertIn(b"agent-crew:agent-crew", archive.read(plugin + "README.md"))
                paths = {name[len(plugin):] for name in archive.namelist() if name.startswith(plugin)}
                components = {name.removeprefix(client + "/") for name in self.files
                              if name.startswith(client + "/skills/") or
                              (client == "claude" and name.startswith("claude/agents/"))}
                self.assertEqual(paths, components | {f".{client}-plugin/plugin.json", "LICENSE", "README.md"})
                for name in components:
                    content = archive.read(plugin + name)
                    if not name.endswith((".md", "roles.tsv")) or name.endswith("/UPSTREAM.md"):
                        self.assertEqual(content, self.files[f"{client}/{name}"], name)
                    if name.endswith(".md"):
                        for link in re.findall(r"\]\(([^)#\s]+)", content.decode()):
                            if not link.startswith("https://"):
                                self.assertIn(posixpath.normpath(posixpath.join(posixpath.dirname(name), link)), paths)

    def test_no_file_uses_the_previous_plugin_namespace(self):
        with ZipFile(io.BytesIO(self.package())) as archive:
            names = [name for name in archive.namelist() if not name.endswith(".tar.gz")]
            for client in ("codex", "claude"):
                self.assertTrue(any(f"/plugins/{client}/" in name for name in names))
            for name in names:
                with self.subTest(name=name):
                    self.assertNotRegex(archive.read(name), rb"(?<![a-zA-Z0-9_.-])agents:[a-z`]|agents-crew|belevtsev-agents")
                    self.assertNotRegex(archive.read(name), rb"agent-crew:(?:archify|clarify|coding-teams?|team-audit|test-first)\b")

    def test_codex_routes_private_workflows_and_keeps_installer_role_names(self):
        root = "agent-crew-marketplace/plugins/codex/skills/"
        with ZipFile(io.BytesIO(self.package())) as archive:
            handoff = archive.read(root + "agent-crew/SKILL.md")
            self.assertIn(b"](references/assignments.md)", handoff)
            assignments = archive.read(root + "agent-crew/references/assignments.md")
            self.assertIn(b"For GitHub, Jira, docs or diagrams read [operations](operations.md).", assignments)
            operations = archive.read(root + "agent-crew/references/operations.md")
            self.assertIn(b"](archify.md)", operations)
            self.assertIn(b"addons/archify/bin/archify.mjs", operations)
            self.assertIn(b"`verifier`", handoff)
            self.assertIn(b"`risk_reviewer`", handoff)
            self.assertIn(b"](references/clarify.md)", handoff)
            self.assertIn(b"](references/audit.md)", handoff)
            roster = "agent-crew/references/roles.tsv"
            self.assertEqual(archive.read(root + roster), self.files["codex/skills/" + roster])

    def test_claude_delegates_to_plugin_roles_and_preserves_native_settings(self):
        root = "agent-crew-marketplace/plugins/claude/"
        with ZipFile(io.BytesIO(self.package())) as archive:
            table = "skills/agent-crew/references/roles.tsv"
            rows = archive.read(root + table).decode().splitlines()
            original = self.files["claude/" + table].decode().splitlines()
            self.assertEqual(rows, [row.replace("claude\t", "claude\tagent-crew:", 1) for row in original])
            for name in [*build.SKILLS, *(build.native("claude", key) for key in build.roles())]:
                path = f"skills/{name}/SKILL.md" if name in build.SKILLS else f"agents/{name}.md"
                before = yaml.safe_load(self.files["claude/" + path].split(b"---\n", 2)[1])
                after = yaml.safe_load(archive.read(root + path).split(b"---\n", 2)[1])
                self.assertEqual(after, before, name)
            for path, data in self.files.items():
                if not path.startswith("claude/") or not path.endswith(".md"):
                    continue
                current = archive.read(root + path.removeprefix("claude/")).decode()
                for role in build.roles():
                    name = build.native("claude", role)
                    if f"`{name}`" in data.decode():
                        self.assertIn(f"`agent-crew:{name}`", current, path)
                        self.assertNotIn(f"`{name}`", current, path)
            self.assertIn(b"absolute paths", archive.read(root + "agents/diagram-writer.md"))
            self.assertIn(b"`agent-crew/scripts/push-scope.sh`", archive.read(root + "agents/github.md"))
            router = archive.read(root + "skills/agent-crew/SKILL.md")
            self.assertIn(b"](references/clarify.md)", router)
            self.assertIn(b"](references/audit.md)", router)
            handoff = archive.read(root + "skills/agent-crew/references/assignments.md")
            self.assertIn(b"omit `model` and `effort`", handoff)

    def test_marketplace_packages_diagram_guide_without_bundling_archify_runtime(self):
        with ZipFile(io.BytesIO(self.package())) as archive:
            for client in ("codex", "claude"):
                with self.subTest(client=client):
                    root = f"agent-crew-marketplace/plugins/{client}/skills/"
                    paths = {name.removeprefix(root) for name in archive.namelist() if name.startswith(root)}
                    self.assertEqual({path for path in paths if path.endswith("/SKILL.md")},
                                     {"agent-crew/SKILL.md"})
                    self.assertFalse({path for path in paths if path.startswith("archify/")})
                    self.assertIn("agent-crew/references/archify.md", paths)
                    self.assertNotIn("agent-crew/archify/bin/archify.mjs", paths)
                    self.assertNotIn("agent-crew/archify/runtime.tar.gz", paths)
                    self.assertNotIn("agent-crew/archify/UPSTREAM.md", paths)

    def test_marketplace_exposes_one_agent_crew_workflow_with_private_routes(self):
        with ZipFile(io.BytesIO(self.package())) as archive:
            for client in ("codex", "claude"):
                root = f"agent-crew-marketplace/plugins/{client}/"
                names = {name.removeprefix(root) for name in archive.namelist() if name.startswith(root)}
                for check, expected in (
                        ("skill roots", {"agent-crew"}),
                        ("entries", {"skills/agent-crew/SKILL.md"})):
                    with self.subTest(client=client, check=check):
                        actual = ({name.split("/")[1] for name in names if name.startswith("skills/")}
                                  if check == "skill roots" else
                                  {name for name in names if name.endswith("/SKILL.md")})
                        self.assertEqual(actual, expected)
                for guide in ("batch", "clarify", "audit", "test-first", "archify"):
                    with self.subTest(client=client, guide=guide):
                        self.assertIn(f"skills/agent-crew/references/{guide}.md", names)

    def test_refuses_symlinked_marketplace_output_before_writing_other_assets(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()):
            output = Path(tmp)
            untouched = output / "existing"
            untouched.write_text("user file")
            (output / "agent-crew-plugins.zip").symlink_to(untouched)
            with self.assertRaisesRegex(ValueError, "refusing symlink"):
                build.build(self.version, output, "balanced")
            self.assertEqual(untouched.read_text(), "user file")
            self.assertFalse((output / "install.sh").exists())

    def test_directory_packages_use_the_released_version_and_keep_native_components(self):
        commit = "a" * 64
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            marketplace = root / "agent-crew-plugins.zip"
            marketplace.write_bytes(self.package())
            output = root / "directory"
            prepare_directories.prepare(marketplace, output, self.version, commit)
            codex_zip = f"agent-crew-codex-{self.version}.zip"
            with ZipFile(output / codex_zip) as codex:
                manifest = json.loads(codex.read(".codex-plugin/plugin.json"))
                self.assertTrue(manifest["requires_local_executor"])
                self.assertEqual(manifest["name"], "agent-crew")
                self.assertEqual(manifest["interface"]["displayName"], "Agent Crew")
                self.assertIn(b"--bundle agent-crew.tar.gz", codex.read("README.md"))
                self.assertEqual(manifest["interface"]["logo"], manifest["interface"]["composerIcon"])
                logo = codex.read(manifest["interface"]["logo"].removeprefix("./"))
                self.assertTrue(logo.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\x0dIHDR"))
                width, height = struct.unpack(">II", logo[16:24])
                self.assertLessEqual(max(width, height), 1024)
                self.assertLessEqual(len(logo), 1024 * 1024)
                self.assertIn(f"/releases/tag/{self.version}".encode(), codex.read("README.md"))
                self.assertTrue(all(not path.startswith("agent-crew-marketplace/") for path in codex.namelist()))
                with ZipFile(marketplace) as source:
                    catalog = ".agents/plugins/marketplace.json"
                    expected = {catalog: source.read("agent-crew-marketplace/" + catalog)}
                    expected.update({"plugins/codex/" + name: codex.read(name) for name in codex.namelist()})
                    branch = output / "codex"
                    actual = {path.relative_to(branch).as_posix(): path.read_bytes()
                              for path in branch.rglob("*") if path.is_file()}
                    self.assertEqual(actual.keys(), expected.keys())
                    for name, data in expected.items():
                        self.assertEqual(actual[name], data, name)
                    prefix = "agent-crew-marketplace/plugins/codex/"
                    for path in source.namelist():
                        if path.startswith(prefix + "skills/"):
                            self.assertEqual(source.read(path), codex.read(path.removeprefix(prefix)))
            claude = output / "claude"
            manifest = json.loads((claude / ".claude-plugin/plugin.json").read_text())
            self.assertEqual(manifest["version"], self.version[1:])
            # The guide at the release commit still calls that version unpublished.
            guide = "https://github.com/belevtsev/agent-crew/blob/main/docs/install.md#"
            self.assertEqual(manifest["documentationUrl"], guide + "lightweight-claude-directory-plugin")
            for client, anchor in (("codex/plugins/codex", "match-the-native-roles-to-the-plugin"),
                                   ("claude", "lightweight-claude-directory-plugin")):
                readme = (output / client / "README.md").read_text()
                self.assertIn(f"[Setup and verification]({guide}{anchor})", readme)
                self.assertIn(f"[Source](https://github.com/belevtsev/agent-crew/tree/{commit})", readme)
            self.assertEqual((claude / manifest["icon"]).read_bytes(),
                             (build.ROOT / "docs/brand/agent-crew-icon.png").read_bytes())
            self.assertEqual(len(list((claude / "agents").glob("*.md"))), 14)
            second = root / "second"
            prepare_directories.prepare(marketplace, second, self.version, commit)
            self.assertEqual((output / codex_zip).read_bytes(), (second / codex_zip).read_bytes())

    def test_guide_headings_that_released_packages_link_to_exist(self):
        # Released packages link to these headings on main, so renaming one breaks them.
        headings = re.findall(r"^#+ (.+)$", build.read(build.ROOT / "docs/install.md"), re.MULTILINE)
        slugs = {re.sub(r"[^\w -]", "", heading.lower()).replace(" ", "-") for heading in headings}
        for anchor in ("match-the-native-roles-to-the-plugin", "lightweight-claude-directory-plugin",
                       "install-from-a-local-marketplace"):
            with self.subTest(anchor=anchor):
                self.assertIn(anchor, slugs)

    def test_directory_packaging_rejects_a_build_for_another_version(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            marketplace = root / "agent-crew-plugins.zip"
            marketplace.write_bytes(self.package())
            output = root / "directory"
            with self.assertRaisesRegex(ValueError, "manifest does not match"):
                prepare_directories.prepare(marketplace, output, "v9.9.9", "a" * 40)
            self.assertFalse(output.exists())

    def test_rejects_a_catalog_that_points_outside_the_codex_bundle(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            marketplace = root / "agent-crew-plugins.zip"
            with ZipFile(io.BytesIO(self.package())) as source, ZipFile(marketplace, "w") as wrong:
                for entry in source.infolist():
                    data = source.read(entry)
                    if entry.filename == "agent-crew-marketplace/.agents/plugins/marketplace.json":
                        data = data.replace(b"./plugins/codex", b"./plugins/claude")
                    wrong.writestr(entry, data)
            with self.assertRaisesRegex(ValueError, "unexpected Codex marketplace entry"):
                prepare_directories.prepare(marketplace, root / "directory", self.version, "a" * 64)
            self.assertFalse((root / "directory").exists())
