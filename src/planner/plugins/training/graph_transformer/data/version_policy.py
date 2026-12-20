"""Training §47: закрепление паспортов установленного adapter и исполнителей.

record сохраняет фактическое происхождение. pinned запрещает вызов компонента,
паспорт которого отсутствует в настройке или отличается от ожидаемого SHA-256.
Политика не скачивает зависимости и не меняет общий lock сборки.
"""

import re
from copy import deepcopy

from planner.errors import PlannerError
from planner.plugins.training.graph_transformer.metrics.rollout_provenance import passport
from planner.storage.local_project_store import digest

KINDS = ('scheduler', 'twin', 'observation', 'science')


def validate_policy(value):
    """Точный JSON-контракт без игнорируемых полей и автоматических обновлений."""
    if value is None:
        return {'mode': 'record'}
    if isinstance(value, dict) and value == {'mode': 'record'}:
        return dict(value)
    def hashes(mapping):
        return (isinstance(mapping, dict) and all(isinstance(key, str) and key and isinstance(sha, str)
                and re.fullmatch('[0-9a-f]{64}', sha) for key, sha in mapping.items()))
    if (not isinstance(value, dict) or value.get('mode') != 'pinned'
            or set(value) - {'mode', 'adapters', 'engines', 'software_sha256'}
            or not hashes(value.get('adapters')) or not value['adapters']
            or not isinstance(value.get('engines'), dict) or not value['engines']
            or any(kind not in KINDS or not hashes(pins) or not pins for kind, pins in value['engines'].items())
            or 'software_sha256' in value and not hashes({'software': value['software_sha256']})):
        raise PlannerError('TRAINING_VERSION_POLICY_INVALID', 'Нужен mode=record либо pinned с SHA-256 adapters/engines')
    return deepcopy(value)


class VersionGate:
    """Проверки до вычисления и чтения checkpoint; несовпадение — ошибка стадии."""

    def __init__(self, policy, versions=None):
        self.policy = validate_policy(policy)
        expected = self.policy.get('software_sha256')
        if expected is not None:
            self._check('software', expected, digest(versions))

    def _check(self, component, expected, actual):
        if expected != actual:
            # Этот общий provenance error проходит через nested assessment и
            # не превращается в отрицательный физический/статистический label.
            raise PlannerError('PROVENANCE_INPUT_CHANGED', 'Компонент не соответствует закреплённой политике версий',
                               reason='training_version_policy', component=component, expected=expected, actual=actual)

    def domain(self, planner, scenario_id):
        """Выбрать установленный адаптер и проверить именно этот экземпляр."""
        from planner.plugins.training.graph_transformer.environment.registry import training_domain
        component = training_domain(scenario_id, plugins=planner.registry.application_plugins())
        self.adapter(scenario_id, component)
        return component

    def adapter(self, scenario_id, component):
        """Паспорт adapter выбирается явным ID сценария установленного плагина."""
        if self.policy['mode'] == 'pinned':
            self._check('adapter:' + scenario_id, self.policy['adapters'].get(scenario_id), digest(passport(component)))

    def engine(self, component):
        """Фактический экземпляр, а не только запись каталога или номер release."""
        if self.policy['mode'] == 'pinned':
            spec = component.spec
            expected = self.policy['engines'].get(spec.kind, {}).get(spec.plugin_id)
            self._check(spec.kind + ':' + spec.plugin_id, expected, digest(passport(component)))

    def label(self, value, scenario_id):
        """Закреплённый L4 не принимает сохранённый L3 другого происхождения."""
        if self.policy['mode'] != 'pinned':
            return
        metadata = value.get('provenance', {})
        self._check('adapter:' + scenario_id, self.policy['adapters'].get(scenario_id),
                    digest(metadata.get('training_adapter')))
        for kind, call in metadata.get('runtime_engines', {}).items():
            saved = call.get('passport', {})
            spec = saved.get('spec', {})
            identity = spec.get('plugin_id', '')
            # scenario_inputs принадлежат отдельной задаче, не версии компонента.
            version = {key: item for key, item in saved.items() if key != 'scenario_inputs'}
            expected = self.policy['engines'].get(kind, {}).get(identity)
            self._check(kind + ':' + identity, expected, digest(version))
        expected = self.policy.get('software_sha256')
        if expected is not None:
            self._check('saved_software', expected, digest(metadata.get('versions')))
            if 'science_versions' in metadata:
                self._check('saved_science_software', expected, digest(metadata['science_versions']))


def capture_policy(planner, intents, *, pin_software=False, teacher_physical_checks=None):
    """Подготовить редактируемые pins из выбранных intent без запуска моделей.

    Это явный запрос оператора, не автоматическое принятие нового исполнителя
    при несовпадении. Сценарные входы остаются отдельными hashes каждой задачи.
    """
    from planner.runtime.provenance import software_manifest
    from planner.plugins.training.graph_transformer.environment.registry import training_domain
    from planner.plugins.training.graph_transformer.environment.teachers import prepare_teacher
    if type(pin_software) is not bool or teacher_physical_checks is not None and type(teacher_physical_checks) is not bool:
        raise PlannerError('TRAINING_VERSION_POLICY_INVALID', 'Нужны boolean настройки захвата паспортов')
    result = {'mode': 'pinned', 'adapters': {}, 'engines': {}}
    def add(engine):
        pins = result['engines'].setdefault(engine.spec.kind, {})
        identity, sha = engine.spec.plugin_id, digest(passport(engine))
        if identity in pins and pins[identity] != sha:
            raise PlannerError('TRAINING_VERSION_POLICY_INVALID', 'Один plugin_id имеет разные паспорта в выбранном составе', plugin_id=identity)
        pins[identity] = sha
    for intent in intents:
        scene = intent.scenario
        adapter = training_domain(scene.scenario, plugins=planner.registry.application_plugins())
        result['adapters'][scene.scenario] = digest(passport(adapter))
        for kind in KINDS:
            if getattr(scene.profile, kind):
                engine = planner.registry.resolve(kind, scene)
                add(engine)
        if teacher_physical_checks is not None:
            teacher, _ = prepare_teacher(planner, intent, seed=intent.seed, physical_checks=teacher_physical_checks)
            add(teacher.engine)
    if pin_software:
        result['software_sha256'] = digest(software_manifest(planner=planner))
    return validate_policy(result)
