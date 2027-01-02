"""Check the two main reports from an optional local model comparison.

Run from the approved checkout:

    python3 tools/check_evidence.py --reports DIR --candidate DIR --baseline DIR \
        --commit SHA --output FILE

The reports are codex.json and claude.json from tools/live_eval.py --suite full.
Both asset directories contain install.sh and agent-crew.tar.gz. CI runs the
offline suite separately. This command reads reports and assets without
launching native clients, consulting authentication or accessing the network.

Exit 0 means accepted evidence for these exact assets and the caller's tested
commit. Exit 2 means missing, inconsistent, failed or incomplete evidence.
The output contains only fixed failure codes, commit and asset hashes, and
per-client comparison summaries. API USD and standard Codex credits are
usage estimates calculated in their own units. Use the approved commit and
reports from a trusted source. Publication does not consume these reports.
"""

from __future__ import annotations

import argparse
from collections import Counter
from contextlib import contextmanager
from decimal import Decimal
import gzip
import hashlib
import importlib.util
from io import BytesIO
import json
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
import tarfile
import tomllib
import zlib

if __package__:
    from . import build
    from .accounting import COST, previous_spend, reprice_codex
    from .activity import measured_peak
    from .live_cases import PUBLIC_SKILL, correct_fixture_facts
    from .provenance import COMMIT, producer
else:
    import build
    from accounting import COST, previous_spend, reprice_codex
    from activity import measured_peak
    from live_cases import PUBLIC_SKILL, correct_fixture_facts
    from provenance import COMMIT, producer


ROOT = Path(__file__).resolve().parents[1]
CLIENTS = {"codex": "codex", "claude": "claude-code"}
SKILLS = {PUBLIC_SKILL}
SHA256 = re.compile(r"[0-9a-f]{64}")
VERSION = re.compile(r"\d+\.\d+\.\d+(?:[-.][a-zA-Z0-9.-]+)?")
BUNDLE_FILES = {"installer_sha256": "install.sh", "bundle_sha256": "agent-crew.tar.gz"}
MAX_ARCHIVE = 2_000_000
MAX_EXPANDED = 8_000_000
MAX_MEMBER = 1_000_000
TRIALS = {"standard": 3, "high-risk": 3, "jira-read": 1}
COMMON_CHECKS = {
    "native_turn", "root.model", "root.effort", "checkout_scope",
    "no_model_substitution", "concurrent_children", "no_nested_children",
}
IMPLEMENTATION_CHECKS = {
    "known_failure_reproduced", "fixture_behavior", "native_verification_command",
    "test_first_red", "test_first_green", "independent_verification", "worker_routing",
}
TEST_FIRST_EVENTS = ("red_event", "worker_event", "green_event", "verifier_event")
TEST_FIRST_FIELDS = {
    *TEST_FIRST_EVENTS, "verifier_completed_event", "red_candidate_sha256", "red_exit",
    "verifier_candidate_sha256", "verifier_exit", "attempts", "correction_count", "withdrawals", "false_blockers",
}
ATTEMPT_FIELDS = {
    "verifier_id", "green_started_event", "green_event", "green_candidate_sha256",
    "verifier_candidate_sha256", "verifier_exit", "command_green", "command_event", "command_completed_event",
}
CASE_ROLES = {
    "standard": {"coder", "verifier", "reviewer"},
    "high-risk": {"coder_pro", "verifier", "reviewer", "risk_reviewer"},
    "jira-read": {"jira"},
    "audit": {"reviewer"},
}
INSTALL_SCOPES = {"isolated_user_install", "project_install_with_separate_auth_scope"}
AUTH_FOR_INSTALL = {
    "isolated_user_install": {"env"},
    "project_install_with_separate_auth_scope": {"profile", "project"},
}


class InvalidEvidence(Exception):
    """A sanitized gate rejection."""


def require(condition: bool, code: str) -> None:
    if not condition:
        raise InvalidEvidence(code)


def native(client: str, role: str) -> str:
    return role.replace("_", "-") if client == "claude" else role


def read_toml(path: Path) -> dict:
    with path.open("rb") as stream:
        return tomllib.load(stream)


