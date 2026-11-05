"""Two independent solar-monitoring assets, composed from explicit input models.

No daily cadence, five-minute goal, detector calibration or hardware value is
silently turned into a physical configuration. Those belong to the supplied
intents and their parameter passports.
"""

from copy import deepcopy

from mission_planner.domain import ExperimentIntent
from mission_planner.errors import PlannerError
from mission_planner.plugins.experiment.asset_studies import study_product
from mission_planner.plugins.science.spacecraft.solar_observation import configuration


def solar_monitor_study(main, oaim, *, study_id, shared_resources, shared_bindings, assumptions,
                        required_scopes=('structural', 'model_feasible', 'SOAP_dynamic', 'science_evaluated'),
                        planning=None, analysis_channels=None):
    """Compose separate main/OAIM state ledgers and retain independent data paths."""
    if not isinstance(shared_bindings, dict) or set(shared_bindings) != {'main', 'oaim'}:
        raise PlannerError('SOLAR_ASSET_INVALID', 'Нужны отдельные привязки общих ресурсов main и oaim')
    if analysis_channels is not None and (not isinstance(analysis_channels, dict) or set(analysis_channels) - {'main', 'oaim'}):
        raise PlannerError('SOLAR_ASSET_INVALID', 'Научные каналы задаются по ролям main/oaim')
    assets, instruments = [], set()
    for role, intent in (('main', main), ('oaim', oaim)):
        if not isinstance(intent, ExperimentIntent):
            raise PlannerError('SOLAR_ASSET_INVALID', 'Каждый аппарат требует отдельного ExperimentIntent')
        config, _ = configuration(intent.scenario)
        identifier = config['context']['instrument_id']
        if identifier in instruments:
            raise PlannerError('SOLAR_ASSET_INVALID', 'Независимые приборы требуют разных instrument_id для происхождения измерений')
        instruments.add(identifier)
        if intent.scenario.profile.observation != 'solar_observation' or intent.scenario.profile.science != 'solar_events':
            raise PlannerError('SOLAR_ASSET_INVALID', 'Нужен явный профиль solar_observation / solar_events')
        assets.append({'asset_id': role, 'role': role, 'intent': intent.to_dict(), 'shared_bindings': shared_bindings[role]})
        if analysis_channels is not None and role in analysis_channels:
            assets[-1]['analysis_channels'] = deepcopy(analysis_channels[role])
    return study_product(study_id=study_id, assets=assets, shared_resources=shared_resources,
                         required_scopes=required_scopes, assumptions=assumptions, planning=planning)
