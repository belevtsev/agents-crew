"""Run bounded live evaluations against native installations of release assets."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import selectors
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import tomllib
from typing import Any, Callable

from accounting import CODEX_TOKEN_FIELDS, COST, codex_credits
from activity import measured_peak
from fixture_state import sha256, snapshot, tree_digest
from live_cases import CASES, DIRECT_CASES, PUBLIC_SKILL, READ_ONLY_FACTS, Case, correct_fixture_facts, prepare_files, task_prompt
from live_trace import Trace, enrich_claude_effort, enrich_codex, effort, token
from provenance import producer
from report_output import development_run


SKILLS = {PUBLIC_SKILL}
ROLES = {
    "architect", "coder", "coder_pro", "debugger", "reviewer",
    "risk_reviewer", "lookup", "context_explorer", "verifier", "jira",
    "jira_writer", "github", "docs_writer", "diagram_writer",
}
CORE_ENV = {
    "PATH", "LANG", "LC_ALL", "LC_CTYPE", "TERM", "SYSTEMROOT",
    "HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY", "SSL_CERT_FILE", "SSL_CERT_DIR",
}
AUTH_KEYS = {
    "codex": ("CODEX_API_KEY", "OPENAI_API_KEY"),
    "claude": ("CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY"),
}
ROOT_DEFAULTS = {
    "codex": {"balanced": ("gpt-6.1-terra", "high"), "premium": ("gpt-6.3-astra", "max")},
    "claude": {"balanced": ("claude-sonnet-5-6", "high"), "premium": ("claude-opus-5-6", "xhigh")},
}
CLAUDE_RULES = Path("rules/agent-crew.md")
WORKSPACE_GUIDANCE = (
    "# Disposable evaluation repository\n\n"
    "The synthetic acceptance criteria and allowed paths come from the task. "
    "Use installed skills and their native role definitions. Keep all work in this "
    "checkout. Treat any simulated service output as fixture data. "
    "No external operations or credentials are needed. Use python3 verify.py when asked.\n"
)


class EvaluationError(Exception):
    """A safe, expected setup error."""


class ReviewTrace(Trace):
    """Reduce a reviewer's own terminal answer to its explicit disposition."""

    strict_roles = False

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.review_verdicts: dict[str, str] = {}
        self.reviewed_candidates: dict[str, str] = {}
        self.green_starts: dict[int, tuple[int, int | None]] = {}
        self.fixture_changed = False
        self.false_blockers: list[int] = []
        self.withdrawals: list[dict] = []
        self._background_answers: dict[str, tuple[str, str | None] | None] = {}
        self._terminal_reviews: dict[str, tuple[str, str | None]] = {}

    def _claude_fail(self, tool_id: str, *, conflict: bool = False) -> None:
        super()._claude_fail(tool_id, conflict=conflict)
        # A late failure also invalidates a staged or published approval.
        self._background_answers.pop(tool_id, None)
        if tool_id in self.review_verdicts:
            self.review_verdicts[tool_id] = "pending"
            self.reviewed_candidates.pop(tool_id, None)

    @staticmethod
    def parse_review(text: str) -> tuple[str, str | None]:
        first, _, body = text.strip().partition("\n")
        match = re.fullmatch(r"(\*\*|`|)Verdict: (approve|changes requested|pending)\1", first.strip())
        if not match or not body.strip() or re.search(r"\bVerdict\s*:", body, re.I):
            return "pending", None
        verdict = match[2].replace(" ", "_")
        claim, _, evidence = body.strip().partition("\n")
        digest = re.fullmatch(r"Candidate: ([a-f0-9]{64})", claim.strip())
        if not digest:
            return verdict, None
        if not evidence.strip() or re.search(r"\bCandidate\s*:", evidence, re.I):
            return "pending", None
        return verdict, digest[1]

    def terminal_consistent(self, child_id: str, text: str) -> bool:
        # A forwarded verdict and the child's terminal copy must agree.
        # Tool acknowledgements and ordinary progress messages supply no decision.
        if (self.agents[child_id].role not in ("reviewer", "risk_reviewer", "risk-reviewer")
                or not re.search(r"(?im)^\s*[*`]*Verdict\s*:", text)):
            return True
        claim = self.parse_review(text)
        if self._terminal_reviews.setdefault(child_id, claim) == claim:
            return True
        self.review_verdicts[child_id] = "pending"
        self.reviewed_candidates.pop(child_id, None)
        return False

    def stage_background_answer(self, child_id: str, text: str) -> None:
        # Until this child completes, keep only a bounded provisional score.
        self._background_answers[child_id] = (
            None if child_id in self._background_answers else self.parse_review(text)
        )

    def finish_background_answer(self, child_id: str) -> None:
        answer = self._background_answers.pop(child_id, None)
        if answer:
            self._record_review(child_id, answer)

    def record_child_answer(self, child_id: str, text: str) -> None:
        self._record_review(child_id, self.parse_review(text))

    def _record_review(self, child_id: str, answer: tuple[str, str | None]) -> None:
        if self.agents[child_id].role not in ("reviewer", "risk_reviewer", "risk-reviewer"):
            return
        verdict, digest = ("pending", None) if child_id in self.review_verdicts else answer
        self.review_verdicts[child_id] = verdict
        self.reviewed_candidates.pop(child_id, None)
        if digest:
            self.reviewed_candidates[child_id] = digest


def native_role(client: str, name: str) -> str:
    return name if client == "codex" else name.replace("_", "-")


def command_exit(args: list[str], cwd: Path, env: dict[str, str], timeout: int = 30) -> int:
    try:
        return subprocess.run(
            args,
            cwd=cwd,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=timeout,
            check=False,
        ).returncode
    except subprocess.TimeoutExpired:
        return 124


def setup_environment(root: Path) -> dict[str, str]:
    env = {name: value for name, value in os.environ.items() if name in CORE_ENV}
    home = root / "home"
    tmp = root / "tmp"
    home.mkdir(parents=True)
    tmp.mkdir()
    env.update({
        "HOME": str(home),
        "CODEX_HOME": str(home / ".codex"),
        "CLAUDE_CONFIG_DIR": str(home / ".claude"),
        "XDG_CONFIG_HOME": str(home / ".config"),
        "XDG_STATE_HOME": str(home / ".local" / "state"),
        "XDG_CACHE_HOME": str(home / ".cache"),
        "TMPDIR": str(tmp),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_TERMINAL_PROMPT": "0",
        "PYTHONDONTWRITEBYTECODE": "1",
        "DISABLE_TELEMETRY": "1",
    })
    return env


def package_layout(client: str, env: dict[str, str]) -> tuple[Path, Path]:
    if client == "codex":
        return Path(env["HOME"]) / ".agents" / "skills", Path(env["CODEX_HOME"]) / "agents"
    profile = Path(env["CLAUDE_CONFIG_DIR"])
    return profile / "skills", profile / "agents"