def source_roles() -> dict:
    result = {}
    baseline = read_toml(ROOT / "evals" / "premium.toml")
    for client, location in CLIENTS.items():
        settings = read_toml(ROOT / "platforms" / location / "config.toml")
        result[client] = {}
        for variant in ("balanced", "premium"):
            pairs = dict(settings["assignments"])
            main = settings["main"]
            if variant == "premium":
                pairs.update({role: pair for role, pair in baseline[client].items() if role != "main"})
                main = baseline[client]["main"]
            result[client][variant] = (
                tuple(main),
                {native(client, role): {"model": pair[0], "effort": pair[1]} for role, pair in pairs.items()},
            )
    return result


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def outside_checkout(*paths: Path) -> None:
    require(all(not path.resolve().is_relative_to(ROOT.resolve()) for path in paths), "release_path")


def release_producer(commit: str, *paths: Path) -> dict:
    require(COMMIT.fullmatch(commit) is not None, "commit_sha")
    identity = producer(ROOT)
    require(identity["producer_commit"] == commit, "producer_commit")
    outside_checkout(*paths)
    try:
        # Status can silently skip assume-unchanged (lowercase) and
        # skip-worktree (S) entries. Require ordinary tracked files throughout.
        index = subprocess.check_output(
            ["git", "--no-optional-locks", "ls-files", "-v", "-z"],
            cwd=ROOT, stderr=subprocess.DEVNULL, timeout=30,
        )
        require(all(entry.startswith(b"H ") for entry in index.split(b"\0") if entry), "checkout_dirty")
        dirty = subprocess.check_output(
            ["git", "--no-optional-locks", "status", "--porcelain", "--untracked-files=all",
             "--ignore-submodules=none"], cwd=ROOT, stderr=subprocess.DEVNULL, timeout=30,
        )
        require(not dirty, "checkout_dirty")
    except subprocess.SubprocessError:
        raise InvalidEvidence("checkout_unavailable") from None
    return identity


@contextmanager
def revision_builder(commit: str | None):
    if commit is None:
        yield build
        return
    # Do not rebuild from a potentially stale checkout, ignored files, or the index.
    with TemporaryDirectory(prefix="agent-crew-source-") as temporary:
        source = Path(temporary)
        outside_checkout(source)
        try:
            archive = subprocess.check_output(
                ["git", "archive", "--format=tar", commit], cwd=ROOT,
                stderr=subprocess.DEVNULL, timeout=30,
            )
        except subprocess.SubprocessError:
            raise InvalidEvidence("checkout_unavailable") from None
        with tarfile.open(fileobj=BytesIO(archive), mode="r:") as tree:
            for entry in tree:
                require(entry.isdir() or entry.isfile(), "checkout_entry")
                tree.extract(entry, source, filter="data")
        # Load the revision's builder with its own ROOT. The working copy never
        # supplies ignored or untracked inputs to the deterministic build.
        spec = importlib.util.spec_from_file_location("reviewed_build", source / "tools/build.py")
        builder = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(builder)
        yield builder


def read_assets(directory: Path, settings: dict, variant: str, builder=build) -> dict:
    files = {kind: directory / name for kind, name in BUNDLE_FILES.items()}
    for kind, path in files.items():
        limit = MAX_ARCHIVE if kind == "bundle_sha256" else MAX_MEMBER
        require(not path.is_symlink() and path.is_file() and 0 < path.stat().st_size <= limit,
                "asset_file_size")
    hashes = {kind: digest(path) for kind, path in files.items()}
    # Bound decompression before tarfile processes any extended headers. Never
    # Bound decompression before tarfile processes any extended headers. Never extract a path.
    with gzip.open(files["bundle_sha256"], "rb") as stream:
        payload = stream.read(MAX_EXPANDED + 1)
    require(len(payload) <= MAX_EXPANDED, "asset_expanded_size")
    expected = builder.payload(variant)
    remaining = set(expected)
    identical = True
    with tarfile.open(fileobj=BytesIO(payload), mode="r:") as bundle:
        roles = None
        for index, entry in enumerate(bundle):
            require(entry.isfile() and entry.name in remaining, "asset_unexpected_member")
            remaining.remove(entry.name)
            require(index < 500 and 0 <= entry.size <= MAX_MEMBER, "asset_manifest_size")
            if entry.name == "roles.tsv":
                require(entry.size <= 100_000, "asset_roles_type")
            content = bundle.extractfile(entry)
            require(content is not None, "asset_member_missing")
            data = content.read()
            identical &= data == expected[entry.name]
            if entry.name == "roles.tsv":
                roles = data.decode("utf-8")
    require(roles is not None, "asset_roles_missing")
    require(not remaining, "asset_missing_member")
    observed = {client: {} for client in build.PLATFORMS}
    for row in roles.splitlines():
        fields = row.split("\t")
        require(len(fields) == 5, "asset_roles_schema")
        client, role, model, effort, _ = fields
        require(client in build.PLATFORMS and role not in observed[client], "asset_roles_duplicate")
        observed[client][role] = {"model": model, "effort": effort}
    for client in CLIENTS:
        require(observed[client] == settings[client][variant][1], "asset_roles_policy")
    require(identical, "asset_member_digest")
    installer, archive = builder.render(builder.read(builder.ROOT / "VERSION").strip(), expected)
    require(hashes["bundle_sha256"] == build.digest(archive), "asset_bundle_digest")
    require(hashes["installer_sha256"] == build.digest(installer), "asset_installer_digest")
    return hashes


