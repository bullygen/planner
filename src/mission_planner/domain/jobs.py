"""Portable worker requests: MSB metadata and immutable inputs, no live engine state."""
# MSB clones declared defaults for each entity; these are serialized instance fields.
# ruff: noqa: RUF012

import re
from typing import Literal

from msb_arch import invariant

from mission_planner.domain.models import ArtifactRef, Entity
from mission_planner.domain.simulation import _finite_json


def artifact_references(value):
    """Collect explicit references without loading their numerical contents."""
    found = {}
    def visit(item):
        if isinstance(item, dict):
            if item.get('type') == 'ArtifactRef':
                reference = ArtifactRef.from_dict(item)
                found[reference.relative_path, reference.sha256, reference.size_bytes] = reference
            else:
                for child in item.values():
                    visit(child)
        elif isinstance(item, list):
            for child in item:
                visit(child)
    visit(value)
    return [found[key] for key in sorted(found)]


class JobEnvelope(Entity):
    """One normalized operation with content identities fixed before queue admission."""

    format_id: Literal['job-request-1.0'] = 'job-request-1.0'
    """Версия сохраняемого формата worker-запроса."""
    job_id: str
    """ID одной подачи задания; повтор исполнения сохраняет этот ID."""
    project_id: str
    """Проект, которому принадлежат входы и результаты."""
    operation: str
    """Зарегистрированная MSB-операция, а не путь импорта Python."""
    object_name: str = ''
    """Адрес исходного объекта; пустая строка выбирает корень проекта."""
    attributes: dict = {}
    """Нормализованные переносимые параметры, включая ресурсный бюджет."""
    owner: str
    """Автор подачи задания; не входит в содержательную идентичность расчёта."""
    execution_kind: Literal['worker', 'trainer']
    """Очередь, выбранная контрактом установленного провайдера."""
    execution_requirements: dict = {}
    """Явные требования к процессу, проверяемые до его запуска."""
    operation_contract: dict
    """ID, версия и SHA-256 дескриптора публичной операции."""
    project_fingerprint: str
    """MSB fingerprint исходной версии проекта."""
    input_project: ArtifactRef
    """Проверяемая CAS-копия исходной версии; без живых объектов процесса."""
    input_artifacts: list[ArtifactRef] = []
    """Файлы исходного проекта, проверяемые повторно перед исполнением."""
    engine_digest: str
    """SHA-256 состава кода, зависимостей и фабрик на момент подачи."""
    idempotency_key: str
    """Hash версии контракта, входов, движков и параметров; не номер попытки."""
    retry_policy: Literal['recompute', 'manual'] = 'recompute'
    """Внешнее воздействие нельзя повторять без выяснения его фактического исхода."""
    required_fields = ('job_id', 'project_id', 'operation', 'owner', 'execution_kind',
                       'operation_contract', 'project_fingerprint', 'input_project',
                       'engine_digest', 'idempotency_key')

    def content_key(self):
        """Stable across process restarts and independent of job ID or submission time."""
        from mission_planner.storage.local_project_store import digest
        return digest({'contract': self.operation_contract,
            'input_digest': digest({'project': self.project_fingerprint,
                'snapshot': self.input_project.sha256,
                'artifacts': [(ref.relative_path, ref.sha256, ref.size_bytes) for ref in self.input_artifacts]}),
            'engine_digest': self.engine_digest,
            'options_digest': digest({'operation': self.operation, 'object': self.object_name,
                'attributes': self.attributes, 'requirements': self.execution_requirements,
                'execution_kind': self.execution_kind, 'retry_policy': self.retry_policy})})

    @invariant('Нужны идентичности контракта, входов и кода, а также конечные JSON-параметры')
    def _contract(self):
        contract_keys = {'id', 'schema_id', 'contract_version', 'provider_id', 'provider_version', 'descriptor_sha256'}
        return (all(isinstance(value, str) and value.strip() for value in
                    (self.job_id, self.project_id, self.operation, self.owner, self.project_fingerprint))
                and isinstance(self.operation_contract, dict) and set(self.operation_contract) == contract_keys
                and all(isinstance(value, str) and value for value in self.operation_contract.values())
                and all(isinstance(value, str) and re.fullmatch('[a-f0-9]{64}', value) for value in
                        (self.engine_digest, self.idempotency_key, self.operation_contract['descriptor_sha256']))
                and _finite_json([self.attributes, self.execution_requirements])
                and self.content_key() == self.idempotency_key)

    @classmethod
    def create(cls, **values):
        """Compute identity before constructing the invariant-checked MSB entity."""
        from types import SimpleNamespace
        values = {'object_name': '', 'attributes': {}, 'execution_requirements': {},
                  'input_artifacts': [], 'retry_policy': 'recompute', **values}
        values['idempotency_key'] = cls.content_key(SimpleNamespace(**values))
        return cls(**values)
