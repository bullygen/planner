"""Training §34: связь зарегистрированной модели с выполненным MSB запросом."""

from mission_planner.domain import DatasetManifest, RunManifest
from mission_planner.errors import PlannerError
from mission_planner.plugins.training.core.storage import by_role, publish_json
from mission_planner.storage.local_project_store import file_digest, safe_path


def registration_evidence(planner, training_run, *, versions):
    """Найти сохранённый worker run либо завершённый train в текущей Python сессии.

    Отсутствие доказательства сохраняется явно: импортированный TrainingRun
    не получает вымышленный журнал. Модель остаётся экспериментальной.
    """
    fingerprint = training_run.fingerprint()
    runs = []
    for item in planner.project.get_items():
        if not isinstance(item, RunManifest) or item.state != 'COMPLETE':
            continue
        if {'name': training_run.name, 'fingerprint': fingerprint} not in item.provenance.get('outputs', []):
            continue
        if item.versions != versions:
            raise PlannerError('TRAINING_VERSION_MISMATCH', 'Версии исходного worker run и ModelContract различаются')
        journal = by_role(item, 'msb-journal')
        if journal.sha256 != item.journal_sha256:
            raise PlannerError('TRAINING_JOURNAL_MISMATCH', 'RunManifest ссылается на другой журнал')
        # Для проверки ссылки не нужен весь журнал в RAM или в JSON cache.
        path = safe_path(planner.artifact_store.project_path(planner.project.name), journal.relative_path)
        if path.stat().st_size != journal.size_bytes or file_digest(path) != journal.sha256:
            raise PlannerError('ARTIFACT_CORRUPTED', 'Журнал исходного training run повреждён')
        manifest = publish_json(planner, 'model-source-run', item.to_dict())
        runs.append({'run_id': item.name, 'manifest_ref': manifest.to_dict(), 'journal_ref': journal.to_dict()})
    if runs:
        return {'schema': 'model-training-evidence-1.0', 'status': 'recorded', 'source': 'worker',
                'training_result_fingerprint': fingerprint, 'runs': runs}

    journal = getattr(planner.journal, 'inner', planner.journal)
    entries = journal.entries
    inputs = {item.name: item.fingerprint() for item in planner.project.get_items()
              if isinstance(item, DatasetManifest) and item.manifest == training_run.dataset_manifest}
    def same_configuration(requested):
        """Сохранённые resolved defaults не теряют связь с исходным MSB запросом."""
        if requested == training_run.config:
            return True
        from mission_planner.plugins.training.graph_transformer.learning.optimization import (
            optimization_configuration,
        )
        try:
            heads = training_run.config.get('regression_heads', sorted(training_run.dataset_manifest['target_normalization']))
            return optimization_configuration(requested, heads) == training_run.config
        except (PlannerError, KeyError, TypeError, ValueError):
            return False
    matched = [index for index, entry in enumerate(entries) if entry.get('operation') == 'train'
               and entry.get('status') is True and entry.get('object') in inputs
               and entry.get('before') == inputs[entry['object']]
               and same_configuration(entry.get('attributes', {}).get('configuration'))]
    if matched:
        # Следующие register/inspect запросы не меняют доказательство обучения
        # и не создают новую запись при повторной регистрации тех же весов.
        # Runtime каждого вызова остаётся в исходном MSB journal. В identity
        # обучения входят запросы, fingerprints и исходы, без меняющихся при
        # replay замеров seconds. Исходные строки журнала не мутируются.
        requests = [{key: value for key, value in entry.items() if key != 'seconds'}
                    for entry in entries[:matched[-1] + 1]]
        reference = publish_json(planner, 'model-session-journal', requests)
        return {'schema': 'model-training-evidence-1.0', 'status': 'recorded', 'source': 'python_session',
                'training_result_fingerprint': fingerprint, 'request_indices': matched,
                'journal_ref': reference.to_dict(), 'journal_scope': 'session_through_training',
                'omitted_run_metadata': ['seconds']}
    return {'schema': 'model-training-evidence-1.0', 'status': 'unavailable',
            'training_result_fingerprint': fingerprint, 'reason': 'No matching completed MSB training request'}