def checked_assets(candidate: Path, baseline: Path, settings: dict, commit: str | None = None) -> dict:
    try:
        with revision_builder(commit) as builder:
            assets = {
                "balanced": read_assets(candidate, settings, "balanced", builder),
                "premium": read_assets(baseline, settings, "premium", builder),
            }
        require(assets["balanced"] != assets["premium"], "assets_equal")
        return assets
    except (OSError, ValueError, KeyError, TypeError, EOFError, tarfile.TarError, zlib.error):
        raise InvalidEvidence("assets_unreadable_or_invalid") from None


def list_matches(observed, expected: set[str]) -> bool:
    return isinstance(observed, list) and len(observed) == len(expected) and all(
        isinstance(item, str) and item in expected for item in observed
    ) and len(set(observed)) == len(expected)


def has_digest(value) -> bool:
    return isinstance(value, str) and SHA256.fullmatch(value) is not None


def number(value) -> Decimal | None:
    if type(value) is int:
        value = Decimal(value)
    if not isinstance(value, Decimal) or not value.is_finite() or not 0 <= value < Decimal("1e15"):
        return None
    return value


def native_int(value, expected: int) -> bool:
    return type(value) is int and value == expected


def read_report(path: Path) -> dict:
    def unique(pairs):
        result = {}
        for key, value in pairs:
            require(key not in result, "report_duplicate_json_key")
            result[key] = value
        return result

    def reject_nonfinite(_):
        raise InvalidEvidence("report_nonfinite_number")

    require(path.stat().st_size <= 5_000_000, "report_size")
    with path.open(encoding="utf-8") as stream:
        report = json.load(stream, parse_float=Decimal, object_pairs_hook=unique,
                           parse_constant=reject_nonfinite)
    require(isinstance(report, dict), "report_schema")
    return report


def trial_key(run: dict) -> tuple[str, str, int]:
    variant = run.get("configuration")
    case = run.get("case")
    repeat = run.get("repeat")
    require(variant in ("balanced", "premium") and isinstance(case, str) and type(repeat) is int,
            "run_identity")
    return variant, case, repeat


def review_roles(case: str, roles: set[str], client: str) -> set[str]:
    required = {native(client, role) for role in CASE_ROLES[case]}
    if case == "audit" and native(client, "risk_reviewer") in roles and required.isdisjoint(roles):
        return {native(client, "risk_reviewer")}
    return required


def check_test_first(run: dict, agents: list[dict], client: str) -> None:
    """Recheck the measured sequence. Both seeded fixtures have a known failing assertion."""
    proof = run.get("test_first")
    require(isinstance(proof, dict) and set(proof) == TEST_FIRST_FIELDS, "run_test_first_schema")
    positions = [proof[key] for key in TEST_FIRST_EVENTS]
    if client != "codex" or proof["verifier_completed_event"] is not None:
        positions.append(proof["verifier_completed_event"])
    require(all(type(value) is int and value > 0 for value in positions)
            and all(a < b for a, b in zip(positions, positions[1:])), "run_test_first_order")
    require(native_int(proof["red_exit"], 1)
            and proof["red_candidate_sha256"] == run["baseline_candidate_sha256"], "run_red_baseline")
    require(native_int(proof["verifier_exit"], 0)
            and proof["verifier_candidate_sha256"] == run["final_candidate_sha256"], "run_verifier_candidate")
    require(any(a["role"] == "verifier" and a.get("verification_command_observed") is True
                for a in agents), "run_verifier_command")


