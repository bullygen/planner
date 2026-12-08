"""Select and preserve external model files for a saved project or a job."""

from planner.plugins.twin.spacecraft.soap_storage import pin_inputs, record_inputs, requires_soap


def model_files(document, *, store=None, include_unused=False):
    """Describe the file sets required by a saved document, or pin them in its project.

    With no store this only reads the document. An explicit empty set prevents
    a worker from falling back to files from its installation.
    """
    required = requires_soap(document)
    if not required and not include_unused:
        return {}
    files = pin_inputs(store, document['name']) if required and store is not None else {}
    return {'soap': files}


def restore_model_files(store, project_id, files):
    """Restore a copied project's selection after its immutable files have been copied."""
    if files:
        record_inputs(store, project_id, files.get('soap'))
