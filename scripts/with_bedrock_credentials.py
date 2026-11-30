#!/usr/bin/env python3
"""Run a command with auto-refreshed AWS CLI login credentials for Bedrock."""

import argparse
import configparser
import datetime
import json
import os
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path


def _credential_profile_config(source_profile, region, workdir, source_config,
                               source_credentials):
    refresh = workdir / "refresh-credentials.sh"
    parts = ["#!/bin/sh"]
    assignments = [
        ("AWS_CONFIG_FILE", source_config),
        ("AWS_PROFILE", source_profile),
    ]
    if source_credentials.is_file():
        assignments.append(("AWS_SHARED_CREDENTIALS_FILE", source_credentials))
    prefix = " ".join(
        f"{name}={shlex.quote(str(value))}" for name, value in assignments)
    parts.append(
        f"{prefix} exec aws configure export-credentials "
        f"--profile {shlex.quote(source_profile)} --format process")
    refresh.write_text("\n".join(parts) + "\n")
    refresh.chmod(0o700)

    config = workdir / "config"
    config.write_text(
        "[profile benchmark-bedrock]\n"
        f"region = {region}\n"
        f"credential_process = /bin/sh {shlex.quote(str(refresh))}\n")
    return config


def _validate_credentials(env, profile, minimum_ttl):
    exported = subprocess.run(
        ["aws", "configure", "export-credentials", "--profile", profile,
         "--format", "process"],
        env=env, text=True, capture_output=True, timeout=45)
    if exported.returncode != 0:
        raise RuntimeError(
            "AWS credential-process validation failed: "
            f"{exported.stderr[-1000:]}")
    try:
        credentials = json.loads(exported.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"AWS credential process returned invalid JSON: {exc}") from exc
    expiration = credentials.get("Expiration")
    if not expiration:
        return "non-expiring"
    expires_at = datetime.datetime.fromisoformat(
        expiration.replace("Z", "+00:00"))
    ttl = int((expires_at - datetime.datetime.now(
        datetime.timezone.utc)).total_seconds())
    if ttl <= minimum_ttl:
        raise RuntimeError(
            f"AWS credentials expire in {ttl}s; need more than "
            f"{minimum_ttl}s for the maximum model session")
    return ttl


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--source-profile", default="default")
    parser.add_argument("--region", default="us-east-1")
    parser.add_argument("--max-session-seconds", type=int, default=600)
    parser.add_argument("--refresh-margin-seconds", type=int, default=120)
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not command:
        parser.error("provide a command after --")

    source_config = Path(os.environ.get(
        "AWS_CONFIG_FILE", Path.home() / ".aws" / "config")).expanduser().resolve()
    source_credentials = Path(os.environ.get(
        "AWS_SHARED_CREDENTIALS_FILE",
        Path.home() / ".aws" / "credentials")).expanduser().resolve()
    config_data = configparser.ConfigParser()
    if not config_data.read(source_config):
        raise SystemExit(f"AWS config not found: {source_config}")
    section = ("default" if args.source_profile == "default"
               else f"profile {args.source_profile}")
    if section not in config_data:
        raise SystemExit(f"AWS profile not found in {source_config}: {section}")
    if not (config_data[section].get("login_session")
            or config_data[section].get("credential_process")):
        raise SystemExit(
            "source profile must use AWS CLI login or credential_process "
            "so its credentials can refresh")

    with tempfile.TemporaryDirectory(prefix="bedrock-credential-process-") as tmp:
        temp_config = _credential_profile_config(
            args.source_profile, args.region, Path(tmp), source_config,
            source_credentials)
        env = dict(os.environ)
        env.pop("AWS_BEARER_TOKEN_BEDROCK", None)
        env["AWS_CONFIG_FILE"] = str(temp_config)
        env["AWS_PROFILE"] = "benchmark-bedrock"
        env["AWS_REGION"] = args.region
        env["AWS_DEFAULT_REGION"] = args.region
        env["BENCH_BEDROCK_CREDENTIALS_VALIDATED"] = "1"
        profile = "benchmark-bedrock"
        try:
            ttl = _validate_credentials(
                env, profile,
                args.max_session_seconds + args.refresh_margin_seconds)
        except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
            raise SystemExit(str(exc)) from exc
        env["BENCH_BEDROCK_CREDENTIAL_TTL_SECONDS"] = str(ttl)
        env["BENCH_BEDROCK_CREDENTIAL_REFRESH_ENABLED"] = "1"
        print(f"Bedrock credentials validated; TTL={ttl}s; "
              "credential_process refresh enabled.", file=sys.stderr)
        return subprocess.run(command, env=env).returncode


if __name__ == "__main__":
    raise SystemExit(main())