def event(value) -> bool:
    return type(value) is int and value > 0


def review_after_verification(run: dict, review: dict, verifier: dict, reviewer: dict) -> bool:
    launch = review.get("launch_event")
    if not event(launch) or launch <= verifier["launch_event"]:
        return False
    windows = run["observed"].get("codex_activity")
    if windows:
        gap = windows[reviewer["activity_index"]]["start_ms"] - windows[verifier["activity_index"]]["end_ms"]
        if gap <= 0:
            return False
    finished = verifier["completed_event"]
    if finished is not None:
        return "verifier_to_launch_ms" not in review and finished < launch
    # No parent wait. A measured launch gap must fit this exact pair of
    # child lifetimes, even when the same roles ran several times.
    delay = review.get("verifier_to_launch_ms")
    return bool(windows and event(delay) and delay <= gap and delay <= run["duration_seconds"] * 1000 + 10)


def history_agents(run: dict, agents: list[dict], client: str, worker: str) -> dict[int, dict]:
    launches = {}
    actors = {}
    windows = run["observed"].get("codex_activity")
    indices = set()
    for agent in agents:
        role = agent["role"]
        key, actor = agent.get("launch_id"), agent.get("actor_id")
        start, end = agent.get("launch_event"), agent.get("completed_event")
        require(event(key) and key <= len(agents) and key not in launches
                and event(actor) and actor <= len(agents)
                and (actor not in actors or actors[actor] == role == worker), "run_actor_identity")
        require(event(start) and "completed_event" in agent and has_digest(agent.get("candidate_sha256_at_launch")),
                "run_launch_evidence")
        inferred = client == "codex" and end is None and role in {worker, "verifier"}
        require(inferred or (event(end) and end > start), "run_child_order")
        if windows:
            index = agent.get("activity_index")
            require(type(index) is int and 0 <= index < len(windows) and index not in indices
                    and windows[index]["role"] == role, "run_activity_identity")
            indices.add(index)
        else:
            require("activity_index" not in agent, "run_activity_identity")
        if inferred and role == worker:
            gap = agent.get("worker_to_green_ms")
            require(windows and event(gap) and gap <= run["duration_seconds"] * 1000 + 10,
                    "run_worker_order")
        else:
            require("worker_to_green_ms" not in agent, "run_worker_order")
        launches[key] = agent
        actors[actor] = role
    return launches


