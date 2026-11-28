"""Append-only, fsync-backed attempt accounting outside benchmark records."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows runners serialize externally
    fcntl = None


SCHEMA = "nool.benchmark.attempt/v1"


def append_event(path, event):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = dict(event, schema=SCHEMA,
                   recorded_utc=datetime.now(timezone.utc).isoformat())
    with path.open("a", encoding="utf-8") as stream:
        if fcntl is not None:
            fcntl.flock(stream, fcntl.LOCK_EX)
        stream.write(json.dumps(payload, sort_keys=True, separators=(",", ":")) + "\n")
        stream.flush()
        os.fsync(stream.fileno())
        if fcntl is not None:
            fcntl.flock(stream, fcntl.LOCK_UN)


def attempt_started(path, record):
    append_event(path, {
        "event": "attempt_started", "run_id": record["run_id"],
        "arm": record["arm"], "harness": record["harness"],
        "model": record["model"], "protocol": record["protocol"],
        "corpus_sha256": record["corpus_sha256"],
        "task_artifacts_sha256": record["task_artifacts_sha256"],
    })


def attempt_finished(path, run_id, succeeded, error_type=None):
    append_event(path, {
        "event": "attempt_finished", "run_id": run_id,
        "outcome": "record_ready" if succeeded else "failed_before_record",
        "error_type": error_type,
    })
