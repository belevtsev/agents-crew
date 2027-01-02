#!/usr/bin/env python3
"""Compatibility entry point for building the Pixel Office addon plugins."""

from __future__ import annotations

import importlib.util
from pathlib import Path

_BUILDER_PATH = Path(__file__).resolve().parents[1] / "addons/pixel-office/build.py"
_SPEC = importlib.util.spec_from_file_location("_pixel_office_build", _BUILDER_PATH)
if _SPEC is None or _SPEC.loader is None:
    raise RuntimeError(f"Cannot load Pixel Office addon builder: {_BUILDER_PATH}")
_MOD = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MOD)

MARKETPLACE = _MOD.MARKETPLACE
build = _MOD.build
compile_crew = _MOD.compile_crew
main = _MOD.main
package_files = _MOD.package_files

if __name__ == "__main__":
    raise SystemExit(main())
