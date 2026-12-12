"""Штатные модели L3 для реестра проекта и проверки отдельного расписания."""

from contextlib import closing, nullcontext


def antenna_twin(context=None):
    from planner.plugins.twin.antenna.antennaarray import AntennaTwin
    return AntennaTwin()


def spacecraft_twin(context=None):
    from planner.plugins.twin.spacecraft.soap_twin import SoapTwin
    if context is None:
        return SoapTwin(ground_twin=antenna_twin())
    return SoapTwin(ground_twin=context.registry.get('twin', 'antenna'), artifact_store=context.artifact_store,
                    project_id=context.project_id, run_directory=context.simulator_work_directory,
                    pinned_inputs=context.model_inputs.get("soap"))


def checking_twin(scenario, selected):
    """Без контекста проекта нельзя подменять сторонний двойник штатным."""
    if selected is not None:
        return nullcontext(selected)
    if scenario.scenario == 'antennaarray' and scenario.profile.twin in ('', 'antenna'):
        return nullcontext(antenna_twin())
    if scenario.scenario in ('spacecraft', 'svlbi') and scenario.profile.twin in ('', 'soap'):
        return closing(spacecraft_twin())
    return nullcontext()
