"""Exercise the Archify addon installer, offline rendering, corruption checks, and isolated rollback."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest
from xml.etree import ElementTree

from test_installer import (
    BUILD, FIRST, INSTALLER_TIMEOUT, ROOT, SH, SYSTEM_PATH, digest, executable, kill_group,
    path_snapshot,
)


SPEC = Path("docs/diagrams/slip-lookup.archify.json")
HTML = Path("docs/diagrams/slip-lookup.html")
SVG = HTML.with_suffix(".svg")
LAUNCHER = Path("bin/archify.mjs")
RUNTIME = Path("runtime.tar.gz")


class ArchifyInstallerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        temporary = tempfile.TemporaryDirectory(prefix="agent-crew archify release ")
        cls.addClassCleanup(temporary.cleanup)
        root = Path(temporary.name).resolve()
        cls.release = root / "built release"
        subprocess.run(
            [sys.executable, str(BUILD), "--version", FIRST, "--output", str(cls.release)],
            cwd=ROOT, env={"HOME": str(root), "TMPDIR": str(root), "PATH": SYSTEM_PATH, "LC_ALL": "C"},
            check=True, capture_output=True, text=True, timeout=40,
        )

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory(prefix="agent-crew archify profile ")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.home = self.root / "home profile"
        self.state = self.root / "installer state"
        self.data = self.root / "user data"
        self.tmp = self.root / "runtime temp"
        self.commands = self.root / "commands"
        self.skill_roots = {
            "codex": self.home / ".agents/skills",
            "claude": self.home / ".claude/skills",
        }
        self.addon_dir = self.data / "agent-crew/addons/archify"
        for directory in (self.home, self.state, self.data, self.tmp, self.commands):
            directory.mkdir()
        self.network_marker = self.root / "unexpected network attempt"
        self.env = {
            "HOME": str(self.home),
            "XDG_STATE_HOME": str(self.state),
            "XDG_DATA_HOME": str(self.data),
            "TMPDIR": str(self.tmp),
            "PATH": f"{self.commands}:{SYSTEM_PATH}",
            "LC_ALL": "C",
            "AGENTS_TEST_BLOCKED_NETWORK": str(self.network_marker),
        }
        for name in ("curl", "npm", "npx"):
            executable(
                self.commands / name,
                '#!/bin/sh\nprintf "%s\\n" "$0" > "$AGENTS_TEST_BLOCKED_NETWORK"\nexit 43\n',
            )

    def tearDown(self) -> None:
        self.assertFalse(self.network_marker.exists(), "An offline Archify test attempted a download")

    def run_command(
        self, command: list[str], *, cwd: Path, success: bool = True,
    ) -> subprocess.CompletedProcess[str]:
        with subprocess.Popen(
            command, cwd=cwd, env=self.env, text=True, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, start_new_session=True,
        ) as process:
            try:
                stdout, stderr = process.communicate(timeout=INSTALLER_TIMEOUT)
            except subprocess.TimeoutExpired:
                kill_group(process)
                stdout, stderr = process.communicate(timeout=5)
                self.fail(f"Command timed out: {command!r}\n{stdout}{stderr}")
        details = f"{command!r} exited {process.returncode}\n{stdout}{stderr}"
        if success:
            self.assertEqual(process.returncode, 0, details)
        else:
            self.assertNotEqual(process.returncode, 0, details)
        return subprocess.CompletedProcess(command, process.returncode, stdout, stderr)

    def install_core(self, *args: str, success: bool = True) -> subprocess.CompletedProcess[str]:
        command = [SH, str(self.release / "install.sh"), "--target", "both"]
        if "--rollback" not in args and "--doctor" not in args:
            command.extend(("--bundle", str(self.release / "agent-crew.tar.gz")))
        return self.run_command([*command, *args], cwd=self.root, success=success)

    def install_addon(self, *args: str, with_core: bool = False, success: bool = True) -> subprocess.CompletedProcess[str]:
        command = [SH, str(self.release / "install.sh"), "--target", "both", "--addon", "archify"]
        if "--rollback" not in args:
            if with_core:
                command.extend(("--bundle", str(self.release / "agent-crew.tar.gz")))
            command.extend(("--addon-bundle", str(self.release / "agent-crew-addon-archify.tar.gz")))
        return self.run_command([*command, *args], cwd=self.root, success=success)

    def use_node(self) -> None:
        node = shutil.which("node")
        if node is None:
            self.skipTest("Archify runtime integration requires Node.js")
        (self.commands / "node").symlink_to(Path(node).resolve())
        self.assertIsNone(shutil.which("archify", path=self.env["PATH"]))

    def project(self, label: str) -> Path:
        root = self.root / f"{label} project"
        source = root / SPEC
        source.parent.mkdir(parents=True)
        shutil.copyfile(ROOT / SPEC, source)
        return root

    def test_shared_addon_validates_and_renders_offline_for_both_clients(self) -> None:
        self.use_node()
        # Core bundle is lean (< 300 KB) and omits Archify runtime until opted in via --addon.
        self.assertLess((self.release / "agent-crew.tar.gz").stat().st_size, 300_000)
        self.install_addon(with_core=True)
        install_check = self.install_addon("--check", with_core=True)

        launcher = self.addon_dir / LAUNCHER
        self.assertTrue(launcher.is_file(), f"Missing shared renderer at {launcher}")
        self.assertTrue((self.addon_dir / "references/archify.md").is_file())
        self.assertTrue((self.addon_dir / RUNTIME).is_file())
        self.assertTrue((self.addon_dir / "UPSTREAM.md").is_file())

        export_args = ["export-svg", "sequence", str(SPEC), str(SVG),
                       "--theme", "light", "--quality", "showcase", "--json"]
        for target, skill_root in self.skill_roots.items():
            with self.subTest(client=target):
                # No per-client duplicate runtime under client skills folders.
                self.assertFalse((skill_root / "agent-crew/archify").exists())
                guide = skill_root / "agent-crew/references/archify.md"
                self.assertTrue(guide.is_file(), f"Missing diagram writer guide at {guide}")
                self.assertFalse(guide.read_text(encoding="utf-8").startswith("---\n"))
                role = "diagram_writer" if target == "codex" else "diagram-writer"
                row = next(line.split("\t") for line in install_check.stdout.splitlines()
                           if line.startswith(f"{target}\t{role}\t"))
                self.assertEqual(row[4:6], ["matches-release", "-"])

        project = self.project("shared")
        source = (project / SPEC).read_bytes()
        cli = ["node", str(launcher)]
        validation = self.run_command(
            [*cli, "validate", "sequence", str(SPEC), "--quality", "showcase", "--json"],
            cwd=project,
        )
        receipt = json.loads(validation.stdout)
        self.assertIs(receipt["ok"], True)
        self.assertEqual(receipt["type"], "sequence")
        self.assertEqual(receipt["composition"]["profile"], "showcase")
        self.assertEqual(receipt["candidate"]["sha256"], digest((project / SPEC).read_bytes()))
        self.assertFalse((project / HTML).exists())
        self.run_command([*cli, "render", "sequence", str(SPEC), "--quality", "showcase"], cwd=project)
        artifact = (project / HTML).read_bytes()
        for content in (b"<!doctype html>", b"<svg", b"Packing slips on demand", b"Request packing slip"):
            self.assertIn(content.lower(), artifact.lower())
        result = self.run_command([*cli, *export_args], cwd=project)
        export = json.loads(result.stdout)
        self.assertIs(export["ok"], True)
        self.assertEqual(export["command"], "export-svg")
        output, = export["outputs"]
        self.assertEqual(output["theme"], "light")
        self.assertEqual(Path(output["path"]), project / SVG)
        self.assertEqual(output["sha256"], digest((project / SVG).read_bytes()))
        svg = ElementTree.parse(project / SVG)
        labels = {node.text for node in svg.iter("{http://www.w3.org/2000/svg}text")}
        spec = json.loads(source)
        for item in spec["participants"] + spec["messages"]:
            self.assertIn(item["label"], labels)
        edges = [(node.get("data-composition-edge-from"), node.get("data-composition-edge-to"))
                 for node in svg.iter() if node.get("marker-end") and node.get("data-composition-edge-from")]
        self.assertEqual(edges, [(item["from"], item["to"]) for item in spec["messages"]])
        self.assertEqual((project / SPEC).read_bytes(), source)

        doctor = self.install_core("--doctor")
        self.assertIn("PASS [addon:archify] ADDON_OK", doctor.stdout)

        guide = (ROOT / "docs/tools.md").read_text(encoding="utf-8")
        self.assertIn('archify="${XDG_DATA_HOME:-$HOME/.local/share}/agent-crew/addons/archify/bin/archify.mjs"', guide)
        self.assertIn('node "$archify" ' + " ".join(export_args), " ".join(guide.replace("\\\n", "").split()))
        self.assertEqual(list(self.tmp.iterdir()), [])

    def test_installed_launcher_exposes_unmodified_upstream_notices(self) -> None:
        self.use_node()
        self.install_addon()
        with tarfile.open(ROOT / "addons/archify" / RUNTIME) as runtime:
            for name in ("LICENSE", "LICENSE-MIT", "NOTICE", "THIRD_PARTY_NOTICES.md"):
                with self.subTest(name=name):
                    result = self.run_command(
                        ["node", str(self.addon_dir / LAUNCHER), "--reference", name], cwd=self.root,
                    )
                    self.assertEqual(result.stdout.encode(), runtime.extractfile(name).read())
        self.assertEqual(list(self.tmp.iterdir()), [])

    def test_runtime_corruption_blocks_render_and_installer_check(self) -> None:
        self.use_node()
        self.install_addon()
        runtime = self.addon_dir / RUNTIME
        with runtime.open("r+b") as archive:
            self.assertEqual(archive.read(2), b"\x1f\x8b")
            # Alter the gzip timestamp, so extraction would still succeed without the checksum check.
            archive.seek(4)
            timestamp = archive.read(1)[0]
            archive.seek(4)
            archive.write(bytes([timestamp ^ 1]))
        project = self.project("corrupt")
        render = self.run_command(
            ["node", str(self.addon_dir / LAUNCHER), "render", "sequence", str(SPEC)], cwd=project, success=False,
        )
        self.assertIn("runtime checksum mismatch", render.stderr)
        self.assertFalse((project / HTML).exists())
        self.assertEqual(list(self.tmp.iterdir()), [])
        checked = self.install_addon("--check", success=False)
        self.assertIn(f"differs from release {runtime}", checked.stdout + checked.stderr)

    def interrupt_launcher(self, *args: str) -> None:
        ready = self.root / "child ready"
        received = self.root / "child signal"
        environment = self.env | {"ARCHIFY_TEST_READY": str(ready), "ARCHIFY_TEST_SIGNAL": str(received)}
        with subprocess.Popen(
            ["node", str(self.addon_dir / LAUNCHER), *args],
            cwd=self.root, env=environment, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            start_new_session=True,
        ) as process:
            try:
                deadline = time.monotonic() + 10
                while not ready.exists() and process.poll() is None and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertTrue(ready.exists(), "Launcher child never reached its readiness marker")
                self.assertEqual(len(list(self.tmp.glob("agent-crew-archify-*"))), 1)
                process.send_signal(signal.SIGTERM)
                try:
                    stdout, stderr = process.communicate(timeout=3)
                except subprocess.TimeoutExpired:
                    self.fail("Signalling only the launcher left its child running")
                self.assertEqual(process.returncode, -signal.SIGTERM, stdout + stderr)
                self.assertEqual(received.read_text(encoding="utf-8"), "SIGTERM")
                self.assertEqual(list(self.tmp.iterdir()), [])
            finally:
                kill_group(process)
                process.communicate(timeout=5)

    def test_termination_reaches_the_packaged_cli_before_removing_the_runtime(self) -> None:
        self.use_node()
        self.install_addon()
        preload = self.root / "hold CLI.cjs"
        preload.write_text(
            """const fs = require('node:fs');
