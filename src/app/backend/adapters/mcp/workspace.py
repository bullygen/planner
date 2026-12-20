"""Private IDE actions use the same Git history, revisions, checks and queue as Workbench."""

from typing import Any

from mcp.server.mcpserver import Context
from starlette.concurrency import run_in_threadpool
from planner.errors import PlannerError


def register(app, tool, principal, invoke, check_paths):
    from .server import file_page, paged

    service = app.state.workspaces

    async def read(ctx, method, workspace_id, *, offset=0, limit=32768, **kwargs):
        value = await invoke(ctx, method, workspace=workspace_id, **kwargs)
        return await run_in_threadpool(paged, value, offset, limit)

    async def edit(ctx, method, workspace_id, *args, **kwargs):
        who = await principal(ctx, 'edit')
        return await run_in_threadpool(method, who['project_id'], who['user_id'], workspace_id, *args, **kwargs)

    @tool()
    async def inspect_workspace(ctx: Context, workspace_id: str, offset: int = 0, limit: int = 32768) -> dict[str, Any]:
        """Get private files, workspace version, code commit, base revision and current branch head before editing."""
        return await read(ctx, service.read, workspace_id, offset=offset, limit=limit)

    @tool(write=True, capability='edit')
    async def replace_workspace_text(ctx: Context, workspace_id: str, version: int, path: str, code_commit: str,
                                     before: str, after: str, request_key: str) -> dict[str, Any]:
        """Replace one unique literal fragment, preserving unseen pages and comments. Copy version and code_commit
        from read_workspace_file at the current head. Include surrounding text if before occurs more than once."""
        state = await invoke(ctx, service.read, workspace=workspace_id, capability='edit')
        if version > state['version'] or (version == state['version'] and code_commit != state['head_commit']):
            raise PlannerError('WORKSPACE_CONFLICT', 'Заново прочитайте файл текущей версии')
        # Rebuild the same save request from the original immutable commit even on retry after publication.
        original = await invoke(ctx, service.read_file, workspace=workspace_id, path=path, revision=code_commit,
                                capability='edit')
        text = original['text']
        if not before or before not in text or text.find(before) != text.rfind(before):
            raise PlannerError('WORKSPACE_REPLACEMENT_AMBIGUOUS', 'Укажите непустой фрагмент, который встречается в файле ровно один раз')
        return await edit(ctx, service.save, workspace_id, version=version,
                          changes={path: text.replace(before, after, 1)}, request_key=request_key)

    @tool()
    async def workspace_history(ctx: Context, workspace_id: str, revision: str | None = None,
                                limit: int = 25) -> dict[str, Any]:
        """List private Git commits, newest first. Pass next as revision for the next page (up to 50)."""
        return await invoke(ctx, service.history, workspace=workspace_id, revision=revision, limit=limit)

    @tool()
    async def read_workspace_commit(ctx: Context, workspace_id: str, commit: str,
                                    offset: int = 0, limit: int = 32768) -> dict[str, Any]:
        """List files and changes in one reachable Git commit. Pass commit as revision to read_workspace_file."""
        return await read(ctx, service.git_revision, workspace_id, commit=commit, offset=offset, limit=limit)

    @tool()
    async def read_workspace_draft(ctx: Context, workspace_id: str, request_id: str,
                                   offset: int = 0, limit: int = 32768) -> dict[str, Any]:
        """Read a saved private request, including the attempted edits retained after a conflict."""
        return await read(ctx, service.draft, workspace_id, request_id=request_id, offset=offset, limit=limit)

    @tool()
    async def read_workspace_sketch(ctx: Context, workspace_id: str, offset: int = 0,
                                    limit: int = 32768) -> dict[str, Any]:
        """Read an incomplete board sketch, including world, workflow, bindings and layout, from saved IDE files."""
        return await read(ctx, service.read_sketch, workspace_id, offset=offset, limit=limit)

    @tool(write=True, capability='edit')
    async def save_workspace_sketch(ctx: Context, workspace_id: str, version: int, revision: str,
                                    world: dict, graph: dict, bindings: dict[str, str], positions: dict,
                                    world_positions: dict, request_key: str) -> dict[str, Any]:
        """Save a private sketch in sketch/. Use the current branch revision and workspace version. No publication."""
        return await edit(ctx, service.save_sketch, workspace_id, version=version, revision=revision,
                          world=world, graph=graph, bindings=bindings, positions=positions,
                          world_positions=world_positions, request_key=request_key)

    @tool()
    async def validate_workspace(ctx: Context, workspace_id: str, version: int, base_revision: str,
                                 bindings: dict[str, str] | None = None,
                                 offset: int = 0, limit: int = 32768) -> dict[str, Any]:
        """Check saved main.py, world.py and declared inputs without executing the program.
        Omit bindings for a declared project. On success use entity.name and bindings with apply_workflow."""
        return await read(ctx, service.validate, workspace_id, version=version, base_revision=base_revision,
                          bindings=bindings or {}, source_guard=check_paths, offset=offset, limit=limit)

    @tool(write=True, capability='run')
    async def submit_workspace(ctx: Context, workspace_id: str, version: int, request_key: str,
                               bindings: dict[str, str] | None = None, budget: dict | None = None,
                               environment: dict | None = None) -> dict[str, Any]:
        """Queue the accepted IDE program at its applied revision, using workspace_version from apply_workflow.
        Omit bindings for a declared project. A modified program must be applied first. For EDA use submit_script."""
        who = await principal(ctx, 'run')
        check_paths(bindings or {})
        return await run_in_threadpool(service.submit, who['project_id'], who['user_id'], workspace_id,
            version=version, bindings=bindings or {}, budget=budget, environment=environment, request_key=request_key,
            attribution={key: who[key] for key in ('credential_id', 'agent_id') if key in who})

    @tool()
    async def list_workspace_runs(ctx: Context, workspace_id: str) -> dict[str, Any]:
        """List the last 50 jobs sent from this workspace, with their code commits and statuses."""
        return await invoke(ctx, service.runs, workspace=workspace_id)

    @tool()
    async def get_workspace_run(ctx: Context, workspace_id: str, job_id: str, result: bool = False,
                                offset: int = 0, limit: int = 32768) -> dict[str, Any]:
        """Read the status or saved output of an IDE job. result=true includes the script's JSON analysis_report."""
        return await read(ctx, service.job, workspace_id, job_id=job_id, result=result, offset=offset, limit=limit)

    @tool()
    async def list_script_inputs(ctx: Context, workspace_id: str, job_id: str | None = None,
                                 offset: int = 0, limit: int = 20) -> dict[str, Any]:
        """Discover published runs and manual schedules. Supply job_id for outputs with step and variant,
        including schedules, Pareto solutions and telemetry. Continue with next_offset."""
        return await invoke(ctx, service.script_inputs, workspace=workspace_id, job_id=job_id, offset=offset, limit=limit)

    @tool(capability='edit')
    async def read_analysis_inputs(ctx: Context, workspace_id: str, inputs: dict | None = None,
                                   results: dict | None = None, offset: int = 0, limit: int = 32768) -> dict[str, Any]:
        """Get selected data for local EDA without a job, requiring edit as in the IDE. inputs maps aliases
        to {filename,sha256}. results maps aliases to {job_id,revision,step,variant} or {manual_schedule,revision}
        from list_script_inputs. Collect JSON pages before decoding base64 bytes and payloads. Max 16 MiB."""
        return await read(ctx, service.local_inputs, workspace_id, capability='edit', inputs=inputs or {},
                          results=results or {}, offset=offset, limit=limit)

    @tool()
    async def read_script_output(ctx: Context, workspace_id: str, job_id: str, name: str = 'report',
                                 offset: int = 0, limit: int = 49152) -> dict[str, Any]:
        """Read a named published output of this workspace's script. Decode each base64 page separately.
        Byte offsets, up to 98304 bytes per page. Continue at next_offset while truncated."""
        path, media = await invoke(ctx, service.script_output, workspace=workspace_id, job_id=job_id, name=name)
        return {'media_type': media, **await run_in_threadpool(file_page, path, offset, limit)}

    @tool(write=True, capability='edit')
    async def preview_workspace_merge(ctx: Context, workspace_id: str, version: int, target_revision: str,
                                      target_graph: str, request_key: str) -> dict[str, Any]:
        """Compare private files with the current accepted branch program. Use request_id as merge_id."""
        return await edit(ctx, service.merge_preview, workspace_id, version=version, target_revision=target_revision,
                          target_graph=target_graph, request_key=request_key)

    @tool()
    async def read_merge_file(ctx: Context, workspace_id: str, merge_id: str, path: str,
                              offset: int = 0, limit: int = 32768) -> dict[str, Any]:
        """Read a file's base, local, incoming and proposed merged texts for a private comparison."""
        return await read(ctx, service.merge_file, workspace_id, request_id=merge_id, path=path,
                          offset=offset, limit=limit)

    @tool(write=True, capability='edit')
    async def apply_workspace_merge(ctx: Context, workspace_id: str, version: int, merge_id: str,
                                    resolutions: dict[str, str | None], request_key: str) -> dict[str, Any]:
        """Merge into personal Git. Map only conflicting paths to full text or null for deletion.
        Use {} for a clean merge. If requires_apply, validate and apply the program before running."""
        return await edit(ctx, service.merge_apply, workspace_id, merge_id, version=version,
                          resolutions=resolutions, request_key=request_key)

    @tool()
    async def read_parameters(ctx: Context, workspace_id: str, base_revision: str, object_name: str,
                              collection_id: str | None = None, row_id: str | None = None,
                              offset: int = 0, limit: int = 32768) -> dict[str, Any]:
        """Inspect declared preparation parameters, their current and snapshot values, or a collection row."""
        return await read(ctx, service.parameter_state, workspace_id, base_revision=base_revision,
                          object_name=object_name, collection_id=collection_id, row_id=row_id, offset=offset, limit=limit)

    @tool(write=True, capability='edit')
    async def patch_parameters(ctx: Context, workspace_id: str, version: int, base_revision: str, object_name: str,
                               values: dict, request_key: str, auto_names: bool = False) -> dict[str, Any]:
        """Edit declared parameters in personal files using IDs from read_parameters. Does not launch preparation."""
        return await edit(ctx, service.patch_parameters, workspace_id, version=version, base_revision=base_revision,
                          object_name=object_name, values=values, auto_names=auto_names, request_key=request_key)

    @tool()
    async def read_generator(ctx: Context, workspace_id: str, base_revision: str, object_name: str,
                             offset: int = 0, limit: int = 32768) -> dict[str, Any]:
        """Read the preparation generator's execution settings and data files for a prepared object."""
        who = await principal(ctx)
        state = await run_in_threadpool(service.generator_state, who['project_id'], who['user_id'], workspace_id,
                                        base_revision=base_revision, object_name=object_name)
        state['capabilities'] = sorted(set(state['capabilities']) & set(who['scopes']))
        if 'edit' not in state['capabilities']:
            state.update(full_edit=False, execution_editable=False)
        return paged(state, offset, limit)

    @tool(write=True, capability='edit')
    async def patch_generator(ctx: Context, workspace_id: str, version: int, base_revision: str,
                              object_name: str, execution: dict, request_key: str) -> dict[str, Any]:
        """Replace execution settings in private files. Start with read_generator.execution. Does not run code."""
        return await edit(ctx, service.patch_generator, workspace_id, version=version, base_revision=base_revision,
                          object_name=object_name, execution=execution, request_key=request_key)

    @tool(write=True, capability='edit')
    async def preview_preparation(ctx: Context, workspace_id: str, version: int, base_revision: str,
                                  job_id: str, output_name: str, request_key: str) -> dict[str, Any]:
        """Stage a private comparison from a completed preparation job. Pass request_id as preview_id."""
        return await edit(ctx, service.preparation_preview, workspace_id, version=version, base_revision=base_revision,
                          job_id=job_id, output_name=output_name, request_key=request_key, source_guard=check_paths)

    @tool()
    async def read_preparation(ctx: Context, workspace_id: str, preview_id: str,
                               offset: int = 0, limit: int = 32768) -> dict[str, Any]:
        """Read a frozen preparation comparison before publishing its entities with apply_preparation."""
        return await read(ctx, service.preparation_document, workspace_id, request_id=preview_id, offset=offset, limit=limit)

    @tool(write=True, capability='edit')
    async def apply_preparation(ctx: Context, workspace_id: str, version: int, preview_id: str,
                                request_key: str) -> dict[str, Any]:
        """Publish the inspected preparation into the project with revision and permission checks."""
        return await edit(ctx, service.preparation_apply, workspace_id, preview_id, version=version,
                          request_key=request_key, source_guard=check_paths)
