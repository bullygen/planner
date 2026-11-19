"""Publish only checked MSB versions, using the existing publication ledger."""

from planner.domain.publications import merge_publications, record_publication, validate_publications
from planner.errors import PlannerError


def merge_job_outputs(current, source, manifest, *, initial_names, revision_job, result_name=None):
    names = {item.name for item in current.get_items()}
    for item in source.get_items():
        if item.name in initial_names:
            continue
        if item.name in names:
            if current.get_item(item.name).to_dict() != item.to_dict():
                raise PlannerError('RESULT_COLLISION', 'Имя результата занято другим содержимым')
        else:
            current.add_item(item)
            names.add(item.name)
    if revision_job:
        published = validate_publications(source)
        output_names = {item.name for item in source.get_items() if item.name not in initial_names}
        if result_name in published:
            output_names.add(result_name)
        for name in output_names:
            item = source.get_item(name)
            if name not in names:
                current.add_item(item)
            elif current.get_item(name).to_dict() != item.to_dict():
                raise PlannerError('RESULT_COLLISION', 'Имя результата занято другим содержимым')
            if name in published:
                record_publication(current, item)
    else:
        merge_publications(current, source)
    current.add_item(manifest)
    record_publication(current, manifest)