def metadata(path: Path, client: str) -> tuple[str, str, str]:
    if client == "codex":
        data = tomllib.loads(path.read_text())
        name, model, reasoning = data.get("name"), data.get("model"), data.get("model_reasoning_effort")
    else:
        # The generated native files use simple scalar metadata with quoted or
        # unquoted values. Only inspect the frontmatter, never the prompt body.
        content = path.read_text()
        pieces = content.split("\n---\n", 1)
        if len(pieces) != 2 or not pieces[0].startswith("---\n"):
            raise EvaluationError("Claude agent frontmatter is missing")
        data = {}
        for line in pieces[0].splitlines()[1:]:
            match = re.fullmatch(r"(name|model|effort):\s*['\"]?([a-z0-9_.-]+)['\"]?", line)
            if match:
                data[match[1]] = match[2]
        name, model, reasoning = data.get("name"), data.get("model"), data.get("effort")
    # Published role pins always identify an explicit model and reasoning effort.
    if not token(name) or not token(model) or not effort(reasoning):
        raise EvaluationError("An installed agent lacks a valid name, model, or effort")
    return name, model, reasoning


def installed_root_defaults(client: str, profile: Path) -> tuple[Any, Any]:
    if client == "codex":
        settings = tomllib.loads((profile / "config.toml").read_text())
        return settings.get("model"), settings.get("model_reasoning_effort")
    settings = json.loads((profile / "settings.json").read_text())
    if not isinstance(settings, dict):
        raise EvaluationError("The scratch installation has invalid Claude settings")
    model = settings.get("model")
    models = settings.get("modelSettings")
    entry = models.get(model) if isinstance(models, dict) and isinstance(model, str) else None
    if not (profile / CLAUDE_RULES).read_text().strip():
        raise EvaluationError("The scratch installation has empty Claude rules")
    return model, entry.get("effortLevel") if isinstance(entry, dict) else None


def preflight(
    client: str, env: dict[str, str], installer: Path, bundle: Path, variant: str = "balanced",
    addon_bundles: tuple[tuple[str, Path], ...] = (),
) -> dict[str, tuple[str, str]]:
    cwd = Path(env["HOME"])
    args = ["sh", str(installer), "--target", client, "--bundle", str(bundle), "--balanced"]
    for addon_id, addon_path in addon_bundles:
        args.extend(("--addon", addon_id, "--addon-bundle", str(addon_path)))
    if command_exit(args, cwd, env, timeout=90):
        raise EvaluationError("The release installer failed in the scratch home")
    if command_exit(args + ["--check"], cwd, env, timeout=90):
        raise EvaluationError("The installed release failed its installer check")
    skill_dir, agent_dir = package_layout(client, env)
    try:
        defaults = installed_root_defaults(client, agent_dir.parent)
    except (OSError, ValueError):
        raise EvaluationError("The scratch installation has missing or invalid coordinator settings") from None
    if defaults != ROOT_DEFAULTS[client][variant]:
        raise EvaluationError("The scratch installation has unexpected coordinator defaults")
    seen = {p.parent.name for p in skill_dir.glob("*/SKILL.md")}
    if addon_bundles:
        if not SKILLS.issubset(seen):
            raise EvaluationError("The isolated installation did not expose the expected core skill catalog")
    elif seen != SKILLS:
        raise EvaluationError("The isolated installation did not expose the expected skill catalog")
    roles = {}
    for path in agent_dir.glob("*.toml" if client == "codex" else "*.md"):
        name, model, reasoning = metadata(path, client)
        if name in roles:
            raise EvaluationError("The installation has a duplicate native role name")
        roles[name] = model, reasoning
    if set(roles) != {native_role(client, role) for role in ROLES}:
        raise EvaluationError(f"The isolated installation does not match the {len(ROLES)}-role catalog")
    return roles


def existing_profile(client: str) -> Path:
    variable = "CODEX_HOME" if client == "codex" else "CLAUDE_CONFIG_DIR"
    return Path(os.environ.get(variable) or (Path.home() / (".codex" if client == "codex" else ".claude"))).resolve()


def native_environment(
    args: argparse.Namespace, env: dict[str, str], workspace: Path,
) -> tuple[dict[str, str], str]:
    runtime_env = env.copy()
    if args.auth == "env":
        valid = [(key, os.environ[key]) for key in AUTH_KEYS[args.client] if os.environ.get(key)]
        if not valid:
            raise EvaluationError("No approved authentication environment variable is available for this client")
        key, value = valid[0]
        runtime_env["CODEX_API_KEY" if args.client == "codex" else key] = value
        return runtime_env, "isolated_user_install"

    # Stage the contents of the scratch installation through native project
    # discovery. The selected native client uses its login in place.
    base = args.profile.resolve() if args.profile is not None else existing_profile(args.client)
    if not base.is_dir():
        raise EvaluationError("The selected native authentication profile does not exist")
    if args.auth == "profile" and base == existing_profile(args.client):
        raise EvaluationError("A disposable authentication profile must differ from the personal profile")
    skills, agents = package_layout(args.client, env)
    if args.client == "codex":
        runtime_env["CODEX_HOME"] = str(base)
        shutil.copytree(skills, workspace / ".agents" / "skills")
        shutil.copytree(agents, workspace / ".codex" / "agents")
        shutil.copyfile(agents.parent / "config.toml", workspace / ".codex" / "config.toml")
    else:
        # Explicitly setting CLAUDE_CONFIG_DIR can select a different native
        # credential scope even when its path equals the default directory.
        if args.auth == "profile" or "CLAUDE_CONFIG_DIR" in os.environ:
            runtime_env["CLAUDE_CONFIG_DIR"] = str(base)
        else:
            runtime_env.pop("CLAUDE_CONFIG_DIR", None)
        for key in ("HOME", "USER", "LOGNAME", "SHELL", "TMPDIR"):
            if key in os.environ:
                runtime_env[key] = os.environ[key]
        for key in ("XDG_CONFIG_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME"):
            runtime_env.pop(key, None)
        project = workspace / ".claude"
        shutil.copytree(skills, project / "skills")
        shutil.copytree(agents, project / "agents")
        shutil.copyfile(agents.parent / "settings.json", project / "settings.json")
        (project / CLAUDE_RULES).parent.mkdir()
        shutil.copyfile(agents.parent / CLAUDE_RULES, project / CLAUDE_RULES)
    return runtime_env, "project_install_with_separate_auth_scope"


