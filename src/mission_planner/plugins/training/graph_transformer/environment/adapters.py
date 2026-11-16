"""Training: снимки физического входа штатных antennaarray и spacecraft/svlbi.

Каждый binding указывает на исходное значение ExperimentIntent. Здесь нет
симуляции, производных метрик или подстановки неизвестных физических величин.
"""


def binding(field, path, source):
    """Пути состоят из ключей JSON и целых индексов; единицы не преобразуются."""
    return {'field': field, 'path': path, 'source': source}


def config_bindings(configuration, keys, field, *, prefix=()):
    """Сохранить только явно присутствующие значения, включая явный null."""
    return [binding(field, [key], ['scenario', 'config', *prefix, key]) for key in keys if key in configuration]


class BuiltinTrainingDomain:
    """Общие graph/action routines штатных примеров; сторонний прибор задаёт свои."""

    VERSION = '1.0'
    perturbation_generator_id = 'GDS_PERTURBED'
    IMPLEMENTATION_FILES = {'graph': '../model/graph.py', 'masks': 'masks.py', 'checker': '../../../scheduler/checker.py',
                            'input_contract': '../data/instance_contract.py', 'input_schema': '../data/schemas/training-instance-1.0.json',
                            'teachers': 'teachers.py', 'teacher_solver': '../../../scheduler/optimization/gds_adapter.py',
                            'antenna_features': 'antenna/features.py', 'spacecraft_features': 'spacecraft/features.py'}

    def teacher(self, planner, intent, *, restart, physical_checks):
        """Штатный GDS teacher: его seed/settings не относятся к общему pipeline."""
        from copy import deepcopy

        from mission_planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
        from mission_planner.plugins.training.graph_transformer.environment.teachers import PreparedTeacher
        intent.scenario.config.get('gds', {}).pop('seed', None)
        engine = self.runtime_scheduler(planner, intent.scenario) if physical_checks else GdsScheduler(physical_checks=False)
        return PreparedTeacher(intent, engine, 'GDS' if restart == 0 else 'GDS_RANDOM_RESTART',
            {'physical_checks': physical_checks, 'restart': restart,
             'gds': deepcopy(intent.scenario.config.get('gds', {})),
             'profile': deepcopy(intent.scenario.profile.config.get('scheduler', {}))},
            'physical' if physical_checks else 'structural_only')

    def runtime_scheduler(self, planner, scenario, *, twin=None):
        """Штатные сценарии используют GDS; конкретный L3 берётся из профиля."""
        from mission_planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
        twin = planner.registry.resolve('twin', scenario) if twin is None else twin
        return GdsScheduler(spacecraft_twin=twin)

    def native_calls(self, counted_twin):
        """Наземный twin исполняется в Python, без native процесса SOAP."""
        return 0

    def check_plan(self, planner, schedule):
        """Штатный checker соответствующих сценариев; физический rollout отдельный."""
        from mission_planner.plugins.scheduler.checker import check_schedule
        return check_schedule(schedule)

    def build_graph(self, intent):
        """Обычный sparse graph; прибор может предоставить свой encoder той же схемы."""
        from mission_planner.plugins.training.graph_transformer.model.graph import common_graph
        return common_graph(intent)

    def hard_mask(self, intent, prefix, **kwargs):
        """Явные штатные hard checks; нейросеть не меняет внешний запрет."""
        from mission_planner.plugins.training.graph_transformer.environment.masks import builtin_hard_mask
        return builtin_hard_mask(intent, prefix, **kwargs)


