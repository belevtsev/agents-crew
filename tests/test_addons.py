"""Tests for addon manifest discovery, validation, and deterministic archive builds."""

from __future__ import annotations

import hashlib
import sys
import tarfile
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import addons


def write_sample_addon(base: Path, addon_id: str = "sample", *, extra_toml: str = "", skill: bool = False) -> Path:
    root = base / addon_id
    (root / "bin").mkdir(parents=True)
    (root / "references").mkdir(parents=True)
    (root / "bin" / "tool.sh").write_text("#!/bin/sh\necho ok\n", encoding="utf-8")
    (root / "references" / "guide.md").write_text("# Guide\n", encoding="utf-8")
    skill_line = ""
    if skill:
        skill_dir = root / "skills" / f"agent-crew-{addon_id}"
        skill_dir.mkdir(parents=True)
        (skill_dir / "SKILL.md").write_text(
            f"---\nname: agent-crew-{addon_id}\ndescription: Sample skill.\n---\n\nUse sample.\n",
            encoding="utf-8",
        )
        skill_line = f'skill_dir = "skills/agent-crew-{addon_id}"\n'
    (root / "addon.toml").write_text(
        f'api_version = 1\n'
        f'id = "{addon_id}"\n'
        f'name = "Sample Addon"\n'
        f'description = "Sample optional addon for unit testing."\n'
        f'clients = ["codex", "claude"]\n'
        f'platforms = ["linux", "darwin"]\n\n'
        f'[capabilities]\n'
        f'opt_in_required = true\n'
        f'mcp_server = false\n'
        f'hooks = ["review.completed", "repair.succeeded"]\n\n'
        f'[install]\n'
        f'kind = "archive"\n'
        f'shared_dir = "addons/{addon_id}"\n'
        f'{skill_line}'
        f'{extra_toml}\n'
        f'[doctor]\n'
        f'command = "bin/tool.sh"\n',
        encoding="utf-8",
    )
    return root