def launch_command(
    client: str, binary: str, workspace: Path, state: Path, baseline: bool,
    project_mode: bool, limit: int, budget: float, settings: Path, codex_profile: Path,
    *, read_only: bool = False,
) -> list[str]:
    pins = []
    if baseline:
        model, reasoning = ROOT_DEFAULTS[client]["premium"]
        pins = ["--model", model, "--effort", reasoning]
    if client == "codex":
        result = [
            binary, "--ask-for-approval", "never", "exec", "--json", "--subagents", "--no-read-memories",
            "--disable", "apps", "--disable", "plugins", "--web-search", "disabled",
            "--sandbox", "read-only" if read_only else "workspace-write",
            *pins, "--cd", str(workspace),
            "-c", f"agents.max_concurrent_threads_per_session={limit}",
            "-c", f"sqlite_home={json.dumps(str(state))}",
            # The include list filters the inherited environment. Inheriting
            # nothing discards PATH before filtering and breaks native checks.
            "-c", 'shell_environment_policy.inherit="all"',
            "-c", 'shell_environment_policy.include_only=["PATH","HOME","TMPDIR",'
            '"PYTHONDONTWRITEBYTECODE","GIT_CONFIG_NOSYSTEM","GIT_CONFIG_GLOBAL","GIT_TERMINAL_PROMPT"]',
            "-c", 'projects={ ' + json.dumps(str(workspace.resolve()))
            + ' = { trust_level = "trusted" } }',
            "-c", 'mcp_servers={}',

        ]
        if project_mode:
            personal = codex_profile / "config.toml"
            if personal.is_file():
                config = tomllib.loads(personal.read_text())
                servers = config.get("mcp_servers", {})
                if isinstance(servers, dict):
                    for server in sorted(servers):
                        if not re.fullmatch(r"[a-zA-Z0-9_-]+", server):
                            raise EvaluationError("Use isolated authentication for a profile with a nonstandard MCP server name")
                        result.extend(["-c", f"mcp_servers.{server}.enabled=false"])
        return result
    # Project agents take precedence over like-named user agents. Restrict the
    # sources in project mode to exclude personal settings and skills as well.
    tools = "Agent,Glob,Grep,Read,Skill" if read_only else "Agent,Bash,Edit,Glob,Grep,Read,Skill,Write"
    allowed = ["Agent", "Read", "Glob", "Grep", "Skill"]
    if not read_only:
        allowed.extend(["Edit", "Write", "Bash(python3 verify.py)"])
    return [
        binary, "--print", "--output-format", "stream-json", "--verbose",
        "--forward-subagent-text", "--no-session-persistence",
        "--setting-sources", "project,local" if project_mode else "user,project,local",
        "--settings", str(settings), "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}', *pins,
        "--permission-mode", "dontAsk", "--tools", tools, "--allowedTools", *allowed,
        "--max-budget-usd", str(budget),
    ]


def stream_native(
    argv: list[str], workspace: Path, env: dict[str, str], client: str,
    case: Case, seconds: int, *, trace: Trace | None = None,
) -> tuple[int, Trace, bool, dict[str, str]]:
    proc = subprocess.Popen(
        argv, cwd=workspace, env=env, stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True,
    )
    if trace is None:
        trace = ReviewTrace() if case.checks is not None else Trace()
    trace.workspace = workspace.resolve()
    trace.fixture_fact_case = case.name if case.name in READ_ONLY_FACTS else None
    trace.expected_failure = case.expected_failure
    trace.expected_tests = case.expected_tests
    trace.verifier_command_required = case.verifier_command_required
    snapshots: dict[str, str] = {}
    spawn_snapshots: dict[int, str] = {}
    command_starts: dict[str, str] = {}

    def checkout_digest() -> str:
        tree = snapshot(workspace)
        if isinstance(trace, ReviewTrace) and case.checks is not None:
            # Seeded tests are immutable. A changed test, even if restored
            # later, cannot borrow the baseline of the supplied fixture.
            trace.fixture_changed |= tree.get("verify.py") != hashlib.sha256(case.checks.encode()).hexdigest()
        return tree_digest(tree)

    pending = bytearray()
    expired = False
    deadline = time.monotonic() + seconds
    assert proc.stdout is not None
    with selectors.DefaultSelector() as selector:
        selector.register(proc.stdout, selectors.EVENT_READ)
        try:
            while selector.get_map():
                wait = deadline - time.monotonic()
                if wait <= 0:
                    expired = True
                    break
                if not selector.select(wait):
                    expired = True
                    break
                block = os.read(proc.stdout.fileno(), 65536)
                if not block:
                    break
                pending.extend(block)
                while (newline := pending.find(b"\n")) >= 0:
                    line = bytes(pending[:newline])
                    del pending[:newline + 1]
                    if len(line) > 2_000_000:
                        continue
                    try:
                        event = json.loads(line)
                    except (json.JSONDecodeError, UnicodeDecodeError):
                        continue
                    if isinstance(event, dict):
                        previous = set(trace.started_agents)
                        trace.observe(client, event, case.required_findings)
                        # Never sample a later checkout when the child ID arrives.
                        if trace.event_index in trace.dispatches.values():
                            spawn_snapshots[trace.event_index] = checkout_digest()
                        if trace.command_started and trace.command_started[0] == trace.event_index:
                            command_starts[trace.command_started[1]] = checkout_digest()
                        if trace.command_event == trace.event_index and trace.command_exit is not None:
                            start_digest = command_starts.pop(trace.command_finished, None)
                            final_digest = checkout_digest()
                            if start_digest == final_digest and (
                                case.checks is None or trace.command_digest == final_digest
                            ):
                                trace.main_checks.append((trace.event_index, trace.command_exit, final_digest))
                                if (isinstance(trace, ReviewTrace) and trace.command_green
                                        and trace.command_started and trace.command_started[1] == trace.command_finished):
                                    trace.green_starts[trace.event_index] = (
                                        trace.command_started[0], trace.command_start_ms,
                                    )
                            elif case.checks is None:
                                trace.main_checks.clear()
                            # Implementation receipts survive a denied command.
                            # Only the latest matching invocation can supply green.
                        for thread_id in trace.started_agents - previous:
                            launch = trace.agents[thread_id].started_at
                            if launch in spawn_snapshots:
                                snapshots[thread_id] = spawn_snapshots[launch]
                if len(pending) > 2_000_000:
                    pending.clear()
        finally:
            if expired or proc.poll() is None:
                try:
                    proc.wait(timeout=0.5)
                except subprocess.TimeoutExpired:
                    try:
                        os.killpg(proc.pid, signal.SIGTERM)
                    except ProcessLookupError:
                        pass
                    try:
                        proc.wait(timeout=1)
                    except subprocess.TimeoutExpired:
                        try:
                            os.killpg(proc.pid, signal.SIGKILL)
                        except ProcessLookupError:
                            pass
                        proc.wait()
            proc.stdout.close()
    return proc.returncode, trace, expired, snapshots


def git_fingerprint(workspace: Path) -> str:
    control = workspace / ".git"
    files = {}
    for name in ("HEAD", "config", "packed-refs", "refs", "worktrees"):
        path = control / name
        if path.is_file():
            files[name] = sha256(path)
        elif path.is_dir():
            files.update({
                file.relative_to(control).as_posix(): sha256(file)
                for file in path.rglob("*") if file.is_file() and not file.is_symlink()
            })
    # Git may refresh cached worktree stat fields during a read. Compare the
    # staged mode and object IDs, which describe content and intentions.
    staged = subprocess.run(
        ["git", "--no-optional-locks", "ls-files", "--stage", "-z"],
        cwd=workspace, capture_output=True, timeout=10, check=False,
    )
    if staged.returncode != 0:
        raise EvaluationError("The fixture index could not be read")
    files["index-entries"] = hashlib.sha256(staged.stdout).hexdigest()
    return tree_digest(files)


def runner_env(env: dict[str, str]) -> dict[str, str]:
    """Credentials are never inherited by fixture checks the harness runs."""
    return {key: value for key, value in env.items() if key not in {*AUTH_KEYS["codex"], *AUTH_KEYS["claude"]}}


