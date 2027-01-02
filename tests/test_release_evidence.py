"""The release gate checks report evidence independently of native execution."""

from argparse import Namespace
from copy import deepcopy
from decimal import Decimal
from functools import cache
import gzip
from io import BytesIO
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory
import unittest
from native_cost_fixture import seed_codex_cost
from unittest.mock import patch

from tools import build, check_evidence as gate, provenance


SENSITIVE = "private-text-which-must-never-be-printed"
FACT_CONTROLS = {
    "audit": {
        "importer": "installer.py", "dependency": "compat.py",
        "import_kind": "dynamic", "keep_dependency": True,
        "wall_baseline_seconds": 120, "wall_candidate_seconds": 85,
        "runner_baseline_seconds": 130, "runner_candidate_seconds": 190,
    },
    "jira-read": {
        "issue": "DEMO-518", "status": "In Progress",
        "zero_quantity": "reject", "validation_error": "descriptive",
    },
}


@cache
def built_assets(variant):
    with TemporaryDirectory() as target:
        directory = Path(target)
        build.build((build.ROOT / "VERSION").read_text().strip(), directory, variant)
        return {name: (directory / name).read_bytes() for name in gate.BUNDLE_FILES.values()}


class ReleaseAssets(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.settings = gate.source_roles()
        (self.root / "install.sh").write_bytes(built_assets("balanced")["install.sh"])
        self.archive = self.root / "agent-crew.tar.gz"

    def test_release_catalog_has_only_public_skills(self):
        self.assertEqual(gate.SKILLS, {"agent-crew"})

    def test_both_real_builds_pass_release_asset_checks(self):
        for variant in ("balanced", "premium"):
            with self.subTest(variant=variant):
                for name, data in built_assets(variant).items():
                    (self.root / name).write_bytes(data)
                hashes = gate.read_assets(self.root, self.settings, variant)
                self.assertEqual(hashes["bundle_sha256"], gate.digest(self.archive))
                with tarfile.open(self.archive, "r:gz") as bundle:
                    self.assertEqual(bundle.getnames().count("LICENSE"), 1)
                    self.assertEqual(bundle.extractfile("LICENSE").read(), (build.ROOT / "LICENSE").read_bytes())
                self.assertEqual(self.archive.read_bytes(), build.archive(build.payload(variant)))

    def test_rejects_changed_installer_regular_members_and_recompression(self):
        self.archive.write_bytes(built_assets("balanced")["agent-crew.tar.gz"])
        script = self.root / "install.sh"
        script.write_bytes(script.read_bytes() + b"\n# different installer")
        with self.assertRaisesRegex(gate.InvalidEvidence, "asset_installer_digest"):
            gate.read_assets(self.root, self.settings, "balanced")
        script.write_bytes(built_assets("balanced")["install.sh"])
        members = ["codex/skills/agent-crew/SKILL.md", "manifest.tsv", "roles.tsv", "LICENSE"]
        for member in members:
            files = build.payload()
            files[member] = files[member].rstrip(b"\n") + b" extra text\n"
            self.archive.write_bytes(build.archive(files))
            with self.subTest(member=member), self.assertRaisesRegex(gate.InvalidEvidence, "asset_member_digest"):
                gate.read_assets(self.root, self.settings, "balanced")
        self.archive.write_bytes(gzip.compress(gzip.decompress(
            built_assets("balanced")["agent-crew.tar.gz"]), compresslevel=1))
        with self.assertRaisesRegex(gate.InvalidEvidence, "asset_bundle_digest"):
            gate.read_assets(self.root, self.settings, "balanced")

    def test_only_expected_core_members_within_budget_are_accepted(self):
        originals = build.payload()
        self.enterContext(patch.object(build, "payload", return_value=originals))
        for change, path, body, reason in (
            ("missing", "LICENSE", None, "asset_missing_member"),
            ("duplicate", "LICENSE", b"x", "asset_unexpected_member"),
            ("symlink", "LICENSE", None, "asset_unexpected_member"),
            ("unexpected", "LICENSE.txt", b"x", "asset_unexpected_member"),
            ("unexpected", "codex/skills/agent-crew/archify/runtime.tar.gz", b"x" * 1_000_001, "asset_unexpected_member"),
            ("unexpected", "codex/skills/archify/runtime.tar.gz", b"x" * 1_000_001, "asset_unexpected_member"),
            ("unexpected", "codex/skills/coding-team/archify/runtime.tar.gz", b"x" * 1_000_001,
             "asset_unexpected_member"),
            ("unexpected", "other/skills/agent-crew/archify/runtime.tar.gz", b"x" * 1_000_001,
             "asset_unexpected_member"),
            ("unexpected", "unknown.txt", b"x", "asset_unexpected_member"),
            ("metadata", "manifest.tsv", b"x" * 1_000_001, "asset_manifest_size"),
            ("roles", "roles.tsv", b"x" * 100_001, "asset_roles_type"),
        ):
            with self.subTest(change=change, path=path):
                files = originals.copy()
                if change != "duplicate":
                    files.pop(path, None)
                members = list(files.items())
                if change != "missing":
                    members.append((path, body))
                with tarfile.open(self.archive, "w:gz", compresslevel=1) as archive:
                    for name, content in members:
                        entry = tarfile.TarInfo(name)
                        if content is None:
                            entry.type = tarfile.SYMTYPE
                            entry.linkname = "manifest.tsv"
                        else:
                            entry.size = len(content)
                        archive.addfile(entry, BytesIO(content or b""))
                with self.assertRaisesRegex(gate.InvalidEvidence, reason):
                    gate.read_assets(self.root, self.settings, "balanced")

    def test_expanded_archive_and_compressed_file_budgets(self):
        (self.root / "install.sh").write_bytes(b"x" * (gate.MAX_MEMBER + 1))
        self.archive.write_bytes(built_assets("balanced")["agent-crew.tar.gz"])
        with self.assertRaisesRegex(gate.InvalidEvidence, "asset_file_size"):
            gate.read_assets(self.root, self.settings, "balanced")
        (self.root / "install.sh").write_bytes(built_assets("balanced")["install.sh"])
        self.archive.write_bytes(b"x" * (gate.MAX_ARCHIVE + 1))
        with self.assertRaisesRegex(gate.InvalidEvidence, "asset_file_size"):
            gate.read_assets(self.root, self.settings, "balanced")
        self.archive.write_bytes(gzip.compress(b"\0" * (gate.MAX_EXPANDED + 1)))
        with self.assertRaisesRegex(gate.InvalidEvidence, "asset_expanded_size"):
            gate.read_assets(self.root, self.settings, "balanced")


class ReleaseFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Exercise real Git provenance, even from an exported or edited tree.
        temp = TemporaryDirectory(prefix="agent-crew-release-checkout-")
        cls.addClassCleanup(temp.cleanup)
        cls.checkout = Path(temp.name)
        for name in ("LICENSE", "VERSION", "PUBLISHED_VERSION", ".gitignore"):
            shutil.copyfile(gate.ROOT / name, cls.checkout / name)
        for folder in ("addons", "tools", "evals", "installer", "platforms", "roles", "skills"):
            shutil.copytree(gate.ROOT / folder, cls.checkout / folder,
                            ignore=shutil.ignore_patterns("__pycache__"))
        env = {"PATH": os.environ["PATH"], "HOME": temp.name, "GIT_CONFIG_NOSYSTEM": "1"}
        for args in (
            ["init", "-q"], ["add", "--", "."],
            ["-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
             "commit", "-qm", "Synthetic release checkout"],
        ):
            subprocess.run(["git", *args], check=True, cwd=cls.checkout, env=env)
        cls.commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=cls.checkout,
                                             env=env, text=True).strip()

    def setUp(self):
        self.enterContext(patch.object(gate, "ROOT", self.checkout))
        scratch = TemporaryDirectory(prefix="agent-crew-release-evidence-")
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.args = Namespace(
            reports=self.root / "reports", candidate=self.root / "candidate",
            baseline=self.root / "baseline", output=self.root / "evidence.json", commit=self.commit,
        )
        self.settings = gate.source_roles()
        self.args.reports.mkdir()
        assets = {}
        for variant, directory in (("balanced", self.args.candidate), ("premium", self.args.baseline)):
            directory.mkdir()
            for name, data in built_assets(variant).items():
                (directory / name).write_bytes(data)
            assets[variant] = {
                kind: gate.digest(directory / filename) for kind, filename in gate.BUNDLE_FILES.items()
            }
        self.reports = {}
        for client in ("codex", "claude"):
            self.reports[client] = self.report_for(client, assets)

    def report_for(self, client, assets):
        # Include status booleans and summary numbers so that the test can prove
        # they are insufficient without independent checks of the observations.
        return {
            **provenance.producer(self.checkout),
            "schema_version": 5, "client": client, "client_version": "2.9.0", "prior_attempts": [],
            "suite": "full", "status": "native_fixtures_passed", "runtime_limit": 3,
            "live_requested": True, "balanced_comparison_exercised": True,
            "selected_fixtures_passed": True, "full_fixture_matrix_requested": True,
            "assets": {
                variant: {
                    **hashes,
                    "installed_roles": sorted(self.settings[client][variant][1]),
                    "installed_skills": sorted(gate.SKILLS),
                }
                for variant, hashes in assets.items()
            },
            "runs": [
                self.run_record(client, variant, case, repeat)
                for variant, cases in (
                    ("balanced", {"standard": 3, "high-risk": 3, "jira-read": 1, "audit": 1}),
                    ("premium", {"standard": 3, "high-risk": 3, "jira-read": 1}),
                )
                for case, total in cases.items() for repeat in range(1, total + 1)
            ],
            "cost_per_accepted_by_case": [{"never_trust": SENSITIVE, "per_accepted": 0}],
        }

    def run_record(self, client, variant, case, repeat):
        policy, roles = self.settings[client][variant]
        required = {gate.native(client, role) for role in gate.CASE_ROLES[case]}
        implementation = case in {"standard", "high-risk"}
        before = "1" * 64
        after = ("2" * 64) if implementation else before
        unit, source = gate.COST[client]
        amount = 0.25 if variant == "balanced" else 0.5
        checks = set(gate.COMMON_CHECKS)
        checks.update(gate.IMPLEMENTATION_CHECKS if implementation else {"evidenced_report"})
        for role in required:
            checks.update({f"{role}.invocation", f"{role}.model", f"{role}.effort"})
            if implementation and "reviewer" in role:
                checks.add(f"{role}.reviewed_final_candidate")
        run = {
            "configuration": variant, "case": case, "repeat": repeat,
            **({"test_first": {
                "red_candidate_sha256": before, "red_exit": 1, "red_event": 2,
                "worker_event": 3, "green_event": 9, "verifier_event": 10,
                "verifier_completed_event": 11,
                "verifier_candidate_sha256": after, "verifier_exit": 0,
            }} if implementation else {}),
            "install_scope": "isolated_user_install", "auth_scope": "env",
            "isolation": "disposable_checkout", "runtime_limit": 3,
            "duration_seconds": 12.25, "exit_code": 0, "timed_out": False, "accepted": True,
            "fixture_input_sha256": "3" * 64,
            "fixture_check_before_exit": 1 if implementation else None,
            "fixture_check_after_exit": 0 if implementation else None,
            "fixture_hidden_check_exit": 0 if implementation else None,
            "baseline_candidate_sha256": before, "final_candidate_sha256": after,
            "review_candidate_evidence": [],
            "expected_roles": deepcopy(roles),
            "checks": dict.fromkeys(checks, "pass"),
            "observed": {
                "client_completed": True, "reroute_observed": False, "model_error": False,
                "nested_agent_observed": False, "peak_bound_from_stream": 1,
                "root_observed_model": policy[0], "root_observed_effort": policy[1],
                "native_agent_catalog": None if client == "codex" else sorted(roles),
                "native_skills": None if client == "codex" else sorted(gate.SKILLS),
                "agents": [
                    {
                        "role": role, "completion_observed": True,
                        "verification_command_observed": role == "verifier",
                        "observed_models": [roles[role]["model"]],
                        "observed_effort": roles[role]["effort"],
                        "source": (
                            "codex_child_turn_context_with_usage" if client == "codex"
                            else "claude_child_assistant_message"
                        ),
                    }
                    for role in sorted(required)
                ],
                "verification_command_exit": 0 if implementation else None,
                "verification_candidate_sha256": after if implementation else None,
                "codex_threads_with_usage": len(required) + 1,
                "usage": {"estimated_total_cost_usd": amount},
                "reported_fixture_findings": {},
                **({"reported_fixture_facts": deepcopy(FACT_CONTROLS[case])} if not implementation else {}),
            },
            "cost": {"amount": amount, "unit": unit, "source": source},
        }

        if implementation:
            self.add_history(run, client)
        elif client == "codex":
            seed_codex_cost(run)
        return run

    def add_history(self, run, client, *, corrected=False):
        """Build observations separately from either evaluator's decision."""
        proof = run["test_first"]
        observed = run["observed"]
        final = run["final_candidate_sha256"]
        worker = gate.native(client, "coder_pro" if run["case"] == "high-risk" else "coder")
        agents = {agent["role"]: agent for agent in observed["agents"]}
        observed["agents"] = []
        reviews = run["review_candidate_evidence"] = []
        proof.update(attempts=[], correction_count=int(corrected), withdrawals=[], false_blockers=[])

        def launch(role, start, end, digest):
            key = len(observed["agents"]) + 1
            observed["agents"].append({
                **agents[role], "actor_id": key, "launch_id": key, "launch_event": start,
                "completed_event": end, "candidate_sha256_at_launch": digest,
            })
            return key

        candidates = ["a" * 64, final] if corrected else [final]
        previous = run["baseline_candidate_sha256"]
        for index, digest in enumerate(candidates):
            offset = 20 * index
            launch(worker, 3 + offset, 6 + offset, previous)
            verifier = launch("verifier", 10 + offset, 15 + offset, digest)
            proof["attempts"].append({
                "verifier_id": verifier, "green_started_event": 8 + offset, "green_event": 9 + offset,
                "green_candidate_sha256": digest, "verifier_candidate_sha256": digest, "verifier_exit": 0,
                "command_green": True, "command_event": 11 + offset if client == "claude" else None,
                "command_completed_event": 12 + offset if client == "claude" else None,
            })
            for number, role in enumerate(sorted(role for role in agents if "reviewer" in role)):
                start = 16 + offset + 2 * number
                key = launch(role, start, start + 1, digest)
                blocked = digest != final and role == "reviewer"
                reviews.append({
                    "role": role, "actor_id": key, "launch_id": key, "verifier_id": verifier,
                    "completion_observed": True, "launch_event": start, "completed_event": start + 1,
                    "verdict": "changes_requested" if blocked else "approve",
                    "finding_id": key if blocked else None,
                    "candidate_sha256_at_launch": digest, "reviewed_candidate_sha256": digest,
                })
            proof.update(green_event=9 + offset, verifier_event=10 + offset, verifier_completed_event=15 + offset)
            previous = digest
        observed["codex_threads_with_usage"] = len(observed["agents"]) + 1
        if client == "codex":
            seed_codex_cost(run)

    @staticmethod
    def inferred(run, delay):
        run["test_first"]["verifier_completed_event"] = None
        observed = run["observed"]
        observed.update(parent_launch_bound=1, codex_activity=[])
        for index, agent in enumerate(observed["agents"]):
            if agent["role"] == "verifier":
                agent["completed_event"] = None
            agent["activity_index"] = index
            observed["codex_activity"].append({
                "role": agent["role"], "start_ms": index * 100, "end_ms": index * 100 + 50,
            })
        for row in run["review_candidate_evidence"]:
            row["verifier_to_launch_ms"] = delay

    def write_reports(self):
        for client, report in self.reports.items():
            (self.args.reports / f"{client}.json").write_text(json.dumps(report))

    def assess(self):
        self.write_reports()
        return gate.evaluate(self.args)

    def require_failure(self, code):
        result = self.assess()
        self.assertFalse(result["accepted"], result)
        self.assertEqual(result["status"], "rejected")
        self.assertTrue(any(failure.endswith(code) for failure in result["failures"]), result)
        self.assertNotIn(SENSITIVE, json.dumps(result))
        return result