if (process.argv[1]?.startsWith(`${process.env.TMPDIR}/agent-crew-archify-`)) {
  process.once('SIGTERM', () => {
    if (fs.existsSync(process.argv[1])) fs.writeFileSync(process.env.ARCHIFY_TEST_SIGNAL, 'SIGTERM');
    process.exit(0);
  });
  setInterval(() => {}, 1000);
  fs.writeFileSync(process.env.ARCHIFY_TEST_READY, 'ready');
}
""",
            encoding="utf-8",
        )
        self.env["NODE_OPTIONS"] = f'--require="{preload}"'
        self.interrupt_launcher("doctor")

    def test_termination_reaches_tar_and_removes_an_incomplete_runtime(self) -> None:
        self.use_node()
        self.install_addon()
        executable(
            self.commands / "tar",
            """#!/bin/sh
trap 'printf SIGTERM > "$ARCHIFY_TEST_SIGNAL"; exit 0' TERM
printf partial > "$4/partial"
printf ready > "$ARCHIFY_TEST_READY"
while :; do sleep 0.1; done
""",
        )
        self.interrupt_launcher("--reference")

    def test_personal_archify_coexists_with_addon_and_isolated_rollback(self) -> None:
        personal = [root / "archify" for root in self.skill_roots.values()]
        for skill in personal:
            (skill / LAUNCHER).parent.mkdir(parents=True)
            (skill / "SKILL.md").write_text("---\nname: archify\ndescription: Personal skill\n---\n", encoding="utf-8")
            executable(skill / LAUNCHER, "console.log('Personal Archify');\n")
            (skill / "personal.md").write_text("Keep my diagram conventions.\n", encoding="utf-8")
        snapshots = {skill: path_snapshot(skill) for skill in personal}
        before_home = path_snapshot(self.home)
        before_data = path_snapshot(self.data)
        self.install_addon("--dry-run", with_core=True)
        self.assertEqual(path_snapshot(self.home), before_home)
        self.assertEqual(path_snapshot(self.data), before_data)
        self.install_addon(with_core=True)
        self.install_addon("--check", with_core=True)
        for skill, snapshot in snapshots.items():
            self.assertEqual(path_snapshot(skill), snapshot)

        # Rolling back the addon restores user data without touching Core files in HOME.
        core_snapshot = path_snapshot(self.home)
        self.install_addon("--rollback")
        self.assertEqual(path_snapshot(self.data), before_data)
        self.assertEqual(path_snapshot(self.home), core_snapshot)
        self.install_core("--check")

        self.install_core("--rollback")
        self.assertEqual(path_snapshot(self.home), before_home)

    def test_private_addon_conflicts_require_replace_and_rollback_restores_them(self) -> None:
        launcher = self.addon_dir / LAUNCHER
        guide = self.addon_dir / "references/archify.md"
        note = self.addon_dir / "personal.md"
        launcher.parent.mkdir(parents=True)
        guide.parent.mkdir(parents=True)
        executable(launcher, "console.log('Personal Archify');\n")
        guide.write_text("My diagram guide.\n", encoding="utf-8")
        note.write_text("Keep my diagram conventions.\n", encoding="utf-8")
        conflicts = [launcher, guide]

        before_data = path_snapshot(self.data)
        conflict = self.install_addon(success=False)
        for file in conflicts:
            self.assertIn(f"Unmanaged file differs at {file}", conflict.stdout + conflict.stderr)
        self.assertEqual(path_snapshot(self.data), before_data)

        self.install_addon("--replace")
        known_time = 1_650_000_000_000_000_000
        managed = conflicts + [self.addon_dir / RUNTIME]
        self.assertEqual(note.read_text(encoding="utf-8"), "Keep my diagram conventions.\n")
        self.assertNotIn(b"Personal Archify", launcher.read_bytes())
        for path in managed:
            os.utime(path, ns=(known_time, known_time))
        self.install_addon()
        for path in managed:
            self.assertEqual(path.stat().st_mtime_ns, known_time, f"Rewrote unchanged file at {path}")

        self.install_addon("--rollback")
        self.assertEqual(path_snapshot(self.data), before_data)
