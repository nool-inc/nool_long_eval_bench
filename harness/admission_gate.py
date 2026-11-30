"""Verify durable admission evidence before confirmatory benchmark runs."""

import hashlib
import json
from pathlib import Path


VALID_CLASSIFICATIONS = {"valid_agent_success", "valid_agent_failure"}


def _read_records(path):
    records = []
    path = Path(path)
    if not path.is_file():
        return records
    with path.open() as stream:
        for line_number, line in enumerate(stream, start=1):
            try:
                records.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise ValueError(
                    f"invalid run ledger JSON at {path}:{line_number}") from exc
    return records


def _valid_evidence(record, repo_root):
    if record.get("attempt_classification") not in VALID_CLASSIFICATIONS:
        return False
    if record.get("execution_ok") is not True:
        return False
    if not record.get("evidence_transcript_count"):
        return False
    relative = record.get("evidence_bundle_path")
    expected = record.get("evidence_bundle_sha256")
    if not relative or not expected:
        return False
    path = (Path(repo_root) / relative).resolve()
    try:
        path.relative_to(Path(repo_root).resolve())
    except ValueError:
        return False
    if not path.is_file():
        return False
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    return digest == expected


def verify_trackc_admission(path, protocol_id, model, task_ids, cells,
                            repo_root, expected_seed=None):
    selected = [
        row for row in _read_records(path)
        if row.get("phase") == "admission"
        and (row.get("protocol") or {}).get("id") == protocol_id
        and row.get("model_requested") == model
    ]
    for task_id in task_ids:
        task_rows = [row for row in selected if row.get("task") == task_id]
        if len(task_rows) != len(cells):
            return False, f"{task_id}: expected one attempt per admission cell"
        if {row.get("cell") for row in task_rows} != set(cells):
            return False, f"{task_id}: admission cell set is incomplete"
        if len({row.get("pair_id") for row in task_rows}) != 1:
            return False, f"{task_id}: Git/Nool attempts are not paired"
        if expected_seed is not None and any(
                row.get("schedule_seed") != expected_seed for row in task_rows):
            return False, f"{task_id}: admission seed does not match the protocol"
        if any(not _valid_evidence(row, repo_root) for row in task_rows):
            return False, f"{task_id}: execution or evidence gate failed"
    return True, "Track C admission pair verified"


def verify_trackd_admission(path, protocol_id, model, required_arms,
                            repo_root, expected_seed=None,
                            expected_worker_count=None,
                            expected_ticket_limit=None):
    selected = [
        row for row in _read_records(path)
        if row.get("phase") == "admission"
        and (row.get("protocol") or {}).get("id") == protocol_id
        and row.get("model") == model
    ]
    if len(selected) != len(required_arms):
        return False, "expected exactly one admission attempt per Track D arm"
    if {row.get("arm") for row in selected} != set(required_arms):
        return False, "Track D admission arm set is incomplete"
    if len({row.get("pair_id") for row in selected}) != 1:
        return False, "Track D admission arms are not paired"
    if len({tuple(row.get("ticket_order") or []) for row in selected}) != 1:
        return False, "Track D admission arms used different ticket orders"
    if expected_seed is not None and any(
            row.get("shuffle_seed") != expected_seed for row in selected):
        return False, "Track D admission seed does not match the protocol"
    if expected_worker_count is not None and any(
            row.get("n_workers") != expected_worker_count for row in selected):
        return False, "Track D admission worker count does not match the protocol"
    if expected_ticket_limit is not None and any(
            row.get("ticket_limit") != expected_ticket_limit
            for row in selected):
        return False, "Track D admission ticket slice does not match the protocol"
    if any(not _valid_evidence(row, repo_root) for row in selected):
        return False, "Track D admission execution or evidence gate failed"
    return True, "Track D admission seed verified"