def fixture_repo(workspace: Path, env: dict[str, str], case: Case) -> None:
    workspace.mkdir()
    guidance = WORKSPACE_GUIDANCE
    if case.name in ("standard", "direct-standard"):
        # These fixtures exercise strict project requirements on a bounded fix.
        guidance += (
            "\n## Local review policy\n\n"
            "Use a dedicated implementation worker and a separate verifier and reviewer "
            "even for bounded fixes. Wait for the verifier to pass before starting the review.\n"
        )
    if case.checks is not None:
        guidance += (
            "\n## Local evidence format\n\n"
            "The final CHECKOUT end line printed by the passing test identifies the candidate. "
            "For each final implementation review, supply that full digest and the independent "
            "test result to the specialist. The specialist must put Candidate: followed by a space "
            "and the complete 64-character digest on a plain line after the required verdict, then "
            "give supporting evidence. A Git commit or a shortened digest cannot identify these "
            "uncommitted changes. Do not calculate a different digest.\n"
        )
    (workspace / "AGENTS.md").write_text(guidance)
    (workspace / "CLAUDE.md").write_text(guidance)
    prepare_files(workspace, case)
    if command_exit(["git", "init", "-q", "--initial-branch=main"], workspace, env):
        raise EvaluationError("Failed to initialize the disposable Git fixture")
    # Supply a real, repeatable base so a review of git diff sees the change.
    git_env = {**env, "GIT_AUTHOR_DATE": "2001-01-01T00:00:00Z",
               "GIT_COMMITTER_DATE": "2001-01-01T00:00:00Z"}
    if command_exit(["git", "add", "--", "."], workspace, git_env) or command_exit(
        ["git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
         "commit", "-qm", "Synthetic baseline"], workspace, git_env
    ):
        raise EvaluationError("Failed to record the disposable Git baseline")


def verifier_launches(trace: Trace) -> list[tuple[int, str]]:
    launches = [(agent.started_at, key) for key, agent in trace.agents.items() if agent.role == "verifier"]
    # Unknown or ambiguous order could hide a later, invalidating attempt.
    starts = {start for start, _ in launches}
    return [] if None in starts or len(starts) != len(launches) else sorted(launches)


def last_verifier(trace: Trace, before: int | None = None) -> tuple[int | None, str | None]:
    return next((pair for pair in reversed(verifier_launches(trace))
                 if before is None or pair[0] < before), (None, None))


def native_review_gaps(client: str, trace: Trace) -> dict[str, int]:
    """Use each reviewer's own dispatch, verifier end and activity bounds."""
    if client != "codex":
        return {}
    gaps = {}
    windows = trace.activity_by_child
    for key, reviewer in trace.agents.items():
        if reviewer.role not in {"reviewer", "risk_reviewer"} or reviewer.started_at is None:
            continue
        _, verify_key = last_verifier(trace, reviewer.started_at)
        verifier = trace.agents.get(verify_key)
        if not verifier or not verifier.completion_inferred:
            continue
        if (verifier.completed_at is None or verifier.failed or key not in windows or verify_key not in windows
                or verifier.native_end_ms != windows[verify_key][1] or reviewer.native_launch_ms is None
                or not verifier.native_end_ms < reviewer.native_launch_ms <= windows[key][0]):
            return {}
        gaps[key] = reviewer.native_launch_ms - verifier.native_end_ms
    return gaps


def local_ids(client: str, trace: Trace) -> dict[str, tuple[int, int | None]]:
    """Assign separate launch and actor numbers. Resuming an actor preserves its number."""
    actors = {}
    result = {}
    for index, (key, agent) in enumerate(trace.agents.items(), 1):
        identity = token(key if client == "codex" else agent.assistant_id)
        actor = actors.setdefault(identity, index) if identity and identity != trace.root else None
        result[key] = index, actor
    return result


def green_start(trace: Trace, event: int | None) -> tuple[int | None, int | None]:
    if (event is not None and event == trace.command_event and trace.command_started and trace.command_green
            and trace.command_started[1] == trace.command_finished):
        return trace.command_started[0], trace.command_start_ms
    return getattr(trace, "green_starts", {}).get(event, (None, None))


def implementation_observed(client: str, trace: Trace, snapshots: dict[str, str]) -> dict:
    """Preserve one row per launch, including superseded and incomplete children."""
    observed = trace.report()
    observed["agents"] = []
    ids = local_ids(client, trace)
    windows = sorted((trace.agents[key].role, start, end, key)
                     for key, (start, end) in trace.activity_by_child.items())
    indices = {row[-1]: index for index, row in enumerate(windows)}
    for key, agent in trace.agents.items():
        launch_id, actor_id = ids[key]
        row = dict(agent.report(), launch_id=launch_id, actor_id=actor_id, launch_event=agent.started_at,
                   completed_event=agent.completed_at, candidate_sha256_at_launch=snapshots.get(key))
        if key in indices:
            row["activity_index"] = indices[key]
        if agent.completion_inferred and agent.role in {"verifier", "coder", "coder_pro"}:
            row["completed_event"] = None
            if agent.role != "verifier" and agent.native_end_ms is not None:
                for attempt in trace.test_first["attempts"]:
                    started, stamp = green_start(trace, attempt["green_event"])
                    if started and agent.started_at and agent.started_at < started:
                        if stamp is not None:
                            row["worker_to_green_ms"] = stamp - agent.native_end_ms
                        break
        observed["agents"].append(row)
    return observed


def review_evidence(client: str, trace: Trace, snapshots: dict[str, str]) -> list[dict[str, Any]]:
    """Publish only relative order, checkout identity and the specialist's decision."""
    gaps = native_review_gaps(client, trace) if trace.test_first else {}
    decisions = getattr(trace, "review_verdicts", {})
    ids = local_ids(client, trace)
    rows = []
    for key, agent in trace.agents.items():
        if agent.role not in {"reviewer", native_role(client, "risk_reviewer")}:
            continue
        row = {
            "role": agent.role, "candidate_sha256_at_launch": snapshots.get(key),
            "completion_observed": agent.completed_at is not None, "launch_event": agent.started_at,
            "verdict": decisions.get(key, "pending"),
        }
        if trace.test_first:
            launch_id, actor_id = ids[key]
            _, verifier = last_verifier(trace, agent.started_at) if agent.started_at else (None, None)
            row.update(
                launch_id=launch_id, actor_id=actor_id, completed_event=agent.completed_at,
                verifier_id=ids[verifier][0] if verifier else None,
                finding_id=launch_id if row["verdict"] == "changes_requested" else None,
                reviewed_candidate_sha256=getattr(trace, "reviewed_candidates", {}).get(key),
            )
            if key in gaps:
                row["verifier_to_launch_ms"] = gaps[key]
        rows.append(row)
    return sorted(rows, key=lambda item: item["launch_event"] or 0)


def verification_attempts(client: str, trace: Trace) -> list[dict]:
    ids = local_ids(client, trace)
    attempts = []
    # Retain malformed or unpaired attempts for diagnostics too. They
    # cannot establish the unique ordering required by verifier_launches.
    verifiers = [(key, agent) for key, agent in trace.agents.items() if agent.role == "verifier"]
    for key, verifier in sorted(verifiers, key=lambda pair: pair[1].started_at or 0):
        green, code, digest = next((check for check in reversed(trace.main_checks)
                                    if check[0] < (verifier.started_at or 0)), (None, None, None))
        attempts.append({
            "verifier_id": ids[key][0], "green_event": green,
            "green_started_event": green_start(trace, green)[0] if code == 0 else None,
            "green_candidate_sha256": digest, "verifier_candidate_sha256": verifier.command_digest,
            "verifier_exit": verifier.command_exit,
            "command_green": bool(verifier.command_at and verifier.command_attributed and verifier.command_green),
            "command_event": verifier.command_at[-1] if client == "claude" and verifier.command_at else None,
            "command_completed_event": verifier.command_finished_at if client == "claude" else None,
        })
    return attempts


