"""Installed APS MCP tools eligible for scoped browser conversations."""

from planner.errors import PlannerError

# Pre-selection sessions stored only scopes. Keep their original tool surface
# when reopening them; new sessions persist the actual names explicitly.
INITIAL_TOOLS = {
    'read': {'inspect_project', 'inspect_catalogue', 'read_object', 'search_docs', 'read_document',
             'validate_revision', 'get_run', 'read_run_value', 'compare_runs', 'read_workspace_file', 'read_workspace_selection'},
    'fork': {'fork_project'},
    'edit': {'open_workspace', 'copy_tutorial', 'propose_patch', 'save_workspace_files', 'apply_workflow', 'apply_script'},
    'run': {'submit_run', 'submit_script', 'cancel_run'},
}
TOOLS = {**INITIAL_TOOLS,
    'read': INITIAL_TOOLS['read'] | {
        'article_history', 'authoring_library', 'check_connection', 'compare_revisions', 'describe_input',
        'export_schedule', 'get_workspace_run', 'inspect_workspace', 'list_inputs', 'list_project_branches',
        'list_reviews', 'list_runs', 'list_scenarios', 'list_script_inputs', 'list_workspace_runs',
        'operator_guide', 'preview_schedule', 'preview_workflow', 'preview_world', 'project_events',
        'read_article_draft', 'read_catalogue', 'read_generator', 'read_input', 'read_merge_file',
        'read_parameters', 'read_preparation', 'read_project_draft', 'read_published_revision', 'read_run_log',
        'read_schedule_view', 'read_script_output', 'read_workflow_source', 'read_workspace_commit',
        'read_workspace_draft', 'read_workspace_sketch', 'review_changes', 'revision_history', 'run_context',
        'run_options', 'run_receipt', 'schedule_slots', 'training_results', 'validate_workspace',
        'workflow_bindings', 'workspace_history'},
    'edit': INITIAL_TOOLS['edit'] | {
        'apply_preparation', 'apply_workspace_merge', 'patch_generator', 'patch_parameters',
        'preview_preparation', 'preview_workspace_merge', 'propose_revision', 'read_analysis_inputs', 'replace_workspace_text',
        'save_schedule', 'save_workflow_source', 'save_workspace_sketch', 'upload_input'},
    'run': INITIAL_TOOLS['run'] | {'control_run', 'submit_workspace'},
    'fork.project': {'copy_project'},
    'docs.edit': {'save_project_article'},
}


def session_tools(scopes, names):
    available = set().union(*(TOOLS[scope] for scope in scopes))
    if names is None:
        return sorted(available)
    if (not isinstance(names, list) or any(not isinstance(name, str) for name in names)
            or len(names) != len(set(names)) or not set(names) <= available):
        raise PlannerError('AGENT_TOOLS_INVALID', 'Выберите инструменты в пределах предоставленных прав')
    return sorted(names)
