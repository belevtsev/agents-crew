"""Exercise the integrated developer marketplace through its build command."""

import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

import yaml

from tools import build as release_build


ROOT = Path(__file__).resolve().parents[1]
MARKETPLACE = "agent-crew-integrated-macos-arm64"
PANE_SOURCE = Path("visualizer/internal/claudemod/register.js")
FIXTURE_EXECUTABLE = b'#!/bin/sh\nprintf "%s\\n" "$@"\n'
FIXTURE_PANE = b"export function register(on) {}\n"


@unittest.skipUnless(
    os.environ.get("AGENT_CREW_TEST_REAL_PLUGIN_BUILD") == "1",
    "set AGENT_CREW_TEST_REAL_PLUGIN_BUILD=1 after preparing the Go module cache",
)
class IntegratedPlugins(unittest.TestCase):
    def test_developer_build_emits_an_integrated_marketplace(self):
        with tempfile.TemporaryDirectory(prefix="agent crew package ") as tmp:
            output = Path(tmp) / "build output"
            builder = ROOT / "tools/build_integrated_plugins.py"
            # The original release builder is a working control on revisions
            # before the separate developer entry point exists.
            if not builder.is_file():
                builder = ROOT / "tools/build.py"
            result = subprocess.run(
                [sys.executable, str(builder), "--output", str(output)],
                cwd=tmp, capture_output=True, text=True, check=True,
            )
            folder = output / MARKETPLACE
            self.assertTrue(folder.is_dir(), f"missing integrated marketplace directory\n{result.stdout}")
            self.assertTrue((output / f"{MARKETPLACE}.zip").is_file())
            for client in ("codex", "claude"):
                self.assertTrue((folder / "plugins" / client / "bin/crew").is_file())

    def test_real_build_is_reproducible(self):
        with tempfile.TemporaryDirectory(prefix="agent crew real build ") as tmp:
            left, right = [Path(tmp) / name for name in ("first build", "second build")]
            builder = ROOT / "tools/build_integrated_plugins.py"
            for output in (left, right):
                command = builder if builder.is_file() else ROOT / "tools/build.py"
                subprocess.run([sys.executable, str(command), "--output", str(output)],
                               cwd=tmp, capture_output=True, text=True, check=True)
            archive = left / f"{MARKETPLACE}.zip"
            self.assertTrue(archive.is_file(), "the real build did not create the integrated ZIP")
            self.assertEqual(archive.read_bytes(), (right / archive.name).read_bytes())
            expected_version = (ROOT / "VERSION").read_text().strip()
            for client in ("codex", "claude"):
                plugin = left / MARKETPLACE / "plugins" / client
                binary = plugin / "bin/crew"
                self.assertEqual(binary.read_bytes()[:8], bytes.fromhex("cffaedfe0c000001"))
                if sys.platform == "darwin" and os.uname().machine == "arm64":
                    version = subprocess.run(
                        [str(binary), "--version"], cwd=plugin, env={"PATH": str(left / "empty path")},
                        capture_output=True, text=True, check=True,
                    )
                    self.assertEqual(version.stdout.strip(), expected_version)


