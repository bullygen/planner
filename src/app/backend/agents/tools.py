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
TOOLS = {**INITIAL_TOOLS, 'read': INITIAL_TOOLS['read'] | {'article_history', 'read_article_draft', 'read_workflow_source', 'read_published_revision',
                                                        'list_project_branches', 'revision_history', 'compare_revisions', 'list_reviews'},
         'edit': INITIAL_TOOLS['edit'] | {'propose_revision'},
         'docs.edit': {'save_project_article'}, 'fork.project': {'copy_project'}}


def session_tools(scopes, names):
    available = set().union(*(TOOLS[scope] for scope in scopes))
    if names is None:
        return sorted(available)
    if (not isinstance(names, list) or any(not isinstance(name, str) for name in names)
            or len(names) != len(set(names)) or not set(names) <= available):
        raise PlannerError('AGENT_TOOLS_INVALID', 'Выберите инструменты в пределах предоставленных прав')
    return sorted(names)
