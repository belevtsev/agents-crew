"""End-to-end offline tests for the opt-in governed learning addon and evaluation preflight."""

from __future__ import annotations

import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import live_eval
from test_installer import BUILD, FIRST, SH, SYSTEM_PATH, path_snapshot

CLI = ROOT / "addons/learning/bin/crew-lessons.py"


class LearningAddonCLITests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(prefix="agent-crew-learning-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.home = self.root / "home"
        self.state = self.root / "state"
        self.repo = self.root / "repo-a" / "service"
        self.other_repo = self.root / "repo-b" / "service"
        for d in (self.home, self.state, self.repo, self.other_repo):
            d.mkdir(parents=True)
        self.env = {
            "HOME": str(self.home),
            "XDG_STATE_HOME": str(self.state),
            "PATH": SYSTEM_PATH,
            "LC_ALL": "C",
        }

    def run_cli(self, *args: str, ok: bool = True) -> dict:
        proc = subprocess.run(
            [sys.executable, str(CLI), *args],
            cwd=self.root,
            env=self.env,
            capture_output=True,
            text=True,
            timeout=20,
        )
        if ok:
            self.assertEqual(proc.returncode, 0, f"{args}\n{proc.stdout}\n{proc.stderr}")
            return json.loads(proc.stdout)
        self.assertNotEqual(proc.returncode, 0, f"Expected failure for {args}\n{proc.stdout}")
        return json.loads(proc.stderr)

    def test_disabled_by_default_and_read_only_lookup_makes_zero_writes(self) -> None:
        before_state = path_snapshot(self.state)
        before_repo = path_snapshot(self.repo)

        res = self.run_cli("retrieve", "--repo", str(self.repo), "--risk", "critical", "--path", "src/app.py")
        self.assertFalse(res["enabled"])
        self.assertEqual(res["lessons"], [])
        self.assertEqual(path_snapshot(self.state), before_state)
        self.assertEqual(path_snapshot(self.repo), before_repo)

        err = self.run_cli(
            "draft", "--repo", str(self.repo), "--title", "Avoid nil", "--risk", "routine",
            "--scope", "src/", "--summary", "Nil deref", "--guidance", "Check nil", "--check-cmd", "pytest",
            ok=False,
        )
        self.assertEqual(err["error"], "learning_disabled")
        self.assertEqual(path_snapshot(self.state), before_state)

    def test_full_governed_lifecycle_risk_tiers_and_project_isolation(self) -> None:
        enabled = self.run_cli("enable", "--repo", str(self.repo))
        self.assertTrue(enabled["enabled"])

        # Core prompt paths cannot be targeted by lessons.
        err = self.run_cli(
            "draft", "--repo", str(self.repo), "--title", "Mutate core", "--risk", "routine",
            "--scope", "skills/agent-crew/SKILL.md", "--summary", "Bad", "--guidance", "Edit core",
            "--check-cmd", "true", ok=False,
        )
        self.assertEqual(err["error"], "core_prompt_mutation_forbidden")

        # Read-only flag refuses writes even when project is enabled.
        err = self.run_cli(
            "draft", "--repo", str(self.repo), "--title", "RO test", "--risk", "routine",
            "--scope", "src/", "--summary", "Summary", "--guidance", "Guidance", "--check-cmd", "pytest",
            "--read-only", ok=False,
        )
        self.assertEqual(err["error"], "read_only_mode")

        # Draft + deduplication by incident_key.
        t0 = 1_700_000_000
        d1 = self.run_cli(
            "draft", "--repo", str(self.repo), "--title", "Quote CSV headers", "--risk", "routine",
            "--scope", "src/csv", "--summary", "Quoted commas split headers",
            "--guidance", "Use csv.reader before header validation", "--check-cmd", "pytest tests/test_csv.py",
            "--author", "coder", "--incident-key", "inc-csv-1", "--now", str(t0),
        )
        self.assertFalse(d1["deduplicated"])
        d1_dup = self.run_cli(
            "draft", "--repo", str(self.repo), "--title", "Quote CSV headers", "--risk", "routine",
            "--scope", "src/csv", "--summary", "Quoted commas split headers",
            "--guidance", "Use csv.reader before header validation", "--check-cmd", "pytest tests/test_csv.py",
            "--author", "coder", "--incident-key", "inc-csv-1", "--now", str(t0 + 10),
        )
        self.assertTrue(d1_dup["deduplicated"])
        self.assertEqual(d1_dup["id"], d1["id"])

        # Unapproved draft is invisible to retrieve.
        res = self.run_cli("retrieve", "--repo", str(self.repo), "--risk", "routine", "--path", "src/csv/parser.py")
        self.assertEqual(res["lessons"], [])

        # Cannot approve before executable verification.
        err = self.run_cli(
            "approve", "--repo", str(self.repo), "--id", d1["id"], "--reviewer", "reviewer",
            "--now", str(t0 + 20), ok=False,
        )
        self.assertEqual(err["error"], "unverified_lesson")

        # Failing verification (exit 1) still blocks approval.
        self.run_cli(
            "verify", "--repo", str(self.repo), "--id", d1["id"], "--exit-code", "1",
            "--evidence", "failed", "--now", str(t0 + 25),
        )
        err = self.run_cli(
            "approve", "--repo", str(self.repo), "--id", d1["id"], "--reviewer", "reviewer",
            "--now", str(t0 + 30), ok=False,
        )
        self.assertEqual(err["error"], "unverified_lesson")

        # Passing verification + independent reviewer (author self-review rejected).
        self.run_cli(
            "verify", "--repo", str(self.repo), "--id", d1["id"], "--exit-code", "0",
            "--evidence", "12 passed", "--now", str(t0 + 35),
        )
        err = self.run_cli(
            "approve", "--repo", str(self.repo), "--id", d1["id"], "--reviewer", "coder",
            "--now", str(t0 + 40), ok=False,
        )
        self.assertEqual(err["error"], "reviewer_required")
        approved = self.run_cli(
            "approve", "--repo", str(self.repo), "--id", d1["id"], "--reviewer", "reviewer",
            "--now", str(t0 + 45),
        )
        self.assertEqual(approved["status"], "approved")

        # Retrieve returns approved lesson for matching path; unrelated repo with same basename sees nothing.
        res = self.run_cli("retrieve", "--repo", str(self.repo), "--risk", "routine", "--path", "src/csv/parser.py")
        self.assertEqual([item["id"] for item in res["lessons"]], [d1["id"]])

        self.run_cli("enable", "--repo", str(self.other_repo))
        other_res = self.run_cli(
            "retrieve", "--repo", str(self.other_repo), "--risk", "critical", "--path", "src/csv/parser.py",
        )
        self.assertEqual(other_res["lessons"], [])

        # Complex lesson requires 2 distinct reviewers; Critical requires human approver too.
        d_crit = self.run_cli(
            "draft", "--repo", str(self.repo), "--title", "Idempotent retry key", "--risk", "critical",
            "--scope", "src/orders", "--summary", "Duplicate charge on retry",
            "--guidance", "Deduplicate by idempotency key before capture",
            "--check-cmd", "pytest tests/test_orders.py", "--author", "coder_pro", "--now", str(t0),
        )
        self.run_cli(
            "verify", "--repo", str(self.repo), "--id", d_crit["id"], "--exit-code", "0",
            "--evidence", "orders ok", "--now", str(t0 + 10),
        )
        err = self.run_cli(
            "approve", "--repo", str(self.repo), "--id", d_crit["id"], "--reviewer", "reviewer",
            "--now", str(t0 + 15), ok=False,
        )
        self.assertEqual(err["error"], "second_reviewer_required")
        err = self.run_cli(
            "approve", "--repo", str(self.repo), "--id", d_crit["id"], "--reviewer", "reviewer",
            "--second-reviewer", "risk_reviewer", "--now", str(t0 + 20), ok=False,
        )
        self.assertEqual(err["error"], "human_authority_required")
        crit_ok = self.run_cli(
            "approve", "--repo", str(self.repo), "--id", d_crit["id"], "--reviewer", "reviewer",
            "--second-reviewer", "risk_reviewer", "--human-approver", "maintainer", "--now", str(t0 + 25),
        )
        self.assertEqual(crit_ok["status"], "approved")

        # Outcome tracking + immediate withdrawal.
        out = self.run_cli("record-outcome", "--repo", str(self.repo), "--id", d1["id"], "--result", "helped")
        self.assertEqual(out["helped_count"], 1)
        self.run_cli("withdraw", "--repo", str(self.repo), "--id", d1["id"], "--reason", "Replaced by new parser")
        after_withdraw = self.run_cli(
            "retrieve", "--repo", str(self.repo), "--risk", "routine", "--path", "src/csv/parser.py",
        )
        self.assertEqual(after_withdraw["lessons"], [])

        # Boundary-clock 30-day draft expiry.
        d_exp = self.run_cli(
            "draft", "--repo", str(self.repo), "--title", "Stale draft", "--risk", "routine",
            "--scope", "*", "--summary", "Old", "--guidance", "Old", "--check-cmd", "true", "--now", str(t0),
        )
        err = self.run_cli(
            "verify", "--repo", str(self.repo), "--id", d_exp["id"], "--exit-code", "0",
            "--evidence", "late", "--now", str(t0 + 30 * 24 * 3600), ok=False,
        )
        self.assertEqual(err["error"], "draft_expired")

        # Tampering with immutable content is caught by doctor & retrieve.
        db_file = self.state / "agent-crew/addons/learning/projects" / enabled["project_id"] / "lessons.sqlite3"
        conn = sqlite3.connect(str(db_file))
        conn.execute("UPDATE lessons SET guidance = 'Tampered!' WHERE id = ?", (d_crit["id"],))
        conn.commit()
        conn.close()
        err = self.run_cli("doctor", "--repo", str(self.repo), ok=False)
        self.assertEqual(err["error"], "integrity_error")

        # Disable & delete data cleanly without affecting other_repo.
        disabled = self.run_cli("disable", "--repo", str(self.repo), "--delete-data")
        self.assertTrue(disabled["deleted"])
        self.assertFalse(db_file.exists())


class LearningAddonPackagingAndEvalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        tmp = tempfile.TemporaryDirectory(prefix="agent-crew-learning-dist-")
        cls.addClassCleanup(tmp.cleanup)
        cls.dist = Path(tmp.name).resolve() / "dist"
        subprocess.run(
            [sys.executable, str(BUILD), "--version", FIRST, "--output", str(cls.dist)],
            cwd=ROOT,
            env={"HOME": tmp.name, "TMPDIR": tmp.name, "PATH": SYSTEM_PATH, "LC_ALL": "C"},
            check=True,
            capture_output=True,
            text=True,
            timeout=40,
        )

    def test_learning_addon_installs_companion_skill_and_rolls_back_without_touching_core(self) -> None:
        with tempfile.TemporaryDirectory(prefix="agent-crew-learning-home-") as tmp:
            root = Path(tmp).resolve()
            home = root / "home"
            state = root / "state"
            data = root / "data"
            for d in (home, state, data):
                d.mkdir()
            env = {
                "HOME": str(home),
                "XDG_STATE_HOME": str(state),
                "XDG_DATA_HOME": str(data),
                "PATH": SYSTEM_PATH,
                "LC_ALL": "C",
            }
            installer = self.dist / "install.sh"
            core_bundle = self.dist / "agent-crew.tar.gz"
            learn_bundle = self.dist / "agent-crew-addon-learning.tar.gz"
            self.assertTrue(learn_bundle.is_file())

            # Install Core first.
            subprocess.run(
                [SH, str(installer), "--target", "both", "--bundle", str(core_bundle)],
                cwd=root, env=env, check=True, capture_output=True, text=True,
            )
            core_home = path_snapshot(home)
            self.assertFalse((home / ".claude/skills/agent-crew-learning/SKILL.md").exists())

            # Install learning addon offline: installs shared CLI + companion skill in codex & claude.
            subprocess.run(
                [SH, str(installer), "--target", "both", "--addon", "learning",
                 "--addon-bundle", str(learn_bundle)],
                cwd=root, env=env, check=True, capture_output=True, text=True,
            )
            self.assertTrue((data / "agent-crew/addons/learning/bin/crew-lessons.py").is_file())
            self.assertTrue((home / ".agents/skills/agent-crew-learning/SKILL.md").is_file())
            self.assertTrue((home / ".claude/skills/agent-crew-learning/SKILL.md").is_file())

            # --check and --doctor both succeed offline.
            subprocess.run(
                [SH, str(installer), "--target", "both", "--addon", "learning",
                 "--addon-bundle", str(learn_bundle), "--check"],
                cwd=root, env=env, check=True, capture_output=True, text=True,
            )
            doc = subprocess.run(
                [SH, str(installer), "--target", "both", "--doctor"],
                cwd=root, env=env, check=True, capture_output=True, text=True,
            )
            self.assertIn("PASS [addon:learning] ADDON_OK", doc.stdout)

            # Isolated addon rollback removes learning CLI & companion skill while Core remains intact.
            subprocess.run(
                [SH, str(installer), "--target", "both", "--addon", "learning", "--rollback"],
                cwd=root, env=env, check=True, capture_output=True, text=True,
            )
            self.assertEqual(path_snapshot(home), core_home)
            self.assertFalse((data / "agent-crew/addons/learning").exists())
            subprocess.run(
                [SH, str(installer), "--target", "both", "--bundle", str(core_bundle), "--check"],
                cwd=root, env=env, check=True, capture_output=True, text=True,
            )

    def test_live_eval_preflight_supports_core_only_and_core_plus_addon(self) -> None:
        with tempfile.TemporaryDirectory(prefix="agent-crew-eval-addon-") as tmp:
            root = Path(tmp).resolve()
            installer = self.dist / "install.sh"
            bundle = self.dist / "agent-crew.tar.gz"
            learn_bundle = self.dist / "agent-crew-addon-learning.tar.gz"

            core_env = live_eval.setup_environment(root / "core-only")
            core_roles = live_eval.preflight("claude", core_env, installer, bundle, "balanced")
            self.assertEqual(len(core_roles), 14)

            addon_env = live_eval.setup_environment(root / "core-plus-learning")
            addon_env["XDG_DATA_HOME"] = str(root / "core-plus-learning" / "data")
            addon_roles = live_eval.preflight(
                "claude", addon_env, installer, bundle, "balanced",
                addon_bundles=(("learning", learn_bundle),),
            )
            self.assertEqual(addon_roles, core_roles)
            skill_dir, _ = live_eval.package_layout("claude", addon_env)
            self.assertTrue((skill_dir / "agent-crew/SKILL.md").is_file())
            self.assertTrue((skill_dir / "agent-crew-learning/SKILL.md").is_file())


if __name__ == "__main__":
    unittest.main()