class AntennaTrainingDomain(BuiltinTrainingDomain):
    """Только antennaarray: станции, наземные приводы и checkpoint наблюдений."""

    def input_bindings(self, intent):
        """Сохранить station inventory и исходное либо подтверждённое resume state."""
        config = intent.scenario.config
        rows = config_bindings(config, ('stations', 'resource_limits', 'resource_demands'), 'resources')
        checkpoint = config.get('antenna_execution')
        if checkpoint is not None:
            rows += [binding('initial_state', [key], ['scenario', 'config', 'antenna_execution', key])
                     for key in ('resume_s', 'resume_states')]
        else:
            for index, station in enumerate(config['stations']):
                rows.append(binding('initial_state', ['stations', station['station_id']],
                                    ['scenario', 'config', 'stations', index, 'initial_state']))
        return rows

    def initial_features(self, scenario):
        """Ресурсы космического аппарата для наземной сети не импортируются."""
        from mission_planner.plugins.training.graph_transformer.environment.antenna.features import (
            state_features,
        )
        return state_features(scenario.config)

    def measured_features(self, scenario, row):
        """Наземные каналы не интерпретируются как ресурсные каналы КА."""
        from mission_planner.plugins.training.graph_transformer.environment.antenna.features import (
            telemetry_features,
        )
        return telemetry_features(row)


