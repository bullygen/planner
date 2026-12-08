"""Воспроизводимое повторение сохранённого MSB journal в отдельной копии проекта."""

import json
from contextlib import nullcontext

from msb_arch import RequestJournal

from planner import MissionPlanner
from planner.runtime.provenance import software_manifest
from planner.domain import ArtifactRef, MissionProject
from planner.domain.jobs import artifact_references
from planner.errors import PlannerError
from planner.storage.local_project_store import atomic_json, digest, file_digest, safe_path


def _trace_difference(saved, actual, original, replayed, initial_names):
    """Check every nested dispatch, including the wiring of regenerated immutable outputs."""
    if len(saved) != len(actual):
        return {'reason': '0301_DISPATCH_COUNT', 'expected': len(saved), 'actual': len(actual)}
    names, used = {}, {}
    for index, (old, new) in enumerate(zip(saved, actual)):
        mismatch = {'index': index, 'operation': old['operation'], 'reason': '0300_DISPATCH_CHANGED'}
        if any(old.get(k) != new.get(k) for k in ('operation', 'attributes', 'status', 'method', 'error')):
            return mismatch
        left, right = old.get('path'), new.get('path')
        if left == right and old.get('object') == new.get('object'):
            if left and len(left) == 2 and left[1] in initial_names and old.get('before') != new.get('before'):
                return mismatch
            if left and len(left) == 2:
                name = left[1]
                if names.setdefault(name, name) != name or used.setdefault(name, name) != name:
                    return mismatch
            continue
        if not left or not right or len(left) != 2 or len(right) != 2 or left[0] != right[0]:
            return mismatch
        a, b = left[1], right[1]
        if (a in initial_names or b in initial_names or old.get('object') != a or new.get('object') != b
                or a not in original or b not in replayed or original[a]['type'] != replayed[b]['type']
                or names.setdefault(a, b) != b or used.setdefault(b, a) != a):
            return mismatch
    return None


def _output_snapshot(directory, receipt, manifest, fixed):
    path = directory/'output-project.json'
    if not path.is_file() and receipt is not None:
        generation = manifest.get('provenance', {}).get('fencing_token')
        if (type(generation) is int and generation > 0 and receipt.get('fencing_token') == generation
                and receipt.get('job_id') == directory.name and receipt.get('request_sha256') == fixed):
            path = safe_path(directory, f'attempts/{generation}/work/run/output-project.json')
    if path.is_file():
        if receipt is not None and file_digest(path) != receipt.get('project_sha256'):
            raise PlannerError('JOB_OUTPUT_INVALID', 'Сохранённый выход replay изменён')
        return json.loads(path.read_bytes())
    return None