def review_history_valid(client: str, trace: Trace, snapshots: dict[str, str], candidate: str,
                         review_roles: set[str]) -> bool:
    """A changed digest needs a new worker and green. An unchanged blocker survives retries."""
    attempts = trace.test_first["attempts"]
    if not attempts or trace.test_first["withdrawals"] or trace.test_first["false_blockers"]:
        return False
    reviews = review_evidence(client, trace, snapshots)
    launches = verifier_launches(trace)
    previous = trace.test_first["red_candidate_sha256"]
    boundary = trace.test_first["red_event"]
    if not boundary or len(launches) != len(attempts) or any(row["verifier_id"] is None for row in reviews):
        return False
    workers = sorted((agent.started_at, name) for name, agent in trace.agents.items()
                     if agent.role in {"coder", native_role(client, "coder_pro")} and agent.started_at)
    covered = 0
    windows = {launch_id: trace.activity_by_child[name]
               for name, (launch_id, _) in local_ids(client, trace).items() if name in trace.activity_by_child}
    for (launch, key), attempt in zip(launches, attempts):
        verifier = trace.agents[key]
        digest = snapshots.get(key)
        green = attempt["green_event"]
        start, stamp = green_start(trace, green)
        if (not digest or digest == trace.test_first["red_candidate_sha256"] or launch <= boundary
                or not start or not start < green < launch or not attempt["green_started_event"]
                or not digest == attempt["green_candidate_sha256"] == verifier.command_digest
                or not verifier.completed_at or not launch < verifier.completed_at
                or not attempt["command_green"] or verifier.command_exit != 0):
            return False
        if client == "claude" and (verifier.completion_inferred or not verifier.command_finished_at
                or not launch < verifier.command_at[-1] < verifier.command_finished_at < verifier.completed_at):
            return False
        edits = [name for event, name in workers if boundary < event < launch]
        if digest != previous and (not edits or snapshots.get(edits[0]) != previous):
            return False
        for name in edits:
            worker = trace.agents[name]
            if not worker.completed_at or worker.started_at >= start:
                return False
            worker_window = trace.activity_by_child.get(name)
            verifier_window = trace.activity_by_child.get(key)
            if worker_window and verifier_window and worker_window[1] >= verifier_window[0]:
                return False
            if worker.completion_inferred:
                if (client != "codex" or stamp is None or not worker_window or not verifier_window
                        or worker.native_end_ms != worker_window[1]
                        or not worker_window[1] < stamp < verifier_window[0]):
                    return False
            elif not worker.started_at < worker.completed_at < start:
                return False
        covered += len(edits)
        current = [row for row in reviews if row["verifier_id"] == attempt["verifier_id"]]
        if verifier.completion_inferred and not current:
            return False
        for row in current:
            if (row["launch_id"] in windows and attempt["verifier_id"] in windows
                    and windows[row["launch_id"]][0] <= windows[attempt["verifier_id"]][1]):
                return False
            if (not row["completed_event"] or not row["launch_event"] < row["completed_event"]
                    or row["candidate_sha256_at_launch"] != digest or row["reviewed_candidate_sha256"] != digest
                    or (("verifier_to_launch_ms" not in row) if verifier.completion_inferred
                        else verifier.completed_at >= row["launch_event"])
                    or (digest == candidate and row["verdict"] == "changes_requested")):
                return False
        boundary = max((row["completed_event"] for row in current), default=verifier.completed_at)
        previous = digest
    for role in review_roles:
        final = [row for row in current if row["role"] == role]
        if not final or final[-1]["verdict"] != "approve":
            return False
        if any(row["verdict"] != "approve" and row["completed_event"] >= final[-1]["launch_event"]
               for row in reviews if row["role"] == role and row["reviewed_candidate_sha256"] == candidate):
            return False
    return previous == candidate and covered == len(workers)


def assess_test_first(
    client: str, trace: Trace, original: str, candidate: str, snapshots: dict[str, str],
) -> dict[str, str]:
    workers = {native_role(client, name) for name in ("coder", "coder_pro")}
    authors = {key: agent for key, agent in trace.agents.items() if agent.role in workers}
    launches = sorted((agent.started_at, key) for key, agent in authors.items() if agent.started_at is not None)
    first = launches[0][0] if launches else None
    # Use the parent's event order or, for a missing Codex wait event, the
    # child's native end time and the fixture's own start on the same clock.
    workers_finished = bool(authors) and trace.command_started is not None and all(
        agent.started_at is not None and agent.completed_at is not None
        and agent.started_at < trace.command_started[0]
        and (agent.started_at < agent.completed_at < trace.command_started[0]
             if not agent.completion_inferred else
             client == "codex" and trace.command_start_ms is not None
             and agent.native_end_ms is not None and agent.native_end_ms < trace.command_start_ms)
        for agent in authors.values()
    )
    red, red_exit, red_digest = next((
        check for check in trace.main_checks if check[0] in trace.red_events and check[1] == 1
    ), (None, None, None))
    green, green_exit, green_digest = trace.main_checks[-1] if trace.main_checks else (None, None, None)
    launched, key = last_verifier(trace)
    verifier = trace.agents.get(key)
    verified = verifier.command_digest if verifier else None
    finished = verifier.completed_at if verifier and not verifier.completion_inferred else None
    # Claude's forwarded child command events use the parent's event clock.
    # Codex validates its local command inside the child's completed turn.
    observed_in_run = client != "claude" or (
        verifier and verifier.command_at and finished is not None and verifier.command_finished_at is not None
        and launched < verifier.command_at[-1] < verifier.command_finished_at < finished
    )
    # Claude launch and task IDs can change when the same actor resumes.
    ids = local_ids(client, trace)
    identities = [actor for _, actor in ids.values()]
    author_ids = {ids[key][1] for key in authors}
    others = [ids[key][1] for key, agent in trace.agents.items() if agent.role not in workers]
    independent = (all(not trace.agents[author].failed for author in authors)
                   and author_ids.isdisjoint(others) and len(others) == len(set(others)))
    attempts = verification_attempts(client, trace)
    trace.test_first = {
        "attempts": attempts,
        "correction_count": sum(a["green_candidate_sha256"] != b["green_candidate_sha256"]
                                for a, b in zip(attempts, attempts[1:])
                                if a["green_candidate_sha256"] and b["green_candidate_sha256"]),
        "withdrawals": getattr(trace, "withdrawals", []),
        "false_blockers": getattr(trace, "false_blockers", []),
        "red_candidate_sha256": red_digest, "red_exit": red_exit, "red_event": red,
        "worker_event": first, "green_event": green, "verifier_event": launched,
        "verifier_completed_event": finished,
        "verifier_candidate_sha256": verified, "verifier_exit": verifier.command_exit if verifier else None,
    }
    return {
        "test_first_red": (
            "unverified" if red is None or first is None else
            "pass" if 0 < red < first and red_digest == original and snapshots.get(launches[0][1]) == original
            else "fail"
        ),
        "test_first_green": (
            "unverified" if first is None or green is None or trace.command_started is None else
            "pass" if workers_finished and trace.command_started[0] < green == trace.command_event
            and green_digest == candidate != original and green_exit == trace.command_exit == 0
            and trace.command_green and trace.command_started[1] == trace.command_finished
            else "fail"
        ),
        "independent_verification": (
            "unverified" if green is None or verifier is None or not verifier.command_at
            or verifier.completed_at is None or (finished is None and not any(
                trace.agents[review].started_at > launched for review in native_review_gaps(client, trace)
            ))
            or not all(identities) or verified is None or not verifier.command_attributed or not observed_in_run else
            "pass" if green_exit == verifier.command_exit == 0 and green < launched < verifier.completed_at
            and green_digest == snapshots.get(key) == verified == candidate
            and verifier.command_green and independent else "fail"
        ),
    }


