"""Check the two generated clients, cross-skill links and the published roster."""

from io import BytesIO
import json
from pathlib import Path
import re
import shutil
import tempfile
import tomllib
import unittest
from unittest.mock import patch
from xml.etree import ElementTree
from zipfile import ZipFile

import yaml

from tools import build, check_evidence


def header(text):
    return yaml.safe_load(text.split("---\n", 2)[1])


def role_text(files, client, role):
    """Return one role's rendered instructions with whitespace collapsed."""
    raw = files[f"{client}/agents/{build.native(client, role)}{build.role_ext(client)}"].decode()
    if client == "codex":
        raw = tomllib.loads(raw)["developer_instructions"]
    return " ".join(raw.split())


class BundleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.files = build.payload()

    def test_standalone_packages_expose_one_agent_crew_workflow(self):
        routes = {"batch", "clarify", "audit", "test-first"}
        for client in build.PLATFORMS:
            prefix = f"{client}/skills/"
            skills = {path.removeprefix(prefix): data for path, data in self.files.items()
                      if path.startswith(prefix)}
            entries = {path: header(data.decode()) for path, data in skills.items()
                       if path.endswith("/SKILL.md")}
            with self.subTest(client=client, check="entry"):
                self.assertEqual({path: fields["name"] for path, fields in entries.items()},
                                 {"agent-crew/SKILL.md": "agent-crew"})
            with self.subTest(client=client, check="menu"):
                menus = {path: yaml.safe_load(data)["interface"]["display_name"]
                         for path, data in skills.items() if path.endswith("/agents/openai.yaml")}
                expected = {"agent-crew/agents/openai.yaml": "Agent Crew"} if client == "codex" else {}
                self.assertEqual(menus, expected)
            with self.subTest(client=client, check="private routes"):
                self.assertEqual({route for route in routes if f"agent-crew/references/{route}.md" in skills},
                                 routes)
            with self.subTest(client=client, check="retired paths"):
                self.assertEqual({path.split("/")[0] for path in skills}, {"agent-crew"})

    def test_public_router_retains_native_roles_and_can_match_a_request(self):
        self.assertEqual(build.SKILLS, {"agent-crew"})
        self.assertEqual(len(build.roles()), 14)
        codex = yaml.safe_load(self.files["codex/skills/agent-crew/agents/openai.yaml"])
        self.assertIs(codex["policy"]["allow_implicit_invocation"], True)
        claude = header(self.files["claude/skills/agent-crew/SKILL.md"].decode())
        self.assertNotIn("disable-model-invocation", claude)

    def test_test_first_policy_is_shared_by_single_change_batch_and_handoffs(self):
        for client in build.PLATFORMS:
            skill = f"{client}/skills/agent-crew/"
            policy = self.files[skill + "references/test-first.md"].decode()
            for field in ("Red", "Green", "Independent verification", "Verified with exception",
                          "residual risk", "`verifier`"):
                self.assertIn(field, policy)
            self.assertIn(b"](references/test-first.md)", self.files[skill + "SKILL.md"])
            self.assertIn(b"](test-first.md)", self.files[skill + "references/batch.md"])
            for role in ("coder", "coder_pro", "verifier", "reviewer"):
                path = f"{client}/agents/{build.native(client, role)}{build.role_ext(client)}"
                with self.subTest(client=client, role=role):
                    self.assertIn(b"test-first", self.files[path], path)
                    if role in {"coder", "coder_pro"}:
                        instructions = role_text(self.files, client, role)
                        self.assertNotRegex(
                            instructions,
                            r"(?i)\b(?:load that skill|test[- ]first[`']? skill|agent-crew:test-first)\b",
                        )

    def test_shared_review_policy_and_final_role_handoffs(self):
        policy = "references/review-policy.md"
        verdicts = ("Verdict: approve", "Verdict: changes requested", "Verdict: pending")
        profiles = {"balanced": self.files, "premium": build.payload("premium")}
        for profile, files in profiles.items():
            for client in build.PLATFORMS:
                with self.subTest(profile=profile, client=client):
                    skill = f"{client}/skills/agent-crew/"
                    self.assertIn(f"[review policy]({policy})".encode(), files[skill + "SKILL.md"])
                    self.assertIn(b"[review policy](review-policy.md)", files[skill + "references/batch.md"])
                    self.assertIn(b"Stay within the authorized test or fix scope.",
                                  files[skill + "references/test-first.md"])
                    shared = files[skill + policy].decode()
                    risk_role = build.native(client, "risk_reviewer")
                    self.assertIn(f"`{risk_role}`", shared)
                    self.assertNotIn("SKILL.md", shared)
                    entry = files[skill + "references/test-first.md"].decode()
                    self.assertRegex(entry, r"(?i)freeze.*material docs")
                    self.assertRegex(shared, r"separate `reviewer` after verification passes")
                    self.assertIn("neither authored nor reviewed any revision", shared)
                    self.assertRegex(shared, r"Hold model or effort.*rerun as configured.*specific user approval")
                    self.assertRegex(shared, r"Hold delivery.*all required checks and approvals")
                    self.assertRegex(shared, r"Missing.*stale.*conflicting.*Pending")
                    self.assertIn("one plain line", shared)
                    for verdict in verdicts:
                        self.assertIn(f"`{verdict}`", shared)

                    # The ordinary path must carry the limits and tell the reader
                    # when to load the exceptional steps in the installed bundle.
                    self.assertRegex(entry, r"missing entry points.*infeasible red.*waiver.*"
                                            r"\]\(exceptions\.md\)")
                    self.assertIn("](exceptions.md)", shared)
                    self.assertRegex(shared, r"Only the user may explicitly waive.*bounded low-risk Standard.*"
                                             r"genuine red and green.*outside implemented Jira stories")
                    self.assertRegex(shared, r"Never combine.*red exception")
                    self.assertRegex(shared, r"findings.*\]\(findings\.md\)")
                    self.assertRegex(shared, r"Every edit invalidates approvals.*fresh checks and reviews")
                    details = files[skill + "references/findings.md"].decode()
                    for rule in ("unavailable reviewer", "pending", "withdrawal", "original finding",
                                 "evidence disproving", "fresh independent review", "two unsuccessful fixes",
                                 "unattended", "stop", "Pending"):
                        self.assertIn(rule, details)

        for client in build.PLATFORMS:
            ext = build.role_ext(client)
            for role in ("reviewer", "risk_reviewer", "github"):
                with self.subTest(client=client, role=role):
                    path = f"{client}/agents/{build.native(client, role)}{ext}"
                    definition = self.files[path].decode()
                    if role == "github":
                        self.assertIn("coordinator's authorized read-only integration", definition)
                    else:
                        for verdict in verdicts:
                            self.assertIn(f"`{verdict}`", definition)

    def test_four_levels_in_both_native_bundles(self):
        for profile, files in (("balanced", self.files), ("premium", build.payload("premium"))):
            for client in build.PLATFORMS:
                with self.subTest(client=client, profile=profile):
                    skills = f"{client}/skills/"
                    policy = files[skills + "agent-crew/references/review-policy.md"].decode()
                    rows = [line.strip("|").split("|") for line in policy.splitlines()
                            if line.startswith("| ")][2:]
                    pro = build.native(client, "coder_pro")
                    risk = build.native(client, "risk_reviewer")
                    self.assertEqual([
                        (level.strip(), "Coordinator" in owner, re.findall(r"`([\w-]+)`", owner),
                         re.findall(r"`([\w-]+)`", checks))
                        for level, _, owner, checks in rows
                    ], [
                        ("Simple", False, ["coder"], []),
                        ("Standard", False, ["coder"], ["verifier"]),
                        ("Complex", False, [pro], ["verifier", "reviewer"]),
                        ("Critical", False, [pro], ["verifier", "reviewer", risk]),
                    ])
                    self.assertIn("highest applicable", policy)
                    self.assertRegex(policy, r"Behavior changes.*implemented Jira stories.*docs.*Standard")
                    self.assertEqual(rows[0][3].strip(), "Writer self-check")
                    self.assertIn("low-risk", rows[1][1])
                    self.assertIn("uncertain dependencies", rows[2][1])
                    self.assertIn("independent", rows[3][3])
                    for trigger in ("security", "access", "financial", "migrations", "persistent state",
                                    "concurrent writes", "races", "consequential retries", "shared contracts",
                                    "cross-service"):
                        self.assertIn(trigger, rows[3][1].lower())
                    batch = files[skills + "agent-crew/references/batch.md"].decode()
                    self.assertIn("per story", batch)
                    self.assertIn("separate `reviewer`", batch)

    def test_agent_crew_walks_a_change_from_request_to_report(self):
        steps = ["Understand", "Plan", "Implement", "Verify", "Review", "Deliver", "Report"]
        for client in build.PLATFORMS:
            with self.subTest(client=client):
                guide = self.files[f"{client}/skills/agent-crew/SKILL.md"].decode()
                self.assertEqual(re.findall(r"^## (.+)$", guide, re.MULTILINE),
                                 [f"{number}. {step}" for number, step in enumerate(steps, 1)])
                sections = dict(zip(steps, re.split(r"^## .+$", guide, flags=re.MULTILINE)[1:]))
                preamble = guide.split("## 1.")[0]
                self.assertIn("Delegate all patch writing, candidate edits, implementation checks and fixes.", preamble)
                self.assertIn("Infer intent.", preamble)
                self.assertIn("Plan, review, status and explicit no-write requests stay read-only", preamble)
                self.assertIn("[review policy](references/review-policy.md) first", preamble)
                self.assertIn("references/skill-routing.md", preamble)
                self.assertIn("references/assignments.md", preamble)
                risk = build.native(client, "risk_reviewer")
                for step, rules in {
                    "Understand": ("observable criteria", "requirements brief",
                                   "use only a reversible default and disclose it", "Hold unresolved contracts or permissions"),
                    "Plan": ("Review only goes to 5",
                             "Plan only reports", "unrun", "`architect` writes every plan", "Before edits",
                             "[check baseline](references/review.md)", "writer’s self-check on the final candidate",
                             "then 6", "Otherwise show that plan"),
                    "Implement": ("Follow policy ownership", "Use [test-first](references/test-first.md) for behavior changes",
                                  "`debugger`", "before freeze"),
                    "Verify": ("Recheck paths", "freeze", "fresh `verifier`", "same candidate, location",
                               "unless validly waived", "combined review and require approval"),
                    "Review": ("local candidate with full diff", "`github` PR base, head, diff and checks",
                               "No reruns, repairs or delivery", "Missing verification stays pending",
                               "only after verification passes or valid waiver", "`reviewer`",
                               f"`{risk}` for Critical", "implementation owner, then repeat from 4"),
                    "Deliver": ("Hold pending work", "Otherwise leave approved edits locally",
                                "Commit only on request",
                                "Assign authorized worktree and branch operations, commits, pushes and PRs to `github`",
                                "External writes, push, merge, release, deployment and cleanup each require",
                                "specific authorization"),
                    "Report": ("Separate per-behavior status", "candidate checks and decisions", "CI, delivery",
                               "risks and next actions", "Lead with the outcome",
                               "Omit empty parts"),
                }.items():
                    for rule in rules:
                        self.assertIn(rule, sections[step], step)
                proof = self.files[f"{client}/skills/agent-crew/references/test-first.md"].decode()
                before_green = proof.split("**Green.**")[0]
                self.assertIn("Confirm or reuse baseline before edits.",
                              before_green.split("**Red.**")[0])
                self.assertIn("Guard identity through delivery", before_green)
                self.assertIn("Test in place", before_green)
                self.assertIn("isolate mixed or uncertain inputs and repeat green and affected checks there",
                              before_green)

    def test_candidate_has_one_definition(self):
        definition = ("The candidate is the exact content under check: a commit, or a base revision plus "
                      "the listed working-tree changes, including relevant untracked files.")
        policy_definition = ("The candidate is the exact content checked, a commit or base revision "
                             "with listed changes and relevant untracked files.")
        for client in build.PLATFORMS:
            with self.subTest(client=client, path="review-policy.md"):
                self.assertIn(policy_definition,
                              self.files[f"{client}/skills/agent-crew/references/review-policy.md"].decode())
            with self.subTest(client=client, path="review.md"):
                guidance = self.files[f"{client}/skills/agent-crew/references/review.md"].decode()
                self.assertNotIn(policy_definition, guidance)
                self.assertNotIn(definition, guidance)
            for role in build.roles():
                with self.subTest(client=client, role=role):
                    name = build.native(client, role)
                    raw = self.files[f"{client}/agents/{name}{build.role_ext(client)}"].decode()
                    if client == "codex":
                        raw = tomllib.loads(raw)["developer_instructions"]
                    self.assertIn(definition, " ".join(raw.split()))

    def test_repairs_stop_on_one_issue_chain(self):
        for client in build.PLATFORMS:
            findings = self.files[f"{client}/skills/agent-crew/references/findings.md"].decode()
            for phrase in ("counts as the same issue as the finding that repair answered",
                           "remove or narrow that addition", "only if the plan the user saw says so",
                           "one full round of checks and reviews", "report the number of repair rounds",
                           "what each earlier fix changed and why it failed, and what happens if this one fails",
                           "or on the same behavior, counts as the same issue",
                           "If every open finding sits in an addition the criteria do not require",
                           "If that round fails, or in any other case, give the user the open findings and options "
                           "before another attempt"):
                with self.subTest(client=client, phrase=phrase):
                    self.assertIn(phrase, findings)
            guide = self.files[f"{client}/skills/agent-crew/SKILL.md"].decode()
            review = guide.split("## 5. Review")[1].split("## 6.")[0]
            with self.subTest(client=client, section="Review"):
                self.assertIn("After two failed fixes, stop retries.", review)
                self.assertNotIn("report options", review)

    def test_only_blockers_start_another_round(self):
        mark = ("Mark each finding as a blocker or a follow-up. An unmet acceptance criterion or an unrequested "
                "loss of a rule is always a blocker. So is a defect in changed behavior with a concrete failure "
                "scenario, unless it predates the change and the change neither causes nor exposes it. Then report "
                "it as a pre-existing follow-up.")
        for client in build.PLATFORMS:
            for role in ("reviewer", "risk_reviewer", "verifier"):
                with self.subTest(client=client, role=role):
                    self.assertIn(mark, role_text(self.files, client, role))
            findings = self.files[f"{client}/skills/agent-crew/references/findings.md"].decode()
            for phrase in ("resolved, rejected against evidence or listed as a follow-up",
                           "Never list a blocker as a follow-up",
                           "Add no other stage or agent to judge findings again",
                           "stands unless you can name a fault in its setup",
                           "repeat it once, with the setup corrected and the candidate unchanged",
                           "If it passes, the pass replaces only the failed check it repeats. A blocker stays open "
                           "until it is resolved or withdrawn.",
                           "Once every required review approves", "They start no repair, check or review round"):
                with self.subTest(client=client, phrase=phrase):
                    self.assertIn(phrase, findings)
            with self.subTest(client=client, path="agent-crew/SKILL.md"):
                self.assertNotIn("follow-up fixes", self.files[f"{client}/skills/agent-crew/SKILL.md"].decode())

    def test_verifier_scores_only_commands(self):
        for client in build.PLATFORMS:
            text = role_text(self.files, client, "verifier")
            for phrase in ("Give pass or fail only for a check that has a command and an exit status",
                           "Return any other assigned criterion as not verified here, for the review step",
                           "criteria not verified here", "`Verification: blocked` when a check could not run",
                           "A criterion with no command or a check left to CI does not make the line `blocked` when "
                           "at least one assigned check ran",
                           "When none ran, the line is `blocked`, even if every check was left to CI"):
                with self.subTest(client=client, phrase=phrase):
                    self.assertIn(phrase, text)

    def test_docs_writer_lists_reader_cases(self):
        for client in build.PLATFORMS:
            findings = self.files[f"{client}/skills/agent-crew/references/findings.md"].decode()
            for source, text, phrases in (
                ("docs_writer", role_text(self.files, client, "docs_writer"),
                 ("list the reader cases first", "exclude it by name", "the reader cases covered and excluded")),
                ("reviewer", role_text(self.files, client, "reviewer"),
                 ("check every reader case the writer listed",)),
                ("findings.md", findings, ("list of reader cases",)),
            ):
                for phrase in phrases:
                    with self.subTest(client=client, source=source, phrase=phrase):
                        self.assertIn(phrase, text)

    def test_report_reaches_the_coordinator(self):
        for client in build.PLATFORMS:
            for role in build.roles():
                text = role_text(self.files, client, role)
                for phrase in ("hand-back tool", "does not reach the coordinator",
                               "start your report with one plain line",
                               "`Status: done`, `Status: partial` or `Status: blocked`"):
                    with self.subTest(client=client, role=role, phrase=phrase):
                        self.assertIn(phrase, text)

    def test_writers_reread_the_diff_and_name_interpreted_criteria(self):
        for client in build.PLATFORMS:
            for role in ("coder", "coder_pro"):
                text = role_text(self.files, client, role)
                for phrase in ("Before the final checks, reread your own diff. Remove additions that no criterion, "
                               "plan step, project rule or traced failure needs, and leftovers from earlier attempts. "
                               "Keep every case the criteria name.",
                               "Name any criterion you had to interpret and the reading you chose."):
                    with self.subTest(client=client, role=role, phrase=phrase):
                        self.assertIn(phrase, text)

    def test_audit_repeats_the_baseline(self):
        for client in build.PLATFORMS:
            playbook = self.files[f"{client}/skills/agent-crew/references/audit-playbook.md"].decode()
            with self.subTest(client=client):
                self.assertIn("Confirm the result with a repeated measurement. Repeat the baseline too, and treat "
                              "a gain inside its spread as unconfirmed.", playbook)

    def test_audit_scores_a_suite_with_planted_bugs(self):
        for client in build.PLATFORMS:
            playbook = self.files[f"{client}/skills/agent-crew/references/audit-playbook.md"].decode()
            for phrase in ("before reading its tests", "one bug per behavior",
                           "count a miss only when a caller could see the difference",
                           "State in the `coder` assignment that this audit authorizes these bugs in that copy, as an "
                           "exception to its read-only scope and to test-first.",
                           "Discard the copies, keep nothing planted, and report each miss",
                           "The audit writes no tests", "Leave tests intact"):
                with self.subTest(client=client, phrase=phrase):
                    self.assertIn(phrase, playbook)

    def test_ordinary_git_is_the_default_and_isolation_is_explicit(self):
        for client in build.PLATFORMS:
            with self.subTest(client=client):
                prefix = f"{client}/skills/agent-crew/references/"
                guide = self.files[prefix + "review.md"].decode()
                self.assertIn("](direct-git.md)", guide)
                self.assertIn("](isolated-git.md)", guide)
                self.assertLess(guide.index("](direct-git.md)"), guide.index("](isolated-git.md)"))
                for guard in ("Before edits", "staged", "ignored", "mixed ownership",
                              "before and after each check", "and review"):
                    self.assertIn(guard, guide)
                direct = self.files[prefix + "direct-git.md"].decode()
                self.assertNotIn("python3 ", guide + direct)
                self.assertIn("](direct-git.md)", self.files[prefix + "isolated-git.md"].decode())

    def test_handoff_and_commit_safeguards_reach_both_clients(self):
        rules = {
            "assignments.md": ("no history fork or generic substitute", "Await each final result",
                               "one writer per file", "Require red before production edits",
                               "validate exception authority and justification"),
            "operations.md": ("Read back the destination head, PR URL and checks",),
            "direct-git.md": ("For a default or detached checkout use an authorized task branch",),
            "review.md": ("Use project candidate identity if defined", "For clean commits with known inputs",
                          "Keep the real index intact during verification.",
                          "before and after each check", "and review",
                          "Keep isolated commits on a separately authorized task branch",
                          "Never bypass hooks", "the commit is a new candidate."),
            "isolated-git.md": ("original checkout and its staging stay as they are",
                                "Stop if a file mixes", "so the hooks run", "until the user allows its removal"),
        }
        for client in build.PLATFORMS:
            for name, phrases in rules.items():
                text = self.files[f"{client}/skills/agent-crew/references/{name}"].decode()
                for phrase in phrases:
                    with self.subTest(client=client, file=name, phrase=phrase):
                        self.assertIn(phrase, text)

    def test_writing_stages_exclude_the_coordinator(self):
        for client in build.PLATFORMS:
            routing = self.files[f"{client}/skills/agent-crew/references/skill-routes.md"].decode()
            for stage in ("reproduce", "implement", "document", "diagram", "integrate", "deliver"):
                with self.subTest(client=client, stage=stage):
                    row = next(line for line in routing.splitlines() if line.startswith(f"| `{stage}`"))
                    self.assertNotIn("coordinator", row.split("|")[3].casefold())

    def test_standard_handoff_requires_a_review_after_the_rerun(self):
        for client in build.PLATFORMS:
            with self.subTest(client=client):
                routing = self.files[f"{client}/skills/agent-crew/references/skill-routes.md"].decode()
                review = next(line for line in routing.splitlines() if line.startswith("| `review`"))
                self.assertIn("`verifier`", review)
                self.assertIn("Standard", review)
                ext = "toml" if client == "codex" else "md"
                verifier = self.files[f"{client}/agents/verifier.{ext}"].decode()
                if client == "codex":
                    verifier = tomllib.loads(verifier)["developer_instructions"]
                combined = " ".join(verifier.split())
                for rule in ("For Standard work", "explicitly assigned", "genuine red and green", "Jira story",
                             "only after", "full diff", "Verdict: approve",
                             "Verdict: changes requested", "Verdict: pending"):
                    self.assertIn(rule, combined)

    def test_waiver_and_diff_safeguards_reach_both_clients(self):
        for profile in ("balanced", "premium"):
            files = self.files if profile == "balanced" else build.payload(profile)
            for client in build.PLATFORMS:
                def instructions(role):
                    path = f"{client}/agents/{build.native(client, role)}"
                    if client == "codex":
                        return tomllib.loads(files[path + ".toml"].decode())["developer_instructions"]
                    return files[path + ".md"].decode()

                with self.subTest(client=client, profile=profile):
                    policy = files[f"{client}/skills/agent-crew/references/test-first.md"].decode()
                    self.assertIn("Self-verified", policy)
                    self.assertIn("Never weaken expectations.", policy)
                    refs = f"{client}/skills/agent-crew/references/"
                    self.assertIn("neither authored nor reviewed any revision",
                                  files[refs + "review-policy.md"].decode())
                    exceptions = files[refs + "exceptions.md"].decode()
                    for rule in ("Never combine", "minimal stub", "Only the user can explicitly waive",
                                 "Hold implementation unless", "runnable alternative", "follow-up",
                                 "A waiver cannot erase a failed rerun", "no business logic"):
                        self.assertIn(rule, exceptions)
                    story = files[f"{client}/skills/agent-crew/references/batch.md"].decode()
                    self.assertIn("No combined assignment or verifier waiver applies to an implemented Jira story.",
                                  story)
                    self.assertIn(f"Add `{build.native(client, 'risk_reviewer')}` for Critical stories.", story)
                    stub = "no business logic, side effects or change to existing behavior"
                    withdrawal = "withdrawal and a fresh independent review"
                    own = {
                        "coder": ("Only the user can waive that rerun", stub,
                                  "Before editing production code, observe the intended assertion fail"),
                        "coder_pro": (stub, "always require that independent rerun"),
                        "verifier": ("Decline if you authored or previously reviewed any revision of this change.",
                                     "`Verification: pass`", "Do not edit source or tests"),
                        "reviewer": ("Give a final approval only when the assignment includes passing independent "
                                     "verification", "A waiver is valid only from the user", "no red exception",
                                     withdrawal),
                        "risk_reviewer": ("A waiver never covers high risk.", withdrawal),
                        "github": ("Hold writes while the required tool is unavailable",
                                   "The remote head must equal that commit."),
                    }
                    for role in build.roles():
                        body = " ".join(instructions(role).split())
                        self.assertIn("Never revert others' work or reset the checkout", body, role)
                        for rule in ("Do not stage, commit, switch branches or change refs unless the assignment "
                                     "says to.",
                                     "with explicit authorization for the specific action, may modify remote state",
                                     "`Status: done`, `Status: partial` or `Status: blocked`",
                                     "apply the skill text or readable path in the assignment", *own.get(role, ())):
                            self.assertIn(rule, body, role)
                        if role in {"reviewer", "risk_reviewer"}:
                            self.assertIn("request the diff", body, role)
                            self.assertIn("author's summary", body, role)
                        if role == "reviewer":
                            self.assertIn("waiver", body, role)

    def test_archify_runtime_is_pinned_in_shared_addon(self):
        for client in build.PLATFORMS:
            prefix = f"{client}/skills/agent-crew/archify/"
            self.assertNotIn(prefix + "runtime.tar.gz", self.files)
        addons_mod = build._addons_module()
        archify_files = addons_mod.addon_payload("archify")
        self.assertEqual(build.digest(archify_files["runtime.tar.gz"]), build.ARCHIFY_SHA256)
        self.assertIn(build.ARCHIFY_SHA256.encode(), archify_files["bin/archify.mjs"])
        self.assertIn(build.ARCHIFY_SHA256.encode(), archify_files["UPSTREAM.md"])
        with patch.object(Path, "read_bytes", return_value=b"altered"):
            with self.assertRaisesRegex(ValueError, "Archify runtime checksum mismatch"):
                build.addon_assets()

    def test_main_defaults_come_from_the_selected_profile(self):
        for profile in ("balanced", "premium"):
            with self.subTest(profile=profile):
                files = build.payload(profile)
                codex = tomllib.loads(files["settings/codex.toml"].decode())
                claude = json.loads(files["settings/claude.json"])
                gemini = json.loads(files["settings/gemini.json"])
                model, level = build.platform("codex", profile)["main"]
                self.assertEqual(codex, {"model": model, "model_reasoning_effort": level})
                sonnet, effort = build.platform("claude", profile)["main"]
                self.assertEqual(claude, {
                    "model": sonnet, "modelSettings": {sonnet: {"effortLevel": effort}},
                })
                gemini_model, _ = build.platform("gemini", profile)["main"]
                self.assertEqual(gemini, {"model": {"name": gemini_model}})
                expected_main = [
                    f"{client}\t{build.platform(client, profile)['main'][0]}\t"
                    f"{build.platform(client, profile)['main'][1] or '-'}"
                    for client in build.PLATFORMS
                ]
                self.assertEqual(files["settings/main.tsv"].decode().splitlines(), expected_main)
                rule = files["settings/claude-rules.md"].decode()
                self.assertEqual(re.findall(r"^- `([a-z-]+)`$", rule, re.MULTILINE),
                                 [build.native("claude", key) for key in build.roles()])
                self.assertIn("omit `model` and `effort`", rule)
                self.assertEqual(files["settings/merge_settings.py"],
                                 (build.ROOT / "installer/merge_settings.py").read_bytes())

    def test_balanced_claude_model_assignments(self):
        settings = json.loads(self.files["settings/claude.json"])
        self.assertEqual(settings["model"], "claude-sonnet-5-6")
        self.assertEqual(settings["modelSettings"][settings["model"]]["effortLevel"], "high")
        opus_efforts = {
            "architect": "xhigh",
            "coder": "medium",
            "coder-pro": "medium",
            "reviewer": "xhigh",
            "risk-reviewer": "xhigh",
        }
        for name, effort in opus_efforts.items():
            with self.subTest(role=name):
                native_role = header(self.files[f"claude/agents/{name}.md"].decode())
                self.assertEqual((native_role["model"], native_role["effort"]),
                                 ("claude-opus-5-6", effort))

    def test_balanced_codex_luna_assignments(self):
        luna_efforts = {
            "lookup": "low",
            "context_explorer": "high",
            "verifier": "high",
            "jira": "medium",
            "github": "high",
        }
        for name, effort in luna_efforts.items():
            with self.subTest(role=name):
                native_role = tomllib.loads(self.files[f"codex/agents/{name}.toml"].decode())
                self.assertEqual((native_role["model"], native_role["model_reasoning_effort"]),
                                 ("gpt-6-luna", effort))

    def test_optional_openspec_writer_is_a_native_codex_role(self):
        path = build.ROOT / "platforms/codex/optional-agents/openspec_writer.toml"
        self.assertTrue(path.is_file(), "The manual installation needs a native TOML source")
        definition = tomllib.loads(build.read(path))
        self.assertEqual(definition["name"], path.stem)
        self.assertEqual(definition["model"], "gpt-6.3-astra")
        self.assertEqual(definition["model_reasoning_effort"], "xhigh")
        self.assertTrue(definition["description"].strip())
        self.assertTrue(definition["developer_instructions"].strip())

    def test_optional_openspec_writer_is_a_native_claude_role(self):
        path = build.ROOT / "platforms/claude-code/optional-agents/openspec-writer.md"
        self.assertTrue(path.is_file(), "The manual installation needs a native Markdown source")
        text = build.read(path)
        self.assertTrue(text.startswith("---\n"))
        definition = header(text)
        self.assertEqual(definition["name"], path.stem)
        self.assertEqual(definition["model"], "claude-opus-5-6")
        self.assertEqual(definition["effort"], "xhigh")
        self.assertEqual(set(definition["tools"].split(", ")),
                         {"Read", "Glob", "Grep", "Bash", "Write", "Edit"})
        self.assertTrue(definition["description"].strip())
        self.assertTrue(text.split("---\n", 2)[2].strip())

    def test_optional_openspec_writer_stays_out_of_generated_packages(self):
        role = "openspec_writer"
        self.assertNotIn(role, build.roles())
        for profile in ("balanced", "premium"):
            files = self.files if profile == "balanced" else build.payload(profile)
            for client in build.PLATFORMS:
                with self.subTest(profile=profile, client=client):
                    prefix = f"{client}/agents/"
                    names = {Path(path).stem for path in files if path.startswith(prefix)}
                    self.assertEqual(len(names), 14)
                    self.assertNotIn(build.native(client, role), names)
            for path in ("roles.tsv", "manifest.tsv", "settings/claude-rules.md"):
                for name in (b"openspec_writer", b"openspec-writer"):
                    self.assertNotIn(name, files[path], path)

        with ZipFile(BytesIO(build.plugin_archive("v0.0.0", self.files))) as package:
            for path in package.namelist():
                self.assertNotIn(role, path.replace("-", "_"))

    def test_roster_and_metadata_match_the_native_artifacts(self):
        rows = [row.split("\t") for row in self.files["roles.tsv"].decode().splitlines()]
        expected_total = len(build.PLATFORMS) * 14
        self.assertEqual(len(rows), expected_total)
        self.assertEqual(len({(row[0], row[1]) for row in rows}), expected_total)
        for client, name, model, effort, purpose in rows:
            filename = f"{client}/agents/{name}"
            if client == "codex":
                entry = tomllib.loads(self.files[filename + ".toml"].decode())
                self.assertEqual(entry["model_reasoning_effort"], effort)
                if name == "jira_writer":
                    self.assertIs(entry["features"]["shell_tool"], False)
            elif client == "claude":
                self.assertNotIn("_", name)
                entry = header(self.files[filename + ".md"].decode())
                self.assertEqual(entry["effort"], effort)
                self.assertNotIn("Agent", entry["tools"])
                if name in {"jira-writer", "risk-reviewer", "reviewer"}:
                    self.assertFalse({"Bash", "Write", "Edit"} & set(entry["tools"].split(", ")))
            else:
                self.assertNotIn("_", name)
                entry = header(self.files[filename + ".md"].decode())
                self.assertEqual(effort, "-")
                self.assertNotIn("effort", entry)
            self.assertEqual((entry["name"], entry["model"], entry["description"]),
                             (name, model, purpose))
        for client in build.PLATFORMS:
            self.assertEqual(
                self.files[f"{client}/skills/agent-crew/references/roles.tsv"].decode(),
                # Another client can load the three new clients' copies, so those hold every row.
                "".join("\t".join(row) + "\n" for row in rows
                        if row[0] == client or client in build.SHARED_CLIENTS),
            )

    def test_guides_state_the_archive_limits_and_every_target(self):
        release = build.read(build.ROOT / "docs/release.md")
        for limit in (check_evidence.MAX_ARCHIVE, check_evidence.MAX_EXPANDED):
            self.assertIn(f"{limit:,}", release)
        self.assertNotIn("both pinned runtimes", release)
        options = re.findall(r"^\| `--target.*$", build.read(build.ROOT / "docs/install.md"), re.MULTILINE)
        self.assertEqual(len(options), 1)
        for target in (*build.PLATFORMS, "all"):
            with self.subTest(target=target):
                self.assertRegex(options[0], rf"\b{target}\b")

    def test_each_native_role_uses_its_dedicated_prompt(self):
        role_dir = build.ROOT / "roles"
        catalog = build.roles()
        common = (role_dir / "common.md").read_text(encoding="utf-8").strip()
        self.assertEqual({path.stem for path in role_dir.glob("*.md")}, {"common", *catalog})
        self.assertTrue(common)
        prompts = {}
        for role in catalog:
            body = (role_dir / f"{role}.md").read_text(encoding="utf-8").strip()
            headings = ["## Approach", "## Boundaries"]
            if role == "github":
                headings.append("## Local Git")
            self.assertEqual(re.findall(r"^#{1,6} .+$", body, re.MULTILINE),
                             [*headings, "## Handoff"], role)
            self.assertTrue(body.partition("\n## Approach\n")[0].strip(), role)
            prompts[role] = body
        self.assertEqual(len(set(prompts.values())), len(prompts))
        self.assertNotEqual(prompts["coder"], prompts["coder_pro"])
        boundaries = prompts["coder"].split("## Boundaries")[1].split("## Handoff")[0]
        for decision in ("shared contract", "same owner", "stop", "`coder_pro`"):
            self.assertIn(decision, " ".join(boundaries.lower().split()))

        for profile in ("balanced", "premium"):
            files = self.files if profile == "balanced" else build.payload(profile)
            for client in ("codex", "claude"):
                names = {role: role.replace("_", "-") if client == "claude" else role
                         for role in catalog}
                suffix = "md" if client == "claude" else "toml"
                prefix = f"{client}/agents/"
                self.assertEqual({path for path in files if path.startswith(prefix)},
                                 {f"{prefix}{name}.{suffix}" for name in names.values()})
                settings = build.platform(client, profile)
                for role, name in names.items():
                    with self.subTest(profile=profile, client=client, role=role):
                        source = f"{common}\n\n{prompts[role]}\n"
                        expected = re.sub(r"`([a-z][a-z0-9_]*)`",
                                          lambda match: f"`{names.get(match[1], match[1])}`",
                                          source)
                        model, effort = settings["assignments"][role]
                        raw = files[f"{prefix}{name}.{suffix}"].decode()
                        if client == "claude":
                            entry = header(raw)
                            body = raw.split("---\n", 2)[2].removeprefix("\n")
                            self.assertEqual(entry["effort"], effort)
                            self.assertEqual(entry["tools"], settings["tools"][catalog[role]["capability"]])
                            if role == "jira_writer":
                                self.assertEqual(entry["tools"], "Read")
                        else:
                            entry = tomllib.loads(raw)
                            body = entry["developer_instructions"]
                            self.assertEqual(entry["model_reasoning_effort"], effort)
                            features = {"shell_tool": False, "apps": False, "plugins": False}
                            self.assertEqual(entry.get("features"), features if role == "jira_writer" else None)
                        self.assertEqual(body, expected)
                        self.assertEqual(entry["name"], name)
                        self.assertEqual(entry["description"], catalog[role]["description"])
                        self.assertEqual(entry["model"], model)

    def test_shared_instructions_are_resolved_for_each_client(self):
        for client in build.PLATFORMS:
            rendered = "\n".join(data.decode() for name, data in self.files.items()
                                 if name.startswith(client + "/skills/") and name.endswith(".md"))
            for role in build.roles():
                self.assertIn(f"`{build.native(client, role)}`", rendered)
                if build.PLATFORM_SPECS[client].role_style == "kebab" and "_" in role:
                    self.assertNotIn(f"`{role}`", rendered)

    def test_manifest_covers_each_file_and_only_the_release_inputs(self):
        manifest = {path: digest for digest, path in (line.split("\t")
                    for line in self.files["manifest.tsv"].decode().splitlines())}
        self.assertEqual(manifest, {path: build.digest(data) for path, data in self.files.items()
                                    if path != "manifest.tsv"})
        for name, contents in self.files.items():
            self.assertNotIn(b"/Users/", contents, name)
            self.assertNotIn(b"/home/runner/", contents, name)
            self.assertNotIn(b"PRIVATE KEY-----", contents, name)

    def test_both_profiles_include_exact_project_license_and_one_digest(self):
        for profile in ("balanced", "premium"):
            with self.subTest(profile=profile):
                files = build.payload(profile)
                self.assertIn("LICENSE", files.keys())
                license_bytes = (build.ROOT / "LICENSE").read_bytes()
                self.assertIn(b"MIT License\n", license_bytes)
                self.assertIn(b"Copyright (c) 2026 Pavlo Belevtsev", license_bytes)
                self.assertEqual(files["LICENSE"], license_bytes)
                rows = files["manifest.tsv"].decode().splitlines()
                self.assertEqual([row for row in rows if row.endswith("\tLICENSE")],
                                 [f"{build.digest(license_bytes)}\tLICENSE"])
                self.assertIn("[MIT License](LICENSE)", build.read(build.ROOT / "README.md"))

    def test_premium_is_evaluation_only_and_preserves_shared_text(self):
        baseline = build.payload("premium")
        self.assertEqual(baseline.keys(), self.files.keys())
        for name, contents in self.files.items():
            if name.endswith("SKILL.md"):
                self.assertEqual(contents, baseline[name])
        worker = "codex/agents/coder.toml"
        self.assertNotEqual(self.files[worker], baseline[worker])
        self.assertEqual(build.platform("codex")["assignments"]["coder"],
                         ["gpt-6.2-sol", "xhigh"])
        self.assertEqual(build.platform("claude")["assignments"]["coder"],
                         ["claude-opus-5-6", "medium"])

    def test_bad_versions_and_broken_links_are_rejected(self):
        with tempfile.TemporaryDirectory() as dest:
            for version in ["../main", "latest", "v1.0.0\n", "v0.1.2+draft", "v1.00.1"]:
                with self.assertRaises(ValueError):
                    build.build(version, Path(dest), "balanced")
            self.assertEqual(list(Path(dest).iterdir()), [])
        original = build.read
        with patch.object(build, "read", side_effect=lambda p: original(p) + (
                "\n[broken](references/absent.md)" if p.name == "SKILL.md" else "")):
            with self.assertRaisesRegex(ValueError, "broken reference"):
                build.payload()

    def test_archify_handoff_is_native_to_each_client(self):
        for client in build.PLATFORMS:
            role = build.native(client, "diagram_writer")
            suffix = "toml" if client == "codex" else "md"
            definition = self.files[f"{client}/agents/{role}.{suffix}"].decode()
            self.assertIn("Archify", definition)
            self.assertIn(".archify.json", definition)
            self.assertIn("export-svg", definition)
            self.assertIn("no native PNG export", definition)
            self.assertIn("outstanding", definition)
            self.assertNotIn("HTML, SVG and PNG outputs", definition)
            self.assertIn("absolute paths", definition)
            self.assertIn("assignment", definition)
            self.assertNotIn("installed `archify` skill", definition)
            coding_team = f"{client}/skills/agent-crew/"
            self.assertIn(coding_team + "references/archify.md", self.files)
            guide = self.files[coding_team + "references/archify.md"].decode()
            self.assertFalse(guide.startswith("---\n"))
            self.assertIn('node "<cli>" export-svg <type> <source.archify.json> <output.svg>', guide)
            self.assertIn("no native PNG export", guide)
            self.assertNotIn("bin/export-svg.mjs", guide)
            self.assertIn("addons/archify/bin/archify.mjs", guide)
            entry = self.files[coding_team + "SKILL.md"].decode()
            operations = self.files[coding_team + "references/operations.md"].decode()
            for instructions in (entry, operations):
                self.assertIn(f"`{role}`", instructions)
                self.assertNotIn("`archify`", instructions)
            self.assertIn("](references/assignments.md)", entry)
            assignments = self.files[coding_team + "references/assignments.md"].decode()
            self.assertIn("For GitHub, Jira, docs or diagrams read [operations](operations.md).", assignments)
            self.assertIn("](archify.md)", operations)
            self.assertIn("addons/archify/bin/archify.mjs", operations)
            self.assertIn("absolute path", operations)
            writer = build.native(client, "docs_writer")
            self.assertIn(f"`{role}`", self.files[f"{client}/agents/{writer}.{suffix}"].decode())

    def test_draft_only_diagram_work_cannot_write_or_render(self):
        boundary = ("For draft-only or read-only work, return a draft in the response "
                    "without writing files or running a renderer.")
        for client in build.PLATFORMS:
            guide = self.files[f"{client}/skills/agent-crew/references/archify.md"].decode()
            for source, content in (("role", role_text(self.files, client, "diagram_writer")),
                                    ("guide", guide)):
                with self.subTest(client=client, source=source):
                    introduction = " ".join(content.split()).partition("For rendering")[0]
                    self.assertIn(boundary, introduction)

    def test_readme_is_current(self):
        readme = build.read(build.ROOT / "README.md")
        self.assertIn(build.roster(), readme)
        version = build.read(build.ROOT / "VERSION").strip()
        self.assertTrue(build.VERSION.fullmatch(version))

    def assert_public_guide(self, tag, readme, guide):
        self.assertRegex(tag, rf"^{build.VERSION.pattern}$")
        releases = "https://github.com/belevtsev/agent-crew/releases"
        self.assertIn(releases + "/latest/download/install.sh", readme)
        self.assertIn(f"published {tag} installer", guide)
        curl = next((line for line in guide.splitlines() if line.startswith("curl ")), "")
        self.assertIn(f"{releases}/download/{tag}/install.sh", curl.split())
        # v2.3.0 shipped the Archify skill before the renderer moved into Coding Team.
        skills, roles = set(build.SKILLS), len(build.roles())
        if tag == "v2.3.0":
            skills = {"coding-team", "coding-teams", "team-audit", "archify", "test-first", "clarify"}
            roles = 14
        noun = "skill" if len(skills) == 1 else "skills"
        self.assertIn(f"The published [{tag} release]({releases}/tag/{tag}) includes "
                      f"**{len(skills)} {noun} and {roles} roles** per client.", readme)
        self.assert_skill_inventory(guide, f"The public {tag} release installs", skills, roles)

    def assert_skill_inventory(self, guide, label, skills, roles):
        inventories = re.findall(rf"^{re.escape(label)} (.+?) plus (\d+) native specialist roles\b",
                                 guide, re.MULTILINE)
        self.assertEqual(len(inventories), 1, label)
        names, count = inventories[0]
        self.assertCountEqual(re.findall(r"`([a-z-]+)`", names), skills)
        self.assertEqual(int(count), roles)

    def assert_checkout_guide(self, readme, guide):
        workflows, heading, _ = readme.partition("## Install or update")
        self.assertTrue(heading)
        roles = len(build.roles())
        self.assertCountEqual(re.findall(r"\(skills/([a-z-]+)/SKILL\.md\)", workflows), build.SKILLS)
        self.assertIn(f"Builds from this checkout include **1 skill and {roles} roles** per client.", readme)
        self.assert_skill_inventory(guide, "The standalone installer built from this checkout installs",
                                    build.SKILLS, roles)

    def test_install_guide_starts_with_the_published_installer(self):
        self.assert_public_guide(build.read(build.ROOT / "PUBLISHED_VERSION").strip(),
                                 build.read(build.ROOT / "README.md"),
                                 build.read(build.ROOT / "docs/install.md"))

    def test_integrated_codex_roles_come_from_the_same_checkout(self):
        guide = build.read(build.ROOT / "docs/install.md")
        tag = build.read(build.ROOT / "PUBLISHED_VERSION").strip()
        published, integrated = guide.split("\n## Agent Crew with visualization\n", 1)
        published = published.split("\n## Codex release marketplace\n", 1)[1]
        integrated = integrated.split("\n## ", 1)[0]
        self.assertIn("](#match-the-native-roles-to-the-plugin)", published)
        self.assertIn(f"/releases/tag/{tag})", published)
        self.assertNotIn("](#match-the-native-roles-to-the-plugin)", integrated)

        heading = "\n### Install matching Codex roles from this checkout\n"
        self.assertIn(heading, integrated)
        role_setup = integrated.split(heading, 1)[1].split("\n### ", 1)[0]
        for section in ("Register the marketplace and install the plugin", "Replace or remove the plugin"):
            instructions = integrated.split(f"\n### {section}\n", 1)[1].split("\n### ", 1)[0]
            self.assertIn("](#install-matching-codex-roles-from-this-checkout)", instructions)
        self.assertIn("same checkout", role_setup)
        self.assertRegex(" ".join(role_setup.split()), r"even (?:if|when)[^.]*version")
        self.assertIn('python3 tools/build.py --version "$(cat VERSION)" --output "$PWD/dist-integrated/codex-roles"',
                      role_setup)
        commands = re.findall(r'^sh "([^"\n]+/install\.sh)" --target codex --roles-only '
                              r'--bundle "([^"\n]+/agent-crew\.tar\.gz)"( --dry-run| --check)?$',
                              role_setup, re.MULTILINE)
        self.assertEqual([option.strip() for _, _, option in commands], ["--dry-run", "", "--check"])
        for installer, bundle, _ in commands:
            self.assertEqual(installer.removesuffix("/install.sh"), bundle.removesuffix("/agent-crew.tar.gz"))

    def test_integrated_codex_rollback_restores_roles_before_marketplace_removal(self):
        guide = build.read(build.ROOT / "docs/install.md")
        integrated = guide.split("\n## Agent Crew with visualization\n", 1)[1].split("\n## ", 1)[0]
        replace = integrated.split("\n### Replace or remove the plugin\n", 1)[1].split("\n### ", 1)[0]
        before, command, after = replace.partition("\ncodex plugin marketplace remove agent-crew\n")
        self.assertTrue(command)
        rollback = re.findall(r'^sh "\$roles_dir/install\.sh" --target codex --rollback( --dry-run)?$',
                              before, re.MULTILINE)
        self.assertEqual(rollback, [" --dry-run", ""])
        guidance = " ".join(before.split())
        self.assertIn("If you updated native Codex roles and want to return to the previous plugin", guidance)
        self.assertIn("same Codex profile and installer state directory", guidance)
        self.assertIn("Confirm the preview identifies the role update you intend to undo", guidance)
        self.assertIn("register the saved marketplace source and reinstall its plugin", after)

    def test_published_workflow_guidance_is_labeled(self):
        readme = build.read(build.ROOT / "README.md")
        roles = build.read(build.ROOT / "docs/roles.md")
        heading = "### Verification and review\n"
        self.assertIn(heading, readme)
        workflow = readme.split(heading, 1)[1].split("\n### ", 1)[0]
        for heading in ("**A waiver is narrow.**", "**Review follows risk.**"):
            with self.subTest(heading=heading):
                self.assertIn(heading, workflow)
        self.assertIn("skill instructions", workflow)
        self.assertIn("agent compliance", workflow)
        verifier = next(line for line in roles.splitlines() if line.startswith("- [`verifier`]"))
        self.assertRegex(verifier, r"test-first instructions.+bounded low-risk waiver")
        self.assertNotIn("checkout candidate", verifier)

    def test_docs_describe_repair_stops_and_check_owners(self):
        for path, phrases in {"docs/workflows.md": ("counts as the same issue", "remove or narrow",
                                                    "writer runs the focused check",
                                                    "the affected suites and project checks if it gets none",
                                                    "with the outcome, then give the status of each behavior",
                                                    "a blocker or a failed check starts another round"),
                              "docs/roles.md": ("who runs each check", "not verified here, for the review step",
                                                "reader cases",
                                                "marks each finding as a blocker or a follow-up"),
                              "docs/live-evaluation.md": ("A custom file runs one case per session and rejects "
                                                          "`--limit 2`",)}.items():
            text = " ".join(build.read(build.ROOT / path).split())
            for phrase in phrases:
                with self.subTest(path=path, phrase=phrase):
                    self.assertIn(phrase, text)

    def test_install_guide_distinguishes_rollback_diagnostics_and_version_risks(self):
        guide = build.read(build.ROOT / "docs/install.md")
        recovery = guide.split("## Backups and recovery\n", 1)[1].split("\n### ", 1)[0]
        self.assertIn("identifies the verified pre-install backup", recovery)
        self.assertIn("sensitive settings", recovery)
        self.assertIn("symlinked home directory", guide)
        self.assertIn("An older installer can downgrade", guide)

    def test_visualizer_docs_give_the_command_that_turns_recording_off_without_the_plugin(self):
        label = "com.belevtsev.agent-crew.office.<client>"
        command = ('"$HOME/.local/state/agent-crew-office/<client>/crew" disable --client <client> '
                   "--delete-recordings")
        for path in ("docs/install.md", "docs/visualizer.md"):
            guide = build.read(build.ROOT / path)
            with self.subTest(path=path):
                self.assertIn(command, guide)
                self.assertIn(f"launchctl bootout gui/$(id -u)/{label}", guide)

    def test_install_guide_repeats_the_claude_rollback_until_nothing_is_managed(self):
        guide = build.read(build.ROOT / "docs/install.md")
        switch = guide.split("### Register the marketplace and install the plugin\n", 1)[1]
        switch = " ".join(switch.split("\n```", 1)[0].split())
        self.assertIn('until the installer reports "There is no managed claude installation to roll back"', switch)
        self.assertIn("`--replace`", switch)

    def test_project_mit_notice_distinguishes_the_v1_1_0_artifacts(self):
        readme = build.read(build.ROOT / "README.md")
        notice = readme.split("## License\n", 1)[1]
        self.assertIn("[MIT License](LICENSE)", notice)
        self.assertIn("including the project-owned material in the original Agents v1.1.0 release", notice)
        self.assertIn("The v1.1.0 tag and release archive omitted the `LICENSE` file", notice)
        self.assertIn("[upstream licenses and notices]", notice)

    def test_story_diagram_export_identifies_link_checks_as_verification(self):
        diagrams = build.ROOT / "docs/diagrams"
        source = json.loads(build.read(diagrams / "stories.archify.json"))
        svg = ElementTree.parse(diagrams / "stories.svg").getroot()
        self.assertEqual(svg.get("data-animation"), "trace")
        link_check = next(node for node in source["nodes"] if node["sublabel"] == "link-checks")
        self.assertEqual(link_check["label"], "Verify EX-13")
        rendered = svg.find(f".//*[@data-node-id='{link_check['id']}']")
        self.assertIsNotNone(rendered)
        self.assertEqual(rendered.get("data-node-label"), link_check["label"])
        self.assertEqual(rendered.get("data-node-sublabel"), link_check["sublabel"])
        self.assertEqual(
            {(path.get("data-edge-from"), path.get("data-edge-to"), path.get("data-edge-label"))
             for path in svg.findall(".//{http://www.w3.org/2000/svg}path[@data-edge-from]")},
            {(edge["from"], edge["to"], edge["label"]) for edge in source["edges"]},
        )

    def test_publication_requires_a_coordinated_docs_update(self):
        tag = "v2.3.1"
        releases = "https://github.com/belevtsev/agent-crew/releases"
        roles = len(build.roles())
        summary = f"**1 skill and {roles} roles**"
        readme = (f"The published [{tag} release]({releases}/tag/{tag}) includes {summary} per client.\n"
                  f"## Install or update\n{releases}/latest/download/install.sh")
        names = ", ".join(f"`{name}`" for name in build.SKILLS)
        guide = (f"Download the published {tag} installer\n"
                 f"curl -fsSL {releases}/download/{tag}/install.sh\n"
                 f"The public {tag} release installs {names} plus {roles} native specialist roles.")
        self.assert_public_guide(tag, readme, guide)
        for reason, stale in {
            "download for the old tag": guide.replace("/download/" + tag, "/download/v0.0.1"),
            "missing skill": guide.replace(names, ""),
            "duplicate skill": guide.replace(names, f"{names}, {names}"),
            "retired skill": guide.replace(names, f"{names}, `archify`"),
            "wrong role count": guide.replace(f"plus {roles}", "plus 0"),
        }.items():
            with self.subTest(reason=reason), self.assertRaises(AssertionError):
                self.assert_public_guide(tag, readme, stale)
        with self.assertRaises(AssertionError):
            self.assert_public_guide("v0.0.2", readme, guide)
        for reason, stale in {
            "stale release link": readme.replace(f"/tag/{tag}", "/tag/v0.0.1"),
            "stale release count": readme.replace(summary, f"**{len(build.SKILLS) + 1} skills and {roles} roles**"),
            "missing latest download": readme.replace("/latest/download/install.sh", ""),
        }.items():
            with self.subTest(reason=reason), self.assertRaises(AssertionError):
                self.assert_public_guide(tag, stale, guide)

    def test_checkout_count_matches_the_actual_skill_inventory(self):
        readme = build.read(build.ROOT / "README.md")
        guide = build.read(build.ROOT / "docs/install.md")
        self.assert_checkout_guide(readme, guide)
        summary = "Builds from this checkout include **1 skill"
        checkout = "The standalone installer built from this checkout installs"
        for reason, stale_readme, stale_guide in (
            ("wrong checkout count", readme.replace(summary, "Builds from this checkout include **0 skills"), guide),
            ("missing checkout link", readme.replace("(skills/agent-crew/SKILL.md)", ""), guide),
            ("retired skill in checkout inventory", readme, guide.replace(checkout, f"{checkout} `archify`,")),
            ("duplicate skill in checkout inventory", readme, guide.replace(checkout, f"{checkout} `agent-crew`,")),
        ):
            with self.subTest(reason=reason), self.assertRaises(AssertionError):
                self.assert_checkout_guide(stale_readme, stale_guide)

    def test_documentation_links(self):
        pages = [build.ROOT / "README.md", build.ROOT / "SECURITY.md", *(build.ROOT / "docs").glob("*.md")]
        for page in pages:
            for rel in re.findall(r"\]\((?!https?://)([^)#]+)", build.read(page)):
                with self.subTest(page=page.name, link=rel):
                    self.assertTrue((page.parent / rel).is_file())

    def test_documented_role_tools_match_the_catalog(self):
        guide = build.read(build.ROOT / "docs/tools.md")
        rows = re.findall(r"^\| (\w+) \| ([^|\n]+) \| ([^|\n]+) \|$", guide, re.MULTILINE)
        roles = build.roles()
        tools = build.platform("claude")["tools"]
        documented = {}
        for label, names, access in rows:
            capability = label.lower()
            if capability not in tools:
                continue
            self.assertEqual(re.findall(r"`([^`]+)`", access), tools[capability].split(", "))
            for role in re.findall(r"`([^`]+)`", names):
                self.assertNotIn(role, documented)
                documented[role] = capability
        self.assertEqual(documented, {role: spec["capability"] for role, spec in roles.items()})