class AddonManifestAndBuildTests(unittest.TestCase):
    def test_valid_addon_loads_and_builds_deterministically(self):
        with TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            addons_dir = tmp_path / "addons"
            write_sample_addon(addons_dir, "sample", skill=True)
            spec = addons.load_addon("sample", addons_dir=addons_dir, repo_root=ROOT)
            self.assertEqual(spec.id, "sample")
            self.assertEqual(spec.api_version, 1)
            self.assertEqual(spec.clients, ("codex", "claude"))
            self.assertEqual(spec.hooks, ("review.completed", "repair.succeeded"))
            self.assertEqual(spec.skill_dir, "skills/agent-crew-sample")
            self.assertTrue(spec.opt_in_required)

            out1 = tmp_path / "dist1"
            out2 = tmp_path / "dist2"
            path1, sha1 = addons.build_addon("sample", "v1.2.3", out1, addons_dir=addons_dir, repo_root=ROOT)
            path2, sha2 = addons.build_addon("sample", "v1.2.3", out2, addons_dir=addons_dir, repo_root=ROOT)
            self.assertEqual(path1.name, "agent-crew-addon-sample.tar.gz")
            self.assertEqual(sha1, sha2)
            self.assertEqual(path1.read_bytes(), path2.read_bytes())

            with tarfile.open(path1, "r:gz") as tar:
                members = {m.name: m for m in tar.getmembers()}
                self.assertIn("addon.toml", members)
                self.assertIn("LICENSE", members)
                self.assertIn("manifest.tsv", members)
                self.assertIn("bin/tool.sh", members)
                self.assertIn("skills/agent-crew-sample/SKILL.md", members)
                self.assertEqual(members["bin/tool.sh"].mode, 0o755)
                self.assertEqual(members["addon.toml"].mode, 0o644)

                manifest = tar.extractfile("manifest.tsv").read().decode("utf-8").splitlines()
                for line in manifest:
                    expected_sha, name = line.split("\t")
                    actual_sha = hashlib.sha256(tar.extractfile(name).read()).hexdigest()
                    self.assertEqual(actual_sha, expected_sha, name)

    def test_invalid_manifests_are_rejected(self):
        with TemporaryDirectory() as tmp:
            addons_dir = Path(tmp) / "addons"

            # Unknown lifecycle hook
            bad_hook = addons_dir / "bad-hook"
            bad_hook.mkdir(parents=True)
            (bad_hook / "addon.toml").write_text(
                'api_version = 1\nid = "bad-hook"\nname = "Bad"\ndescription = "Bad hook."\n'
                'clients = ["claude"]\nplatforms = ["linux"]\n'
                '[capabilities]\nopt_in_required = false\nmcp_server = false\nhooks = ["unknown.event"]\n'
                '[install]\nkind = "archive"\nshared_dir = "addons/bad-hook"\n',
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "capabilities.hooks"):
                addons.load_addon("bad-hook", addons_dir=addons_dir, repo_root=ROOT)

            # Wrong API version
            bad_ver = addons_dir / "bad-ver"
            bad_ver.mkdir(parents=True)
            (bad_ver / "addon.toml").write_text(
                'api_version = 2\nid = "bad-ver"\nname = "Bad"\ndescription = "Bad version."\n'
                'clients = ["claude"]\nplatforms = ["linux"]\n'
                '[capabilities]\nopt_in_required = false\nmcp_server = false\nhooks = []\n'
                '[install]\nkind = "archive"\nshared_dir = "addons/bad-ver"\n',
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "api_version"):
                addons.load_addon("bad-ver", addons_dir=addons_dir, repo_root=ROOT)

            # Mismatched shared_dir
            bad_dir = addons_dir / "bad-dir"
            bad_dir.mkdir(parents=True)
            (bad_dir / "addon.toml").write_text(
                'api_version = 1\nid = "bad-dir"\nname = "Bad"\ndescription = "Bad dir."\n'
                'clients = ["claude"]\nplatforms = ["linux"]\n'
                '[capabilities]\nopt_in_required = false\nmcp_server = false\nhooks = []\n'
                '[install]\nkind = "archive"\nshared_dir = "addons/other"\n',
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "shared_dir"):
                addons.load_addon("bad-dir", addons_dir=addons_dir, repo_root=ROOT)

            # Symlink inside addon payload rejected
            sym_addon = write_sample_addon(addons_dir, "sym-addon")
            (sym_addon / "references" / "link.md").symlink_to("/etc/hosts")
            with self.assertRaisesRegex(ValueError, "symlink"):
                addons.addon_payload("sym-addon", addons_dir=addons_dir, repo_root=ROOT)

    def test_repo_addons_discover_cleanly(self):
        specs = addons.discover_addons()
        self.assertIn("archify", specs)
        self.assertIn("pixel-office", specs)
        self.assertIn("learning", specs)
        archify = specs["archify"]
        self.assertEqual(archify.install_kind, "archive")
        self.assertFalse(archify.opt_in_required)
        self.assertFalse(archify.mcp_server)

        pixel = specs["pixel-office"]
        self.assertEqual(pixel.install_kind, "plugin-bundle")
        self.assertEqual(pixel.source_dir, "visualizer")
        self.assertEqual(pixel.platforms, ("darwin-arm64",))
        self.assertEqual(pixel.clients, ("codex", "claude"))
        self.assertTrue(pixel.opt_in_required)
        self.assertTrue(pixel.mcp_server)
        self.assertEqual(pixel.hooks, ("workflow.enrolled", "plan.published"))

        learning = specs["learning"]
        self.assertEqual(learning.install_kind, "archive")
        self.assertTrue(learning.opt_in_required)
        self.assertFalse(learning.mcp_server)
        self.assertEqual(learning.skill_dir, "skills/agent-crew-learning")
        self.assertEqual(learning.hooks, ("review.completed", "repair.succeeded"))
        for addon_id, spec in specs.items():
            self.assertEqual(addon_id, spec.id)
            self.assertEqual(spec.api_version, 1)


if __name__ == "__main__":
    unittest.main()
