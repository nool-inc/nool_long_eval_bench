"""Content-addressed, self-contained evidence bundles for benchmark runs."""

import hashlib
import io
import json
import os
import tarfile
from pathlib import Path


EXCLUDED_PARTS = {
    ".git", ".nool", ".opencode", ".claude", ".aws", ".config",
    "__pycache__", "node_modules", "target",
}
EXCLUDED_NAMES = {
    ".env", "auth.json", "credentials", "credentials.json",
    "credentials.toml", "identity.key",
}


def _excluded(relative):
    return any(part in EXCLUDED_PARTS or part in EXCLUDED_NAMES
               or part.endswith(".pyc") or part.startswith(".env.")
               for part in relative.parts)


def _file_sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _tree_files(root):
    root = Path(root)
    files = []
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        if _excluded(relative) or path.is_symlink() or not path.is_file():
            continue
        files.append({
            "path": relative.as_posix(),
            "bytes": path.stat().st_size,
            "sha256": _file_sha256(path),
        })
    return files


def _tree_sha256(files):
    digest = hashlib.sha256()
    for entry in files:
        digest.update(entry["path"].encode())
        digest.update(b"\0")
        digest.update(entry["sha256"].encode())
        digest.update(b"\0")
    return digest.hexdigest()


def _add_file(archive, path, archive_name):
    path = Path(path)
    info = archive.gettarinfo(str(path), arcname=archive_name)
    with path.open("rb") as stream:
        archive.addfile(info, stream)


def _add_tree(archive, root, prefix, files):
    root = Path(root)
    for entry in files:
        _add_file(archive, root / entry["path"],
                  f"{prefix}/{entry['path']}")


def create_run_bundle(run_id, record, workspace, task_root, protocol_path,
                      transcript_paths, output_dir, repo_root):
    """Archive inputs, transcripts, result metadata, and the final workspace."""
    workspace = Path(workspace).resolve()
    task_root = Path(task_root).resolve()
    protocol_path = Path(protocol_path).resolve()
    output_dir = Path(output_dir).resolve()
    repo_root = Path(repo_root).resolve()
    if not workspace.is_dir() or not task_root.is_dir() \
            or not protocol_path.is_file():
        raise FileNotFoundError("evidence input workspace, task, or protocol is missing")

    workspace_files = _tree_files(workspace)
    task_files = _tree_files(task_root)
    transcript_entries = []
    transcript_sources = []
    for transcript in sorted({Path(path).resolve() for path in transcript_paths}):
        if not transcript.is_file():
            raise FileNotFoundError(f"run transcript is missing: {transcript}")
        try:
            relative = transcript.relative_to(repo_root.resolve())
        except ValueError as exc:
            raise ValueError(f"transcript is outside repository: {transcript}") from exc
        entry = {
            "path": relative.as_posix(),
            "archive_path": f"transcripts/{transcript.name}",
            "bytes": transcript.stat().st_size,
            "sha256": _file_sha256(transcript),
        }
        transcript_entries.append(entry)
        transcript_sources.append((transcript, entry["archive_path"]))

    protocol_digest = _file_sha256(protocol_path)
    protocol_archive_path = f"protocols/{protocol_path.name}"
    manifest = {
        "schema": "nool-benchmark-evidence/v1",
        "run_id": run_id,
        "run_record": record,
        "protocol": {
            "path": str(protocol_path.relative_to(repo_root.resolve())),
            "sha256": protocol_digest,
            "archive_path": protocol_archive_path,
        },
        "task": {
            "path": str(task_root.relative_to(repo_root.resolve())),
            "tree_sha256": _tree_sha256(task_files),
            "files": task_files,
        },
        "workspace": {
            "tree_sha256": _tree_sha256(workspace_files),
            "files": workspace_files,
        },
        "transcripts": transcript_entries,
        "excluded_path_parts": sorted(EXCLUDED_PARTS | EXCLUDED_NAMES),
    }

    output_dir.mkdir(parents=True, exist_ok=True)
    target = output_dir / f"{run_id}.tar.gz"
    temporary = output_dir / f".{run_id}.tmp"
    try:
        with tarfile.open(temporary, "w:gz") as archive:
            _add_file(archive, protocol_path, protocol_archive_path)
            _add_tree(archive, task_root, "task", task_files)
            _add_tree(archive, workspace, "workspace", workspace_files)
            for source, archive_path in transcript_sources:
                _add_file(archive, source, archive_path)
            payload = json.dumps(manifest, sort_keys=True, indent=2).encode()
            info = tarfile.TarInfo("manifest.json")
            info.size = len(payload)
            archive.addfile(info, io.BytesIO(payload))
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)

    return {
        "evidence_bundle_path": str(target.relative_to(repo_root.resolve())),
        "evidence_bundle_sha256": _file_sha256(target),
        "workspace_tree_sha256": manifest["workspace"]["tree_sha256"],
        "task_tree_sha256": manifest["task"]["tree_sha256"],
        "evidence_transcript_count": len(transcript_entries),
    }
