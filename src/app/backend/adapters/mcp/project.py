"""Project data and constructor operations shared with the operator's workbench."""

import base64
import binascii
from typing import Any, Literal

from mcp.server.mcpserver import Context
from starlette.concurrency import run_in_threadpool

from aps_app.projects.inputs import uploads
from planner.errors import PlannerError

from .server import file_page, paged


def register(app, tool, principal, invoke, check_paths):
    projects = app.state.project_service

    @tool()
    async def list_inputs(ctx: Context, after: str = '', limit: int = 25) -> dict[str, Any]:
        """List registered scientific inputs. Continue at next_after. Use reference.sha256 for read_input."""
        who = await principal(ctx)
        page = await run_in_threadpool(uploads.input_catalogue, projects, who['project_id'], who['user_id'],
                                       after=after, limit=limit)
        return page | {'can_upload': page['can_upload'] and 'edit' in who['scopes']}

    @tool()
    async def read_input(ctx: Context, sha256: str, offset: int = 0, limit: int = 49152) -> dict[str, Any]:
        """Read a registered project file in base64 chunks by byte position. Decode each chunk separately."""
        who = await principal(ctx)
        path, name = await run_in_threadpool(uploads.download, projects, who['project_id'], who['user_id'], sha256)
        return {'filename': name, 'sha256': sha256, **await run_in_threadpool(file_page, path, offset, limit)}

    @tool(write=True)
    async def upload_input(ctx: Context, filename: str, content: str, encoding: Literal['utf8', 'base64'] = 'utf8',
                           media_type: str = 'application/octet-stream',
                           replace_sha256: str | None = None) -> dict[str, Any]:
        """Register small input data, never a path on the server. Replace only with the previous checksum.
        Use the IDE upload for requests exceeding 1 MiB. Identical bytes are deduplicated."""
        who = await principal(ctx, 'edit')
        try:
            data = content.encode() if encoding == 'utf8' else base64.b64decode(content, validate=True)
        except (ValueError, binascii.Error):
            raise PlannerError('FILE_ENCODING_INVALID', 'Проверьте кодировку файла') from None
        upload = uploads.InputUpload(projects, who['project_id'], who['user_id'], None, len(data), media_type,
                                     filename, replace_sha256=replace_sha256)
        try:
            await run_in_threadpool(upload.begin)
            await run_in_threadpool(upload.write, data)
            await principal(ctx, 'edit')
            ref = await run_in_threadpool(upload.finish)
            return {'filename': upload.filename, 'reference': ref}
        finally:
            await run_in_threadpool(upload.close)

    @tool()
    async def list_examples(ctx: Context, components: bool = False) -> dict[str, Any]:
        """List installed examples. Include component collections to use with authoring_library."""
        from aps_app.projects.inputs.examples import catalogue
        await principal(ctx)
        return {'examples': catalogue(components=components)}

    @tool()
    async def authoring_library(ctx: Context, collection: str, offset: int = 0, limit: int = 32768) -> dict[str, Any]:
        """Read models and blocks by example ID, or analysis scripts with collection='analysis'.
        For paged JSON continue at next_offset until truncated is false."""
        from aps_app.projects.inputs.authoring_library import profiles
        await principal(ctx)
        return paged({'profiles': await run_in_threadpool(profiles, collection)}, offset, limit)

    @tool()
    async def run_options(ctx: Context) -> dict[str, Any]:
        """Check worker and training budgets, installed engines and available environments before submitting."""
        return await invoke(ctx, app.state.run_options)

    @tool()
    async def read_catalogue(ctx: Context, section: Literal['operations', 'types', 'input_forms', 'form_schemas',
                              'configuration_types', 'system_inputs'], name: str | None = None,
                              offset: int = 0, limit: int = 32768, environment_id: str | None = None) -> dict[str, Any]:
        """Read a constructor schema or operation by key. For large JSON continue at next_offset.
        Named environments expose operations and types only."""
        await principal(ctx)
        if environment_id is None:
            data = await run_in_threadpool(app.state.runtime_catalogue)
        else:
            from aps_app.projects.catalogue.store import EnvironmentStore
            store = EnvironmentStore(projects.database)
            record = await run_in_threadpool(store.get, environment_id)
            data = await run_in_threadpool(store.manifest, record['manifest_digest'])
        values = data['catalogue'] if section in ('operations', 'types') else data
        group = values.get(section)
        if group is None or name is not None and (not isinstance(group, dict) or name not in group):
            raise PlannerError('CATALOGUE_ENTRY_INVALID', 'Проверьте раздел или имя в каталоге')
        return paged(group if name is None else group[name], offset, limit)

    @tool()
    async def check_connection(ctx: Context, target_operation: str, source_operation: str | None = None,
                               source_entity: dict | None = None, environment: dict | None = None) -> dict[str, Any]:
        """Test ports before connecting blocks. Specify one source operation or {branch_id, revision, object_name}."""
        who = await principal(ctx)
        body = dict(target_operation=target_operation, source_operation=source_operation,
                    source_entity=source_entity, environment=environment)
        return await app.state.check_connection(who['project_id'], who['user_id'],
                                                {k: v for k, v in body.items() if v is not None})

    @tool()
    async def describe_input(ctx: Context, branch_id: str, revision: str, object_name: str,
                             parameters: bool = False, adapter: str | None = None,
                             offset: int = 0, limit: int = 32768) -> dict[str, Any]:
        """Inspect system objects and their clocks. For a parameter registry set parameters=true."""
        method = app.state.parameter_fields if parameters else app.state.input_description
        options = {} if parameters else {'adapter': adapter}
        value = await invoke(ctx, method, branch_id, revision=revision, object_name=object_name, **options)
        return paged(value, offset, limit)

    @tool()
    async def workflow_bindings(ctx: Context, branch_id: str, revision: str, object_name: str,
                                preparation: bool = False, offset: int = 0, limit: int = 32768) -> dict[str, Any]:
        """Read the selected program's input bindings or its saved preparation contract."""
        method = projects.read_preparation if preparation else projects.read_bindings
        return paged(await invoke(ctx, method, branch_id, object_name=object_name, revision=revision), offset, limit)

    @tool()
    async def preview_world(ctx: Context, branch_id: str, revision: str, entity: dict,
                            source_text: str | None = None, previous_source: str | None = None,
                            file_selection: dict | None = None, offset: int = 0, limit: int = 32768) -> dict[str, Any]:
        """Preview edits to the world and world.py without publishing or running Python."""
        value = await invoke(ctx, projects.preview_world, branch_id, revision=revision, entity=entity,
                             source_text=source_text, previous_source=previous_source, file_selection=file_selection)
        return paged(value, offset, limit)

    @tool()
    async def preview_workflow(ctx: Context, branch_id: str, revision: str, entity: dict, bindings: dict,
                               source_origin: str | None = None, offset: int = 0, limit: int = 32768) -> dict[str, Any]:
        """Preview a change to the constructor blocks as Python, keeping the previous program as source_origin."""
        value = await invoke(ctx, projects.preview_graph, branch_id, revision=revision, entity=entity,
                             source_origin=source_origin, bindings=bindings)
        return paged(value, offset, limit)

    @tool(write=True)
    async def save_workflow_source(ctx: Context, branch_id: str, base_revision: str, object_name: str,
                                   source_text: str, bindings: dict, request_key: str) -> dict[str, Any]:
        """Commit a Python change from the constructor. For multiple files use the personal IDE workspace."""
        await principal(ctx, 'edit')
        check_paths(bindings)
        return await invoke(ctx, projects.configure, branch_id, capability='edit', base_revision=base_revision,
                            entity={'type': 'PipelineDefinition', 'name': object_name}, code_edit=True,
                            bindings=bindings, source_text=source_text, source_guard=check_paths, request_key=request_key)

    @tool()
    async def project_events(ctx: Context, after: int = 0, limit: int = 100) -> dict[str, Any]:
        """Read authorized changes, job notifications and revision events after the last cursor."""
        return await invoke(ctx, projects.events, after=after, limit=limit)

    @tool()
    async def read_project_draft(ctx: Context, draft_id: str, offset: int = 0, limit: int = 32768) -> dict[str, Any]:
        """Read a rejected or conflicting configuration draft using its returned draft_id."""
        return paged(await invoke(ctx, projects.read_draft, draft_id), offset, limit)

    @tool()
    async def review_changes(ctx: Context, identity: str, offset: int = 0, limit: int = 32768) -> dict[str, Any]:
        """Preview the changes of a proposal returned by list_reviews."""
        return paged(await invoke(ctx, projects.review_preview, identity=identity), offset, limit)
