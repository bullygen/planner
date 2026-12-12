"""Publish only checked MSB versions, using the existing publication ledger."""

from planner.domain.publications import merge_publication_index, record_publication, validate_publications
from planner.errors import PlannerError


def merge_job_outputs(current, source, manifest, *, initial_names, revision_job, result_name=None):
    published = validate_publications(source)
    if revision_job:
        # Keep later edits to the project. A job can return a previously published input.
        published = {name: value for name, value in published.items()
                     if name not in initial_names or name == result_name}
    existing = {item.name: item for item in current.get_items()}
    for item in source.get_items():
        if item.name in initial_names and not (revision_job and item.name in published):
            continue
        if item.name not in existing:
            current.add_item(item)
        elif existing[item.name].to_dict() != item.to_dict():
            raise PlannerError('RESULT_COLLISION', 'Имя результата занято другим содержимым')
    merge_publication_index(current, published)
    current.add_item(manifest)
    record_publication(current, manifest)
