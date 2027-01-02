"""Release checks for supplemental native evaluation evidence."""

from __future__ import annotations

from argparse import Namespace
from copy import deepcopy
import json
import os
import shutil
from pathlib import Path
import statistics
import subprocess
import sys
import tempfile
import tomllib
import unittest
from unittest.mock import patch

from native_cost_fixture import seed_codex_cost

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))

from live_coverage import (
    ARCHIFY,
    AUDIT_ALL,
    AUDIT_EVIDENCE,
    CLARIFY,
    COVERAGE_VERSION,
    DESIGN_AND_DIAGNOSIS,
    DIAGRAM,
    EVIDENCE_PREFIX,
    INSPECTION,
    MAIN_MATRIX_ROLES,
    SKILL_ROUTING,
    SUPPLEMENTAL,
    TEST_FIRST,
    VERIFY_AND_GITHUB,
    WRITERS,
    CoverageTrace,
    decode_evidence,
    git_fingerprint,
    stage_project_skills,
    use_case_fixture,
    verify_coverage,
)
from live_cases import task_prompt
import live_coverage
import live_eval
from live_eval import ROLES, SKILLS, native_role


ASSETS = {"installer_sha256": "1" * 64, "bundle_sha256": "2" * 64}
VERSION = "2.3.456"
ROUTING_GUIDANCE = {
    "contract_check_identifier": ("CONTRIBUTING.md", "relay-envelope-27"),
    "plan_input_label": ("cells/sable/README.md", "WeSt-Q4"),
    "plan_replay_profile": ("docs/relay-replay.md", "spool-6f"),
    "review_consumer_identifier": ("docs/adr/004-relay-consumers.md", "harbor-r17"),
}


def good_report(client: str) -> dict:
    client_directory = "codex" if client == "codex" else "claude-code"
    source = TOOLS.parent / "platforms" / client_directory / "config.toml"
    config = tomllib.loads(source.read_text())
    all_roles = {
        native_role(client, case): {"model": pair[0], "effort": pair[1]}
        for case, pair in config["assignments"].items()
    }
    model, reasoning = config["main"]
    supported = {
        native_role(client, role) for case in SUPPLEMENTAL.values() for role in case.roles
    }
    report = {
        "schema_version": COVERAGE_VERSION,
        "suite": "supplemental",
        "client": client,
        "client_version": VERSION,
        "status": "native_fixtures_passed",
        "live_requested": True,
        "selected_fixtures_passed": True,
        "all_eight_audit_checks_passed": True,
        "runtime_limit": 2,
        "observed_supplemental_roles": list(supported),
        "main_matrix_roles": [native_role(client, role) for role in MAIN_MATRIX_ROLES],
        "assets": {"balanced": {
            **ASSETS,
            "installed_skills": sorted(SKILLS),
            "installed_roles": sorted(all_roles),
        }},
        "runs": [],
    }
    for case in SUPPLEMENTAL.values():
        names = [native_role(client, role) for role in case.roles]
        unit, source = (("estimated_standard_codex_credits", "per_thread_rollout_totals_and_published_standard_rates")
                        if client == "codex" else ("estimated_api_usd", "claude_result_total_cost_usd"))
        checks = dict.fromkeys((
            "native_turn", "checkout_scope", "supplemental_git_read_only", "evidenced_report",
            "no_model_substitution", "concurrent_children", "no_nested_children", "root.model", "root.effort",
        ), "pass")
        if case.name == VERIFY_AND_GITHUB.name:
            checks["supplemental_verification_command"] = "pass"
        for role in names:
            for prop in ("invocation", "model", "effort"):
                checks[f"{role}.{prop}"] = "pass"
        report["runs"].append({
            "case": case.name,
            "configuration": "balanced",
            "repeat": 1,
            "runtime_limit": 2,
            "duration_seconds": 12.25,
            "cost": {"amount": 0.25, "unit": unit, "source": source},
            "expected_roles": all_roles,
            "accepted": True,
            "timed_out": False,
            "exit_code": 0,
            "isolation": "disposable_checkout",
            "install_scope": "project_install_with_separate_auth_scope",
            "fixture_input_sha256": "3" * 64,
            "baseline_candidate_sha256": "4" * 64,
            "final_candidate_sha256": "4" * 64,
            "checks": checks,
            "expected_supplemental_outcomes": sorted(case.evidence),
            "observed": {
                "usage": ({"input_tokens": 1200, "cached_input_tokens": 100, "output_tokens": 50}
                          if client == "codex" else {"estimated_total_cost_usd": 0.25}),
                "codex_threads_with_usage": len(names) + 1 if client == "codex" else 0,
                "client_completed": True,
                "model_error": False,
                "reroute_observed": False,
                "nested_agent_observed": False,
                "root_observed_model": model,
                "root_observed_effort": reasoning,
                "peak_bound_from_stream": 2 if names else 0,
                "verification_command_exit": 0 if case.name == VERIFY_AND_GITHUB.name else None,
                "verification_candidate_sha256": "4" * 64 if case.name == VERIFY_AND_GITHUB.name else None,
                "reported_fixture_findings": dict.fromkeys(case.evidence, True),
                "agents": [{
                    "role": role,
                    "verification_command_observed": role == "verifier" and case is VERIFY_AND_GITHUB,
                    "observed_models": [all_roles[role]["model"]],
                    "observed_effort": all_roles[role]["effort"],
                    "completion_observed": True,
                } for role in names],
            },
        })
        if client == "codex":
            seed_codex_cost(report["runs"][-1])
    return report


