#!/usr/bin/env python3
"""Fail unless the PostgreSQL security gate ran every selected test (no skips, no xfail-hiding).

Reads a pytest JUnit XML. A skipped test is not a passed test: the whole point of the gate is that
the security-critical PostgreSQL suites cannot be skipped by a missing fixture. The only skips
tolerated are tests that need the Compose stack or a bare cluster (different environments,
covered by the stack and unit jobs); anything else, including "no owned fixture", fails the job. Also fails on 0 tests run.
"""

import sys
import xml.etree.ElementTree as ET

# The bare-cluster test needs an instance WITHOUT the legacy role; the unit job runs it on one.
ALLOWED = ("Compose stack is not running", "absent-role case needs a bare cluster")


def main(path: str) -> int:
    root = ET.parse(path).getroot()
    total = passed = failed = 0
    bad: list[str] = []
    for case in root.iter("testcase"):
        total += 1
        skip = case.find("skipped")
        if skip is not None:
            message = (skip.get("message") or "") + (skip.text or "")
            if not any(token in message for token in ALLOWED):
                bad.append(f"{case.get('classname')}::{case.get('name')}: {message.strip()[:120]}")
        elif case.find("failure") is not None or case.find("error") is not None:
            failed += 1
        else:
            passed += 1
    print(f"pg-security gate: {total} selected, {passed} passed, {failed} failed, {len(bad)} skipped")
    for line in bad[:30]:
        print("  SKIPPED:", line)
    if total == 0:
        print("no tests ran")
        return 1
    return 1 if bad or failed else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1]))
