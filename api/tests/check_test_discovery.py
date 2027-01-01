#!/usr/bin/env python3
"""Verify that every ``test_*.py`` file contributes discovered unittest tests.

``unittest discover`` silently accepts a module that only defines bare
pytest-style functions (or otherwise exposes no ``TestCase`` subclasses). This
guard counts the tests loaded from each file and exits non-zero when a file
has zero discoverable tests or loading a module fails.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
API_DIR = TESTS_DIR.parent

for directory in (API_DIR, TESTS_DIR):
    if str(directory) not in sys.path:
        sys.path.insert(0, str(directory))


def _iter_cases(suite: unittest.TestSuite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from _iter_cases(item)
        else:
            yield item


def main() -> int:
    loader = unittest.TestLoader()
    suite = loader.discover(
        str(TESTS_DIR),
        pattern="test_*.py",
        top_level_dir=str(TESTS_DIR),
    )

    counts: dict[str, int] = {}
    failed_modules: set[str] = set()
    total = 0

    for case in _iter_cases(suite):
        module = case.__class__.__module__
        if isinstance(case, unittest.loader._FailedTest):
            failed_modules.add(module)
            continue
        short_name = module.rsplit(".", 1)[-1]
        counts[short_name] = counts.get(short_name, 0) + 1
        total += 1

    test_files = sorted(
        path for path in TESTS_DIR.glob("test_*.py") if path.is_file()
    )
    missing = [
        path.name for path in test_files if counts.get(path.stem, 0) == 0
    ]

    for path in test_files:
        print(f"{path.name}: {counts.get(path.stem, 0)} test(s)")

    if loader.errors:
        for error in loader.errors:
            print(error, file=sys.stderr)
        return 1

    if failed_modules:
        print(
            "Test modules failed to import: " + ", ".join(sorted(failed_modules)),
            file=sys.stderr,
        )
        return 1

    if missing:
        print(
            "No unittest tests discovered in: " + ", ".join(missing),
            file=sys.stderr,
        )
        return 1

    if total == 0:
        print("No tests were discovered at all.", file=sys.stderr)
        return 1

    print(f"Total discovered tests: {total}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
