"""Run a real, resumable model conversation through APS MCP in a private loopback project."""

import argparse
import asyncio
import hashlib
import json
import os
from pathlib import Path
import signal
import socket
import sys
import tempfile

import uvicorn
from planner.domain import DataProduct, EngineProfile, PipelineDefinition
from planner.storage.local_project_store import atomic_json
from aps_app.jobs.worker import run_worker

sys.path.insert(0, str(Path(__file__).resolve().parent))
from route_client import prepare

TUTORIAL = "tutorials/antenna/19_instruments.py"
TOOLS = [
    "search_docs",
    "read_document",
    "fork_project",
    "open_workspace",
    "copy_tutorial",
    "inspect_project",
    "propose_patch",
    "validate_revision",
    "submit_run",
    "read_run_value",
    "compare_runs",
    "list_project_branches",
]


def baseline(app, connection, directory):
    project = connection["project"]["project_id"]
    actor = app.state.auth.resolve_user("route-owner")["user_id"]
    svc = app.state.project_service
    revision = connection["project"]["revision"]
    svc.fork(project, revision, "baseline", actor, request_key="baseline-branch")
    graph = PipelineDefinition(
        name="read-settings",
        profile=EngineProfile(name="read"),
        steps={"read": {"operation": "inspect", "obj": "@input", "get": "data"}},
    )
    for item in (
        DataProduct(name="settings", format_id="receiver-settings-v1", data={"integration_s": 2}),
        graph,
    ):
        revision = svc.configure(
            project,
            "baseline",
            actor,
            base_revision=revision,
            entity=item.to_dict(),
            request_key="baseline-" + item.name,
        )["revision"]
    job = svc.submit(
        project,
        "baseline",
        actor,
        revision=revision,
        operation="run_pipeline",
        object_name=graph.name,
        attributes={"bindings": {"input": "settings"}},
        request_key="baseline-job",
    )["job_id"]
    run_worker(directory / "fixture/data", once=True, job_id=job)
    assert app.state.jobs.get(job)["status"] == "COMPLETE"
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    return {"project": project, "revision": revision, "baseline_job": job, "port": port}


def prompt(phase, state):
    if phase == "study":
        return (
            f"Use only APS MCP. Find and read a short passage of the reference tutorial {TUTORIAL}. "
            f"Fork this project's baseline revision {state['revision']} to receiver-study using request key agent-fork. "
            "Open its workspace, copy the complete tutorial to examples/instruments.py, and report the workspace ID."
        )
    if phase == "change":
        return (
            "In receiver-study create a new immutable version of settings named settings-4s, format "
            "receiver-settings-v1, changing only data.integration_s from 2 to 4 seconds. Use request key agent-edit-v2. "
            "Validate and then submit the existing read-settings graph at the accepted revision with input bound to "
            "settings-4s, using request key agent-run. Report the job ID. Use only APS MCP."
        )
    return (
        f"Compare the completed run {state['agent_job']} with baseline {state['baseline_job']} through APS MCP. "
        "Use compare_runs and read_run_value for step read and path /integration_s on both runs. "
        "Report their IDs, values in seconds and the scope of the comparison."
    )


