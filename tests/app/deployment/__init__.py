"""app verification support; not shipped in runtime wheels."""


def runtime_receipt(repository, revision):
    """One fetched source file and the matching installed-executor manifest for service tests."""
    from planner.runtime.provenance import content_hash
    from planner.storage.local_project_store import digest

    module = repository / 'src/app/backend/aps_app/__init__.py'
    module.parent.mkdir(parents=True)
    module.write_text('"""Application fixture."""\n')
    return {'schema': 'installed-app-runtime-check-1.0', 'status': 'passed', 'docs_checked': True,
            'planner_source': {'git_commit': revision},
            'application_source': {'source_sha256': digest({module.name: content_hash(module)})}}