def check_history(run: dict, agents: list[dict], client: str, worker: str, roles: set[str]) -> None:
    """Reconstruct the complete sequence from observations without trusting the runner's checks."""
    proof = run["test_first"]
    require(proof["false_blockers"] == [], "run_false_blocker")
    require(proof["withdrawals"] == [], "run_unverified_withdrawal")
    launches = history_agents(run, agents, client, worker)
    reviewers = {key: agent for key, agent in launches.items() if agent["role"] in roles}
    verifiers = sorted((a for a in agents if a["role"] == "verifier"), key=lambda a: a["launch_event"])
    workers = sorted((a for a in agents if a["role"] == worker), key=lambda a: a["launch_event"])
    attempts = proof["attempts"]
    require(isinstance(attempts, list) and len(attempts) == len(verifiers)
            and all(isinstance(a, dict) and a.keys() == ATTEMPT_FIELDS for a in attempts),
            "run_verification_history")
    require(workers[0]["launch_event"] == proof["worker_event"]
            and workers[0]["candidate_sha256_at_launch"] == run["baseline_candidate_sha256"], "run_worker_order")
    require(verifiers[-1]["launch_event"] == proof["verifier_event"]
            and verifiers[-1]["completed_event"] == proof["verifier_completed_event"]
            and attempts[-1]["green_event"] == proof["green_event"], "run_verification_summary")
    reviews = run["review_candidate_evidence"]
    review_ids = set()
    for review in reviews:
        key = review.get("launch_id")
        require(event(key) and key in reviewers and key not in review_ids, "run_review_snapshot_schema")
        review_ids.add(key)
        reviewer = reviewers[key]
        verdict = review.get("verdict")
        require(review.get("completion_observed") is True and verdict in ("approve", "changes_requested", "pending")
                and review.get("role") == reviewer["role"] and event(review.get("verifier_id"))
                and all(native_int(review.get(field), reviewer[field])
                        for field in ("actor_id", "launch_event", "completed_event"))
                and "finding_id" in review and (native_int(review["finding_id"], key)
                     if verdict == "changes_requested" else review["finding_id"] is None)
                and review.get("candidate_sha256_at_launch") == review.get("reviewed_candidate_sha256")
                == reviewer["candidate_sha256_at_launch"], "run_review_snapshot_stale")
        if reviewer["candidate_sha256_at_launch"] == run["final_candidate_sha256"]:
            require(verdict != "changes_requested", "run_review_snapshot_stale")

    prior = run["baseline_candidate_sha256"]
    boundary = proof["red_event"]
    corrections = covered = 0
    for index, (attempt, verifier) in enumerate(zip(attempts, verifiers)):
        start, end = verifier["launch_event"], verifier["completed_event"]
        digest = verifier["candidate_sha256_at_launch"]
        green_start, green_end = attempt["green_started_event"], attempt["green_event"]
        require(native_int(attempt["verifier_id"], verifier["launch_id"])
                and event(green_start) and event(green_end) and green_start < green_end < start
                and boundary < start and digest != run["baseline_candidate_sha256"]
                and digest == attempt["green_candidate_sha256"] == attempt["verifier_candidate_sha256"],
                "run_verification_history")
        require(verifier.get("verification_command_observed") is True and attempt["command_green"] is True
                and native_int(attempt["verifier_exit"], 0), "run_verifier_command")
        command, result = attempt["command_event"], attempt["command_completed_event"]
        require((event(command) and event(result) and start < command < result < end)
                if client == "claude" else (command is None and result is None), "run_verifier_command")
        edits = [a for a in workers if boundary < a["launch_event"] < start]
        if prior != digest:
            require(edits and edits[0]["candidate_sha256_at_launch"] == prior, "run_correction_edit")
            corrections += int(index > 0)
        for edit in edits:
            require(edit["launch_event"] < green_start and (
                edit["completed_event"] is None or edit["completed_event"] < green_start
            ), "run_worker_order")
            windows = run["observed"].get("codex_activity")
            if windows:
                # The green run must fit between this worker and this verifier,
                # even when the same roles are relaunched after a correction.
                available = (windows[verifier["activity_index"]]["start_ms"]
                             - windows[edit["activity_index"]]["end_ms"])
                require(edit.get("worker_to_green_ms", 0) < available, "run_worker_order")
        covered += len(edits)
        current = [r for r in reviews if r["verifier_id"] == verifier["launch_id"]]
        require(current or end is not None, "run_verifier_completion")
        for row in current:
            require(row["reviewed_candidate_sha256"] == digest
                    and review_after_verification(run, row, verifier, reviewers[row["launch_id"]]),
                    "run_review_snapshot_stale")
        boundary = max((row["completed_event"] for row in current), default=end)
        prior = digest
    require(covered == len(workers) and native_int(proof["correction_count"], corrections)
            and prior == run["final_candidate_sha256"], "run_correction_count")
    require(all(r["verifier_id"] in launches and launches[r["verifier_id"]]["role"] == "verifier"
                for r in reviews), "run_review_snapshot_schema")
    for role in roles:
        latest = max((r for r in current if r["role"] == role), key=lambda r: r["launch_event"], default=None)
        require(latest is not None and latest["verdict"] == "approve" and all(
            r["completed_event"] < latest["launch_event"] for r in reviews
            if r["role"] == role and r["verdict"] == "pending" and r["reviewed_candidate_sha256"] == prior
        ), "run_review_snapshot_stale")


