#!/usr/bin/env python3
"""Verify AWS credential_process refresh across a full model-session window."""

import argparse
import subprocess
import time


def _check_identity():
    result = subprocess.run(
        ["aws", "sts", "get-caller-identity", "--output", "json"],
        capture_output=True, text=True, timeout=45)
    if result.returncode:
        raise RuntimeError(
            "AWS identity check failed; credentials did not refresh "
            f"(exit {result.returncode})")


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--wait-seconds", type=int, default=620)
    parser.add_argument("--max-session-seconds", type=int, default=600)
    args = parser.parse_args(argv)
    if args.wait_seconds <= args.max_session_seconds:
        parser.error("--wait-seconds must exceed --max-session-seconds")
    _check_identity()
    time.sleep(args.wait_seconds)
    _check_identity()
    print("Bedrock credential refresh passed beyond the maximum model session.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
