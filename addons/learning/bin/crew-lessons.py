#!/usr/bin/env python3
"""Opt-in, governed per-project lesson store for the Agent Crew learning addon.

Design invariants:
- Disabled by default until a repository explicitly runs `enable --repo DIR`.
- Private per-project SQLite database stored outside the repository under
  `${XDG_STATE_HOME:-$HOME/.local/state}/agent-crew/addons/learning/projects/<project_id>/`.
- Read-only lookup (`retrieve`) never creates directories or modifies state.
- Every lesson version is bound to an immutable SHA-256 content digest; tampering fails loudly.
- Risk-tiered approval governance:
    * routine: executable verification passing (exit 0) + 1 independent reviewer.
    * complex: executable verification passing (exit 0) + 2 distinct independent reviewers.
    * critical: executable verification passing (exit 0) + 2 distinct independent reviewers + human approver.
- Never mutates Core Agent Crew prompts (`skills/agent-crew/` or `roles/`).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import sqlite3
import sys
import time
import tomllib

MARKER_REL = Path(".agent-crew/learning.toml")
VALID_RISKS = ("routine", "complex", "critical")
VALID_OUTCOMES = ("helped", "harmed", "neutral")
EXPIRY_SECONDS = 30 * 24 * 3600
FORBIDDEN_SCOPES = (
    "skills/agent-crew/",
    "roles/",
)
PROJECT_ID_RE = re.compile(r"^[0-9a-f]{32}$")
SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS lessons (
    id TEXT PRIMARY KEY,
    incident_key TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL,
    risk TEXT NOT NULL,
    scope TEXT NOT NULL,
    summary TEXT NOT NULL,
    guidance TEXT NOT NULL,
    check_cmd TEXT NOT NULL,
    author TEXT NOT NULL,
    content_sha256 TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    expires_at INTEGER NOT NULL,
    verified_sha256 TEXT,
    verified_exit INTEGER,
    verified_evidence TEXT,
    reviewer_1 TEXT,
    reviewer_2 TEXT,
    human_approver TEXT,
    approved_at INTEGER,
    withdrawn_reason TEXT,
    superseded_by TEXT,
    helped_count INTEGER NOT NULL DEFAULT 0,
    harmed_count INTEGER NOT NULL DEFAULT 0,
    neutral_count INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS outcomes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    lesson_id TEXT NOT NULL,
    result TEXT NOT NULL,
    note TEXT NOT NULL,
    recorded_at INTEGER NOT NULL,
    FOREIGN KEY (lesson_id) REFERENCES lessons(id)
);
"""


class LearningError(Exception):
    """Expected operational or governance rejection."""

    def __init__(self, code: str, message: str, exit_code: int = 2) -> None:
        super().__init__(message)
        self.code = code
        self.exit_code = exit_code


def _state_root() -> Path:
    xdg = os.environ.get("XDG_STATE_HOME", "").strip()
    base = Path(xdg) if xdg else (Path.home() / ".local/state")
    return base / "agent-crew/addons/learning"


def _db_path(project_id: str) -> Path:
    if not PROJECT_ID_RE.fullmatch(project_id):
        raise LearningError("invalid_project_id", "Invalid project identifier in .agent-crew/learning.toml.")
    return _state_root() / "projects" / project_id / "lessons.sqlite3"


def _ensure_private_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(path, 0o700)