def check_run(
    run: dict, client: str, case: str, role_policy: tuple, limit: int
) -> tuple[Decimal, tuple[str, str], str]:
    root_policy, expected_roles = role_policy
    require(run.get("accepted") is True and run.get("timed_out") is False, "run_acceptance")
    require(native_int(run.get("exit_code"), 0), "run_exit")
    scope = run.get("install_scope")
    authentication = run.get("auth_scope")
    require(scope in INSTALL_SCOPES and run.get("isolation") == "disposable_checkout", "run_scope")
    require(authentication in AUTH_FOR_INSTALL[scope], "run_auth_scope")
    require(native_int(run.get("runtime_limit"), limit), "run_runtime_limit")
    require(number(run.get("duration_seconds")) not in (None, 0), "run_duration")
    require(run.get("expected_roles") == expected_roles, "run_role_policy")
    require(all(has_digest(run.get(key)) for key in (
        "baseline_candidate_sha256", "final_candidate_sha256", "fixture_input_sha256",
    )), "run_checkout_hashes")
    implementation = case in {"standard", "high-risk"}
    if implementation:
        require(run["baseline_candidate_sha256"] != run["final_candidate_sha256"], "run_checkout_unchanged")
        require(native_int(run.get("fixture_check_before_exit"), 1), "run_original_failure")
        require(native_int(run.get("fixture_check_after_exit"), 0), "run_fixture_result")
        require(native_int(run.get("fixture_hidden_check_exit"), 0), "run_hidden_fixture_result")
    else:
        require(run["baseline_candidate_sha256"] == run["final_candidate_sha256"], "run_read_only_mutation")
        require(all(run.get(key) is None for key in (
            "fixture_check_before_exit", "fixture_check_after_exit", "fixture_hidden_check_exit",
        )), "run_read_only_fixture")

    observed = run.get("observed")
    require(isinstance(observed, dict), "run_observed_schema")
    require(observed.get("reported_fixture_findings") == {}, "run_report_findings")
    if implementation:
        require(observed.get("reported_fixture_facts", {}) == {}, "run_report_facts")
    else:
        require(correct_fixture_facts(case, observed.get("reported_fixture_facts")), "run_report_facts")
    require(observed.get("client_completed") is True and all(observed.get(k) is False for k in (
        "model_error", "reroute_observed", "nested_agent_observed",
    )), "run_native_outcome")
    require((observed.get("root_observed_model"), observed.get("root_observed_effort")) == root_policy,
            "run_root_policy")
    agents = observed.get("agents")
    require(isinstance(agents, list) and agents and all(isinstance(agent, dict) for agent in agents),
            "run_agents_schema")
    peak = observed.get("peak_bound_from_stream")
    if "codex_activity" in observed or "parent_launch_bound" in observed:
        parent_bound = observed.get("parent_launch_bound")
        require(client == "codex" and type(parent_bound) is int and 1 <= parent_bound <= len(agents),
                "run_activity_bound")
        measured = measured_peak(observed.get("codex_activity"), [agent.get("role") for agent in agents],
                                 run.get("duration_seconds"))
        require(measured is not None and measured == peak, "run_activity_mismatch")
    require(type(peak) is int and 1 <= peak <= min(limit, len(agents)), "run_concurrency")
    catalog = observed.get("native_agent_catalog")
    native_skills = observed.get("native_skills")
    require(catalog is None or list_matches(catalog, set(expected_roles)), "run_native_role_catalog")
    require(native_skills is None or list_matches(native_skills, SKILLS), "run_native_skill_catalog")
    for agent in agents:
        role = agent.get("role")
        require(isinstance(role, str) and role in expected_roles, "run_unknown_role")
        policy = expected_roles[role]
        require(agent.get("completion_observed") is True, "run_child_completion")
        require(agent.get("observed_models") == [policy["model"]], "run_child_model")
        require(agent.get("observed_effort") == policy["effort"], "run_child_effort")
        require(agent.get("source") == (
            "codex_child_turn_context_with_usage" if client == "codex" else "claude_child_assistant_message"
        ), "run_child_source")

    actual = {agent["role"] for agent in agents}
    required = review_roles(case, actual, client)
    require(required <= actual, "run_required_roles")
    if case == "jira-read":
        require(actual == required, "run_jira_status_routing")
    if not implementation:
        require(not actual & {native(client, "coder"), native(client, "coder_pro")},
                "run_read_only_worker")
    required_checks = set(COMMON_CHECKS)
    for role in required:
        required_checks.update({f"{role}.invocation", f"{role}.model", f"{role}.effort"})
    if implementation:
        required_checks.update(IMPLEMENTATION_CHECKS)
        check_test_first(run, agents, client)
        require(native_int(observed.get("verification_command_exit"), 0), "run_verification_exit")
        require(observed.get("verification_candidate_sha256") == run["final_candidate_sha256"],
                "run_verification_candidate")
        worker = native(client, "coder" if case == "standard" else "coder_pro")
        other_worker = native(client, "coder_pro" if case == "standard" else "coder")
        require(worker in actual and other_worker not in actual, "run_worker_routing")
        checked_reviews = actual & {native(client, "reviewer"), native(client, "risk_reviewer")}
        for role in checked_reviews:
            required_checks.add(f"{role}.reviewed_final_candidate")
        evidence = run.get("review_candidate_evidence")
        reviews = Counter(agent["role"] for agent in agents if agent["role"] in checked_reviews)
        require(isinstance(evidence, list) and all(
            isinstance(item, dict) and isinstance(item.get("role"), str) for item in evidence
        ) and Counter(item["role"] for item in evidence) == reviews, "run_review_snapshot_schema")
        check_history(run, agents, client, worker, checked_reviews)
    else:
        implementation_fields = {"launch_id", "actor_id", "completed_event", "verifier_id", "finding_id",
                                 "activity_index", "worker_to_green_ms", "verifier_to_launch_ms",
                                 "reviewed_candidate_sha256"}
        require("test_first" not in run and all(implementation_fields.isdisjoint(row)
                    for row in [*agents, *run.get("review_candidate_evidence", [])]), "run_read_only_test_first")
        required_checks.add("evidenced_report")
    checks = run.get("checks")
    require(isinstance(checks, dict) and required_checks <= checks.keys()
            and all(value == "pass" for value in checks.values()), "run_independent_checks")

    cost = run.get("cost")
    require(isinstance(cost, dict) and (cost.get("unit"), cost.get("source")) == COST[client],
            "run_cost_source")
    amount = number(cost.get("amount"))
    require(amount is not None and amount > 0, "run_cost_incomplete")
    if client == "claude":
        usage = observed.get("usage")
        require(isinstance(usage, dict) and amount == number(usage.get("estimated_total_cost_usd")),
                "run_cost_usage")
    else:
        count = observed.get("codex_threads_with_usage")
        require(type(count) is int and count == len(agents) + 1, "run_cost_usage")
        try:
            require(amount == reprice_codex(observed), "run_cost_usage")
        except (KeyError, ValueError, TypeError):
            raise InvalidEvidence("run_cost_usage") from None
    return amount, (scope, authentication), run["fixture_input_sha256"]


