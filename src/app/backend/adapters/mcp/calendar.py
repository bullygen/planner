"""Published jobs and local schedule edits use the same services as the APS workbench."""

from functools import partial
from typing import Any, Literal

from mcp.server.mcpserver import Context

from aps_app.projects import calendar
from aps_app.projects.results import context
from planner.errors import PlannerError


def register(app, tool, principal, invoke, check_paths):
    from .server import paged

    projects = app.state.project_service

    @tool()
    async def list_runs(ctx: Context, branch_id: str, revision: str | None = None, all_branches: bool = False,
                        offset: int = 0, limit: int = 20) -> dict[str, Any]:
        """Find jobs newest first. Use the operator's branch or all_branches for the project.
        Set revision to filter results. Supply a returned id as job_id to get_run."""
        return await invoke(ctx, partial(context.list_runs, projects), branch_id, revision=revision,
                            all_branches=all_branches, offset=offset, limit=limit)

    @tool()
    async def training_results(ctx: Context, branch_id: str, revision: str, graph: str, step: str,
                               offset: int = 0, limit: int = 10) -> dict[str, Any]:
        """List published model weights and datasets for a training step at this branch revision.
        graph is the workflow name. Follow next_offset even if the current page has no weights."""
        return await invoke(ctx, partial(context.training_results, projects), branch_id,
                            revision=revision, graph=graph, step=step, offset=offset, limit=limit)

    @tool()
    async def run_context(ctx: Context, job_id: str, offset: int = 0, limit: int = 32768) -> dict[str, Any]:
        """Read the job's pinned inputs, manifest and outputs. The registry does not prove engine use.
        For large JSON, continue at next_offset in characters and check sha256 across pages."""
        return paged(await invoke(ctx, partial(context.run_context, projects), job_id), offset, limit)

    @tool()
    async def read_run_log(ctx: Context, job_id: str, offset: int = 0, limit: int = 65536) -> dict[str, Any]:
        """Read up to 65536 bytes of worker output as data_base64. Resume at byte next_offset."""
        return await invoke(ctx, projects.read_log, job_id, offset=offset, limit=limit)

    @tool()
    async def run_receipt(ctx: Context, key: str, job_id: str | None = None) -> dict[str, Any]:
        """Recover a submission by its request key. For pause, resume or cancel supply job_id too."""
        if job_id is None:
            return await invoke(ctx, projects.submission_receipt, request_key=key)
        return await invoke(ctx, projects.command_receipt, job_id, request_key=key)

    @tool(write=True, capability='run')
    async def control_run(ctx: Context, job_id: str, action: Literal['pause', 'resume'],
                          expected_version: int, request_key: str) -> dict[str, Any]:
        """Pause or resume the job using version from get_run. Check phase again after the request.
        Retry with identical arguments on connection loss. To cancel, use cancel_run."""
        return await invoke(ctx, projects.control_job, job_id, capability='run', action=action,
                            expected_version=expected_version, request_key=request_key)

    @tool()
    async def read_schedule_view(ctx: Context, job_id: str,
            view: Literal['solver', 'series', 'map', 'orbit', 'baselines', 'benchmark'],
            step: str | None = None, variant: str | None = None,
            section: Literal['rules', 'network', 'both'] = 'both',
            constraint_goal: str | None = None, constraint_action: str | None = None,
            field: str | None = None, start_s: float | None = None, end_s: float | None = None,
            group_offset: int = 0, group_limit: int = 8, line_context: bool = False,
            time_s: float | None = None, resource_id: str | None = None, dataset: str | None = None,
            station_a: str | None = None, station_b: str | None = None, offset: int = 0, limit: int = 20,
            page_offset: int = 0, page_limit: int = 32768) -> dict[str, Any]:
        """Use step and variant from get_run(calendar='outputs'). For solver select section and goal.
        For series omit field to discover telemetry, then specify field, time range and group_offset.
        Map and orbit take time_s or an interval and resource_id. Times are seconds from the epoch.
        Baselines require dataset and optionally a station pair. Baselines and benchmark use row offset/limit.
        For large JSON use page_offset=next_offset in characters, keeping the row filters fixed."""
        if view == 'baselines' and not dataset:
            raise PlannerError('CALENDAR_VLBI_DATASET', 'Укажите набор данных для баз РСДБ')
        value = await invoke(ctx, projects.read_job, job_id, calendar=view, step=step, variant=variant,
            solver_section=section, constraint_goal=constraint_goal, constraint_action=constraint_action,
            plot_field=field, start_s=start_s, end_s=end_s, group_offset=group_offset, group_limit=group_limit,
            line_context=line_context, cursor_s=time_s, resource_id=resource_id, dataset=dataset,
            station_a=station_a, station_b=station_b, offset=offset, limit=limit)
        return paged(value, page_offset, page_limit)

    @tool()
    async def schedule_slots(ctx: Context, job_id: str, branch: str, step: str | None = None,
                             variant: str | None = None, offset: int = 0, limit: int = 32768) -> dict[str, Any]:
        """List possible insertions and occupied IDs for this result and editing branch.
        Use step and variant from get_run(calendar='outputs'). For large JSON continue at next_offset."""
        value = await invoke(ctx, partial(calendar.slots, projects), job_id, branch=branch, step=step, variant=variant)
        return paged(value, offset, limit)

    @tool()
    async def preview_schedule(ctx: Context, job_id: str, branch: str, action_id: str, changes: list[dict],
                               step: str | None = None, variant: str | None = None,
                               offset: int = 0, limit: int = 32768) -> dict[str, Any]:
        """Compare nearby placements without saving or running physical checks.
        Select action_id from get_run(calendar='window'). Pass changes=[] or the draft changes,
        e.g. [{"action_id":"scan-a","patch":{"start_s":60}}]. For large JSON continue at next_offset."""
        value = await invoke(ctx, partial(calendar.preview, projects), job_id, branch=branch, step=step,
                             variant=variant, action_id=action_id, changes=changes)
        return paged(value, offset, limit)

    @tool()
    async def export_schedule(ctx: Context, job_id: str, branch: str, step: str | None = None,
                              variant: str | None = None, changes: list[dict] | None = None,
                              movable: list[str] | None = None, offset: int = 0, limit: int = 32768) -> dict[str, Any]:
        """Export the complete schedule as UTF-8 JSON content for save_schedule, optionally with draft changes.
        For paged responses reassemble the JSON envelope before reading its content field."""
        value = await invoke(ctx, partial(calendar.download, projects), job_id, branch=branch, step=step,
                             variant=variant, changes=changes or [], movable=movable)
        return paged(value, offset, limit)

    # Keep content a plain str. The MCP SDK otherwise pre-parses JSON, losing duplicate-key checks.
    @tool(write=True, capability='edit')
    async def save_schedule(ctx: Context, job_id: str, branch: str, base_revision: str, name: str, request_key: str,
                            step: str | None = None, variant: str | None = None, changes: list[dict] | None = None,
                            movable: list[str] | None = None, content: str = '') -> dict[str, Any]:
        """Save a new draft in branch at base_revision. Keep the original job, step and variant.
        Pass changes from preview_schedule and optionally movable IDs, or pass exported content alone.
        This does not start a check or repair. Use submit_run separately for that."""
        if (changes is None) == (not content) or (content and movable is not None):
            raise PlannerError('CALENDAR_EDITS_REQUIRED', 'Передайте список правок или файл расписания')
        return await invoke(ctx, projects.calendar_version, branch, capability='edit', base_revision=base_revision,
            job=job_id, step=step, variant=variant, name=name, changes=changes, movable=movable, content=content or None,
            source_guard=check_paths, request_key=request_key)