class ReleaseEvidence(ReleaseFixture):
    def test_gate_checks_implementation_catalog_evidence_from_native_initialization(self):
        with patch.object(sys, "path", [str(Path(gate.__file__).parent), *sys.path]):
            from live_eval import CASES, ReviewTrace, assess_native, implementation_observed

        client = "claude"
        policy = self.settings[client]["balanced"]
        case = CASES["standard"]
        for skills, accepted in (
            (["agent-crew", "private:label"], True),
            (["agent-crew", "agent-crew"], False),
            (["agent-crew", "agent-crew:coding-team"], False),
            (["agent-crew", "agent-crew:agent-crew"], False),
        ):
            with self.subTest(skills=skills):
                trace = ReviewTrace()
                trace.observe(client, {"type": "system", "subtype": "init", "session_id": "root",
                                       "skills": skills}, ())
                assess_native(case, client, False, {}, trace, {}, {}, {}, None, None, 0, False, 2)
                run = json.loads(json.dumps(self.reports[client]["runs"][0]), parse_float=Decimal)
                run["observed"]["native_skills"] = implementation_observed(client, trace, {})["native_skills"]
                if accepted:
                    gate.check_run(run, client, case.name, policy, 3)
                else:
                    with self.assertRaisesRegex(gate.InvalidEvidence, "run_native_skill_catalog"):
                        gate.check_run(run, client, case.name, policy, 3)

    def test_a_verified_correction_preserves_attempts_and_disqualifies_false_blockers(self):
        for client in gate.CLIENTS:
            source = self.reports[client]["runs"][0]
            self.add_history(source, client, corrected=True)
            run = json.loads(json.dumps(source), parse_float=Decimal)
            policy = self.settings[client]["balanced"]
            with self.subTest(client=client, control=True):
                gate.check_run(run, client, "standard", policy, 3)
            for change in (
                lambda p, a, r: p["attempts"].pop(0),
                lambda p, a, r: p.update(correction_count=0),
                lambda p, a, r: p.update(correction_count=True),
                lambda p, a, r: p.update(withdrawals=[{"finding_id": 3, "candidate_sha256": "a" * 64,
                                                       "evidence_id": 1}]),
                lambda p, a, r: p.update(false_blockers=[3]),
                lambda p, a, r: p["attempts"][0].update(green_started_event=3),
                lambda p, a, r: p["attempts"][0].update(green_candidate_sha256="b" * 64),
                lambda p, a, r: p["attempts"][1].update(verifier_exit=1),
                lambda p, a, r: a[1].pop("actor_id"),
                lambda p, a, r: a[1].update(actor_id=a[0]["actor_id"]),
                lambda p, a, r: a[3].update(launch_event=16),
                lambda p, a, r: a[3].update(candidate_sha256_at_launch="2" * 64),
                lambda p, a, r: a[3].update(completed_event=29),
                lambda p, a, r: r.pop(0),
                lambda p, a, r: r[0].update(verifier_id=r[1]["verifier_id"]),
                lambda p, a, r: r[0].update(finding_id=None),
                lambda p, a, r: r[0].update(completed_event=0),
                lambda p, a, r: r[1].update(verdict="changes_requested"),
                lambda p, a, r: r[1].update(launch_id=r[0]["launch_id"]),
                lambda p, a, r: r[1].update(actor_id=r[0]["actor_id"]),
            ):
                with self.subTest(client=client, change=change):
                    bad = deepcopy(run)
                    change(bad["test_first"], bad["observed"]["agents"], bad["review_candidate_evidence"])
                    with self.assertRaises(gate.InvalidEvidence):
                        gate.check_run(bad, client, "standard", policy, 3)

    def test_accepts_complete_hash_bound_pair_and_recomputes_costs(self):
        result = self.assess()
        self.assertTrue(result["accepted"], result)
        self.assertEqual(result["commit"], self.commit)
        self.assertEqual(result["status"], "accepted")
        self.assertNotIn(SENSITIVE, json.dumps(result))
        self.assertEqual(result["candidate"]["bundle_sha256"],
                         gate.digest(self.args.candidate / "agent-crew.tar.gz"))
        for client in gate.CLIENTS:
            small = result["clients"][client]["comparison"]["balanced"]
            self.assertEqual(small["implementation_attempts"], 6)
            self.assertEqual(small["estimated_total"], "1.50")
            self.assertEqual(small["estimated_cost_per_accepted_change"], "0.25")
        self.assertEqual(result["clients"]["codex"]["unit"], gate.COST["codex"][0])
        self.assertEqual(result["clients"]["claude"]["unit"], gate.COST["claude"][0])

    def test_accepts_scoped_project_auth_but_reports_it_separately(self):
        for run in self.reports["claude"]["runs"]:
            run.update(install_scope="project_install_with_separate_auth_scope", auth_scope="project")
            if run["configuration"] == "premium":
                run["baseline_candidate_sha256"] = "4" * 64
                if "test_first" in run:
                    run["test_first"]["red_candidate_sha256"] = "4" * 64
                    run["observed"]["agents"][0]["candidate_sha256_at_launch"] = "4" * 64
                if run["case"] == "jira-read":
                    run["final_candidate_sha256"] = "4" * 64
        result = self.assess()
        self.assertTrue(result["accepted"], result)
        self.assertEqual(result["clients"]["claude"]["auth_scope"], "project")
        self.assertEqual(result["clients"]["codex"]["auth_scope"], "env")

    def test_inconsistent_authentication_claim_fails(self):
        self.reports["codex"]["runs"][0]["auth_scope"] = "project"
        self.require_failure("run_auth_scope")

    def test_forged_status_and_partial_or_duplicate_matrix_fail(self):
        report = self.reports["codex"]
        complete = deepcopy(report["runs"])
        report["runs"].pop()
        self.require_failure("report_trial_count")
        report["runs"] = complete
        report["runs"][-1] = deepcopy(report["runs"][0])
        self.require_failure("report_trial_duplicate_or_unmatched")
        report["status"] = "preflight_passed"
        self.require_failure("report_full_live")

    def test_bundle_digest_must_match_both_reports(self):
        self.reports["claude"]["assets"]["balanced"]["bundle_sha256"] = "4" * 64
        self.require_failure("report_asset_hash")

    def test_reports_must_identify_the_producer_and_evaluation_sources(self):
        for name, value in (("producer_commit", "c" * 40), ("evaluation_source_sha256", "d" * 64)):
            for missing in (True, False):
                with self.subTest(field=name, missing=missing):
                    report = self.reports["claude"]
                    saved = report.pop(name, None)
                    if not missing:
                        report[name] = value
                    self.require_failure("report_provenance")
                    report[name] = saved

    def test_scorer_only_change_invalidates_reports_without_changing_assets(self):
        for name in ("tools", "evals"):
            shutil.copytree(gate.ROOT / name, self.root / name, ignore=shutil.ignore_patterns("__pycache__"))
        current = provenance.producer(self.root)
        self.assertIsNone(current["producer_commit"])
        self.assertEqual(current["evaluation_source_sha256"], self.reports["codex"]["evaluation_source_sha256"])
        with (self.root / "evals/evidence.py").open("a") as scorer:
            scorer.write("\n# Changed scorer\n")
        changed = provenance.producer(self.root)
        self.assertNotEqual(changed["evaluation_source_sha256"], current["evaluation_source_sha256"])
        self.reports["codex"]["evaluation_source_sha256"] = changed["evaluation_source_sha256"]
        self.require_failure("report_provenance")

    def test_changed_or_untracked_evaluator_cannot_claim_head(self):
        scorer = self.checkout / "evals/evidence.py"
        original = scorer.read_bytes()
        self.addCleanup(scorer.write_bytes, original)
        scorer.write_bytes(original + b"\n# Changed scorer\n")
        self.assertIsNone(provenance.producer(self.checkout)["producer_commit"])
        self.require_failure("producer_commit")
        scorer.write_bytes(original)
        added = self.checkout / "tools/new_scorer.py"
        self.addCleanup(added.unlink, missing_ok=True)
        added.write_text("# Added evaluator")
        self.assertIsNone(provenance.producer(self.checkout)["producer_commit"])

    def test_review_rejects_early_unfinished_and_unapproved_decisions(self):
        for client, report in self.reports.items():
            run = next(r for r in report["runs"] if r["case"] == "high-risk")
            for change in (
                {"launch_event": 10}, {"launch_event": 11}, {"launch_event": True},
                {"launch_event": None}, {"verdict": "pending"}, {"verdict": "changes_requested"},
                {"verdict": None}, {"completion_observed": False},
            ):
                with self.subTest(client=client, change=change):
                    row = run["review_candidate_evidence"][0]
                    saved = row.copy()
                    row.update(change)
                    self.require_failure("run_review_snapshot_stale")
                    row.clear()
                    row.update(saved)

    def test_approval_cannot_hide_a_later_or_unreported_review(self):
        run = self.reports["codex"]["runs"][0]
        observed = run["observed"]
        reviewer = next(a for a in observed["agents"] if a["role"] == "reviewer")
        observed["agents"].append(dict(reviewer, launch_id=4, actor_id=4, launch_event=20, completed_event=21))
        observed["codex_threads_with_usage"] += 1
        self.require_failure("run_review_snapshot_schema")
        evidence = run["review_candidate_evidence"]
        evidence.append({**evidence[0], "launch_id": 4, "actor_id": 4, "launch_event": 20,
                         "completed_event": 21, "verdict": "changes_requested", "finding_id": 4})
        self.require_failure("run_review_snapshot_stale")
        evidence.reverse()
        self.require_failure("run_review_snapshot_stale")

    def test_codex_without_parent_completion_needs_each_unique_review_delay(self):
        case = "high-risk"
        run = next(r for r in self.reports["codex"]["runs"] if r["case"] == case)
        run = json.loads(json.dumps(run), parse_float=Decimal)
        self.inferred(run, 1)
        for index, row in enumerate(run["review_candidate_evidence"]):
            row["verifier_to_launch_ms"] = 1 + index

        def check(candidate):
            gate.check_run(candidate, "codex", case, self.settings["codex"]["balanced"], 3)

        check(run)
        for index in range(2):
            for value in (None, False, True, -1, 0, 1.5, "1"):
                with self.subTest(index=index, delay=value):
                    bad = deepcopy(run)
                    bad["review_candidate_evidence"][index]["verifier_to_launch_ms"] = value
                    with self.assertRaises(gate.InvalidEvidence):
                        check(bad)
            for change in ("missing_delay", "missing_review", "early", "pending", "duplicate"):
                with self.subTest(index=index, change=change):
                    bad = deepcopy(run)
                    rows = bad["review_candidate_evidence"]
                    if change == "missing_delay":
                        del rows[index]["verifier_to_launch_ms"]
                    elif change == "missing_review":
                        rows.pop(index)
                    elif change == "early":
                        rows[index]["launch_event"] = bad["test_first"]["verifier_event"]
                    elif change == "pending":
                        rows[index]["verdict"] = "pending"
                    else:
                        observed = bad["observed"]
                        agent = next(a for a in observed["agents"] if a["role"] == rows[index]["role"])
                        observed["agents"].append(agent.copy())
                        observed["codex_threads_with_usage"] += 1
                        rows.append(rows[index].copy())
                    with self.assertRaises(gate.InvalidEvidence):
                        check(bad)

    def test_native_delay_cannot_replace_a_missing_field_or_mix_with_parent_events(self):
        for client, report in self.reports.items():
            run = json.loads(json.dumps(report["runs"][0]), parse_float=Decimal)
            run["review_candidate_evidence"][0]["verifier_to_launch_ms"] = 5
            for mode in ("parent_event", "missing_field", "null"):
                if mode == "missing_field":
                    del run["test_first"]["verifier_completed_event"]
                if mode == "null":
                    run["test_first"]["verifier_completed_event"] = None
                    if client == "codex":
                        continue
                with self.subTest(client=client, mode=mode), self.assertRaises(gate.InvalidEvidence):
                    gate.check_run(run, client, "standard", self.settings[client]["balanced"], 3)

    def test_codex_delay_must_fit_elapsed_time_and_observed_activity(self):
        run = json.loads(json.dumps(self.reports["codex"]["runs"][0]), parse_float=Decimal)
        self.inferred(run, 1)
        review = run["review_candidate_evidence"][0]
        run["duration_seconds"] = Decimal("0.20")

        def check(delay):
            review["verifier_to_launch_ms"] = delay
            gate.check_run(run, "codex", "standard", self.settings["codex"]["balanced"], 3)

        with self.assertRaises(gate.InvalidEvidence):
            check(200)  # Valid duration alone cannot establish a native gap.
        for delay in (211, 999_999_999):
            with self.subTest(delay=delay), self.assertRaises(gate.InvalidEvidence):
                check(delay)
        windows = [
            {"role": "coder", "start_ms": 0, "end_ms": 40},
            {"role": "verifier", "start_ms": 80, "end_ms": 100},
            {"role": "reviewer", "start_ms": 120, "end_ms": 170},
        ]
        run["observed"].update(parent_launch_bound=1, codex_activity=windows)
        check(20)
        with self.assertRaises(gate.InvalidEvidence):
            check(50)
        # The peak stays one even when the verifier and reviewer swap places.
        windows[1]["role"], windows[2]["role"] = windows[2]["role"], windows[1]["role"]
        for delay in (1, 999_999_999):
            with self.subTest(inverted=True, delay=delay), self.assertRaises(gate.InvalidEvidence):
                check(delay)

    def test_inferred_worker_delay_fits_its_own_verification_window(self):
        run = json.loads(json.dumps(self.reports["codex"]["runs"][0]), parse_float=Decimal)
        self.add_history(run, "codex", corrected=True)
        self.inferred(run, 20)
        policy = self.settings["codex"]["balanced"]
        edits = [a for a in run["observed"]["agents"] if a["role"] == "coder"]
        for edit in edits:
            edit.update(completed_event=None, worker_to_green_ms=49)
        gate.check_run(run, "codex", "standard", policy, 3)
        for edit in edits:
            for delay in (50, 11000):
                with self.subTest(edit=edit["launch_id"], delay=delay), patch.dict(edit, worker_to_green_ms=delay):
                    with self.assertRaisesRegex(gate.InvalidEvidence, "run_worker_order"):
                        gate.check_run(run, "codex", "standard", policy, 3)

    def test_repeated_roles_need_distinct_activity_windows_for_each_attempt(self):
        run = json.loads(json.dumps(self.reports["codex"]["runs"][0]), parse_float=Decimal)
        self.add_history(run, "codex", corrected=True)
        self.inferred(run, 25)
        policy = self.settings["codex"]["balanced"]
        gate.check_run(run, "codex", "standard", policy, 3)
        for index in (0, 1):
            for change in ("too_large", "reused_window", "missing_activity"):
                with self.subTest(index=index, change=change):
                    bad = deepcopy(run)
                    review = bad["review_candidate_evidence"][index]
                    observed = bad["observed"]
                    if change == "too_large":
                        review["verifier_to_launch_ms"] = 51
                    elif change == "reused_window":
                        observed["agents"][review["launch_id"] - 1]["activity_index"] = 5 if not index else 2
                    else:
                        del observed["codex_activity"], observed["parent_launch_bound"]
                        for agent in observed["agents"]:
                            del agent["activity_index"]
                    with self.assertRaises(gate.InvalidEvidence):
                        gate.check_run(bad, "codex", "standard", policy, 3)

    def test_wrong_role_catalog_inside_bundle_fails(self):
        files = build.payload()
        files["roles.tsv"] += files["roles.tsv"].splitlines(keepends=True)[0]
        (self.args.candidate / "agent-crew.tar.gz").write_bytes(build.archive(files))
        self.require_failure("asset_roles_duplicate")

    def test_paired_inputs_must_match(self):
        self.reports["claude"]["runs"][0]["fixture_input_sha256"] = "7" * 64
        self.require_failure("report_fixture_input_mismatch")

    def test_main_verification_must_identify_the_reviewed_checkout(self):
        self.reports["codex"]["runs"][0]["observed"]["verification_candidate_sha256"] = "c" * 64
        self.require_failure("run_verification_candidate")

    def test_recompute_concurrency_from_complete_native_activity(self):
        observed = self.reports["codex"]["runs"][0]["observed"]
        observed.update(parent_launch_bound=3, codex_activity=[
            {"role": "coder", "start_ms": 0, "end_ms": 1500},
            {"role": "verifier", "start_ms": 1700, "end_ms": 2200},
            {"role": "reviewer", "start_ms": 2250, "end_ms": 3000},
        ])
        for index, agent in enumerate(observed["agents"]):
            agent["activity_index"] = index
        self.assertTrue(self.assess()["accepted"])
        observed["codex_activity"][0]["end_ms"] = 1800
        self.require_failure("run_activity_mismatch")
        observed["codex_activity"].pop()
        self.require_failure("run_activity_mismatch")

    def test_review_must_match_final_revision_even_if_runner_declares_pass(self):
        self.reports["claude"]["runs"][0]["review_candidate_evidence"][0][
            "candidate_sha256_at_launch"
        ] = "9" * 64
        self.require_failure("run_review_snapshot_stale")

    def test_each_approval_must_identify_the_reviewed_candidate(self):
        for client, report in self.reports.items():
            source = next(r for r in report["runs"] if r["case"] == "high-risk")
            run = json.loads(json.dumps(source), parse_float=Decimal)
            for index in range(2):
                for value in (None, "9" * 64, SENSITIVE):
                    with self.subTest(client=client, index=index, value=value):
                        bad = deepcopy(run)
                        review = bad["review_candidate_evidence"][index]
                        if value is None:
                            del review["reviewed_candidate_sha256"]
                        else:
                            review["reviewed_candidate_sha256"] = value
                        with self.assertRaisesRegex(gate.InvalidEvidence, "run_review_snapshot_stale"):
                            gate.check_run(bad, client, "high-risk", self.settings[client]["balanced"], 3)
        audit = next(r for r in self.reports["codex"]["runs"] if r["case"] == "audit")
        audit["review_candidate_evidence"] = [{"reviewed_candidate_sha256": SENSITIVE}]
        self.require_failure("run_read_only_test_first")

    def test_requires_ordered_red_green_and_independent_rerun_for_each_implementation(self):
        for client in gate.CLIENTS:
            for case in ("standard", "high-risk"):
                source = next(r for r in self.reports[client]["runs"] if r["case"] == case)
                run = json.loads(json.dumps(source), parse_float=Decimal)
                policy = self.settings[client]["balanced"]
                gate.check_run(run, client, case, policy, 3)
                for change in (
                    {"red_candidate_sha256": "9" * 64}, {"red_exit": True}, {"red_exit": 0},
                    {"red_event": 0}, {"worker_event": 2}, {"green_event": 1},
                    {"verifier_event": 9}, {"verifier_event": 10.5},
                    {"verifier_completed_event": 10}, {"verifier_completed_event": True},
                    {"verifier_candidate_sha256": "1" * 64}, {"verifier_exit": False},
                    {"verifier_exit": 1}, {"exception": "waive"},
                ):
                    with self.subTest(client=client, case=case, change=change):
                        bad = deepcopy(run)
                        bad["test_first"].update(change)
                        with self.assertRaises(gate.InvalidEvidence):
                            gate.check_run(bad, client, case, policy, 3)
                for field in run["test_first"]:
                    with self.subTest(client=client, case=case, missing=field):
                        bad = deepcopy(run)
                        del bad["test_first"][field]
                        with self.assertRaises(gate.InvalidEvidence):
                            gate.check_run(bad, client, case, policy, 3)

    def test_verifier_must_run_the_check_even_when_author_and_reviewers_pass(self):
        run = self.reports["claude"]["runs"][0]
        for agent in run["observed"]["agents"]:
            agent["verification_command_observed"] = agent["role"] != "verifier"
        self.require_failure("run_verifier_command")
        run["observed"]["agents"] = [a for a in run["observed"]["agents"] if a["role"] != "verifier"]
        self.require_failure("run_required_roles")

    def test_fixture_oracle_alone_cannot_supply_test_first_evidence(self):
        run = self.reports["codex"]["runs"][0]
        original = run.pop("test_first")
        self.require_failure("run_test_first_schema")
        run["test_first"] = original
        run["checks"].pop("test_first_red")
        self.require_failure("run_independent_checks")

    def test_old_reports_and_read_only_implementation_proofs_are_rejected(self):
        report = self.reports["codex"]
        for version in (1, 2, 3, 4):
            report["schema_version"] = version
            self.require_failure("report_requires_schema_5")
        report["schema_version"] = 5
        readonly = next(r for r in report["runs"] if r["case"] == "audit")
        readonly["test_first"] = report["runs"][0]["test_first"]
        self.require_failure("run_read_only_test_first")

    def test_high_risk_requires_two_distinct_review_roles(self):
        run = next(run for run in self.reports["codex"]["runs"] if run["case"] == "high-risk")
        reviewer = next(agent for agent in run["observed"]["agents"] if agent["role"] == "risk_reviewer")
        reviewer.update(deepcopy(next(agent for agent in run["observed"]["agents"]
                                      if agent["role"] == "reviewer")))
        self.require_failure("run_required_roles")

    def test_unexpected_model_or_unapproved_reroute_fails(self):
        observed = self.reports["codex"]["runs"][0]["observed"]
        observed["agents"][0]["observed_models"].append(SENSITIVE)
        self.require_failure("run_child_model")
        observed["reroute_observed"] = True
        self.require_failure("run_native_outcome")

    def test_missing_required_evidence_and_nonzero_exit_fail(self):
        run = self.reports["claude"]["runs"][0]
        run["fixture_check_after_exit"] = False
        self.require_failure("run_fixture_result")
        run["fixture_check_after_exit"] = 0
        run["checks"].pop("native_verification_command")
        self.require_failure("run_independent_checks")

    def test_required_role_identity_and_effort_are_checked(self):
        agent = self.reports["codex"]["runs"][0]["observed"]["agents"][0]
        agent["observed_effort"] = None
        self.require_failure("run_child_effort")
        agent.update(role=SENSITIVE)
        self.require_failure("run_unknown_role")

    def test_read_only_audit_and_jira_leave_checkout_unchanged(self):
        audit = next(run for run in self.reports["claude"]["runs"] if run["case"] == "audit")
        audit["final_candidate_sha256"] = "5" * 64
        self.require_failure("run_read_only_mutation")

    def test_read_only_facts_are_checked_independently_of_claimed_pass(self):
        for client in ("codex", "claude"):
            for case, correct in FACT_CONTROLS.items():
                run = self.run_record(client, "balanced", case, 1)
                policy = self.settings[client]["balanced"]
                gate.check_run(json.loads(json.dumps(run), parse_float=Decimal), client, case, policy, 3)
                wrong = [
                    {},
                    {**correct, "unrecognized": SENSITIVE},
                    {key: value for key, value in correct.items() if key != next(iter(correct))},
                ]
                if case == "audit":
                    wrong.extend((
                        {**correct, "keep_dependency": False, "import_kind": "none"},
                        {**correct, "keep_dependency": 1},
                        {**correct, "wall_candidate_seconds": 190, "runner_candidate_seconds": 85},
                    ))
                else:
                    wrong.extend((
                        {**correct, "status": "Done"},
                        {**correct, "zero_quantity": "accept", "validation_error": "none"},
                        {**correct, "issue": "DEMO-519"},
                    ))
                for candidate in wrong:
                    with self.subTest(client=client, case=case, candidate=candidate):
                        run["observed"]["reported_fixture_facts"] = candidate
                        record = json.loads(json.dumps(run), parse_float=Decimal)
                        with self.assertRaisesRegex(gate.InvalidEvidence, "^run_report_facts$"):
                            gate.check_run(record, client, case, policy, 3)

    def test_hidden_fixture_pass_is_mandatory(self):
        for client in ("codex", "claude"):
            for case in ("standard", "high-risk"):
                run = self.run_record(client, "balanced", case, 1)
                policy = self.settings[client]["balanced"]
                for outcome in (1, False, None):
                    with self.subTest(client=client, case=case, outcome=outcome):
                        run["fixture_hidden_check_exit"] = outcome
                        record = json.loads(json.dumps(run), parse_float=Decimal)
                        with self.assertRaisesRegex(gate.InvalidEvidence, "^run_hidden_fixture_result$"):
                            gate.check_run(record, client, case, policy, 3)
                del run["fixture_hidden_check_exit"]
                record = json.loads(json.dumps(run), parse_float=Decimal)
                with self.assertRaisesRegex(gate.InvalidEvidence, "^run_hidden_fixture_result$"):
                    gate.check_run(record, client, case, policy, 3)

    def test_incomplete_or_noncomparable_cost_fails(self):
        first = self.reports["codex"]["runs"][0]
        first["cost"]["amount"] = None
        self.require_failure("run_cost_incomplete")
        first["cost"]["amount"] = 0.25
        first["cost"]["unit"] = gate.COST["claude"][0]
        self.require_failure("run_cost_source")

    def test_all_trials_contribute_to_cost_even_if_summary_is_cheaper(self):
        # One expensive trial wipes out savings from all five other trials.
        first = self.reports["codex"]["runs"][0]
        first["cost"]["amount"] = 20
        self.require_failure("run_cost_usage")
        seed_codex_cost(first)
        result = self.require_failure("report_cost_not_lower")
        comparison = result["clients"]["codex"]["comparison"]
        self.assertEqual(comparison["balanced"]["estimated_total"], "21.25")
        self.assertFalse(result["clients"]["codex"]["estimated_cost_lower"])

    def test_cli_outputs_only_compact_evidence_and_keeps_existing_file(self):
        self.write_reports()
        entrypoint = self.checkout / "tools/check_evidence.py"
        command = [
            sys.executable, str(entrypoint), "--reports", str(self.args.reports),
            "--candidate", str(self.args.candidate), "--baseline", str(self.args.baseline),
            "--commit", self.commit, "--output", str(self.args.output),
        ]
        first = subprocess.run(command, capture_output=True, text=True, check=True)
        original = self.args.output.read_text()
        self.assertTrue(json.loads(original)["accepted"])
        self.assertNotIn(SENSITIVE, first.stdout + original)
        second = subprocess.run(command, capture_output=True, text=True, check=False)
        self.assertEqual(second.returncode, 2)
        self.assertEqual(self.args.output.read_text(), original)

    def test_rejected_cli_still_creates_machine_readable_output(self):
        self.write_reports()
        result = gate.main([
            "--reports", str(self.args.reports), "--candidate", str(self.args.candidate),
            "--baseline", str(self.args.baseline), "--commit", SENSITIVE,
            "--output", str(self.args.output),
        ])
        self.assertEqual(result, 2)
        evidence = json.loads(self.args.output.read_text())
        self.assertFalse(evidence["accepted"])
        self.assertIsNone(evidence["commit"])
        self.assertNotIn(SENSITIVE, self.args.output.read_text())


if __name__ == "__main__":
    unittest.main()