def assess_report(client: str, report: dict, assets: dict, settings: dict) -> dict:
    require(native_int(report.get("schema_version"), 5), "report_requires_schema_5")
    require(
        report.get("client") == client and report.get("suite") == "full"
        and report.get("live_requested") is True
        and report.get("status") == "native_fixtures_passed"
        and all(report.get(k) is True for k in (
            "balanced_comparison_exercised", "selected_fixtures_passed", "full_fixture_matrix_requested",
        )), "report_full_live"
    )
    version = report.get("client_version")
    require(isinstance(version, str) and len(version) <= 50 and VERSION.fullmatch(version) is not None,
            "report_client_version")
    limit = report.get("runtime_limit")
    require(type(limit) is int and 1 <= limit <= 6, "report_runtime_limit")
    installs = report.get("assets")
    require(isinstance(installs, dict) and set(installs) == set(assets), "report_asset_schema")
    for variant, expected in assets.items():
        observed = installs[variant]
        require(isinstance(observed, dict) and all(observed.get(k) == v for k, v in expected.items()),
                "report_asset_hash")
        require(list_matches(observed.get("installed_roles"), set(settings[variant][1]))
                and list_matches(observed.get("installed_skills"), SKILLS), "report_install_catalog")

    matrix = {
        (variant, case, repeat)
        for variant in assets
        for case, count in {**TRIALS, **({"audit": 1} if variant == "balanced" else {})}.items()
        for repeat in range(1, count + 1)
    }
    all_runs = report.get("runs")
    require(isinstance(all_runs, list) and len(all_runs) == len(matrix), "report_trial_count")
    runs = {}
    inputs = {}
    scopes = set()
    for run in all_runs:
        require(isinstance(run, dict), "report_run_schema")
        key = trial_key(run)
        require(key in matrix and key not in runs, "report_trial_duplicate_or_unmatched")
        variant, case, repeat = key
        try:
            amount, scope, input_hash = check_run(run, client, case, settings[variant], limit)
        except InvalidEvidence as exc:
            raise InvalidEvidence(f"{variant}_{case}_{repeat}:{exc}") from None
        inputs[key] = input_hash
        scopes.add(scope)
        runs[key] = amount
    require(matrix == set(runs), "report_trial_missing")
    require(len(scopes) == 1, "report_install_scope_mismatch")
    for case in TRIALS:
        related = {value for (_, trial_case, _), value in inputs.items() if trial_case == case}
        require(len(related) == 1, "report_fixture_input_mismatch")

    try:
        previous = previous_spend(report)
    except (ValueError, TypeError, KeyError):
        raise InvalidEvidence("report_prior_attempts") from None
    counts = {}
    for variant in assets:
        # Each top-level implementation trial is an accepted change. Its cost
        # includes its entire turn and all workers, diagnosis, retries and review.
        matched = [
            cost for (name, case, _), cost in runs.items()
            if name == variant and case in {"standard", "high-risk"}
        ]
        total = sum(matched, Decimal(0))
        accepted = len(matched)
        counts[variant] = {
            "implementation_attempts": accepted,
            "accepted_changes": accepted,
            "estimated_total": str(total),
            "estimated_cost_per_accepted_change": str(total / accepted),
            "prior_implementation_cost": str(previous[variant]),
            "including_retries_per_accepted_change": str((total + previous[variant]) / accepted),
        }
    cheaper = all(Decimal(counts["balanced"][metric]) < Decimal(counts["premium"][metric])
                  for metric in ("estimated_cost_per_accepted_change", "including_retries_per_accepted_change"))
    install_scope, auth_scope = scopes.pop()
    return {
        "client_version": version,
        "install_scope": install_scope,
        "auth_scope": auth_scope,
        "runtime_limit": limit,
        "matched_cases": {"standard": 3, "high-risk": 3},
        "candidate_audit": "pass",
        "candidate_jira_status": "pass",
        "unit": COST[client][0],
        "estimated_cost_lower": cheaper,
        "comparison": counts,
        "prior_collections": previous["collections"],
        "prior_trials": previous["trials"],
        "prior_total": str(previous["balanced"] + previous["premium"] + previous["other"]),
        "main_total": str(sum(runs.values())),
        "main_duration_seconds": str(sum(run["duration_seconds"] for run in all_runs)),
        "prior_duration_seconds": str(previous["duration_seconds"]),
    }