class RoleSourceTests(unittest.TestCase):
    def test_invalid_role_metadata_is_rejected(self):
        description = 'description = "Make a bounded edit."\n'
        capability = 'capability = "edit"\n'
        cases = {
            "alias": ("coder", description + capability + 'instructions = "architect"\n'),
            "invalid name": ('"bad-name"', description + capability),
            "reserved name": ("common", description + capability),
            "missing description": ("coder", capability),
            "blank description": ("coder", 'description = " "\n' + capability),
            "invalid description type": ("coder", "description = 3\n" + capability),
            "invalid capability": ("coder", description + 'capability = "unknown"\n'),
        }
        for case, (name, fields) in cases.items():
            with self.subTest(case=case), patch.object(build, "read", return_value=f"[{name}]\n{fields}"):
                with self.assertRaisesRegex(ValueError, "invalid role metadata"):
                    build.roles()

    def test_invalid_prompt_files_are_rejected_by_the_build(self):
        with tempfile.TemporaryDirectory() as dest:
            root = Path(dest).resolve()
            shutil.copyfile(build.ROOT / "LICENSE", root / "LICENSE")
            for directory in ("roles", "platforms", "skills", "installer"):
                shutil.copytree(build.ROOT / directory, root / directory)
            source = root / "roles/architect.md"
            original = source.read_bytes()
            other = root / "roles/coder.md"
            cases = {
                "empty": (" \n", "empty role prompt: architect"),
                "duplicate": (other.read_text(encoding="utf-8") + "\n", "duplicate role prompt"),
                "missing": (None, "missing role prompt: architect"),
                "symlink": (other, "not a local source file"),
            }
            with patch.object(build, "ROOT", root):
                for case, (replacement, error) in cases.items():
                    with self.subTest(case=case):
                        source.unlink()
                        try:
                            if isinstance(replacement, Path):
                                source.symlink_to(replacement)
                            elif replacement is not None:
                                source.write_text(replacement, encoding="utf-8")
                            with self.assertRaisesRegex(ValueError, error):
                                build.payload()
                        finally:
                            source.unlink(missing_ok=True)
                            source.write_bytes(original)


if __name__ == "__main__":
    unittest.main()