def _content_hash(title: str, risk: str, scope: str, summary: str, guidance: str, check_cmd: str) -> str:
    canonical = json.dumps(
        {
            "title": title,
            "risk": risk,
            "scope": scope,
            "summary": summary,
            "guidance": guidance,
            "check_cmd": check_cmd,
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _validate_scope(scope: str) -> str:
    norm = scope.strip().lstrip("./")
    if not norm:
        norm = "*"
    if ".." in Path(norm).parts or norm.startswith("/"):
        raise LearningError("invalid_scope", "Lesson scope must be repository-relative or '*'.")
    for forbidden in FORBIDDEN_SCOPES:
        if norm == forbidden.rstrip("/") or norm.startswith(forbidden):
            raise LearningError(
                "core_prompt_mutation_forbidden",
                f"Lessons may not target Core prompt paths ({forbidden}).",
            )
    return norm


def _read_marker(repo: Path) -> dict | None:
    marker = repo / MARKER_REL
    if marker.is_symlink():
        raise LearningError("symlink_marker", "Refusing symlinked .agent-crew/learning.toml.")
    if not marker.exists():
        return None
    if not marker.is_file():
        raise LearningError("invalid_marker", ".agent-crew/learning.toml must be a regular file.")
    try:
        data = tomllib.loads(marker.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise LearningError("invalid_marker", f"Cannot parse .agent-crew/learning.toml: {exc}") from None
    if not isinstance(data, dict) or data.get("version") != 1 or not isinstance(data.get("enabled"), bool):
        raise LearningError("invalid_marker", "Invalid .agent-crew/learning.toml schema.")
    project_id = data.get("project_id", "")
    if not isinstance(project_id, str) or not PROJECT_ID_RE.fullmatch(project_id):
        raise LearningError("invalid_marker", "Invalid project_id in .agent-crew/learning.toml.")
    return data


def _require_enabled(repo: Path, *, read_only: bool = False) -> dict:
    if read_only:
        raise LearningError("read_only_mode", "Writes are forbidden in read-only mode.")
    marker = _read_marker(repo)
    if not marker or not marker.get("enabled"):
        raise LearningError(
            "learning_disabled",
            "Project learning is disabled by default. Run `crew-lessons.py enable --repo <dir>` first.",
        )
    return marker


def _open_db(project_id: str, *, read_only: bool = False) -> sqlite3.Connection:
    path = _db_path(project_id)
    if read_only:
        if not path.is_file():
            raise FileNotFoundError(path)
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    else:
        _ensure_private_dir(path.parent)
        conn = sqlite3.connect(str(path))
        os.chmod(path, 0o600)
        conn.executescript(SCHEMA_SQL)
    conn.row_factory = sqlite3.Row
    return conn


def _verify_row_integrity(row: sqlite3.Row) -> None:
    expected = _content_hash(
        row["title"], row["risk"], row["scope"], row["summary"], row["guidance"], row["check_cmd"],
    )
    if row["content_sha256"] != expected:
        raise LearningError(
            "integrity_error",
            f"Lesson {row['id']} failed immutable content checksum verification.",
            exit_code=3,
        )


def _now(override: int | None) -> int:
    return int(time.time()) if override is None else override


def cmd_enable(args: argparse.Namespace) -> dict:
    repo = args.repo.resolve()
    if not repo.is_dir():
        raise LearningError("missing_repo", f"Repository directory not found: {repo}")
    existing = _read_marker(repo)
    project_id = existing["project_id"] if existing else secrets.token_hex(16)
    marker = repo / MARKER_REL
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(
        f'version = 1\nenabled = true\nproject_id = "{project_id}"\n',
        encoding="utf-8",
    )
    conn = _open_db(project_id, read_only=False)
    conn.close()
    return {"enabled": True, "project_id": project_id, "marker": str(marker)}


def cmd_disable(args: argparse.Namespace) -> dict:
    repo = args.repo.resolve()
    existing = _read_marker(repo)
    if not existing:
        return {"enabled": False, "deleted": False}
    project_id = existing["project_id"]
    marker = repo / MARKER_REL
    marker.write_text(
        f'version = 1\nenabled = false\nproject_id = "{project_id}"\n',
        encoding="utf-8",
    )
    deleted = False
    if args.delete_data:
        store_dir = _db_path(project_id).parent
        if store_dir.exists() and not store_dir.is_symlink():
            shutil.rmtree(store_dir)
            deleted = True
    return {"enabled": False, "project_id": project_id, "deleted": deleted}


def cmd_draft(args: argparse.Namespace) -> dict:
    marker = _require_enabled(args.repo.resolve(), read_only=args.read_only)
    scope = _validate_scope(args.scope)
    now = _now(args.now)
    content_sha = _content_hash(args.title, args.risk, scope, args.summary, args.guidance, args.check_cmd)
    incident_key = args.incident_key or hashlib.sha256(
        f"{args.title}|{scope}|{args.summary}".encode("utf-8")
    ).hexdigest()[:24]
    lesson_id = f"L-{content_sha[:12]}"

    conn = _open_db(marker["project_id"], read_only=False)
    try:
        existing = conn.execute(
            "SELECT * FROM lessons WHERE incident_key = ?", (incident_key,)
        ).fetchone()
        if existing is not None:
            _verify_row_integrity(existing)
            return {
                "id": existing["id"],
                "content_sha256": existing["content_sha256"],
                "status": existing["status"],
                "deduplicated": True,
            }
        conn.execute(
            """
            INSERT INTO lessons (
                id, incident_key, title, risk, scope, summary, guidance, check_cmd,
                author, content_sha256, status, created_at, expires_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'draft', ?, ?)
            """,
            (
                lesson_id, incident_key, args.title, args.risk, scope, args.summary,
                args.guidance, args.check_cmd, args.author, content_sha,
                now, now + EXPIRY_SECONDS,
            ),
        )
        conn.commit()
    finally:
        conn.close()
    return {
        "id": lesson_id,
        "incident_key": incident_key,
        "content_sha256": content_sha,
        "status": "draft",
        "expires_at": now + EXPIRY_SECONDS,
        "deduplicated": False,
    }


def cmd_verify(args: argparse.Namespace) -> dict:
    marker = _require_enabled(args.repo.resolve(), read_only=args.read_only)
    now = _now(args.now)
    conn = _open_db(marker["project_id"], read_only=False)
    try:
        row = conn.execute("SELECT * FROM lessons WHERE id = ?", (args.id,)).fetchone()
        if row is None:
            raise LearningError("lesson_not_found", f"Unknown lesson: {args.id}")
        _verify_row_integrity(row)
        if row["status"] != "draft":
            raise LearningError("invalid_state", f"Only draft lessons can be verified (status={row['status']}).")
        if now >= row["expires_at"]:
            conn.execute("UPDATE lessons SET status = 'expired' WHERE id = ?", (args.id,))
            conn.commit()
            raise LearningError("draft_expired", f"Lesson draft {args.id} has expired after 30 days.")
        conn.execute(
            "UPDATE lessons SET verified_sha256 = ?, verified_exit = ?, verified_evidence = ? WHERE id = ?",
            (row["content_sha256"], args.exit_code, args.evidence, args.id),
        )
        conn.commit()
    finally:
        conn.close()
    return {
        "id": args.id,
        "verified_sha256": row["content_sha256"],
        "verified_exit": args.exit_code,
    }


def cmd_approve(args: argparse.Namespace) -> dict:
    marker = _require_enabled(args.repo.resolve(), read_only=args.read_only)
    now = _now(args.now)
    conn = _open_db(marker["project_id"], read_only=False)
    try:
        row = conn.execute("SELECT * FROM lessons WHERE id = ?", (args.id,)).fetchone()
        if row is None:
            raise LearningError("lesson_not_found", f"Unknown lesson: {args.id}")
        _verify_row_integrity(row)
        if row["status"] != "draft":
            raise LearningError("invalid_state", f"Only draft lessons can be approved (status={row['status']}).")
        if now >= row["expires_at"]:
            conn.execute("UPDATE lessons SET status = 'expired' WHERE id = ?", (args.id,))
            conn.commit()
            raise LearningError("draft_expired", f"Lesson draft {args.id} has expired after 30 days.")
        if row["verified_sha256"] != row["content_sha256"] or row["verified_exit"] != 0:
            raise LearningError(
                "unverified_lesson",
                "Lesson must pass executable verification (exit 0) bound to its immutable content digest before approval.",
            )

        author = row["author"].strip()
        r1 = (args.reviewer or "").strip()
        r2 = (args.second_reviewer or "").strip()
        human = (args.human_approver or "").strip()

        if not r1 or r1 == author:
            raise LearningError("reviewer_required", "An independent reviewer distinct from the author is required.")
        if row["risk"] in ("complex", "critical"):
            if not r2 or r2 == author or r2 == r1:
                raise LearningError(
                    "second_reviewer_required",
                    f"{row['risk'].capitalize()} lessons require two distinct independent reviewers.",
                )
        if row["risk"] == "critical" and not human:
            raise LearningError(
                "human_authority_required",
                "Critical lessons require explicit human approval (--human-approver).",
            )

        conn.execute(
            """
            UPDATE lessons
            SET status = 'approved', reviewer_1 = ?, reviewer_2 = ?, human_approver = ?, approved_at = ?
            WHERE id = ?
            """,
            (r1, r2 or None, human or None, now, args.id),
        )
        conn.commit()
    finally:
        conn.close()
    return {
        "id": args.id,
        "status": "approved",
        "risk": row["risk"],
        "content_sha256": row["content_sha256"],
    }


def _scope_specificity(scope: str, target_path: str | None) -> int | None:
    if scope == "*":
        return 0
    if not target_path:
        return None
    norm = target_path.strip().lstrip("./")
    if norm == scope or norm.startswith(scope.rstrip("/") + "/"):
        return len(scope.rstrip("/"))
    return None


def cmd_retrieve(args: argparse.Namespace) -> dict:
    # Strictly read-only: never creates directories or mutates the store.
    repo = args.repo.resolve()
    marker = _read_marker(repo)
    if not marker or not marker.get("enabled"):
        return {"enabled": False, "lessons": []}
    try:
        conn = _open_db(marker["project_id"], read_only=True)
    except FileNotFoundError:
        return {"enabled": True, "lessons": []}

    risk_rank = {"routine": 1, "complex": 2, "critical": 3}
    max_risk = risk_rank[args.risk]
    matches: list[tuple[tuple[int, int, int], dict]] = []
    try:
        rows = conn.execute("SELECT * FROM lessons WHERE status = 'approved'").fetchall()
        for row in rows:
            _verify_row_integrity(row)
            if risk_rank.get(row["risk"], 99) > max_risk:
                continue
            spec = _scope_specificity(row["scope"], args.path)
            if spec is None:
                continue
            score = row["helped_count"] - row["harmed_count"]
            entry = {
                "id": row["id"],
                "title": row["title"],
                "risk": row["risk"],
                "scope": row["scope"],
                "summary": row["summary"],
                "guidance": row["guidance"],
                "check_cmd": row["check_cmd"],
                "content_sha256": row["content_sha256"],
                "helped_count": row["helped_count"],
                "harmed_count": row["harmed_count"],
            }
            matches.append(((spec, score, row["approved_at"] or 0), entry))
    finally:
        conn.close()

    matches.sort(key=lambda item: item[0], reverse=True)
    return {
        "enabled": True,
        "lessons": [entry for _, entry in matches[: args.limit]],
    }


def cmd_record_outcome(args: argparse.Namespace) -> dict:
    marker = _require_enabled(args.repo.resolve(), read_only=args.read_only)
    now = _now(args.now)
    col = f"{args.result}_count"
    conn = _open_db(marker["project_id"], read_only=False)
    try:
        row = conn.execute("SELECT * FROM lessons WHERE id = ?", (args.id,)).fetchone()
        if row is None:
            raise LearningError("lesson_not_found", f"Unknown lesson: {args.id}")
        _verify_row_integrity(row)
        if row["status"] != "approved":
            raise LearningError("invalid_state", "Outcomes can only be recorded for approved lessons.")
        conn.execute(f"UPDATE lessons SET {col} = {col} + 1 WHERE id = ?", (args.id,))
        conn.execute(
            "INSERT INTO outcomes (lesson_id, result, note, recorded_at) VALUES (?, ?, ?, ?)",
            (args.id, args.result, args.note, now),
        )
        conn.commit()
        updated = conn.execute(
            "SELECT helped_count, harmed_count, neutral_count FROM lessons WHERE id = ?", (args.id,)
        ).fetchone()
    finally:
        conn.close()
    return {
        "id": args.id,
        "result": args.result,
        "helped_count": updated["helped_count"],
        "harmed_count": updated["harmed_count"],
        "neutral_count": updated["neutral_count"],
    }


def cmd_withdraw(args: argparse.Namespace) -> dict:
    marker = _require_enabled(args.repo.resolve(), read_only=args.read_only)
    status = "superseded" if args.superseded_by else "withdrawn"
    conn = _open_db(marker["project_id"], read_only=False)
    try:
        row = conn.execute("SELECT * FROM lessons WHERE id = ?", (args.id,)).fetchone()
        if row is None:
            raise LearningError("lesson_not_found", f"Unknown lesson: {args.id}")
        _verify_row_integrity(row)
        conn.execute(
            "UPDATE lessons SET status = ?, withdrawn_reason = ?, superseded_by = ? WHERE id = ?",
            (status, args.reason, args.superseded_by, args.id),
        )
        conn.commit()
    finally:
        conn.close()
    return {"id": args.id, "status": status, "superseded_by": args.superseded_by}


def cmd_prune_expired(args: argparse.Namespace) -> dict:
    marker = _require_enabled(args.repo.resolve(), read_only=args.read_only)
    now = _now(args.now)
    conn = _open_db(marker["project_id"], read_only=False)
    try:
        cur = conn.execute(
            "UPDATE lessons SET status = 'expired' WHERE status = 'draft' AND expires_at <= ?",
            (now,),
        )
        conn.commit()
        expired = cur.rowcount
    finally:
        conn.close()
    return {"expired": expired}


def cmd_doctor(args: argparse.Namespace) -> dict:
    if args.repo is None:
        return {"ok": True, "mode": "addon-only", "message": "Learning addon CLI available (opt-in per repository)."}
    repo = args.repo.resolve()
    marker = _read_marker(repo)
    if not marker or not marker.get("enabled"):
        return {"ok": True, "enabled": False, "lessons_checked": 0}
    try:
        conn = _open_db(marker["project_id"], read_only=True)
    except FileNotFoundError:
        return {"ok": True, "enabled": True, "lessons_checked": 0}
    checked = 0
    try:
        for row in conn.execute("SELECT * FROM lessons").fetchall():
            _verify_row_integrity(row)
            checked += 1
    finally:
        conn.close()
    return {"ok": True, "enabled": True, "lessons_checked": checked}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Opt-in governed project lesson store for Agent Crew.")
    sub = parser.add_subparsers(dest="command", required=True)

    p_enable = sub.add_parser("enable", help="explicitly opt a repository into project learning")
    p_enable.add_argument("--repo", type=Path, required=True)

    p_disable = sub.add_parser("disable", help="disable project learning and optionally delete its local store")
    p_disable.add_argument("--repo", type=Path, required=True)
    p_disable.add_argument("--delete-data", action="store_true")

    p_draft = sub.add_parser("draft", help="create an immutable versioned lesson draft")
    p_draft.add_argument("--repo", type=Path, required=True)
    p_draft.add_argument("--title", required=True)
    p_draft.add_argument("--risk", choices=VALID_RISKS, required=True)
    p_draft.add_argument("--scope", required=True)
    p_draft.add_argument("--summary", required=True)
    p_draft.add_argument("--guidance", required=True)
    p_draft.add_argument("--check-cmd", required=True)
    p_draft.add_argument("--author", default="coder")
    p_draft.add_argument("--incident-key")
    p_draft.add_argument("--read-only", action="store_true")
    p_draft.add_argument("--now", type=int)

    p_verify = sub.add_parser("verify", help="bind executable verification evidence to a draft")
    p_verify.add_argument("--repo", type=Path, required=True)
    p_verify.add_argument("--id", required=True)
    p_verify.add_argument("--exit-code", type=int, required=True)
    p_verify.add_argument("--evidence", required=True)
    p_verify.add_argument("--read-only", action="store_true")
    p_verify.add_argument("--now", type=int)

    p_approve = sub.add_parser("approve", help="approve a verified draft under risk-tiered governance")
    p_approve.add_argument("--repo", type=Path, required=True)
    p_approve.add_argument("--id", required=True)
    p_approve.add_argument("--reviewer", required=True)
    p_approve.add_argument("--second-reviewer")
    p_approve.add_argument("--human-approver")
    p_approve.add_argument("--read-only", action="store_true")
    p_approve.add_argument("--now", type=int)

    p_retrieve = sub.add_parser("retrieve", help="read-only lookup of approved matching lessons")
    p_retrieve.add_argument("--repo", type=Path, required=True)
    p_retrieve.add_argument("--risk", choices=VALID_RISKS, default="critical")
    p_retrieve.add_argument("--path")
    p_retrieve.add_argument("--limit", type=int, default=5)

    p_outcome = sub.add_parser("record-outcome", help="record whether an approved lesson helped or harmed")
    p_outcome.add_argument("--repo", type=Path, required=True)
    p_outcome.add_argument("--id", required=True)
    p_outcome.add_argument("--result", choices=VALID_OUTCOMES, required=True)
    p_outcome.add_argument("--note", default="")
    p_outcome.add_argument("--read-only", action="store_true")
    p_outcome.add_argument("--now", type=int)

    p_withdraw = sub.add_parser("withdraw", help="immediately withdraw or supersede a lesson")
    p_withdraw.add_argument("--repo", type=Path, required=True)
    p_withdraw.add_argument("--id", required=True)
    p_withdraw.add_argument("--reason", required=True)
    p_withdraw.add_argument("--superseded-by")
    p_withdraw.add_argument("--read-only", action="store_true")

    p_prune = sub.add_parser("prune-expired", help="mark expired unapproved drafts")
    p_prune.add_argument("--repo", type=Path, required=True)
    p_prune.add_argument("--read-only", action="store_true")
    p_prune.add_argument("--now", type=int)

    p_doctor = sub.add_parser("doctor", help="offline integrity check of the lesson store")
    p_doctor.add_argument("--repo", type=Path)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    dispatch = {
        "enable": cmd_enable,
        "disable": cmd_disable,
        "draft": cmd_draft,
        "verify": cmd_verify,
        "approve": cmd_approve,
        "retrieve": cmd_retrieve,
        "record-outcome": cmd_record_outcome,
        "withdraw": cmd_withdraw,
        "prune-expired": cmd_prune_expired,
        "doctor": cmd_doctor,
    }
    try:
        result = dispatch[args.command](args)
    except LearningError as exc:
        print(json.dumps({"ok": False, "error": exc.code, "message": str(exc)}), file=sys.stderr)
        return exc.exit_code
    print(json.dumps({"ok": True, **result}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