def evaluate(arguments: argparse.Namespace) -> dict:
    result = {
        "schema_version": 1,
        "commit": arguments.commit if COMMIT.fullmatch(arguments.commit) else None,
        "status": "rejected",
        "accepted": False,
        "candidate": {},
        "baseline": {},
        "clients": {},
        "failures": [],
    }
    try:
        require(result["commit"] is not None, "commit_sha")
        provenance = release_producer(arguments.commit, arguments.candidate,
                                      arguments.baseline, arguments.reports)
        result["evaluation_source_sha256"] = provenance["evaluation_source_sha256"]
        settings = source_roles()
        assets = checked_assets(arguments.candidate, arguments.baseline, settings, arguments.commit)
        result["candidate"] = assets["balanced"]
        result["baseline"] = assets["premium"]
    except InvalidEvidence as exc:
        result["failures"].append(str(exc))
        return result
    except (OSError, ValueError, KeyError, TypeError, tarfile.TarError):
        result["failures"].append("assets_unreadable_or_invalid")
        return result
    for client in CLIENTS:
        try:
            report = read_report(arguments.reports / f"{client}.json")
            require(all(report.get(key) == value for key, value in provenance.items()), "report_provenance")
            summary = assess_report(client, report, assets, settings[client])
            result["clients"][client] = summary
            if not summary["estimated_cost_lower"]:
                result["failures"].append(f"{client}:report_cost_not_lower")
        except InvalidEvidence as exc:
            result["failures"].append(f"{client}:{exc}")
        except (OSError, ValueError, KeyError, TypeError, RecursionError):
            result["failures"].append(f"{client}:report_unreadable_or_invalid")
    if not result["failures"]:
        result.update(accepted=True, status="accepted")
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("reports", "candidate", "baseline", "output"):
        parser.add_argument("--" + flag, type=Path, required=True)
    parser.add_argument("--commit", required=True)
    arguments = parser.parse_args(argv)
    result = evaluate(arguments)
    try:
        outside_checkout(arguments.output)
        # Exclusive creation prevents replacing reports or an earlier approval.
        with arguments.output.open("x", encoding="utf-8") as stream:
            stream.write(json.dumps(result, indent=2, sort_keys=True) + "\n")
    except (OSError, InvalidEvidence):
        print("Unable to write a new release evidence file", file=sys.stderr)
        return 2
    print("Release evidence " + result["status"])
    return 0 if result["accepted"] else 2


if __name__ == "__main__":
    sys.exit(main())
