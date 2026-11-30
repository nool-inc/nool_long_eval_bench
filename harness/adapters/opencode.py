"""opencode adapter — drives `opencode run` headlessly.

Token/turn/tool counts come from the CLI's own `--format json` event stream.
Nothing is estimated: fields the CLI does not report are null. opencode
exposes no max-turns knob, so `max_turns` is accepted for contract
compatibility but not enforced (the wall-clock timeout is the only bound).

Environment isolation (mandatory, see harness/README.md): the operator's
user-level opencode configuration (~/.config/opencode: global agents,
plugins, skills) must not leak into benchmark sessions. We point
XDG_CONFIG_HOME at a throwaway directory so user-level config is excluded;
project/workspace-level .opencode config stays enabled because the nool
arm's workspace hooks are the treatment under test. Each worker gets a
private data directory to prevent SQLite contention; only provider auth is
copied into it.
"""

import json
import hashlib
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

NAME = "opencode"

# Permission surface mirrored from adapters/claude.ALLOWED_TOOLS so both
# harnesses expose agents an equivalent tool policy: file tools unrestricted,
# shell restricted to the benchmark's VCS/toolchain commands, no network
# fetching. Written as project-level config for each session and removed
# afterwards so it never enters a ticket branch.
ALLOWED_BASH = [
    "go build *", "go test *", "go vet *", "gofmt *", "git *", "nool *",
]


def _permission_config(workdir, allow_all_bash=False):
    cfg_dir = Path(workdir) / ".opencode"
    cfg_dir.mkdir(exist_ok=True)
    path = cfg_dir / "opencode.json"
    path.write_text(json.dumps({
        "$schema": "https://opencode.ai/config.json",
        "permission": {
            "edit": "allow",
            "webfetch": "deny",
            # OpenCode uses the last matching permission. The broad fallback
            # must come first so the specific allow rules override it.
            "bash": "allow" if allow_all_bash else (
                {"*": "ask"} | {p: "allow" for p in ALLOWED_BASH}),
        },
    }, indent=1))
    return path


def _isolated_data_home(env):
    destination = Path(tempfile.mkdtemp(prefix="opencode_bench_data_"))
    source_root = Path(env.get(
        "XDG_DATA_HOME", Path(env.get("HOME", str(Path.home()))) / ".local" /
        "share"))
    source_auth = source_root / "opencode" / "auth.json"
    if source_auth.is_file():
        target_auth = destination / "opencode" / "auth.json"
        target_auth.parent.mkdir(parents=True)
        shutil.copy2(source_auth, target_auth)
    return str(destination)


def _allow_all_bash(env):
    """Select the broad workspace profile only through an explicit opt-in."""
    return env.get("BENCH_OPENCODE_ALLOW_ALL_BASH") == "1"


def _session_model_attestation(session_id, workdir, env):
    exported = subprocess.run(
        ["opencode", "session", "export", "--sanitize", session_id],
        cwd=str(workdir), env=env, timeout=30, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, text=True)
    if exported.returncode != 0:
        return None, f"session export exited {exported.returncode}: {exported.stderr[-1000:]}"
    try:
        data = json.loads(exported.stdout)
    except json.JSONDecodeError as exc:
        return None, f"session export returned invalid JSON: {exc}"
    models = []
    session_model = (data.get("info") or {}).get("model")
    if isinstance(session_model, dict):
        models.append(session_model)
    for message in data.get("messages") or []:
        model = message.get("model") if isinstance(message, dict) else None
        if isinstance(model, dict):
            models.append(model)
    identities = {
        f"{model.get('providerID')}/{model.get('id')}"
        for model in models if model.get("providerID") and model.get("id")
    }
    if len(identities) != 1:
        return None, f"session export reported {len(identities)} distinct model identities"
    return identities.pop(), None


def preflight():
    v = subprocess.run(["opencode", "--version"], capture_output=True,
                       text=True, timeout=30)
    return {
        "adapter": NAME,
        "cli_version": (v.stdout or v.stderr).strip().splitlines()[0],
        "user_config_isolated": True,
        "isolation_mechanism": (
            "per-session temporary XDG_CONFIG_HOME and XDG_DATA_HOME"),
        "permission_precedence": "catch-all first, specific allows last",
        "max_turns_enforced": False,
    }