def replay_run(store, source_id, run_id, target_id, *, allow_version_change=False):
    """Проверить journal hash/версии, восстановить вход и передать replay библиотеке MSB."""
    root = store.project_path(source_id)
    directory = safe_path(root / "runs", run_id)
    manifest = json.loads((directory / "manifest.json").read_text())
    from planner.runtime.compute_budget import RuntimeBudget, resolve_limits
    from planner.ports.runtime_budget import budget_scope
    journal_file = directory / "journal.json"
    if not journal_file.exists():
        refs = [ArtifactRef.from_dict(raw) for raw in manifest.get('artifacts', []) if raw.get('role') == 'msb-journal']
        if len(refs) != 1 or refs[0].sha256 != manifest["journal_sha256"]:
            raise PlannerError("JOURNAL_CORRUPTED", "Для запуска не найден закреплённый MSB-журнал")
        journal_file = store.artifact_path(source_id, refs[0])
    if file_digest(journal_file) != manifest["journal_sha256"]:
        raise PlannerError("JOURNAL_CORRUPTED", "Журнал изменён относительно паспорта расчёта")
    entries = json.loads(journal_file.read_text())
    saved_limits = manifest.get('pipeline', {}).get('compute_budget')
    if saved_limits is None and entries:
        raise PlannerError('REPLAY_BUDGET_MISSING', 'В исходном manifest отсутствует вычислительный бюджет')
    limits = resolve_limits(saved_limits, snapshot=True) if saved_limits is not None else None
    input_path = directory / 'input-project.json'
    model_inputs = request = None
    fixed = manifest.get('provenance', {}).get('job_request', {}).get('request_sha256')
    if fixed is not None and (directory/'request.json').is_file():
        request = json.loads((directory/'request.json').read_bytes())
        if digest(request) != fixed:
            raise PlannerError('JOB_INPUT_CHANGED', 'Запрос replay отличается от RunManifest')
        if request.get('format_id') == 'job-request-1.0':
            if file_digest(input_path) != request['input_project']['sha256']:
                raise PlannerError('JOB_INPUT_CHANGED', 'Снимок replay отличается от входа задания')
            model_inputs = request.get('provenance', {}).get('model_inputs')
    project = MissionProject.from_dict(json.loads(input_path.read_bytes()))
    receipt_file = directory/'offline-output.json'
    receipt = json.loads(receipt_file.read_bytes()) if receipt_file.is_file() else None
    portable = (request is not None and request.get('format_id') == 'job-request-1.0' and receipt is not None
                and receipt.get('state') == 'COMPLETE' and receipt.get('request_sha256') == fixed
                and receipt.get('project_id') == source_id and receipt.get('job_id') == run_id
                and receipt.get('fencing_token') == manifest.get('provenance', {}).get('fencing_token'))
    initial_names = {o.name for o in project.get_items()}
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

        def lock(self, _project_id):
            return store.lock(target_id)

        def put_artifact(self, _project_id, data, **options):
            return store.put_artifact(target_id, data, **options)

        def put_artifact_file(self, _project_id, path, **options):
            return store.put_artifact_file(target_id, path, **options)

        def read_artifact(self, _project_id, reference):
            return store.read_artifact(target_id, reference)

        def artifact_path(self, _project_id, reference):
            return store.artifact_path(target_id, reference)

    with MissionPlanner(project, artifact_store=ReplayArtifacts(), run_directory=run_directory,
                        model_inputs=model_inputs, journal_path=run_directory / "journal.json") as planner:
        def require_replayable(operation, attributes):
            if planner.operation_catalogue.resolve(operation, attributes).side_effect_class == 'external':
                raise PlannerError('REPLAY_EXTERNAL_EFFECT', 'Внешнее воздействие требует отдельного решения оператора',
                                   operation=operation)

        def check_effect(request, call_next):
            require_replayable(request['operation'], request.get('attributes') or {})
            return call_next(request)

        for entry in entries:
            if entry.get('status') is not False:  # MSB skips failed requests in plain journals.
                require_replayable(entry['operation'], entry.get('attributes') or {})
        planner.add_interceptor(check_effect)
        changed = manifest["versions"] != software_manifest(planner=planner)
        if changed and not allow_version_change:
            raise PlannerError("VERSION_MISMATCH", "Версии отличаются; явно разрешите новый опыт с новой реализацией")
        original = _output_snapshot(directory, receipt, manifest, fixed)
        # До проверки версий target не создаётся. Clone переносит content-addressed inputs.
        store.clone(source_id, target_id, initial_project=project,
                    references=artifact_references(request) if portable else None)
        if model_inputs and model_inputs.get('soap'):
            atomic_json(store.project_path(target_id)/'models/soap/inputs.json', model_inputs['soap'])
        if model_inputs and model_inputs.get('soap'):
            atomic_json(safe_path(store.project_path(target_id), 'models/soap/inputs.json'), model_inputs['soap'])
        run_directory.mkdir()
        failures = []
        # A sealed job has one outer MSB request. Replaying its nested calls as
        # independent commands repeats the physical work and can address native
        # results by the old run's IDs. Let MSB dispatch the outer call once,
        # then compare the entire observed trace. Plain journals retain their
        # original ordered-entry behaviour.
        outer = (request is not None and original is not None and bool(entries) and entries[-1].get('status') is True
                 and entries[-1]['operation'] == request.get('operation')
                 and entries[-1].get('path') == ([source_id, request['object_name']] if request.get('object_name') else [source_id])
                 and entries[-1].get('attributes') == {k: v for k, v in request['attributes'].items() if k != 'compute_budget'})
        scope = budget_scope(RuntimeBudget(run_directory, limits)) if limits is not None else nullcontext()
        with scope as budget:
            if budget is not None:
                planner.control = budget.check
                from planner.ports.run_control import RunControl
                planner.registry.bind_run_control(RunControl(check=budget.check, cancelled=lambda: False, progress=lambda value: None))
            for index, entry in enumerate(entries[-1:] if outer else entries):
                budget.check()
                journal = RequestJournal.from_entries([entry], fingerprints=True)
                run = planner.replay(journal)
                if run.failed:
                    failures.append({"index": index, "operation": entry["operation"], "steps": run.failed})
                    break
        if outer and not failures:
            observed = json.loads((run_directory/'journal.json').read_bytes())
            difference = _trace_difference(entries, observed, original['items'], project.to_dict()['items'], initial_names)
            if difference:
                failures.append(difference)
        project.name = target_id
        store.save(target_id, project)
        actual = project.to_dict()
        if original is not None:
            original["name"] = target_id
        result = {"project_id": target_id, "failed_steps": failures, "versions_changed": changed,
                  "same_output": original == actual if original is not None else None,
                  "verified_nested_dispatches": len(entries) if outer and not failures else None,
                  "source_run": run_id, "source_journal_sha256": manifest["journal_sha256"]}
        atomic_json(run_directory / "replay-report.json", result)
        return result