class SpacecraftTrainingDomain(BuiltinTrainingDomain):
    """Только spacecraft/svlbi: входы SOAP, состояния АКБ/SSD/тепла/топлива."""

    IMPLEMENTATION_FILES = BuiltinTrainingDomain.IMPLEMENTATION_FILES | {'physical_labels': '../metrics/spacecraft/labels.py'}

    def input_bindings(self, intent):
        """Показать заданные состояния без интегрирования, преобразования единиц и defaults."""
        config = intent.scenario.config
        rows = config_bindings(config, ('resources', 'resource_limits', 'resource_demands'), 'resources')
        body = config['soap_payload']['spacecraft']
        rows += [binding('initial_state', ['spacecraft', key], ['scenario', 'config', 'soap_payload', 'spacecraft', key])
                 for key in ('state_vector', 'quaternion', 'angular_velocity') if key in body]
        wheels = config['soap_payload'].get('control_systems', {}).get('reaction_wheels', {}).get('parameters', [])
        rows += [binding('initial_state', ['reaction_wheels', str(index), 'initial_speed'],
                         ['scenario', 'config', 'soap_payload', 'control_systems', 'reaction_wheels', 'parameters', index, 'initial_speed'])
                 for index, wheel in enumerate(wheels) if 'initial_speed' in wheel]
        resources = config.get('resources', {})
        for group, field in (('battery', 'initial_charge_ah'), ('storage', 'initial_used_bytes'), ('thermal', 'initial_temperature_k')):
            if resources.get(group) is not None and field in resources[group]:
                rows.append(binding('initial_state', [group, field], ['scenario', 'config', 'resources', group, field]))
        for field in ('initial_propellant_kg', 'cryocooler_available'):
            if field in resources:
                rows.append(binding('initial_state', [field], ['scenario', 'config', 'resources', field]))
        return rows

    def native_calls(self, counted_twin):
        """Для spacecraft/svlbi вызов данного twin включает native SOAP."""
        return counted_twin.calls

    def initial_features(self, scenario):
        """Известные decoder features ресурсной модели КА."""
        from mission_planner.plugins.training.graph_transformer.environment.spacecraft.features import (
            state_features,
        )
        return state_features(scenario.config)

    def measured_features(self, scenario, row):
        """Преобразование уже сохранённой телеметрии SOAP, без вызова симулятора."""
        from mission_planner.plugins.training.graph_transformer.environment.spacecraft.features import (
            telemetry_features,
        )
        return telemetry_features(scenario.config, row)

    def provenance_inputs(self):
        """Закрепить также реально загруженный C++ resource core; не запускать модель."""
        from pathlib import Path

        from mission_planner.plugins.twin.spacecraft import _resource_core
        from mission_planner.storage.local_project_store import file_digest
        return {'resource_core_sha256': file_digest(Path(_resource_core.__file__))}

    def prepare_rollout(self, planner, twin, intent, validations, label):
        """Только КА/SVLBI: preflight шаблона на конкретной версии twin данного batch."""
        from mission_planner.errors import PlannerError
        from mission_planner.ports.simulator import SimulatorRequest
        from mission_planner.storage.local_project_store import digest
        payload = intent.scenario.config['soap_payload']
        template_hash = digest(payload)
        key = digest({'template': template_hash, 'twin': label['provenance']['runtime_engines']['twin']['passport']})
        validation = validations.get(key, lambda: twin.adapter.run(
            SimulatorRequest(simulator='soap', operation='validate', payload=payload, options={'native': True}),
            cancelled=getattr(twin, 'cancelled', None)).to_dict())
        label['provenance'].update(soap_template_hash=template_hash, soap_payload_hash=None, validation=validation)
        if not validation['ok']:
            raise PlannerError('SOAP_TEMPLATE_INVALID', 'Native validation template завершилась неудачей')
        label['full_native_calls'] = 1

    def retain_rollout_outputs(self, planner, execution, label, *, retain_raw):
        """Только SOAP: фактический input и паспорт всегда в CAS, raw по политике."""
        from pathlib import Path

        from mission_planner.app.provenance import content_hash
        from mission_planner.errors import PlannerError
        from mission_planner.domain.simulation import native_result_view
        result = native_result_view(execution.provenance.get('soap_result'))
        outputs = {}
        for kind, value in result.get('artifacts', {}).items():
            path = Path(value)
            if not path.is_file():
                continue
            outputs[kind] = {'sha256': content_hash(path), 'size_bytes': path.stat().st_size}
            if retain_raw or kind in ('input', 'provenance', 'result', 'action_outcomes', 'output_info'):
                reference = planner.artifact_store.put_artifact_file(planner.project.name, path, role='soap-' + kind,
                    media_type='application/json' if kind in ('input', 'provenance', 'result', 'action_outcomes') else 'text/plain').to_dict()
                if any(reference[key] != outputs[kind][key] for key in ('sha256', 'size_bytes')):
                    raise PlannerError('PROVENANCE_INPUT_CHANGED', 'Native файл изменился при сохранении')
                outputs[kind]['reference'] = reference
        label['provenance']['output_artifacts'] = outputs
        label['provenance']['soap_payload_hash'] = outputs.get('input', {}).get('sha256')
        label['provenance']['soap'] = {'run_id': result.get('run_id'), 'release': result.get('release'), 'commit': result.get('commit')}
        label['provenance']['soap_execution'] = None
        metadata = result.get('artifacts', {}).get('provenance')
        if metadata and Path(metadata).is_file():
            from mission_planner.plugins.training.core.storage import read_json
            saved = read_json(planner, outputs['provenance']['reference'])
            label['provenance']['soap_execution'] = saved
            if saved['inputs_unchanged'] is not True or saved['before']['input_sha256'] != label['provenance']['soap_payload_hash']:
                raise PlannerError('PROVENANCE_INPUT_CHANGED', 'Вход или версия SOAP не совпадают с фактическим native вызовом')
        from mission_planner.plugins.training.core.storage import read_json
        from mission_planner.plugins.training.graph_transformer.metrics.spacecraft.labels import (
            rollout_summary,
        )
        outcomes = outputs.get('action_outcomes', {}).get('reference')
        label['physical_summary'] = rollout_summary(execution, result,
            read_json(planner, outcomes) if outcomes is not None else None, outputs)

    def assessment_native_calls(self, assessment):
        """В оценке КА/SVLBI полные twin calls исполняются SOAP."""
        return assessment['twin_calls']

    def retain_rollout_failure(self, planner, twin, label):
        """SOAP завершился, но последующий разбор L3 упал: сохранить native след."""
        from types import SimpleNamespace
        result = getattr(twin, 'last_native_result', None)
        if result is not None:
            label['provenance']['execution'] = {'soap_result': result.to_envelope(simulator='soap').to_dict()}
            self.retain_rollout_outputs(planner, SimpleNamespace(provenance=label['provenance']['execution']),
                                        label, retain_raw=True)
