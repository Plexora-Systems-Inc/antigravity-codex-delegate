#!/usr/bin/env python3
"""Thin repository entrypoint delegating to the packaged plugin visual_demo script."""

import importlib.util
from pathlib import Path
import sys


def main() -> int:
    target = (
        Path(__file__).resolve().parent.parent
        / "plugin/skills/antigravity-codex-delegate/scripts/visual_demo.py"
    )
    spec = importlib.util.spec_from_file_location("acd_visual_demo", target)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["acd_visual_demo"] = module
    spec.loader.exec_module(module)
    return int(module.main())


if __name__ == "__main__":
    raise SystemExit(main())
