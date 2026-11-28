#!/usr/bin/env python3
"""Fail-closed reference validation for the dependency-aware SDD corpus."""

import shutil
import subprocess
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
STARTER = ROOT / "starter"
PATCHES = Path(__file__).resolve().parent / "patches"
DEPS = {
    "t61": [], "t62": ["t61"], "t63": ["t61", "t62"],
    "t64": [], "t65": ["t64"], "t66": ["t64", "t65"],
}


def run(cmd, cwd):
    return subprocess.run(cmd, cwd=cwd, text=True, capture_output=True)


def workspace():
    temp = Path(tempfile.mkdtemp(prefix="sdd-deps-"))
    shutil.copytree(STARTER, temp / "repo")
    repo = temp / "repo"
    run(["git", "init", "-q"], repo)
    return temp, repo


def apply(repo, tids):
    for tid in tids:
        result = run(["git", "apply", str(PATCHES / f"{tid}.patch")], repo)
        if result.returncode:
            return False, f"{tid}: {result.stderr.strip()}"
    return True, ""


def acceptance(repo, tids):
    for tid in tids:
        shutil.copytree(ROOT / "accept" / tid, repo / "accept" / tid,
                        dirs_exist_ok=True)
    return run(["go", "test", "./..."], repo)


def main():
    failures = []
    for tid in DEPS:
        temp, repo = workspace()
        try:
            result = acceptance(repo, [tid])
            if result.returncode == 0:
                failures.append(f"empty starter unexpectedly passes {tid}")
        finally:
            shutil.rmtree(temp)

    for tid, closure in DEPS.items():
        temp, repo = workspace()
        try:
            ok, detail = apply(repo, closure + [tid])
            result = acceptance(repo, [tid]) if ok else None
            if not ok or result.returncode:
                output = detail if not ok else result.stdout + result.stderr
                failures.append(f"gold closure fails {tid}: {output[-500:]}")
        finally:
            shutil.rmtree(temp)

        if closure:
            temp, repo = workspace()
            try:
                without_immediate = closure[:-1] + [tid]
                ok, _ = apply(repo, without_immediate)
                result = acceptance(repo, [tid]) if ok else None
                if ok and result.returncode == 0:
                    failures.append(f"{tid} passes without predecessor {closure[-1]}")
            finally:
                shutil.rmtree(temp)

    temp, repo = workspace()
    try:
        order = ["t61", "t62", "t63", "t64", "t65", "t66"]
        ok, detail = apply(repo, order)
        result = acceptance(repo, order) if ok else None
        if not ok or result.returncode:
            output = detail if not ok else result.stdout + result.stderr
            failures.append(f"composed solution fails: {output[-1000:]}")
    finally:
        shutil.rmtree(temp)

    if failures:
        print("dependency corpus validation: FAIL")
        for failure in failures:
            print(f"- {failure}")
        return 1
    print("dependency corpus validation: PASS (6 empty, 6 gold, 4 predecessor, 1 composed)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