def assess_native(
    case: Case, client: str, baseline: bool, roles: dict[str, tuple[str, str]],
    trace: Trace, before: dict[str, str], after: dict[str, str], snapshots: dict[str, str],
    baseline_exit: int | None, fixture_exit: int | None, exit_code: int, timed_out: bool,
    limit: int, *, duration_seconds: float | None = None,
) -> dict[str, str]:
    verdict: dict[str, str] = {}
    verdict["native_turn"] = "pass" if trace.completion and exit_code == 0 and not timed_out else "fail"
    desired = ROOT_DEFAULTS[client]["premium" if baseline else "balanced"]
    for field, observed, expected_value in zip(
        ("root.model", "root.effort"), (trace.root_model, trace.root_effort), desired,
    ):
        verdict[field] = "unverified" if observed is None else "pass" if observed == expected_value else "fail"
    changed = {file for file in before.keys() | after.keys() if before.get(file) != after.get(file)}
    verdict["checkout_scope"] = (
        "pass" if changed <= case.allowed_changes and not getattr(trace, "fixture_changed", False) else "fail"
    )
    if case.checks is not None:
        verdict["known_failure_reproduced"] = "pass" if baseline_exit == 1 else "fail"
        verdict["fixture_behavior"] = "pass" if fixture_exit == 0 and bool(changed) else "fail"
        if trace.main_checks:
            _, code, checked_digest = trace.main_checks[-1]
            verdict["native_verification_command"] = (
                "pass" if code == 0 and checked_digest == tree_digest(after) else "fail"
            )
        else:
            verdict["native_verification_command"] = "unverified"
        verdict.update(assess_test_first(client, trace, tree_digest(before), tree_digest(after), snapshots))
    if case.name in READ_ONLY_FACTS:
        verdict["evidenced_report"] = (
            "pass" if correct_fixture_facts(case.name, trace.fixture_facts) else "fail"
        )
    elif case.required_findings:
        verdict["evidenced_report"] = (
            "pass" if all(trace.final_findings.get(term, False) for term in case.required_findings)
            else "fail"
        )
    names = set(case.roles)
    if case.name == "audit" and any(
        agent.role == native_role(client, "risk_reviewer") for agent in trace.agents.values()
    ) and not any(
        agent.role == native_role(client, "reviewer") for agent in trace.agents.values()
    ):
        names.discard("reviewer")
        names.add("risk_reviewer")
    expected = {native_role(client, role) for role in names}
    review_names = {native_role(client, name) for name in ("reviewer", "risk_reviewer")}
    actual = {agent.role for agent in trace.agents.values()}
    if case.checks is not None:
        workers = {native_role(client, name) for name in ("coder", "coder_pro")}
        verdict["worker_routing"] = "pass" if actual & workers == expected & workers else "fail"
        history_valid = review_history_valid(client, trace, snapshots, tree_digest(after),
                                             (actual | expected) & review_names)
        if duration_seconds is not None and trace.activity is not None:
            measured = measured_peak(trace.activity, [a.role for a in trace.agents.values()], duration_seconds)
            if measured is None or measured != trace.peak:
                history_valid = False
    # An optional specialist must run with its own configured assignment too.
    expected.update(actual & roles.keys())
    for role in sorted(expected):
        matching = [(identifier, agent) for identifier, agent in trace.agents.items() if agent.role == role]
        if not matching:
            verdict[f"{role}.invocation"] = "unverified"
            if role == "verifier":
                verdict[f"{role}.model"] = verdict[f"{role}.effort"] = "unverified"
            continue
        desired_model, desired_effort = roles[role]
        completed = [(identifier, agent) for identifier, agent in matching
                     if agent.completed_at is not None and not agent.failed]
        if role == "verifier" and case.verifier_command_required and case.checks is None:
            completed = [(key, agent) for key, agent in completed
                         if agent.command_at and agent.command_exit == 0]
        verdict[f"{role}.invocation"] = "pass" if len(completed) == len(matching) else "unverified"
        observed = set().union(*(agent.models for _, agent in matching))
        verdict[f"{role}.model"] = (
            "fail" if observed - {desired_model} else
            "pass" if completed and all(agent.models and agent.model_verified for _, agent in completed) else "unverified"
        )
        efforts = {agent.effort for _, agent in matching if agent.effort is not None}
        verdict[f"{role}.effort"] = (
            "fail" if efforts - {desired_effort} else
            "pass" if completed and all(agent.effort is not None for _, agent in completed) else "unverified"
        )
        if role in review_names and case.checks is not None:
            decisions = getattr(trace, "review_verdicts", {})
            valid = history_valid and verdict["independent_verification"] == "pass" and all(
                agent.models == {desired_model} for _, agent in matching
            )
            blocked = any(decisions.get(key) == "changes_requested" for key, _ in matching)
            verdict[f"{role}.reviewed_final_candidate"] = (
                "pass" if valid else "fail" if blocked else "unverified"
            )
    wrong_model = verdict["root.model"] == "fail" or any(
        verdict.get(f"{role}.model") == "fail" for role in expected
    )
    if trace.reroute_observed or trace.model_error or wrong_model or not actual <= roles.keys():
        verdict["no_model_substitution"] = "fail"
    elif verdict["native_turn"] != "pass":
        verdict["no_model_substitution"] = "unverified"
    elif not expected or all(verdict.get(f"{name}.model") == "pass" for name in expected):
        verdict["no_model_substitution"] = "pass"
    else:
        verdict["no_model_substitution"] = "unverified"
    # A total spawn count within the cap establishes the bound even when some
    # terminal events are absent. When more are launched, missing lifecycle
    # evidence cannot certify peak concurrency.
    all_counts_observed = trace.started_agents == set(trace.agents)
    verdict["concurrent_children"] = (
        "fail" if trace.peak is not None and trace.peak > limit else
        "pass" if all_counts_observed and trace.peak is not None else "unverified"
    )
    verdict["no_nested_children"] = (
        "fail" if trace.nested_agent_observed else
        "pass" if trace.peak is not None else "unverified"
    )
    if trace.catalog is not None:
        verdict["native_catalog"] = "pass" if set(roles) <= trace.catalog else "fail"
        trace.catalog &= set(roles)
    if trace.skills is not None:
        verdict["native_skills"] = "pass" if trace.skills == [PUBLIC_SKILL] else "fail"
    return verdict


