"""Source projections of the existing MSB graph; never a Python executor."""


def board_workflow(item):
    """The validated channel form consumes @execution inside a world."""
    return item.get('type') == 'PipelineDefinition' and not (
        isinstance(item.get('provenance'), dict) and item['provenance'].get('input_form') == 'analysis_workflow')