class IntegratedPluginContents(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory(prefix="agent crew fixture ")
        cls.addClassCleanup(temp.cleanup)
        cls.temp = Path(temp.name)
        cls.source = cls.temp / "source checkout"
        cls.source.mkdir()
        for name in ("addons", "installer", "platforms", "roles", "skills", "tools"):
            shutil.copytree(ROOT / name, cls.source / name, ignore=shutil.ignore_patterns("__pycache__"))
        for name in ("LICENSE", "VERSION"):
            shutil.copyfile(ROOT / name, cls.source / name)
        shutil.copytree(ROOT / "docs/brand", cls.source / "docs/brand")
        cls.version = (cls.source / "VERSION").read_text().strip()
        pane = cls.source / PANE_SOURCE
        pane.parent.mkdir(parents=True)
        pane.write_bytes(FIXTURE_PANE)
        fixture_tools = cls.temp / "fixture tools"
        fixture_tools.mkdir()
        cls.log = cls.temp / "go invocation"
        fake_go = fixture_tools / "go"
        fake_go.write_text(
            '#!/bin/sh\nset -eu\n'
            'printf "%s\\n" "$PWD" "$GOOS" "$GOARCH" "$CGO_ENABLED" "$@" > "$CREW_TEST_GO_LOG"\n'
            'while [ "$1" != -o ]; do shift; done\n'
            'cat > "$2" <<\'CREW\'\n' + FIXTURE_EXECUTABLE.decode() + 'CREW\n'
        )
        fake_go.chmod(0o755)
        cls.output = cls.temp / "output folder"
        cls.env = {**os.environ, "PATH": str(fixture_tools) + os.pathsep + os.environ["PATH"],
                   "CREW_TEST_GO_LOG": str(cls.log)}
        cls.command = cls.source / "tools/build_integrated_plugins.py"
        artifact = f"{MARKETPLACE}.zip"
        cls.archive_root = MARKETPLACE
        if not cls.command.is_file():
            cls.command = cls.source / "tools/build.py"
            artifact = "agent-crew-plugins.zip"
            cls.archive_root = "agent-crew-marketplace"
        cls.build_at(cls.output).check_returncode()
        cls.archive = ZipFile(cls.output / artifact)
        cls.addClassCleanup(cls.archive.close)

    @classmethod
    def build_at(cls, output):
        return subprocess.run([sys.executable, str(cls.command), "--output", str(output)],
                              cwd=cls.temp, env=cls.env, capture_output=True, text=True)

    def content(self, name):
        path = f"{self.archive_root}/{name}"
        self.assertIn(path, self.archive.namelist())
        return self.archive.read(path)

    def test_package_has_one_resolved_local_plugin_per_client(self):
        for client, metadata in (("codex", ".agents/plugins"), ("claude", ".claude-plugin")):
            with self.subTest(client=client):
                listing = json.loads(self.content(f"{metadata}/marketplace.json"))
                entry, = listing["plugins"]
                self.assertEqual(f"{entry['name']}@{listing['name']}", "agent-crew@agent-crew")
                source = entry["source"]
                if client == "codex":
                    self.assertEqual(source["source"], "local")
                    source = source["path"]
                self.assertEqual(source, f"./plugins/{client}")
                root = source.removeprefix("./")
                manifest = json.loads(self.content(f"{root}/.{client}-plugin/plugin.json"))
                self.assertEqual(manifest["name"], entry["name"])
                self.assertEqual(manifest["version"], self.version.removeprefix("v"))
                self.assertEqual(manifest.get("mcpServers"), "./.mcp.json")
                paths = {name.removeprefix(f"{self.archive_root}/{root}/") for name in self.archive.namelist()
                         if name.startswith(f"{self.archive_root}/{root}/")}
                self.assertEqual({name for name in paths if name.endswith("/SKILL.md")},
                                 {"skills/agent-crew/SKILL.md"})
                agents = {f"agents/{release_build.native('claude', role)}.md" for role in release_build.roles()}
                self.assertEqual(len(agents), 14)
                self.assertEqual({name for name in paths if name.startswith("agents/")},
                                 agents if client == "claude" else set())

        presets_path = ROOT / "visualizer/internal/recording/presets.json"
        presets = json.loads(presets_path.read_text(encoding="utf-8")) if presets_path.is_file() else {}
        self.assertEqual(
            presets,
            {client: release_build.platform(client)["assignments"] for client in ("codex", "claude")},
            "office presets must match the balanced role assignments for both clients",
        )

    def test_binary_build_flags_and_zip_modes(self):
        self.assertTrue(self.log.is_file(), "the integrated build must compile crew")
        lines = self.log.read_text().splitlines()
        self.assertEqual(Path(lines[0]).resolve(), (self.source / "visualizer").resolve())
        self.assertEqual(lines[1:8], ["darwin", "arm64", "0", "build", "-trimpath", "-buildvcs=false", "-mod=readonly"])
        self.assertEqual(lines[8:10], ["-ldflags", f"-s -w -X main.version={self.version}"])
        self.assertEqual(lines[-1], "./cmd/crew")
        self.assertNotIn("--install", lines)
        names = self.archive.namelist()
        self.assertEqual(names, sorted(set(names)))
        binaries = {f"{self.archive_root}/plugins/{client}/bin/crew" for client in ("codex", "claude")}
        self.assertTrue(binaries.issubset(names))
        for entry in self.archive.infolist():
            with self.subTest(path=entry.filename):
                mode = 0o755 if entry.filename in binaries else 0o644
                self.assertEqual(entry.create_system, 3)
                self.assertEqual(entry.external_attr >> 16, stat.S_IFREG | mode)
                self.assertEqual(entry.date_time, (1980, 1, 1, 0, 0, 0))
                candidate = self.output / entry.filename
                self.assertEqual(stat.S_IMODE(candidate.stat().st_mode), mode)
                self.assertEqual(candidate.read_bytes(), self.archive.read(entry))
        for path in binaries:
            self.assertEqual(self.archive.read(path), FIXTURE_EXECUTABLE)

    def test_native_wiring_uses_relocatable_binaries(self):
        common = {"SessionStart", "SessionEnd", "PreToolUse", "PostToolUse",
                  "SubagentStart", "SubagentStop", "Stop"}
        for client, variable, extra in (
            ("codex", "PLUGIN_ROOT", {"PostModelRequest"}),
            ("claude", "CLAUDE_PLUGIN_ROOT", {"PostToolUseFailure"}),
        ):
            with self.subTest(client=client):
                plugin = f"plugins/{client}"
                manifest = json.loads(self.content(f"{plugin}/.{client}-plugin/plugin.json"))
                self.assertNotIn("userConfig", manifest)
                if client == "codex":
                    self.assertEqual(manifest.get("hooks"), "./hooks/hooks.json")
                server = json.loads(self.content(f"{plugin}/.mcp.json"))["mcpServers"]
                self.assertEqual(set(server), {"agent_crew"})
                mcp = server["agent_crew"]
                self.assertEqual(mcp["command"], "./bin/crew" if client == "codex" else "${CLAUDE_PLUGIN_ROOT}/bin/crew")
                self.assertEqual(mcp["args"], ["mcp", "--client", client])
                if client == "codex":
                    self.assertEqual(mcp["cwd"], ".")
                hooks = json.loads(self.content(f"{plugin}/hooks/hooks.json"))
                self.assertEqual(set(hooks["hooks"]), common | extra)
                for event, groups in hooks["hooks"].items():
                    with self.subTest(event=event):
                        group, = groups
                        hook, = group["hooks"]
                        self.assertEqual(hook["type"], "command")
                        expected_timeout = 3 if client == "codex" and event == "SessionEnd" else 5
                        self.assertEqual(hook["timeout"], expected_timeout)
                        result = subprocess.run(
                            ["/bin/sh", "-c", hook["command"]],
                            env={variable: str(self.output / MARKETPLACE / plugin)},
                            capture_output=True, text=True, check=True,
                        )
                        self.assertEqual(result.stdout.splitlines(), ["hook", "--client", client])
                self.assertEqual(hooks.get("modules"), ["./register.js"] if client == "claude" else None)
                if client == "claude":
                    self.assertEqual(self.content(f"{plugin}/hooks/register.js"), FIXTURE_PANE)

    def test_workflow_enrollment_exists_in_integrated_skills_only(self):
        legacy = release_build.payload()
        for client, tool in (("codex", "mcp__agent_crew__begin"),
                             ("claude", "mcp__plugin_agent-crew_agent_crew__begin")):
            plan_tool = tool.removesuffix("__begin") + "__plan"
            for skill in release_build.SKILLS:
                with self.subTest(client=client, skill=skill):
                    path = f"skills/{skill}/SKILL.md"
                    contents = self.content(f"plugins/{client}/{path}").decode()
                    self.assertEqual(contents.count(tool), 1)
                    self.assertIn("top-level", contents)
                    self.assertIn("{}", contents)
                    self.assertIn("once", contents)
                    self.assertIn("Continue", contents)
                    self.assertNotIn(tool.encode(), legacy[f"{client}/{path}"])
                    self.assertNotIn(plan_tool.encode(), legacy[f"{client}/{path}"])
                    self.assertEqual(contents.count(f"`{plan_tool}`"), 1)
                    plan = next(section for section in contents.split("\n\n") if f"`{plan_tool}`" in section)
                    for expected in (
                        "top-level Coordinator", "`agent-crew:enrollment-accepted:v1:`", "actual workflow plan",
                        "publish the first snapshot as soon as a plan is available, including when it is created after enrollment",
                        "`revision`", "positive, increasing safe integer", "`steps`", "complete ordered snapshot",
                        "1–12", "80 Unicode characters", "single-line", "`title`", "`status`",
                        "`pending`", "`in_progress`", "`completed`", "`blocked`", "`skipped`",
                        "on step status changes, other meaningful changes and completion", "delegated agents",
                        "disabled", "failed enrollment", "no plan", "Continue",
                        "commands", "excerpts", "private details",
                        "After `begin` returns an `agent-crew:enrollment-accepted:v1:` receipt or says this session "
                        "is already recorded,",
                        "Use the receipt or reported revision only to recognize enrollment. "
                        "Always send a revision higher than the last accepted one.",
                    ):
                        self.assertIn(expected, plan)

    def test_only_the_public_agent_crew_router_can_enroll_or_publish_a_plan(self):
        for client, tool in (("codex", b"mcp__agent_crew__begin"),
                             ("claude", b"mcp__plugin_agent-crew_agent_crew__begin")):
            root = f"{self.archive_root}/plugins/{client}/"
            contents = {name.removeprefix(root): self.archive.read(name) for name in self.archive.namelist()
                        if name.startswith(root) and name.endswith(".md")}
            entry = "skills/agent-crew/SKILL.md"
            with self.subTest(client=client, check="entry"):
                self.assertEqual({name for name in contents if name.endswith("/SKILL.md")}, {entry})
            for hook in (tool, tool.removesuffix(b"__begin") + b"__plan"):
                with self.subTest(client=client, hook=hook):
                    self.assertEqual({name: data.count(hook) for name, data in contents.items() if hook in data},
                                     {entry: 1})
            for guide in ("batch", "clarify", "audit", "test-first", "archify"):
                with self.subTest(client=client, guide=guide):
                    self.assertIn(f"skills/agent-crew/references/{guide}.md", contents)

    def test_codex_routes_to_native_roles_or_the_restricted_fallback(self):
        root = "plugins/codex/skills/agent-crew/references/"
        dispatch = self.content(root + "assignments.md").decode()
        self.assertIn("`Agent Crew role: <canonical_role>`", dispatch)
        self.assertIn('`fork_turns="none"`', dispatch)
        self.assertIn("actual model and effort", dispatch)
        self.assertIn("`jira_writer`", dispatch)
        self.assertIn("hold", dispatch)
        self.assertNotIn("no history fork or generic substitute", dispatch)
        rules = " ".join(dispatch.split())
        for rule in (
            r"the role's `model` and `reasoning_effort` from the \[role table\]\(roles\.tsv\)",
            r"refuses .*hold `architect`, `reviewer` and `risk_reviewer` until the user approves",
            r'if the tool offers them, `agent_type="default"` and `task_name="agent_crew_<canonical_role>__<label>"`',
            r"absolute path of `roles/<canonical_role>\.md`.*full text only if the agent cannot read",
        ):
            with self.subTest(rule=rule):
                self.assertRegex(rules, rule)
        self.assertNotIn("omit model and effort overrides", rules)
        self.assertTrue(self.content(root + "roles.tsv").startswith(b"codex\t"))
        self.assertIn("](operations.md)", dispatch)
        audit = self.content(root + "audit.md").decode()
        self.assertIn("[assignment rules](assignments.md)", audit)
        catalog = release_build.roles()
        prompts = release_build.role_prompts(catalog)
        for name in set(catalog) - {"jira_writer"}:
            with self.subTest(role=name):
                content = self.content(root + f"roles/{name}.md").decode()
                self.assertEqual(content.strip(), f"{prompts['common']}\n\n{prompts[name]}")
        self.assertNotIn(f"{self.archive_root}/{root}roles/jira_writer.md", self.archive.namelist())
        policy = self.content("plugins/codex/skills/agent-crew/references/review-policy.md").decode()
        self.assertIn("independent `reviewer` and `risk_reviewer`", policy)
        self.assertIn("[assignment rules](assignments.md)", policy)
        self.assertIn("fallback", policy)

    def test_unavailable_writer_holds_follow_the_fallback_rules_in_codex_only(self):
        holds = {
            "review-policy.md": "Hold if the required writer is unavailable.",
            "findings.md": "Hold the affected repair when its required writer is unavailable.",
        }
        for guide, hold in holds.items():
            for client in ("codex", "claude"):
                with self.subTest(client=client, guide=guide):
                    text = self.content(f"plugins/{client}/skills/agent-crew/references/{guide}").decode()
                    if client == "claude":
                        self.assertIn(hold, text)
                        continue
                    self.assertNotIn(hold, text)
                    self.assertRegex(text, r"required writer is unavailable, apply the \[assignment rules\]"
                                           r"\(assignments\.md\) and hold [a-z ]*only when they require it\.")

    def test_fallback_task_name_matches_the_recorder(self):
        dispatch = self.content("plugins/codex/skills/agent-crew/references/assignments.md").decode()
        contract = sorted((ROOT / "visualizer/internal/contract").glob("*.go"))
        recorded = {value for path in contract if not path.name.endswith("_test.go")
                    for value in re.findall(r'=\s*"(agent_crew_[a-z_]*)"', path.read_text(encoding="utf-8"))}
        self.assertEqual(set(re.findall(r'task_name="([a-z_]+)<canonical_role>__<label>"', dispatch)),
                         recorded or {"no task name prefix in visualizer/internal/contract"})

    def test_diagram_writer_receives_the_private_renderer_in_both_clients(self):
        boundary = ("For draft-only or read-only work, return a draft in the response "
                    "without writing files or running a renderer.")
        for client, role in (("codex", "skills/agent-crew/references/roles/diagram_writer.md"),
                             ("claude", "agents/diagram-writer.md")):
            with self.subTest(client=client):
                plugin = f"plugins/{client}"
                team = f"{plugin}/skills/agent-crew"
                instructions = " ".join(self.content(f"{plugin}/{role}").decode().split())
                self.assertIn("absolute paths", instructions)
                self.assertIn(boundary, instructions.partition("For Archify rendering")[0])
                operations = self.content(f"{team}/references/operations.md")
                self.assertIn(b"](archify.md)", operations)
                self.assertIn(b"addons/archify/bin/archify.mjs", operations)
                self.assertIn(b"absolute path", operations)
                self.assertTrue(self.content(f"{team}/references/archify.md"))

    def test_claude_preserves_native_role_metadata(self):
        files = release_build.payload()
        for name in release_build.roles():
            with self.subTest(role=name):
                role = f"agents/{release_build.native('claude', name)}.md"
                content = self.content(f"plugins/claude/{role}")
                native = files[f"claude/{role}"]
                self.assertEqual(yaml.safe_load(content.split(b"---\n", 2)[1]),
                                 yaml.safe_load(native.split(b"---\n", 2)[1]))
        dispatch = self.content("plugins/claude/skills/agent-crew/references/assignments.md").decode()
        self.assertIn("omit `model` and `effort`", dispatch)
        self.assertNotIn("Agent Crew role:", dispatch)

    def test_local_listings_explain_workflows_and_how_to_find_the_office(self):
        for client in ("codex", "claude"):
            with self.subTest(client=client):
                root = f"plugins/{client}"
                manifest = json.loads(self.content(f"{root}/.{client}-plugin/plugin.json"))
                self.assertTrue(manifest["description"].startswith("Coordinate coding"))
                readme = self.content(f"{root}/README.md").decode()
                if client == "codex":
                    self.assertIn("`$agent-crew:agent-crew`", readme)
                    info = manifest.get("interface", {})
                    self.assertEqual(info.get("displayName"), "Agent Crew")
                    self.assertEqual(info.get("shortDescription"), "Coordinate coding teams")
                    self.assertIn("office", info["longDescription"])
                    self.assertEqual(info["logo"], info["composerIcon"])
                    icon = info["logo"]
                    source = "agent-crew-codex-icon.png"
                    self.assertIn("office", readme)
                else:
                    self.assertIn("`/agent-crew` or `/agent-crew:agent-crew`", readme)
                    self.assertEqual(manifest.get("displayName"), "Agent Crew")
                    self.assertIn("/agent-crew-office", manifest["description"])
                    self.assertIn("/agent-crew-office", readme)
                    icon = manifest["icon"]
                    source = "agent-crew-icon.png"
                self.assertEqual(self.content(f"{root}/{icon.removeprefix('./')}"),
                                 (ROOT / "docs/brand" / source).read_bytes())

    def test_existing_output_cannot_be_overwritten(self):
        output = self.temp / "preexisting output"
        output.mkdir()
        protected = output / "personal file"
        protected.write_text("preserve")
        (output / f"{MARKETPLACE}.zip").symlink_to(protected)
        result = self.build_at(output)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("already exists", result.stderr)
        self.assertEqual(protected.read_text(), "preserve")
        self.assertFalse((output / MARKETPLACE).exists())