async def model_turn(app, connection, state, args):
    cwd = args.root / "empty-workspace"
    cwd.mkdir(exist_ok=True)
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=state["port"], log_level="error", access_log=False)
    )
    service = asyncio.create_task(server.serve())
    try:
        while not server.started:
            if service.done():
                await service
            await asyncio.sleep(0.05)
        command = [
            str(args.codex),
            "exec",
            "--sandbox",
            "read-only",
            "--skip-git-repo-check",
            "--ignore-user-config",
            "--json",
            "-C",
            str(cwd),
        ]
        for feature in (
            "shell_tool",
            "unified_exec",
            "computer_use",
            "multi_agent",
            "multi_agent_v2",
            "plugins",
            "apps",
            "memories",
        ):
            command += ["--disable", feature]
        settings = {
            "approval_policy": "never",
            "web_search": "disabled",
            "project_doc_max_bytes": 0,
            "model_reasoning_effort": "low",
            "mcp_servers.aps.url": f"http://127.0.0.1:{state['port']}/mcp/",
            "mcp_servers.aps.bearer_token_env_var": "APS_MCP_TOKEN",
            "mcp_servers.aps.enabled_tools": TOOLS,
            "mcp_servers.aps.default_tools_approval_mode": "approve",
        }
        for key, value in settings.items():
            command += ["-c", key + "=" + json.dumps(value)]
        if state.get("thread"):
            command += ["resume", state["thread"]]
        env = {
            k: v
            for k, v in os.environ.items()
            if k
            in {"HOME", "LANG", "LC_ALL", "PATH", "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "SSL_CERT_FILE"}
        }
        env["APS_MCP_TOKEN"] = connection["token"]
        with tempfile.TemporaryFile() as output, tempfile.TemporaryFile() as errors:
            child = await asyncio.create_subprocess_exec(
                *command,
                "-",
                cwd=cwd,
                env=env,
                start_new_session=True,
                stdin=asyncio.subprocess.PIPE,
                stdout=output,
                stderr=errors,
            )
            try:
                await asyncio.wait_for(child.communicate(prompt(args.phase, state).encode()), 44)
            except TimeoutError:
                os.killpg(child.pid, signal.SIGTERM)
                try:
                    await asyncio.wait_for(child.wait(), 2)
                except TimeoutError:
                    os.killpg(child.pid, signal.SIGKILL)
                    await child.wait()
            output.seek(0)
            events = []
            for line in output:
                if connection["token"].encode() in line:
                    raise ValueError("Credential in model output")
                event = json.loads(line)
                if event["type"] == "thread.started":
                    assert state.get("thread", event["thread_id"]) == event["thread_id"]
                    state["thread"] = event["thread_id"]
                    atomic_json(args.root / "case.json", state)
                if event["type"] == "item.completed" and event["item"]["type"] == "mcp_tool_call":
                    item = event["item"]
                    assert item["server"] == "aps" and item["tool"] in TOOLS
                    value = (item.get("result") or {}).get("structured_content") or {}
                    events.append(
                        {
                            "tool": item["tool"],
                            "status": item["status"],
                            "arguments": item["arguments"],
                            "result": {
                                k: value[k]
                                for k in (
                                    "id",
                                    "job_id",
                                    "revision",
                                    "status",
                                    "sha256",
                                    "value",
                                    "same_result",
                                )
                                if k in value
                            },
                        }
                    )
            with (args.root / (args.phase + ".jsonl")).open("a") as stream:
                for event in events:
                    stream.write(json.dumps(event, ensure_ascii=False) + "\n")
            print(
                json.dumps(
                    {
                        "phase": args.phase,
                        "thread": state.get("thread"),
                        "exit_code": child.returncode,
                        "tools": [event["tool"] for event in events],
                    }
                )
            )
            if child.returncode:
                raise RuntimeError(
                    "The model turn did not finish. Inspect its branch and receipts before retrying."
                )
    finally:
        server.should_exit = True
        await service


def verify(app, directory, state):
    phases = {
        p: [json.loads(s) for s in (directory / (p + ".jsonl")).read_text().splitlines()]
        for p in ("study", "change", "compare")
    }
    for phase, required in [
        ("study", {"search_docs", "read_document", "fork_project", "open_workspace", "copy_tutorial"}),
        ("change", {"propose_patch", "validate_revision", "submit_run"}),
        ("compare", {"read_run_value", "compare_runs"}),
    ]:
        assert required <= {e["tool"] for e in phases[phase] if e["status"] == "completed"}
    actor = app.state.auth.resolve_user("route-owner")["user_id"]
    copy = next(e for e in phases["study"] if e["tool"] == "copy_tutorial" and e["status"] == "completed")
    workspace = copy["arguments"]["workspace_id"]
    service = app.state.workspaces
    head = service.read(state["project"], actor, workspace)["head_commit"]
    source = service.repository(state["project"], workspace).content(head, "examples/instruments.py")
    expected = next(
        e["result"]["sha256"]
        for e in phases["study"]
        if e["tool"] == "read_document" and e["arguments"]["identifier"] == TUTORIAL
    )
    assert hashlib.sha256(source.encode()).hexdigest() == expected
    published = app.state.project_service.read_job(state["project"], state["agent_job"], actor, result=True)
    attribution = published["manifest"]["provenance"]["experiment_revision"]
    assert attribution["agent_id"] == "codex-interactive-mcp"
    values = {
        e["result"]["job_id"]: e["result"]["value"]
        for e in phases["compare"]
        if e["tool"] == "read_run_value"
    }
    assert values == {state["baseline_job"]: 2, state["agent_job"]: 4}
    assert any(
        e["result"].get("same_result") is False for e in phases["compare"] if e["tool"] == "compare_runs"
    )
    print(
        json.dumps(
            {
                "status": "PASS",
                "thread": state["thread"],
                "tutorial_sha256": expected,
                "seconds": values,
                "scientific_comparison": False,
            }
        )
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("prepare", "study", "change", "worker", "compare", "verify"))
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--codex", type=Path)
    args = parser.parse_args()
    args.root = args.root.resolve()
    args.root.mkdir(mode=0o700, parents=True, exist_ok=True)
    app, connection = prepare(args.root / "fixture")
    case = args.root / "case.json"
    if args.phase == "prepare":
        if not case.exists():
            atomic_json(case, baseline(app, connection, args.root))
        return
    state = json.loads(case.read_bytes())
    if args.phase == "worker":
        jobs = [j for j in app.state.jobs.list(state["project"]) if j["id"] != state["baseline_job"]]
        assert (
            len(jobs) == 1
            and jobs[0]["operation"] == "run_pipeline"
            and jobs[0]["object_name"] == "read-settings"
        )
        job = jobs[0]["id"]
        if jobs[0]["status"] == "QUEUED":
            run_worker(args.root / "fixture/data", once=True, job_id=job)
        assert app.state.jobs.get(job)["status"] == "COMPLETE"
        atomic_json(case, {**state, "agent_job": job})
    elif args.phase == "verify":
        verify(app, args.root, state)
    else:
        if not args.codex:
            parser.error("Model turns require --codex with the authenticated native client executable")
        asyncio.run(model_turn(app, connection, state, args))


if __name__ == "__main__":
    main()
