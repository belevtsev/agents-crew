"""Consumer checks for the Codex and Claude directory packages."""

import json
from pathlib import Path
import posixpath
import re
import tempfile
import unittest
from zipfile import ZipFile, ZipInfo

import yaml

from tools import build, prepare_directories


class ClaudeDirectory(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.version = "v3.14.15"
        cls.commit = "a" * 64
        cls.root = Path(cls.enterClassContext(tempfile.TemporaryDirectory()))
        cls.package = cls.root / "agent-crew-plugins.zip"
        cls.package.write_bytes(build.plugin_archive(cls.version, build.payload()))
        cls.output = cls.root / "output"
        prepare_directories.prepare(cls.package, cls.output, cls.version, cls.commit)
        cls.claude = cls.output / "claude"
        cls.codex = cls.output / "codex/plugins/codex"
        cls.codex_package = cls.output / f"agent-crew-codex-{cls.version}.zip"
        cls.files = {p.relative_to(cls.claude).as_posix(): p.read_bytes()
                     for p in cls.claude.rglob("*") if p.is_file()}

    def test_directory_packages_expose_only_the_public_workflows(self):
        skills = {"skills/agent-crew/SKILL.md"}
        with ZipFile(self.codex_package) as directory_zip:
            for package, names in (
                    ("Claude directory", self.files),
                    ("Codex directory ZIP", directory_zip.namelist()),
                    ("Codex directory marketplace", (p.relative_to(self.codex).as_posix()
                                                     for p in self.codex.rglob("SKILL.md")))):
                with self.subTest(package=package):
                    self.assertEqual({name for name in names if name.endswith("/SKILL.md")}, skills)

    def test_directory_packages_offer_one_entry_with_private_routes(self):
        with ZipFile(self.codex_package) as directory_zip:
            for package, names in (
                    ("Claude directory", set(self.files)),
                    ("Codex directory ZIP", set(directory_zip.namelist())),
                    ("Codex directory marketplace", {path.relative_to(self.codex).as_posix()
                                                     for path in self.codex.rglob("*") if path.is_file()})):
                with self.subTest(package=package, check="entry"):
                    self.assertEqual({name for name in names if name.endswith("/SKILL.md")},
                                     {"skills/agent-crew/SKILL.md"})
                with self.subTest(package=package, check="private and retired paths"):
                    skill_files = {name for name in names if name.startswith("skills/")}
                    self.assertEqual({name.split("/")[1] for name in skill_files}, {"agent-crew"})
                    for guide in ("batch", "clarify", "audit", "test-first", "archify"):
                        self.assertIn(f"skills/agent-crew/references/{guide}.md", skill_files)

    def test_directory_instructions_advertise_only_public_skills(self):
        retired = rb"(?:archify|clarify|coding-teams?|team-audit|test-first)"
        public_command = re.compile(rb"(?:agent-crew:|(?<![\w./-])/)" + retired + rb"\b")
        old_count = re.compile(rb"\b(?:five|six) (?:(?:workflow|packaged) )?skills\b")
        with ZipFile(self.codex_package) as directory_zip:
            for client, names, read in (
                    ("claude", self.files, self.files.__getitem__),
                    ("codex", directory_zip.namelist(), directory_zip.read)):
                for name in names:
                    if name.endswith(".md") or name == f".{client}-plugin/plugin.json":
                        with self.subTest(client=client, name=name):
                            content = read(name)
                            self.assertIsNone(public_command.search(content))
                            self.assertIsNone(old_count.search(content.lower()))
                            if name in {"README.md", f".{client}-plugin/plugin.json"}:
                                self.assertNotIn(b"the archify skill", content.lower())

    def test_only_directory_variant_is_lightweight(self):
        self.assertLess(len(self.files), 512)
        for name, content in self.files.items():
            with self.subTest(name=name):
                if name == "icon.png":
                    self.assertLess(len(content), 5 * 1024 * 1024)
                    self.assertTrue(content.startswith(b"\x89PNG\r\n\x1a\n"))
                    continue
                self.assertLess(len(content), 256 * 1024)
                self.assertTrue(name in {"README.md", "LICENSE", ".claude-plugin/plugin.json"}
                                or re.fullmatch(r"agents/[^/]+\.md|skills/[^/]+/(?:SKILL\.md|references/[^/]+\.md)", name))
                self.assertNotIn("\x00", content.decode())
        with ZipFile(self.package) as source, ZipFile(self.codex_package) as directory_zip:
            source_names = set(source.namelist())
            for client in ("codex", "claude"):
                prefix = f"agent-crew-marketplace/plugins/{client}/skills/"
                for path in ("agent-crew/scripts/candidate.sh",
                             "agent-crew/scripts/push-scope.sh"):
                    with self.subTest(client=client, path=path):
                        self.assertTrue(prefix + path in source_names, f"missing marketplace file: {prefix}{path}")
                        data = source.read(prefix + path)
                        if client == "codex":
                            self.assertEqual(data, directory_zip.read(f"skills/{path}"))
                            self.assertEqual(data, (self.codex / "skills" / path).read_bytes())
                        self.assertNotIn(f"skills/{path}", self.files.keys())
                for path in ("agent-crew/archify/runtime.tar.gz", "agent-crew/archify/bin/archify.mjs",
                             "agent-crew/archify/UPSTREAM.md"):
                    self.assertNotIn(prefix + path, source_names)

    def test_catalog_and_role_settings_match_the_marketplace(self):
        skills = {f"skills/{skill}/SKILL.md" for skill in build.SKILLS}
        agents = {f"agents/{build.native('claude', role)}.md" for role in build.roles()}
        self.assertEqual(len(agents), 14)
        self.assertEqual({p for p in self.files if p.startswith("agents/") or p.endswith("/SKILL.md")},
                         skills | agents)
        self.assertNotIn("agents/openspec-writer.md", self.files)
        with ZipFile(self.package) as source:
            for path in skills | agents:
                with self.subTest(path=path):
                    old = source.read("agent-crew-marketplace/plugins/claude/" + path)
                    before = yaml.safe_load(old.split(b"---\n", 2)[1])
                    after = yaml.safe_load(self.files[path].split(b"---\n", 2)[1])
                    for fields in (before, after):
                        self.assertTrue(fields.pop("description").strip())
                    self.assertEqual(before, after)
        self.assertIn(b"agent-crew:diagram-writer", self.files["skills/agent-crew/SKILL.md"])
        self.assertIn(b"Delegate all patch writing, candidate edits, implementation checks and fixes.",
                      self.files["skills/agent-crew/SKILL.md"])
        self.assertIn(b"`agent-crew:architect` writes every plan", self.files["skills/agent-crew/SKILL.md"])
        self.assertIn(b"If unavailable, report it and hold.", self.files["skills/agent-crew/SKILL.md"])
        stages = self.files["skills/agent-crew/references/skill-routes.md"].decode()
        for stage in ("plan", "design"):
            self.assertRegex(stages, rf"(?m)^\| `{stage}` \|.*\| `agent-crew:architect` \|$")

    def test_instructions_are_self_contained_without_installed_helpers(self):
        for name, content in self.files.items():
            if not name.endswith(".md"):
                continue
            with self.subTest(name=name):
                text = content.decode()
                self.assertIsNone(re.search(
                    r"scripts/|\.mjs\b|\.sh\b|runtime\.tar|\$helper|\b(?:npx|uvx)\b|!`|```(?:!|sh\b|bash\b)", text))
                for link in re.findall(r"\]\(([^)#\s]+)", text):
                    if not link.startswith("https://"):
                        self.assertIn(posixpath.normpath(posixpath.join(posixpath.dirname(name), link)), self.files)
        guide = "skills/agent-crew/references/archify.md"
        self.assertTrue(guide in self.files, f"missing Claude directory guide: {guide}")
        self.assertFalse(self.files[guide].startswith(b"---\n"))
        self.assertIn(f"(../{guide})".encode(), self.files["agents/diagram-writer.md"])
        self.assertIn(b"(archify.md)", self.files["skills/agent-crew/references/operations.md"])
        for path in (guide, "agents/diagram-writer.md", "README.md"):
            with self.subTest(path=path):
                text = self.files[path].decode().lower()
                self.assertIn("mermaid", text)
                self.assertIn("optional", text)
                self.assertIn("trusted", text)
                self.assertIn("explicit", text)
        review = self.files["skills/agent-crew/references/review.md"].decode().lower()
        for term in ("untracked", "staged", "diff", "commit", "verification"):
            self.assertIn(term, review)
        for rule in ("for a default or detached checkout, use an authorized task branch.",
                     "for isolated work, commit only on a dedicated task branch with separate user authorization."):
            with self.subTest(rule=rule):
                self.assertIn(rule, review)
        self.assertIn(b"lease", self.files["agents/github.md"])
        self.assertIn(b"remote readback", self.files["agents/github.md"])
        self.assertIn(b"agent-crew:github", self.files["skills/agent-crew/references/operations.md"])

    def test_listing_has_no_automatic_execution_or_remote_service(self):
        manifest = json.loads(self.files[".claude-plugin/plugin.json"])
        self.assertEqual(manifest["name"], "agent-crew")
        self.assertEqual(manifest["displayName"], "Agent Crew")
        self.assertEqual(manifest["repository"], "https://github.com/belevtsev/agent-crew")
        self.assertEqual(manifest["version"], self.version[1:])
        self.assertEqual(manifest["privacyPolicyUrl"],
                         "https://github.com/belevtsev/agent-crew/blob/main/PRIVACY.md")
        self.assertEqual(manifest["license"], "MIT")
        self.assertEqual(self.files["LICENSE"], (build.ROOT / "LICENSE").read_bytes())
        self.assertEqual(manifest["icon"], "./icon.png")
        self.assertFalse({"hooks", "mcpServers", "lspServers", "commands", "mods"} & manifest.keys())
        readme = self.files["README.md"].decode()
        self.assertTrue(readme.startswith("# Agent Crew\n"))
        self.assertIn("/agent-crew Ask agent-crew:lookup", readme)
        self.assertIn("`/agent-crew:agent-crew`", readme)
        for name, content in self.files.items():
            if name.endswith(".md"):
                self.assertNotRegex(content, rb"(?<![a-zA-Z0-9_-])agents:", name)
        self.assertGreaterEqual(len(re.sub(r"```.*?```", "", readme, flags=re.S).split()), 40)
        for term in ("GitHub", "Jira", "data"):
            self.assertIn(term, readme)

    def test_rejects_unexpected_execution_surfaces_in_source(self):
        prefix = "agent-crew-marketplace/plugins/claude/"
        for target, extra in (("hooks/hooks.json", b'{"hooks":{}}'),
                              (".claude-plugin/plugin.json", None),
                              ("skills/agent-crew/references/clarify.md", b"\n!`echo surprise`\n"),
                              ("skills/agent-crew/references/audit.md", b"\n```!\necho surprise\n```\n"),
                              ("skills/agent-crew/references/test-first.md", b"x" * (256 * 1024))):
            with self.subTest(target=target), tempfile.TemporaryDirectory() as temp:
                src = Path(temp) / "modified.zip"
                output = Path(temp) / "listing"
                with ZipFile(self.package) as original, ZipFile(src, "w") as changed:
                    for entry in original.infolist():
                        body = original.read(entry)
                        if entry.filename == prefix + target:
                            if extra is None:
                                body = json.dumps({**json.loads(body), "hooks": "./hooks.json"}).encode()
                            else:
                                body += extra
                        changed.writestr(entry, body)
                    if prefix + target not in original.namelist():
                        item = ZipInfo(prefix + target)
                        item.external_attr = 0o100644 << 16
                        changed.writestr(item, extra)
                with self.assertRaises(ValueError):
                    prepare_directories.prepare(src, output, self.version, self.commit)
                self.assertFalse(output.exists())
