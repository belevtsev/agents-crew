#!/usr/bin/env python3
"""Choose the test modules for a set of changed files.

In CI, print what one part of the Validate matrix runs, on one line:

    git diff --name-only --no-renames -z BASE HEAD | python3 tools/ci_scope.py --part rest --null
    python3 tools/ci_scope.py --part rest --full

Locally, name every changed path. A documentation-only change prints its tests.
Any other change exits 3, because the full suite applies:

    python3 tools/ci_scope.py README.md docs/install.md
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]

DOC_FILES = {"README.md", "PRIVACY.md", "PUBLISHED_VERSION"}
DOC_PAGE = re.compile(r"docs/[^/\\]+\.md")
# The tests that read those files.
DOC_TESTS = ("test_build", "test_native_coordination", "test_plugin_packages", "test_skill_routing")
EXTRA = {
    "docs/tools.md": "test_archify",
    "docs/custom-skills.md": "test_balanced_installer.BalancedInstallerTests"
                             ".test_custom_skills_survive_install_update_and_rollback",
}
# Modules moved out of "rest" to balance macOS time. A module not named here runs in "rest".
# The required checks fix the names "installer", "git" and "rest", which no longer describe the content.
# A new part also adds two checks, which block a merge only after the repository settings require them.
PARTS = {
    "installer": ("test_balanced_installer", "test_archify", "test_release_evidence", "test_doctor_profiles"),
    "git": ("test_direct_git", "test_installer", "test_isolated_git", "test_release_gate", "test_doctor_mcp"),
    "clients": ("test_multi_client",),
}


NON_PIXEL_OFFICE_PREFIX = re.compile(r"(?:addons/(?:archify|learning)|evals)/[^\x00\\]+")
NON_PIXEL_OFFICE_FILES = {"tests/test_archify.py", "tests/test_learning_addon.py"}


def module(selector):
    return selector.split(".")[0]


def _is_doc_path(path):
    return path in DOC_FILES or (path.isprintable() and bool(DOC_PAGE.fullmatch(path)))


def documentation_only(paths):
    """Compare names exactly as Git prints them. A doubtful name is not documentation."""
    return bool(paths) and all(_is_doc_path(path) for path in paths)


def _is_non_pixel_office_path(path):
    if _is_doc_path(path) or path in NON_PIXEL_OFFICE_FILES:
        return True
    if not path or not path.isprintable() or ".." in Path(path).parts or path.startswith("/"):
        return False
    return bool(NON_PIXEL_OFFICE_PREFIX.fullmatch(path))


def needs_pixel_office(paths):
    """Return False only when every changed path is documentation or an unrelated addon/eval."""
    if not paths:
        return True
    return not all(_is_non_pixel_office_path(path) for path in paths)


def selection(paths):
    """Return the tests for a documentation-only change, or None when everything applies."""
    if not documentation_only(paths):
        return None
    return list(dict.fromkeys([*DOC_TESTS, *(EXTRA[path] for path in paths if path in EXTRA)]))


def part_selectors(part, paths=()):
    """Return what one part runs. Without paths, that is the whole part."""
    modules = sorted(path.stem for path in (ROOT / "tests").glob("test_*.py"))
    owners = {name: owner for owner, names in PARTS.items() for name in names}
    selected = selection(paths)
    missing = {*owners, *map(module, selected or ())}.difference(modules)
    if missing:
        raise ValueError(f"No test file for {', '.join(sorted(missing))}")
    if selected is None:
        # Keep the order in which a part names its modules.
        selected = [*owners, *(name for name in modules if name not in owners)]
    return [name for name in selected if owners.get(module(name), "rest") == part]


def changed(data):
    """Read the NUL-separated names that git diff -z prints."""
    if data and not data.endswith(b"\0"):
        raise ValueError("The list of changed files is cut off")
    return [os.fsdecode(name) for name in data.split(b"\0")[:-1]]


def main(arguments=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--part", choices=(*PARTS, "rest"))
    parser.add_argument("--needs-pixel-office", action="store_true",
                        help="print true or false for whether Pixel Office / WebKit checks are needed")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--full", action="store_true", help="select the whole part")
    source.add_argument("--null", action="store_true", help="read NUL-separated changed paths from standard input")
    parser.add_argument("paths", nargs="*", metavar="PATH", help="a changed path, for local use")
    args = parser.parse_args(arguments)
    if args.needs_pixel_office:
        if args.part or args.full or not args.null or args.paths:
            parser.error("--needs-pixel-office requires --null and no --part, --full or paths")
        paths = changed(sys.stdin.buffer.read())
        print("true" if needs_pixel_office(paths) else "false")
        return 0
    if args.part:
        if args.paths or not (args.full or args.null):
            parser.error("--part needs --full or --null, and no paths")
        paths = changed(sys.stdin.buffer.read()) if args.null else ()
        print(" ".join(part_selectors(args.part, paths)) or "none")
        return 0
    if args.full or args.null or not args.paths:
        parser.error("name the changed paths, or use --part")
    selected = selection(args.paths)
    if selected is None:
        print("Not documentation-only. The full suite applies and runs in CI.", file=sys.stderr)
        return 3
    print(" ".join(selected))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