def run(workdir, prompt_text, model, max_turns, timeout_s, transcript_path,
        env, permission_config=None):
    # Throwaway XDG_CONFIG_HOME per call; left in the system temp dir on
    # purpose (opencode may still write there after the process exits).
    # Treatment sessions may use a dedicated config populated solely by
    # Nool's official MCP/skill installer. Controls still receive an empty
    # per-session config, and neither path reads the operator's OpenCode home.
    isolated_cfg = env.get("BENCH_OPENCODE_CONFIG_HOME") or tempfile.mkdtemp(
        prefix="opencode_bench_cfg_")
    isolated_data = _isolated_data_home(env)
    cmd = [
        "opencode", "run",
        "--model", model,
        "--format", "json",
        prompt_text,
    ]
    run_env = dict(env, XDG_CONFIG_HOME=isolated_cfg,
                   XDG_DATA_HOME=isolated_data, PWD=str(workdir))
    if permission_config is None:
        perm_path = _permission_config(
            workdir, allow_all_bash=_allow_all_bash(env))
    else:
        perm_path = permission_config(workdir)
    try:
        t0 = time.monotonic()
        try:
            p = subprocess.run(cmd, cwd=str(workdir), env=run_env,
                               timeout=timeout_s, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, text=True)
            timed_out = False
            raw = p.stdout
            stderr_tail = p.stderr[-2000:]
            exit_code = p.returncode
        except subprocess.TimeoutExpired as e:
            timed_out = True
            raw = (e.stdout or b"").decode() if isinstance(e.stdout, bytes) \
                else (e.stdout or "")
            stderr_tail = ""
            exit_code = None
        wall_ms = (time.monotonic() - t0) * 1000.0
    finally:
        # Never let harness config enter the ticket branch.
        try:
            perm_path.unlink()
            perm_path.parent.rmdir()
        except OSError:
            pass

    transcript_bytes = raw.encode()
    Path(transcript_path).write_bytes(transcript_bytes)

    result = {
        "adapter": NAME, "exit_code": exit_code, "timed_out": timed_out,
        "wall_ms": round(wall_ms, 1), "stderr_tail": stderr_tail,
        "model_reported": None, "num_turns": None, "tool_calls": None,
        "tokens_in": None, "tokens_out": None,
        "cache_read_tokens": None, "cache_creation_tokens": None,
        "cost_usd": None, "is_error": None,
        "transcript_sha256": hashlib.sha256(transcript_bytes).hexdigest(),
        "transcript_bytes": len(transcript_bytes),
    }
    session_id = None
    tool_calls = 0
    num_turns = 0
    tok_in = tok_out = cache_read = cache_write = 0
    cost = 0.0
    saw_step = False
    saw_error = False
    model_reported = None
    for line in raw.splitlines():
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        part = ev.get("part") or {}
        session_id = session_id or ev.get("sessionID") or part.get("sessionID")
        if not model_reported:
            mid = part.get("modelID") or ev.get("modelID")
            if mid:
                pid = part.get("providerID") or ev.get("providerID")
                model_reported = f"{pid}/{mid}" if pid else str(mid)
        if ev.get("type") == "step_finish":
            saw_step = True
            num_turns += 1
            usage = part.get("tokens") or {}
            tok_in += usage.get("input") or 0
            tok_out += usage.get("output") or 0
            cache_read += (usage.get("cache") or {}).get("read") or 0
            cache_write += (usage.get("cache") or {}).get("write") or 0
            cost += part.get("cost") or 0.0
        elif ev.get("type") == "tool_use":
            tool_calls += 1
        elif ev.get("type") in ("error",):
            saw_error = True
            result["stderr_tail"] = (result["stderr_tail"] + "\n" +
                                     json.dumps(ev))[-2000:]
    if saw_step:
        result.update({
            "num_turns": num_turns,
            "tokens_in": tok_in,
            "tokens_out": tok_out,
            "cache_read_tokens": cache_read or None,
            "cache_creation_tokens": cache_write or None,
            "cost_usd": round(cost, 6),
        })
    result["session_id"] = session_id
    if session_id:
        model_reported, attestation_error = _session_model_attestation(
            session_id, workdir, run_env)
        result["model_attestation_error"] = attestation_error
    else:
        result["model_attestation_error"] = "OpenCode transcript has no session ID"
    result["model_reported"] = model_reported
    result["model_requested"] = model
    result["model_identity_matches"] = model_reported == model
    if not result["model_identity_matches"]:
        result["model_attestation_error"] = (
            result["model_attestation_error"]
            or f"requested {model}, session reported {model_reported}")
    result["tool_calls"] = tool_calls or None
    # Some provider/configuration failures are emitted as JSON error events
    # while opencode itself exits zero.  Treat those (and a zero-exit run that
    # never completed a model step) as failed execution so an empty worktree
    # cannot be counted as a successful agent run.
    result["is_error"] = (saw_error or (exit_code == 0 and not saw_step)
                          or bool(result["model_attestation_error"]))
    return result