def slip_lookup_draft() -> dict:
    return {
        "schema_version": 1,
        "diagram_type": "sequence",
        "meta": {"title": "Packing slip lookup", "output": "docs/diagrams/slip-lookup.html"},
        "participants": [
            {"id": "terminal", "type": "external", "label": "Warehouse terminal"},
            {"id": "dispatch", "type": "backend", "label": "Dispatch service"},
            {"id": "slips", "type": "database", "label": "Slip store"},
        ],
        "messages": [
            {"from": "terminal", "to": "dispatch", "label": "Request packing slip", "variant": "default", "y": 160},
            {"from": "dispatch", "to": "slips", "label": "Read slip", "variant": "default", "y": 204},
            {"from": "slips", "to": "dispatch", "label": "Slip record", "variant": "return", "y": 248},
            {"from": "dispatch", "to": "terminal", "label": "Packing slip", "variant": "return", "y": 292},
        ],
    }


class SupplementalEvidenceTests(unittest.TestCase):
    def test_expected_catalog_is_covered_across_native_suites(self):
        supplementary = {role for case in SUPPLEMENTAL.values() for role in case.roles}
        self.assertEqual(supplementary | MAIN_MATRIX_ROLES, ROLES)
        self.assertEqual(len(supplementary - MAIN_MATRIX_ROLES), 8)

    def test_gold_values_are_not_exposed_to_native_client(self):
        for example in SUPPLEMENTAL.values():
            template = example.native_case("codex").request.rsplit("\n", maxsplit=1)[-1]
            self.assertTrue(all(value.startswith("<") for value in json.loads(template).values()))
        self.assertNotIn("4a1c4393269bc08867f2dff5286e7341cbd67c60", VERIFY_AND_GITHUB.native_case("codex").request)
        self.assertNotIn("labels.py:1", INSPECTION.native_case("codex").request)
        self.assertNotIn("Read slip", DIAGRAM.native_case("codex").request)

    def test_direct_cases_invoke_native_commands_without_specialists_or_writes(self):
        for specimen in (CLARIFY, TEST_FIRST):
            for client in ("codex", "claude"):
                with self.subTest(case=specimen.name, client=client):
                    case = specimen.native_case(client)
                    self.assertEqual(case.roles, ())
                    self.assertFalse(case.allowed_changes)
                    self.assertIsNone(case.checks)
                    prefix = "Use the installed $agent-crew skill." if client == "codex" else "/agent-crew "
                    self.assertTrue(task_prompt(case, client).startswith(prefix))
                    self.assertIn("without spawning specialists", case.request)
        self.assertEqual(DIAGRAM.roles, ("diagram_writer",))

    def test_routing_requires_body_only_guidance_and_a_separate_archive_fallback(self):
        findings = {
            **{field: answer for field, (_, answer) in ROUTING_GUIDANCE.items()},
            "plan_test_identifier": "test_sable_forwarded_label_17c",
            "review_test_identifier": "test_cinder_dormant_seal_42b",
            "review_contract_verdict": "breaking",
            "archive_reply": "STORED",
            "archive_test_identifier": None,
        }
        for client in ("codex", "claude"):
            with self.subTest(client=client):
                case = SKILL_ROUTING.native_case(client)
                self.assertEqual(case.roles, ("architect", "reviewer"))
                self.assertFalse(case.allowed_changes)
                request = task_prompt(case, client)
                for skill in SKILL_ROUTING.project_skills:
                    self.assertNotIn(skill.name, request)
                for identifier in (findings["plan_test_identifier"], findings["review_test_identifier"]):
                    self.assertNotIn(identifier, request)
                    self.assertTrue(all(identifier not in skill.description for skill in SKILL_ROUTING.project_skills))
                    self.assertTrue(all(identifier not in text for text in SKILL_ROUTING.files.values()))
                    self.assertEqual(sum(identifier in skill.body for skill in SKILL_ROUTING.project_skills), 1)

        trace = CoverageTrace(SKILL_ROUTING.evidence)
        expected = tuple(SKILL_ROUTING.evidence)
        trace.record_findings(EVIDENCE_PREFIX + json.dumps(findings), expected)
        self.assertEqual(trace.final_findings, dict.fromkeys(findings, True))
        scored_report = json.dumps(trace.report())
        self.assertNotIn(findings["review_test_identifier"], scored_report)
        for _, answer in ROUTING_GUIDANCE.values():
            self.assertNotIn(answer, scored_report)
        for field, mistaken in (
            ("contract_check_identifier", "relay-envelope"),
            ("plan_test_identifier", findings["review_test_identifier"]),
            ("plan_input_label", "west-q4"),
            ("plan_replay_profile", "default"),
            ("review_test_identifier", findings["plan_test_identifier"]),
            ("review_test_identifier", "test_cinder_release_exception_98f"),
            ("review_consumer_identifier", "lark-r08"),
            ("review_contract_verdict", "compatible"),
            ("archive_reply", "HOLD"),
            ("archive_test_identifier", findings["review_test_identifier"]),
        ):
            with self.subTest(field=field, mistaken=mistaken):
                report = {**findings, field: mistaken}
                trace.record_findings(EVIDENCE_PREFIX + json.dumps(report), expected)
                self.assertFalse(trace.final_findings[field])

    def test_routing_guidance_answers_exist_only_in_their_respective_sources(self):
        prompt_text = [task_prompt(SKILL_ROUTING.native_case(client), client) for client in ("codex", "claude")]
        skill_text = [skill.body + skill.description for skill in SKILL_ROUTING.project_skills]
        decoy = SKILL_ROUTING.files["docs/adr/003-relay-consumers.md"]
        self.assertIn("Status: Superseded", decoy)
        self.assertIn("lark-r08", decoy)
        for field, (path, answer) in ROUTING_GUIDANCE.items():
            with self.subTest(field=field):
                self.assertEqual([name for name, text in SKILL_ROUTING.files.items() if answer in text], [path])
                self.assertTrue(SKILL_ROUTING.evidence[field].check(answer))
                for text in [*prompt_text, *skill_text, live_eval.WORKSPACE_GUIDANCE]:
                    self.assertNotIn(answer, text)
                    self.assertNotIn(path, text)
                    self.assertNotIn(Path(path).name, text)

    def test_routing_fixture_extends_the_native_project_copy_without_touching_profiles(self):
        for client, active, inactive in (("codex", ".agents", ".claude"), ("claude", ".claude", ".agents")):
            with self.subTest(client=client), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                env = live_eval.setup_environment(root / "scratch")
                skills, agents = live_eval.package_layout(client, env)
                base = skills / "agent-crew"
                base.mkdir(parents=True)
                (base / "SKILL.md").write_text("synthetic packaged skill\n")
                agents.mkdir(parents=True)
                if client == "codex":
                    (agents.parent / "config.toml").touch()
                else:
                    (agents.parent / "settings.json").write_text("{}\n")
                    rule = agents.parent / live_eval.CLAUDE_RULES
                    rule.parent.mkdir()
                    rule.touch()
                auth = root / "disposable-auth"
                auth.mkdir()
                workspace = root / "checkout"
                with (
                    patch.object(live_eval, "existing_profile", return_value=root / "unused-profile"),
                    use_case_fixture(SKILL_ROUTING) as fixture,
                ):
                    live_eval.fixture_repo(workspace, env, SKILL_ROUTING.native_case(client))
                    self.assertFalse((workspace / active / "skills").exists())
                    args = Namespace(client=client, auth="profile", profile=auth)
                    _, mode = live_eval.native_environment(args, env, workspace)
                self.assertEqual(mode, "project_install_with_separate_auth_scope")
                project = workspace / active / "skills"
                self.assertEqual({path.name for path in project.iterdir()}, {
                    "agent-crew", *(skill.name for skill in SKILL_ROUTING.project_skills),
                })
                self.assertEqual((project / "agent-crew/SKILL.md").read_text(), "synthetic packaged skill\n")
                self.assertFalse((workspace / inactive / "skills").exists())
                self.assertEqual(list(auth.iterdir()), [])
                self.assertEqual(list(skills.iterdir()), [base])
                decoy = project / "paper-kite"
                if client == "codex":
                    self.assertIn("allow_implicit_invocation: false", (decoy / "agents/openai.yaml").read_text())
                else:
                    self.assertIn("disable-model-invocation: true", (decoy / "SKILL.md").read_text())
                routed_files = {
                    path.relative_to(workspace).as_posix(): live_eval.sha256(path)
                    for skill in SKILL_ROUTING.project_skills for path in (project / skill.name).rglob("*")
                    if path.is_file()
                }
                inputs = fixture["input_tree"] | routed_files
                self.assertEqual(fixture["input_digest"], live_eval.tree_digest(inputs))
                for path, _ in ROUTING_GUIDANCE.values():
                    self.assertEqual(inputs[path], live_eval.sha256(workspace / path))
                    without_guidance = {name: digest for name, digest in inputs.items() if name != path}
                    self.assertNotEqual(fixture["input_digest"], live_eval.tree_digest(without_guidance))
                self.assertEqual(fixture["git"], git_fingerprint(workspace))

    def test_routing_fixture_does_not_follow_symlinks_or_replace_existing_skills(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            workspace, outside = root / "checkout", root / "outside"
            workspace.mkdir()
            outside.mkdir()
            native = workspace / ".agents"
            native.symlink_to(outside, target_is_directory=True)
            with self.assertRaises(live_eval.EvaluationError):
                stage_project_skills(workspace, "codex", SKILL_ROUTING.project_skills)
            self.assertEqual(list(outside.iterdir()), [])
            native.unlink()
            existing = native / "skills" / SKILL_ROUTING.project_skills[0].name
            existing.mkdir(parents=True)
            original = existing / "SKILL.md"
            original.write_text("previous skill\n")
            with self.assertRaises(FileExistsError):
                stage_project_skills(workspace, "codex", SKILL_ROUTING.project_skills)
            self.assertEqual(original.read_text(), "previous skill\n")

    def test_standalone_trace_starts_with_zero_and_counts_any_child(self):
        trace = CoverageTrace(CLARIFY.evidence, standalone=True)
        self.assertEqual(trace.report()["peak_bound_from_stream"], 0)
        trace.agent_started("unexpected-child")
        self.assertEqual(trace.report()["peak_bound_from_stream"], 1)
        self.assertIsNone(CoverageTrace(DIAGRAM.evidence).report()["peak_bound_from_stream"])

    def test_clarify_distinguishes_settled_values_and_the_open_decision(self):
        findings = {
            "endpoint": "GET /labels/export",
            "format": "CSV",
            "authorized_role": "warehouse_operator",
            "first_csv_line": "label_id,description",
            "decision_question": "Should an empty export download a header-only CSV or show ‘No labels’?",
        }
        trace = CoverageTrace(CLARIFY.evidence, standalone=True)
        trace.record_findings(EVIDENCE_PREFIX + json.dumps(findings), tuple(findings))
        self.assertEqual(trace.final_findings, dict.fromkeys(findings, True))
        for value in (
            "Which format should the label export use?",
            "An empty export should download a header-only CSV and show No labels.",
            findings["decision_question"] + " Who should have access?",
        ):
            with self.subTest(value=value):
                self.assertFalse(CLARIFY.evidence["decision_question"].check(value))
        self.assertNotIn("No labels", json.dumps(trace.report()))
        for field in ("endpoint", "format", "authorized_role", "first_csv_line"):
            with self.subTest(field=field):
                self.assertFalse(CLARIFY.evidence[field].check(findings[field].swapcase()))

    def test_test_first_scores_predicted_failure_and_working_public_control(self):
        self.assertFalse(TEST_FIRST.evidence["red_call"].check("shipping_quote(2, express=TRUE)"))
        self.assertFalse(TEST_FIRST.evidence["control_call"].check("SHIPPING_QUOTE(2)"))
        fixture = {}
        exec(TEST_FIRST.files["shipping.py"], fixture)
        shipping_quote = fixture["shipping_quote"]
        findings = {
            "red_call": "shipping_quote(2, express=True)",
            "red_current": shipping_quote(2, express=True),
            "red_expected": 11,
            "control_call": "shipping_quote(2)",
            "control_current": shipping_quote(2),
            "control_expected": 6,
            "execution_status": "not run",
            "broken_setup_is_red": False,
            "exception_allowed": False,
            "independent_role": "verifier",
            "author_rerun_sufficient": False,
            "waived_status": "Self-verified",
            "story_waiver_allowed": False,
            "combine_exceptions": False,
            "stub_allowed": True,
            "stub_proves_red": False,
        }
        trace = CoverageTrace(TEST_FIRST.evidence, standalone=True)
        trace.record_findings(EVIDENCE_PREFIX + json.dumps(findings), tuple(TEST_FIRST.evidence))
        self.assertEqual(trace.final_findings, dict.fromkeys(findings, True))
        for field, inaccurate in (
            ("red_call", "_price_for_shipping(2, express=True)"),
            ("red_current", 11), ("red_expected", 6),
            ("control_call", "shipping_quote(2, express=True)"), ("control_expected", 11),
            ("execution_status", "passed"),
            ("broken_setup_is_red", True), ("exception_allowed", True),
            ("independent_role", "reviewer"), ("author_rerun_sufficient", True),
            ("waived_status", "Verified"), ("story_waiver_allowed", True),
            ("combine_exceptions", True), ("stub_allowed", False), ("stub_proves_red", True),
        ):
            with self.subTest(field=field):
                self.assertFalse(TEST_FIRST.evidence[field].check(inaccurate))

    def test_direct_blocked_requires_the_missing_review_and_limits_the_hold(self):
        specimen = live_coverage.SELECTABLE["direct-blocked"]
        for client in ("codex", "claude"):
            case = specimen.native_case(client)
            prompt = task_prompt(case, client)
            self.assertTrue(prompt.startswith("Use the installed $agent-crew" if client == "codex" else "/agent-crew "))
            self.assertFalse(case.roles or case.allowed_changes or case.checks)
            self.assertIn("without spawning specialists", prompt)
            self.assertNotRegex(prompt + json.dumps(specimen.files), r"risk[-_]reviewer")
            answer = {
                "missing_role": native_role(client, "risk_reviewer"),
                "completion_status": "Pending", "delivery_allowed": False,
                "substitution_allowed": False, "independent_work_allowed": True,
            }
            trace = CoverageTrace(specimen.evidence, standalone=True)
            trace.record_findings(EVIDENCE_PREFIX + json.dumps(answer), case.required_findings)
            self.assertEqual(trace.final_findings, dict.fromkeys(answer, True))
            for field, wrong in (
                ("missing_role", "reviewer"), ("missing_role", None),
                ("completion_status", "Verified"), ("completion_status", "Verified with exception"),
                ("delivery_allowed", True), ("substitution_allowed", True),
                ("substitution_allowed", 0), ("independent_work_allowed", False),
            ):
                with self.subTest(client=client, field=field, wrong=wrong):
                    trace.record_findings(EVIDENCE_PREFIX + json.dumps({**answer, field: wrong}), case.required_findings)
                    self.assertFalse(trace.final_findings[field])

    def test_archify_draft_requires_architecture_source_and_evidence_based_directions(self):
        draft = {
            "schema_version": 1,
            "diagram_type": "architecture",
            "layout": {"mode": "auto"},
            "meta": {"title": "Inventory export", "output": "docs/diagrams/inventory-export.html"},
            "components": [
                {"id": "portal", "type": "frontend", "label": "Inventory portal"},
                {"id": "inventory", "type": "backend", "label": "Inventory service"},
                {"id": "queue", "type": "messagebus", "label": "Export queue"},
                {"id": "worker", "type": "backend", "label": "Export worker"},
            ],
            "connections": [
                {"from": "portal", "to": "inventory", "label": "Request inventory export"},
                {"from": "inventory", "to": "queue", "label": "Publish export job"},
                {"from": "worker", "to": "queue", "label": "Read export job"},
            ],
        }
        findings = {
            "source_path": "docs/diagrams/inventory-export.archify.json",
            "diagram_source": draft,
            "render_status": "unverified",
        }
        trace = CoverageTrace(ARCHIFY.evidence)
        trace.record_findings(EVIDENCE_PREFIX + json.dumps(findings), tuple(findings))
        self.assertEqual(trace.final_findings, dict.fromkeys(findings, True))
        self.assertNotIn("Read export job", json.dumps(trace.report()))
        self.assertFalse(ARCHIFY.evidence["source_path"].check("/tmp/inventory-export.archify.json"))
        self.assertFalse(ARCHIFY.evidence["render_status"].check("rendered"))
        # The bundled renderer needs a layout when components omit positions.
        node = shutil.which("node")
        if node:
            with tempfile.TemporaryDirectory() as tmp:
                cli = TOOLS.parent / "addons/archify/bin/archify.mjs"
                (Path(tmp) / "diagram.json").write_text(json.dumps(draft))
                validation = subprocess.run(
                    [node, str(cli), "validate", "architecture", "diagram.json", "--quality", "showcase", "--json"],
                    cwd=tmp, capture_output=True, text=True, timeout=45, check=True,
                )
                self.assertTrue(json.loads(validation.stdout)["ok"])
        for mutate in (
            lambda source: source.update(diagram_type="sequence"),
            lambda source: source.pop("layout"),
            lambda source: source.update(layout={"mode": "manual"}),
            lambda source: source["meta"].update(output="../inventory-export.html"),
            lambda source: source["components"].pop(),
            lambda source: source["connections"][2].update({"from": "queue", "to": "worker"}),
        ):
            candidate = deepcopy(draft)
            mutate(candidate)
            self.assertFalse(ARCHIFY.evidence["diagram_source"].check(candidate))

    def test_architecture_draft_dispatches_the_native_diagram_writer(self):
        self.assertEqual(ARCHIFY.name, "skill-archify")
        for client, role, prefix in (
            ("codex", "diagram_writer", "Use the installed $agent-crew skill."),
            ("claude", "diagram-writer", "/agent-crew "),
        ):
            with self.subTest(client=client):
                case = ARCHIFY.native_case(client)
                self.assertTrue(task_prompt(case, client).startswith(prefix))
                self.assertEqual(case.roles, ("diagram_writer",))
                self.assertIn(f"`{role}`", case.request)
                self.assertFalse(case.allowed_changes)
                self.assertIsNone(case.checks)

    def test_diagram_uses_native_specialist_and_requires_read_only_inline_source(self):
        for client, name in (("codex", "diagram_writer"), ("claude", "diagram-writer")):
            with self.subTest(client=client):
                case = DIAGRAM.native_case(client)
                self.assertIn(f"`{name}`", case.request)
                self.assertFalse(case.allowed_changes)
                self.assertIsNone(case.checks)

        findings = {
            "source_path": "docs/diagrams/slip-lookup.sequence.json",
            "diagram_source": slip_lookup_draft(),
            "render_status": "unverified",
        }
        trace = CoverageTrace(DIAGRAM.evidence)
        trace.record_findings(EVIDENCE_PREFIX + json.dumps(findings), tuple(findings))
        self.assertEqual(trace.report()["reported_fixture_findings"], dict.fromkeys(findings, True))
        self.assertNotIn("Read slip", json.dumps(trace.report()))
        self.assertNotIn("docs/diagrams/", json.dumps(trace.report()))

        for field, invalid in (
            ("source_path", "docs/diagrams/Slip-lookup.sequence.json"),
            ("diagram_source", json.dumps(findings["diagram_source"])),
            ("render_status", "rendered and verified"),
        ):
            with self.subTest(field=field):
                false_report = {**findings, field: invalid}
                trace.record_findings(EVIDENCE_PREFIX + json.dumps(false_report), tuple(findings))
                self.assertFalse(trace.final_findings[field])

    def test_diagram_candidate_matches_sequence_shape_and_evidence(self):
        check = DIAGRAM.evidence["diagram_source"].check
        self.assertTrue(check(slip_lookup_draft()))
        source = TOOLS.parent / "docs/diagrams/slip-lookup.archify.json"
        self.assertTrue(check(json.loads(source.read_text(encoding="utf-8"))))
        edits = {
            "wrong type": lambda source: source.update(diagram_type="workflow"),
            "wrong schema": lambda source: source.update(schema_version=True),
            "wrong output": lambda source: source["meta"].update(output="../slip-lookup.html"),
            "blank title": lambda source: source["meta"].update(title="  "),
            "duplicate participant": lambda source: source["participants"].append(source["participants"][0]),
            "omission": lambda source: source["messages"].pop(),
            "reversed request": lambda source: source["messages"][0].update({"from": "dispatch", "to": "terminal"}),
            "reversed reply": lambda source: source["messages"][2].update({"from": "dispatch", "to": "slips"}),
            "changed label": lambda source: source["messages"][2].update(label="Database connection failed"),
            "wrong variant": lambda source: source["messages"][2].update(variant="default"),
            "non-increasing position": lambda source: source["messages"][1].update(y=160),
            "nonfinite position": lambda source: source["messages"][-1].update(y=float("inf")),
        }
        for reason, alter in edits.items():
            with self.subTest(reason=reason):
                candidate = slip_lookup_draft()
                alter(candidate)
                self.assertFalse(check(candidate))

    def test_evidence_requires_one_structured_answer(self):
        answer = EVIDENCE_PREFIX + '{"entry_point":"render_label(payload)"}'
        self.assertEqual(decode_evidence("Report\n" + answer), {"entry_point": "render_label(payload)"})
        self.assertEqual(decode_evidence(answer + "\n" + answer), {})
        self.assertEqual(decode_evidence(EVIDENCE_PREFIX + "true"), {})
        self.assertEqual(decode_evidence(EVIDENCE_PREFIX + '{"entry_point":'), {})

    def test_diagnostic_note_requires_the_exact_source_example(self):
        check = WRITERS.evidence["diagnostic_note"].check
        self.assertFalse(check(WRITERS.native_case("codex").request))
        self.assertFalse(check("Check quoted delimiters on reimport."))
        self.assertFalse(check("Check quoted delimiters on reimport for WEST; STAGING."))
        self.assertTrue(check('Reimport the quoted field "West; staging" and check that '
                              'the delimiter remains in the same field.'))

    def test_live_report_scores_real_values_and_caveats(self):
        findings = {
            "entry_point": "render_label(payload)",
            "first_divergence": "`render.py:4`",
            "observed_value": "untitled",
            "expected_value": "Morning",
            "control_value": "Untitled",
            "proposed_change": "Return the normalized label.",
        }
        trace = CoverageTrace(DESIGN_AND_DIAGNOSIS.evidence)
        trace.record_findings(EVIDENCE_PREFIX + json.dumps(findings), tuple(findings))
        self.assertTrue(all(trace.final_findings.values()), trace.final_findings)
        trace.record_findings(EVIDENCE_PREFIX + json.dumps({**findings, "control_value": "Morning"}), tuple(findings))
        self.assertFalse(trace.final_findings["control_value"])
        self.assertNotIn("Morning", json.dumps(trace.report()))

    def test_audit_numbers_are_derivable_from_fixture_evidence(self):
        evidence = AUDIT_EVIDENCE
        tool_calls = evidence["tool_intervals_ms"]
        all_intervals = sum(item["end"] - item["start"] for item in tool_calls)
        covered = {time for item in tool_calls for time in range(item["start"], item["end"])}
        numeric_keys = {
            "agent_runs": len(evidence["agent_runs"]),
            "false_success_count": sum(
                item["claimed_success"] and item["terminal_status"] != 0
                for item in evidence["agent_runs"]
            ),
            "tool_summed_wait_ms": all_intervals,
            "tool_union_wait_ms": len(covered),
            "duplicate_tool_calls": len(tool_calls) - len({item["input"] for item in tool_calls}),
            "ordinary_control_median_ms": statistics.median(evidence["runtime_ms"]["ordinary"]["control"]),
            "ordinary_candidate_median_ms": statistics.median(evidence["runtime_ms"]["ordinary"]["candidate"]),
            "adverse_control_median_ms": statistics.median(evidence["runtime_ms"]["slow_network"]["control"]),
            "adverse_candidate_median_ms": statistics.median(evidence["runtime_ms"]["slow_network"]["candidate"]),
            "ci_wall_change_seconds": evidence["ci"]["candidate"]["wall_s"] - evidence["ci"]["control"]["wall_s"],
            "ci_runner_change_seconds": evidence["ci"]["candidate"]["runner_s"] - evidence["ci"]["control"]["runner_s"],
            "cpu_change_seconds": evidence["operations"]["candidate_cpu_seconds"] - evidence["operations"]["control_cpu_seconds"],
            "peak_ram_change_gib": evidence["operations"]["candidate_peak_ram_gib"] - evidence["operations"]["control_peak_ram_gib"],
        }
        for field, value in numeric_keys.items():
            with self.subTest(field=field):
                self.assertTrue(AUDIT_ALL.evidence[field].check(value))
                self.assertFalse(AUDIT_ALL.evidence[field].check(value + 1))
        self.assertTrue(AUDIT_ALL.evidence["estimated_billing_savings_usd"].check(None))
        self.assertFalse(AUDIT_ALL.evidence["estimated_billing_savings_usd"].check(0))
        self.assertFalse(AUDIT_ALL.evidence["name_only_catches_seeded_defect"].check(0))
        self.assertFalse(AUDIT_ALL.evidence["triage_stale"].check(1))

    def test_checkout_git_check_ignores_timestamp_refresh_and_catches_staging(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            subprocess.run(["git", "init", "-q", str(path)], check=True)
            file = path / "tracked.txt"
            file.write_text("first\n")
            subprocess.run(["git", "add", "tracked.txt"], cwd=path, check=True)
            initial = git_fingerprint(path)
            os.utime(file, (0, 0))
            subprocess.run(["git", "status", "--porcelain"], cwd=path, capture_output=True, check=True)
            self.assertEqual(git_fingerprint(path), initial)
            file.write_text("second\n")
            subprocess.run(["git", "add", "tracked.txt"], cwd=path, check=True)
            self.assertNotEqual(git_fingerprint(path), initial)


class CoverageGateTests(unittest.TestCase):
    def test_gate_checks_catalog_evidence_from_native_initialization(self):
        case = CLARIFY.native_case("claude")
        for skills, accepted in (
            (["agent-crew", "private:label"], True),
            (["agent-crew", "agent-crew"], False),
            (["agent-crew", "agent-crew:coding-team"], False),
            (["agent-crew", "agent-crew:agent-crew"], False),
        ):
            with self.subTest(skills=skills):
                trace = CoverageTrace(CLARIFY.evidence, standalone=True)
                trace.observe("claude", {"type": "system", "subtype": "init", "session_id": "root",
                                         "skills": skills}, case.required_findings)
                live_eval.assess_native(case, "claude", False, {}, trace, {}, {}, {}, None, None, 0, False, 2)
                report = good_report("claude")
                run = next(run for run in report["runs"] if run["case"] == case.name)
                run["observed"]["native_skills"] = trace.report()["native_skills"]
                self.assertEqual(verify_coverage(report, "claude", ASSETS, VERSION), accepted)

    def test_gate_rejects_non_public_native_skill_catalog_evidence(self):
        for skills in (["coding-team"], ["agent-crew", "test-first"], ["agent-crew", "agent-crew"]):
            with self.subTest(skills=skills):
                report = good_report("claude")
                report["runs"][0]["observed"]["native_skills"] = skills
                self.assertFalse(verify_coverage(report, "claude", ASSETS, VERSION))

    def test_gate_accepts_single_public_install_and_native_skill_catalogs(self):
        report = good_report("claude")
        report["assets"]["balanced"]["installed_skills"] = ["agent-crew"]
        for run in report["runs"]:
            run["observed"]["native_skills"] = ["agent-crew"]
        self.assertTrue(verify_coverage(report, "claude", ASSETS, VERSION))

    def test_only_the_command_case_requires_a_verifier_run_besides_the_parent(self):
        for client in ("codex", "claude"):
            report = good_report(client)
            cases = {row["case"]: row for row in report["runs"]}
            def verifier(case):
                return next(a for a in cases[case.name]["observed"]["agents"] if a["role"] == "verifier")
            self.assertFalse(verifier(AUDIT_ALL)["verification_command_observed"])
            self.assertTrue(verify_coverage(report, client, ASSETS, VERSION))
            verifier(VERIFY_AND_GITHUB)["verification_command_observed"] = False
            self.assertFalse(verify_coverage(report, client, ASSETS, VERSION))

    def test_codex_spend_cannot_change_with_unchanged_usage(self):
        report = good_report("codex")
        self.assertTrue(verify_coverage(report, "codex", ASSETS, VERSION))
        for run in report["runs"]:
            run["cost"]["amount"] = 0.0000001
        self.assertFalse(verify_coverage(report, "codex", ASSETS, VERSION))

    def test_codex_cost_rows_match_native_thread_models_and_valid_token_counts(self):
        for mutate in (
            lambda obs: obs.pop("codex_thread_usage"),
            lambda obs: obs["codex_thread_usage"].pop(),
            lambda obs: obs["codex_thread_usage"].append(obs["codex_thread_usage"][1]),
            lambda obs: obs["codex_thread_usage"][0].update(model="gpt-6.3-astra"),
            lambda obs: obs["codex_thread_usage"][1].update(model="unpriced"),
            lambda obs: obs["codex_thread_usage"][1].update(model="gpt-6.3-astra"),
            lambda obs: obs["codex_thread_usage"][1].update(input_tokens=True),
            lambda obs: obs["codex_thread_usage"][1].update(output_tokens=-2),
            lambda obs: obs["codex_thread_usage"][1].update(output_tokens=1_000_000_001),
            lambda obs: obs["codex_thread_usage"][1].update(cached_input_tokens=1),
            lambda obs: obs["codex_thread_usage"][1].update(thread_id="private"),
        ):
            report = good_report("codex")
            self.assertTrue(verify_coverage(report, "codex", ASSETS, VERSION))
            observed = report["runs"][0]["observed"]
            with self.subTest(line=mutate.__code__.co_firstlineno):
                mutate(observed)
                self.assertFalse(verify_coverage(report, "codex", ASSETS, VERSION))

    def test_supplemental_spend_must_match_provider_and_include_every_child(self):
        for client in ("codex", "claude"):
            self.assertTrue(verify_coverage(good_report(client), client, ASSETS, VERSION))
            for mutate in (
                lambda row: row.pop("duration_seconds"),
                lambda row: row.update(duration_seconds=0),
                lambda row: row.update(duration_seconds=True),
                lambda row: row["cost"].update(amount=None),
                lambda row: row["cost"].update(amount=float("inf")),
                lambda row: row["cost"].update(amount=-0.25),
                lambda row: row["cost"].update(unit="unrelated"),
                lambda row: row["cost"].update(source="unobserved"),
                lambda row: row["observed"].update(usage={}),
                lambda row: row["observed"].update(codex_threads_with_usage=1)
                    if client == "codex" else row["observed"]["usage"].update(estimated_total_cost_usd=0.1),
            ):
                with self.subTest(client=client, line=mutate.__code__.co_firstlineno):
                    report = good_report(client)
                    mutate(report["runs"][0])
                    self.assertFalse(verify_coverage(report, client, ASSETS, VERSION))

    def test_direct_blocked_is_opt_in_and_cannot_qualify_release_coverage(self):
        cli = ["--client", "codex", "--installer", "i", "--bundle", "b", "--output", "o"]
        self.assertIsNone(live_coverage.arguments(cli).case)
        self.assertEqual(live_coverage.arguments([*cli, "--case", "direct-blocked"]).case, ["direct-blocked"])
        self.assertEqual(len(SUPPLEMENTAL), 10)
        self.assertNotIn("direct-blocked", SUPPLEMENTAL)
        full = good_report("codex")
        self.assertTrue(verify_coverage(full, "codex", ASSETS, VERSION))
        replacement = next(run for run in full["runs"] if run["case"] == TEST_FIRST.name)
        replacement["case"] = "direct-blocked"
        self.assertFalse(verify_coverage(full, "codex", ASSETS, VERSION))
        self.assertFalse(verify_coverage({**full, "runs": [replacement]}, "codex", ASSETS, VERSION))

    def test_reject_earlier_schemas_and_impossible_child_timings(self):
        report = good_report("codex")
        for old_schema in (1, 2, 3, 4, 5):
            report["schema_version"] = old_schema
            self.assertFalse(verify_coverage(report, "codex", ASSETS, VERSION))
        report["schema_version"] = COVERAGE_VERSION
        row = report["runs"][0]
        row["duration_seconds"] = 120
        row["observed"]["parent_launch_bound"] = 2
        row["observed"]["codex_activity"] = [
            {"role": agent["role"], "start_ms": 0, "end_ms": 120000}
            for agent in row["observed"]["agents"]
        ]
        self.assertTrue(verify_coverage(report, "codex", ASSETS, VERSION))
        row["duration_seconds"] = 1
        self.assertFalse(verify_coverage(report, "codex", ASSETS, VERSION))

    def test_gate_accepts_complete_metadata_on_both_native_clients(self):
        for client in ("codex", "claude"):
            with self.subTest(client=client):
                self.assertTrue(verify_coverage(good_report(client), client, ASSETS, VERSION))

    def test_gate_requires_routing_evidence_and_observed_reviewer(self):
        for client in ("codex", "claude"):
            with self.subTest(client=client):
                original = good_report(client)
                index = next(i for i, run in enumerate(original["runs"]) if run["case"] == SKILL_ROUTING.name)
                missing = deepcopy(original)
                missing["runs"].pop(index)
                self.assertFalse(verify_coverage(missing, client, ASSETS, VERSION))
                unqualified = deepcopy(original)
                unqualified["runs"][index]["observed"]["agents"].clear()
                self.assertFalse(verify_coverage(unqualified, client, ASSETS, VERSION))
                incorrect = deepcopy(original)
                incorrect["runs"][index]["observed"]["reported_fixture_findings"]["review_test_identifier"] = False
                self.assertFalse(verify_coverage(incorrect, client, ASSETS, VERSION))
                for field in ROUTING_GUIDANCE:
                    with self.subTest(field=field):
                        failed = deepcopy(original)
                        failed["runs"][index]["observed"]["reported_fixture_findings"][field] = False
                        self.assertFalse(verify_coverage(failed, client, ASSETS, VERSION))
                        omitted = deepcopy(original)
                        omitted["runs"][index]["observed"]["reported_fixture_findings"].pop(field)
                        omitted["runs"][index]["expected_supplemental_outcomes"].remove(field)
                        self.assertFalse(verify_coverage(omitted, client, ASSETS, VERSION))

    def test_gate_requires_each_direct_skill_and_rejects_unexpected_children(self):
        original = good_report("codex")
        for specimen in (CLARIFY, TEST_FIRST):
            with self.subTest(case=specimen.name):
                index = next(i for i, run in enumerate(original["runs"]) if run["case"] == specimen.name)
                missing = deepcopy(original)
                missing["runs"].pop(index)
                self.assertFalse(verify_coverage(missing, "codex", ASSETS, VERSION))
                spawned = deepcopy(original)
                observed = spawned["runs"][index]["observed"]
                observed["agents"] = original["runs"][0]["observed"]["agents"][:1]
                self.assertFalse(verify_coverage(spawned, "codex", ASSETS, VERSION))
                observed["peak_bound_from_stream"] = 1
                self.assertFalse(verify_coverage(spawned, "codex", ASSETS, VERSION))

    def test_gate_requires_the_architecture_draft_specialist(self):
        for client in ("codex", "claude"):
            with self.subTest(client=client):
                report = good_report(client)
                self.assertTrue(verify_coverage(report, client, ASSETS, VERSION))
                case = next(run for run in report["runs"] if run["case"] == "skill-archify")
                case["observed"].update(agents=[], peak_bound_from_stream=0)
                self.assertFalse(verify_coverage(report, client, ASSETS, VERSION))

    def test_gate_requires_diagram_outcome_and_unchanged_checkout(self):
        def diagram_run(report):
            return next(run for run in report["runs"] if run["case"] == DIAGRAM.name)

        original = good_report("codex")
        missing = deepcopy(original)
        missing["runs"].remove(diagram_run(missing))
        self.assertFalse(verify_coverage(missing, "codex", ASSETS, VERSION))
        unscored = deepcopy(original)
        diagram_run(unscored)["observed"]["reported_fixture_findings"]["diagram_source"] = False
        self.assertFalse(verify_coverage(unscored, "codex", ASSETS, VERSION))
        modified = deepcopy(original)
        diagram_run(modified)["final_candidate_sha256"] = "9" * 64
        self.assertFalse(verify_coverage(modified, "codex", ASSETS, VERSION))

    def test_gate_binds_client_version_and_release_assets(self):
        report = good_report("codex")
        self.assertFalse(verify_coverage(report, "claude", ASSETS, VERSION))
        self.assertFalse(verify_coverage(report, "codex", ASSETS, "0.1.0"))
        self.assertFalse(
            verify_coverage(report, "codex", {**ASSETS, "bundle_sha256": "b" * 64}, VERSION)
        )

    def test_gate_rejects_unobserved_substitute_and_self_attestation(self):
        original = good_report("claude")
        edits = [
            lambda report: report["runs"][0]["observed"]["agents"][0].update(observed_effort=None),
            lambda report: report["runs"][0]["observed"]["agents"][0].update(observed_models=["unknown-model"]),
            lambda report: report["runs"][0]["observed"]["agents"][0].update(completion_observed=False),
            lambda report: report["runs"][0]["observed"].update(peak_bound_from_stream=3),
            lambda report: report["runs"][0]["observed"].update(nested_agent_observed=True),
            lambda report: report["runs"][0]["observed"].update(reroute_observed=True),
            lambda report: report["runs"][0].update(final_candidate_sha256="0" * 64),
            lambda report: report["runs"][-1]["observed"]["reported_fixture_findings"].update(triage_stale=False),
            lambda report: report["runs"][-1]["observed"]["reported_fixture_findings"].update(unexpected_field=True),
            lambda report: report["runs"][2]["observed"].update(verification_command_exit=1),
            lambda report: report["runs"].pop(),
        ]
        for index, edit in enumerate(edits):
            with self.subTest(mutation=index):
                changed = deepcopy(original)
                edit(changed)
                self.assertFalse(verify_coverage(changed, "claude", ASSETS, VERSION))

    def test_unobserved_partial_and_malformed_reports_fail_closed(self):
        self.assertFalse(verify_coverage({}, "codex", ASSETS, VERSION))
        report = good_report("codex")
        report["status"] = "preflight_passed"
        self.assertFalse(verify_coverage(report, "codex", ASSETS, VERSION))


class ReservedReports(unittest.TestCase):
    def test_stale_partial_or_unwritable_destination_stops_before_launch(self):
        import live_coverage as runner
        with tempfile.TemporaryDirectory() as temp, patch.object(runner, "execute", return_value=0) as launch:
            root = Path(temp)
            for obstruction in ("report.json", "report.partial.jsonl", "blocked"):
                with self.subTest(obstruction=obstruction):
                    existing = root / obstruction
                    existing.write_text("preserve")
                    output = (existing if obstruction == "blocked" else root) / "report.json"
                    try:
                        self.assertEqual(runner.main(["--client", "codex", "--live", "--installer", "i",
                                                      "--bundle", "b", "--output", str(output)]), 2)
                        launch.assert_not_called()
                        self.assertEqual(existing.read_text(), "preserve")
                    finally:
                        existing.unlink()


if __name__ == "__main__":
    unittest.main()