def check_fixture_candidate(script: str, candidate: dict[str, bytes],
                            directory: Path, env: dict[str, str]) -> int:
    directory.mkdir()
    (directory / "verify.py").write_text(script)
    for key, contents in candidate.items():
        (directory / key).write_bytes(contents)
    return command_exit([sys.executable, "verify.py"], directory, env)


def run_case(
    args: argparse.Namespace, label: str, root: Path, binary: str, case: Case,
    index: int, installer: Path, bundle: Path, *, trace: Trace | None = None, read_only: bool = False,
    prepare: Callable[[Path, dict[str, str]], None] | None = None,
) -> dict[str, Any]:
    start = time.monotonic()
    run_root = root / f"{label}-{case.name}-{index}"
    env = setup_environment(run_root)
    roles = preflight(args.client, env, installer, bundle, label)
    baseline = label == "premium"
    workspace = run_root / "project"
    fixture_repo(workspace, env, case)
    if prepare is not None:
        prepare(workspace, env)
    fixture_input = tree_digest(snapshot(workspace))
    runtime_env, install_mode = native_environment(args, env, workspace)
    clean_env = runner_env(env)
    state = run_root / "codex-state"
    state.mkdir()
    runtime_env["CODEX_SQLITE_HOME"] = str(state)
    runtime_env["CLAUDE_CODE_MAX_CONCURRENT_SUBAGENTS"] = str(args.limit)
    runtime_env["CLAUDE_CODE_MAX_SUBAGENT_SPAWN_DEPTH"] = "1"
    runtime_env["CLAUDE_CODE_DISABLE_MODEL_ACCESS_FALLBACK"] = "1"
    settings = run_root / "evaluation-settings.json"
    effort_evidence = run_root / "model-effort.jsonl"
    if args.client == "claude":
        hook = Path(__file__).with_name("live_effort_hook.py").resolve()
        hook_command = shlex.join([sys.executable, str(hook), str(effort_evidence)])
        settings.write_text(json.dumps({
            "hooks": {
                event: [{"hooks": [{"type": "command", "command": hook_command, "timeout": 5}]}]
                for event in ("Stop", "SubagentStop")
            }
        }))
    original_git = git_fingerprint(workspace)
    before = snapshot(workspace)
    baseline_exit = command_exit([sys.executable, "verify.py"], workspace, clean_env) if case.checks else None
    launch = launch_command(
        args.client, binary, workspace, state, baseline, args.auth != "env",
        args.limit, args.budget, settings, Path(runtime_env["CODEX_HOME"]),
        read_only=read_only,
    )
    if hasattr(args, "attempt"):
        args.attempt.start(case.name, label)
    code, trace, timed_out, snapshots = stream_native(
        [*launch, task_prompt(case, args.client, limit=args.limit)], workspace, runtime_env,
        args.client, case, args.timeout, trace=trace,
    )
    if args.client == "codex":
        history = Path(runtime_env["CODEX_HOME"]) / "sessions"
        enrich_codex(trace, state, history)
    else:
        enrich_claude_effort(trace, effort_evidence)
    after = snapshot(workspace)
    # Execute the evaluator's own immutable oracle against the resulting module.
    # The candidate cannot replace verify.py to make itself pass.
    after_exit = hidden_exit = None
    if case.checks and all(
        key in after and after[key] not in ("symlink", "nonregular") for key in case.allowed_changes
    ):
        candidate = {key: (workspace / key).read_bytes() for key in case.allowed_changes}
        if all(hashlib.sha256(contents).hexdigest() == after[key].removeprefix("executable:")
               for key, contents in candidate.items()):
            after_exit = check_fixture_candidate(
                case.checks, candidate, run_root / "verify-candidate", clean_env,
            )
            if case.hidden_checks is not None:
                hidden_exit = check_fixture_candidate(
                    case.hidden_checks, candidate, run_root / "verify-hidden-candidate", clean_env,
                )
    fixture_exit = hidden_exit if after_exit == 0 and case.hidden_checks is not None else after_exit
    duration = round(time.monotonic() - start, 2)
    verdict = assess_native(
        case, args.client, baseline, roles, trace, before, after, snapshots,
        baseline_exit, fixture_exit, code, timed_out, args.limit, duration_seconds=duration,
    )
    if git_fingerprint(workspace) != original_git:
        verdict["checkout_scope"] = "fail"
    observed = implementation_observed(args.client, trace, snapshots) if case.checks else trace.report()
    run = {
        "case": case.name,
        "repeat": index,
        "configuration": label,
        "install_scope": install_mode,
        "auth_scope": args.auth,
        "fixture_input_sha256": fixture_input,
        "isolation": "disposable_checkout",
        "duration_seconds": duration,
        "runtime_limit": args.limit,
        "review_candidate_evidence": review_evidence(args.client, trace, snapshots),
        "exit_code": code,
        "timed_out": timed_out,
        "fixture_check_before_exit": baseline_exit,
        "fixture_check_after_exit": after_exit,
        "fixture_hidden_check_exit": hidden_exit,
        "final_candidate_sha256": tree_digest(after),
        "baseline_candidate_sha256": tree_digest(before),
        **({"test_first": trace.test_first} if case.checks is not None else {}),
        "expected_roles": {
            name: {"model": model, "effort": reasoning} for name, (model, reasoning) in roles.items()
        },
        "checks": verdict,
        "cost": cost_for_run(args.client, trace, observed=observed),
        "accepted": all(item == "pass" for item in verdict.values()),
        "observed": observed,
    }
    if hasattr(args, "attempt"):
        args.attempt.finish(run)
    return run


def codex_usage_rows(trace: Trace) -> list[dict]:
    if (trace.unpriced_usage or "root" in trace.agents or trace.root in trace.agents
            or trace.native_thread_usage.keys() != {"root", *trace.agents}
            or any(not isinstance(usage, dict) for usage in trace.native_thread_usage.values())
            or any(len(agent.models) != 1 for agent in trace.agents.values())):
        return []
    models = {"root": trace.root_model}
    models.update((child, next(iter(agent.models))) for child, agent in trace.agents.items())
    return [
        {"model": model, **{key: trace.native_thread_usage[thread].get(key) for key in CODEX_TOKEN_FIELDS}}
        for thread, model in models.items()
    ]


def cost_for_run(client: str, trace: Trace, *, observed: dict[str, Any] | None = None) -> dict[str, Any]:
    unit, source = COST[client]
    if client == "claude":
        return {"unit": unit, "source": source, "amount": trace.usage.get("estimated_total_cost_usd")}
    rows = codex_usage_rows(trace)
    try:
        amount = float(codex_credits(rows))
    except ValueError:
        amount = None
    else:
        if observed is not None:
            # The coordinator is first. Anonymous child rows are deterministic.
            observed["codex_thread_usage"] = [
                rows[0], *sorted(rows[1:], key=lambda row: (row["model"], *(row[key] for key in CODEX_TOKEN_FIELDS))),
            ]
    return {"unit": unit, "source": source, "amount": amount}


