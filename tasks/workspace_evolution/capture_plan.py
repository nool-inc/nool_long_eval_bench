#!/usr/bin/env python3
"""Capture an actual no-spend semantic Nool plan for the frozen corpus."""

from pathlib import Path
import json
import shutil
import subprocess
import tempfile

from fixture import materialize

ROOT = Path(__file__).resolve().parent


def run(command, cwd):
    result = subprocess.run(command, cwd=cwd, text=True, capture_output=True,
                            timeout=600)
    if result.returncode:
        raise RuntimeError(f"{' '.join(command)}\n{result.stdout}\n{result.stderr}")
    return result.stdout


def capture(destination=ROOT / "observed_plan_v2.json"):
    corpus = json.loads((ROOT / "corpus_v2.json").read_text())
    with tempfile.TemporaryDirectory(prefix="workspace_evolution_plan_") as tmp:
        workspace = materialize(Path(tmp) / "workspace")
        run(["git", "init", "-q"], workspace)
        run(["git", "config", "user.email", "help@nool.dev"], workspace)
        run(["git", "config", "user.name", "Nool Benchmark"], workspace)
        run(["nool", "init"], workspace)
        run(["nool", "thread", "create", "--name", "workspace-evolution-v2",
             "--desc", "Frozen three-episode workspace evolution"], workspace)
        task_ids = {}
        for episode in corpus["episodes"]:
            for task in episode["tasks"]:
                scopes = [f"{task['repository']}/{path}" for path in task["footprint"]]
                command = ["nool", "task", "create", "--name", task["title"],
                           "--desc", task["spec"], "--acceptance", task["spec"],
                           "--scope", ",".join(scopes), "--thread",
                           "workspace-evolution-v2", "--solidify", "--json"]
                for parent in task.get("depends_on", []):
                    command += ["--depends-on", task_ids[parent]]
                payload = json.loads(run(command, workspace))
                task_ids[task["id"]] = payload.get("id") or payload["task_id"]
                run(["nool", "task", "criteria", "review", "--id",
                     task_ids[task["id"]], "--acceptance", task["spec"],
                     "--solidify", "--compact"], workspace)
        raw = run(["nool", "fleet", "plan", "--thread",
                   "workspace-evolution-v2", "--semantic", "--width", "4",
                   "--json"], workspace)
        plan = json.loads(raw)
        plan["task_id_map"] = task_ids
        plan["corpus"] = corpus["corpus"]
        Path(destination).write_text(json.dumps(plan, indent=2, sort_keys=True) + "\n")
        return plan


if __name__ == "__main__":
    plan = capture()
    print(json.dumps({"waves": len(plan.get("waves", [])),
                      "tasks": len(plan["task_id_map"])}, sort_keys=True))
