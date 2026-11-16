"""Воспроизводимое повторение сохранённого MSB journal в отдельной копии проекта."""

import json
from contextlib import nullcontext

from msb_arch import RequestJournal

from mission_planner.app.manipulator import MissionPlanner
from mission_planner.app.provenance import software_manifest
from mission_planner.domain import MissionProject
from mission_planner.errors import PlannerError
from mission_planner.storage.local_project_store import atomic_json, file_digest, safe_path


def replay_run(store, source_id, run_id, target_id, *, allow_version_change=False):
    """Проверить journal hash/версии, восстановить вход и передать replay библиотеке MSB."""
    root = store.project_path(source_id)
    directory = safe_path(root / "runs", run_id)
    manifest = json.loads((directory / "manifest.json").read_text())
    from mission_planner.app.compute_budget import RuntimeBudget, resolve_limits
    from mission_planner.ports.runtime_budget import budget_scope
    journal_file = directory / "journal.json"
    if file_digest(journal_file) != manifest["journal_sha256"]:
        raise PlannerError("JOURNAL_CORRUPTED", "Журнал изменён относительно паспорта расчёта")
    entries = json.loads(journal_file.read_text())
    saved_limits = manifest.get('pipeline', {}).get('compute_budget')
    if saved_limits is None and entries:
        raise PlannerError('REPLAY_BUDGET_MISSING', 'В исходном manifest отсутствует вычислительный бюджет')
    limits = resolve_limits(saved_limits, data_root=store.root,
                            kind=manifest.get('provenance', {}).get('execution_kind', 'worker'), snapshot=True) if saved_limits is not None else None
    project = MissionProject.from_dict(json.loads((directory / "input-project.json").read_text()))
    # Recorded MSB paths имеют имя исходного корня. Меняем его только после replay.
    run_directory = store.project_path(target_id) / "runs" / "replay"
    class ReplayArtifacts:
        """Recorded paths сохраняют source name, а blob I/O направляется только в копию."""

        root = store.root

        @property
        def quota_bytes(self):
            return store.quota_bytes

        def project_path(self, _project_id):
            return store.project_path(target_id)

        def put_artifact(self, _project_id, data, **options):
            return store.put_artifact(target_id, data, **options)

        def put_artifact_file(self, _project_id, path, **options):
            return store.put_artifact_file(target_id, path, **options)

        def read_artifact(self, _project_id, reference):
            return store.read_artifact(target_id, reference)

    planner = MissionPlanner(project, artifact_store=ReplayArtifacts(), run_directory=run_directory,
                             journal_path=run_directory / "journal.json")
    changed = manifest["versions"] != software_manifest(planner=planner)
    if changed and not allow_version_change:
        raise PlannerError("VERSION_MISMATCH", "Версии отличаются; явно разрешите новый опыт с новой реализацией")
    # До проверки версий target не создаётся. Clone переносит content-addressed inputs.
    store.clone(source_id, target_id, initial_project=project)
    run_directory.mkdir()
    failures = []
    # MSB 3.1.2 разрешает все object paths до начала одного replay DAG. В нашем
    # журнале следующие inputs создаются предыдущими операциями, поэтому public
    # replay вызывается последовательно для каждой записи уже существующего графа.
    # Это также сохраняет исходный порядок завершения nested MSB requests.
    # L4 preflight records the declared memory budget in its immutable dataset.
    # Losing that context changes result identities even with identical numbers,
    # and subsequent journal references no longer resolve.
    scope = budget_scope(RuntimeBudget(run_directory, limits)) if limits is not None else nullcontext()
    with scope as budget:
        if budget is not None:
            planner.control = budget.check
            from mission_planner.ports.run_control import RunControl
            planner.registry.bind_run_control(RunControl(check=budget.check, cancelled=lambda: False, progress=lambda value: None))
        for index, entry in enumerate(entries):
            budget.check()
            journal = RequestJournal.from_entries([entry], fingerprints=True)
            run = planner.replay(journal)
            if run.failed:
                failures.append({"index": index, "operation": entry["operation"], "steps": run.failed})
                break
    project.name = target_id
    store.save(target_id, project)
    expected = directory / "output-project.json"
    original = json.loads(expected.read_text()) if expected.is_file() else None
    actual = project.to_dict()
    if original is not None:
        original["name"] = target_id
    result = {"project_id": target_id, "failed_steps": failures, "versions_changed": changed,
              "same_output": original == actual if original is not None else None,
              "source_run": run_id, "source_journal_sha256": manifest["journal_sha256"]}
    atomic_json(run_directory / "replay-report.json", result)
    return result