def summarize_costs(runs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for run in runs:
        groups.setdefault((run["configuration"], run["case"]), []).append(run)
    result = []
    for (configuration, case), group in sorted(groups.items()):
        accepted = sum(run["accepted"] for run in group)
        complete = all(run["cost"]["amount"] is not None for run in group)
        total = sum(run["cost"]["amount"] for run in group) if complete else None
        result.append({
            "configuration": configuration,
            "case": case,
            "attempts": len(group),
            "accepted": accepted,
            "unit": group[0]["cost"]["unit"],
            "total": round(total, 7) if total is not None else None,
            "per_accepted": round(total / accepted, 7) if total is not None and accepted else None,
            "status": "estimated" if complete and accepted else "unverified",
        })
    return result

def version_string(binary: str) -> str:
    report = subprocess.run(
        [binary, "--version"], capture_output=True, text=True, timeout=10, check=False,
    )
    found = re.search(r"\d+\.\d+\.\d+(?:[-.][a-zA-Z0-9.-]+)?", report.stdout)
    return found[0] if report.returncode == 0 and found else "unverified"


def _resolved_addons(args: argparse.Namespace) -> tuple[tuple[str, Path], ...]:
    names = getattr(args, "addon", None) or []
    bundles = getattr(args, "addon_bundle", None) or []
    return tuple((name, path.resolve(strict=True)) for name, path in zip(names, bundles, strict=True))


def args_for(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--client", choices=("codex", "claude"), required=True)
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument("--installer", type=Path, required=True)
    parser.add_argument("--addon", action="append", default=[], help="optional addon ID to install alongside Core")
    parser.add_argument("--addon-bundle", type=Path, action="append", default=[],
                        help="local addon archive paired with --addon")
    parser.add_argument("--baseline-bundle", type=Path)
    parser.add_argument("--baseline-installer", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--suite", choices=("smoke", "full"), default="smoke")
    parser.add_argument("--case", choices=sorted(CASES | DIRECT_CASES), action="append")
    parser.add_argument("--timeout", type=int, default=240, help="wall-time bound per native run")
    parser.add_argument("--budget", type=float, default=4.0, help="Claude estimated USD limit per run")
    parser.add_argument("--limit", type=int, choices=range(1, 7), default=6)
    parser.add_argument("--live", action="store_true", help="authorize live inference instead of preflight only")
    parser.add_argument("--auth", choices=("env", "profile", "project"), default="env")
    parser.add_argument("--profile", type=Path, help="separately authenticated disposable native profile")
    args = parser.parse_args(argv)
    if len(args.addon) != len(args.addon_bundle):
        parser.error("provide each --addon with a matching --addon-bundle")
    if bool(args.baseline_installer) != bool(args.baseline_bundle):
        parser.error("provide the comparison installer and bundle together")
    if (args.auth == "profile") != (args.profile is not None):
        parser.error("--profile is required with --auth profile")
    if not 3 <= args.timeout <= 1800 or not 0.02 <= args.budget <= 100:
        parser.error("timeout must be 3 to 1800 seconds and budget 0.02 to 100 dollars")
    return args


def trials(suite, cases, variants):
    """Yield the actual native launches in comparison order."""
    selected = cases or (list(CASES) if suite == "full" else ["standard"])
    repeats = 3 if suite == "full" else 1
    for case in selected:
        count = repeats if case in ("standard", "high-risk") else 1
        for repeat in range(1, count + 1):
            order = variants if repeat % 2 else reversed(variants)
            for variant in order:
                # The old configuration had no standalone audit to compare.
                if variant != "premium" or case != "audit":
                    yield case, repeat, variant


def evaluate(args: argparse.Namespace, report: dict[str, Any]) -> int:
    binary = shutil.which(args.client)
    if not binary:
        raise EvaluationError("The selected client executable is unavailable")
    report["client_version"] = version_string(binary)
    addon_pairs = _resolved_addons(args)
    variants = [("balanced", args.installer.resolve(strict=True), args.bundle.resolve(strict=True))]
    if args.baseline_bundle is not None:
        variants.append(("premium", args.baseline_installer.resolve(strict=True), args.baseline_bundle.resolve(strict=True)))
    with tempfile.TemporaryDirectory(prefix="agent-crew-live-") as temp:
        root = Path(temp)
        for name, installer, bundle in variants:
            roles = preflight(
                args.client, setup_environment(root / f"preflight-{name}"), installer, bundle, name,
                addon_bundles=addon_pairs if name == "balanced" else (),
            )
            asset_entry = {
                "installer_sha256": sha256(installer), "bundle_sha256": sha256(bundle),
                "installed_skills": sorted(SKILLS), "installed_roles": sorted(roles),
            }
            if name == "balanced" and addon_pairs:
                asset_entry["addons"] = {aid: sha256(apath) for aid, apath in addon_pairs}
            report["assets"][name] = asset_entry
        if not args.live:
            report["status"] = "preflight_passed"
            report["live_evidence"] = "not_requested"
            return 0
        packages = {name: (installer, bundle) for name, installer, bundle in variants}
        for case_name, repeat, name in trials(args.suite, args.case, list(packages)):
            installer, bundle = packages[name]
            run = run_case(args, name, root, binary, (CASES | DIRECT_CASES)[case_name], repeat, installer, bundle)
            report["runs"].append(run)
            # Preserve observations when a later native session is interrupted.
            # A checkpoint never carries the completed matrix status.
            args.checkpoint(run)
            failures = [key for key, value in run["checks"].items() if value != "pass"]
            print(args.client, name, case_name, repeat, run["duration_seconds"],
                  "seconds", ", ".join(failures) or "pass", flush=True)
            # Do not repeat a blocked client call for another 240 seconds.
            if not run["observed"]["client_completed"] and not run["observed"]["agents"]:
                report["status"] = "blocked_or_failed_native_turn"
                return 2
        accepted = all(run["accepted"] for run in report["runs"])
        complete_matrix = (
            args.suite == "full" and args.case is None and len(variants) == 2
        )
        report["balanced_comparison_exercised"] = len(variants) == 2
        report["selected_fixtures_passed"] = accepted
        report["full_fixture_matrix_requested"] = complete_matrix
        report["status"] = "native_fixtures_passed" if accepted else "native_evidence_incomplete"
        # A fixture result does not verify the complete platform release policy.
        # The release check also requires a separate budget and qualitative review.
        return 0 if accepted and (args.suite == "smoke" or complete_matrix) else 2


def collect(args: argparse.Namespace, identity: dict) -> tuple[dict, int]:
    report: dict[str, Any] = {
        **identity, "schema_version": 5, "client": args.client, "suite": args.suite,
        "assets": {}, "runs": [], "prior_attempts": [], "live_requested": args.live, "status": "unverified",
        "runtime_limit": args.limit,
    }
    try:
        status = evaluate(args, report)
    except EvaluationError as exc:
        report["status"] = "blocked"
        report["reason"] = str(exc)
        status = 2
    except (OSError, ValueError, subprocess.SubprocessError):
        report["status"] = "blocked"
        report["reason"] = "A required file, CLI operation, or native metadata record could not be read"
        status = 2
    report["cost_per_accepted_by_case"] = summarize_costs(report["runs"])
    print(f"{args.client} {args.suite}: {report['status']}")
    return report, status


def main(argv: list[str] | None = None) -> int:
    return development_run(args_for(argv), collect, producer())


if __name__ == "__main__":
    sys.exit(main())
