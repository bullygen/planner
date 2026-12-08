"""Exercise the core wheel in an isolated venv, outside the source import path."""

import argparse
import importlib.metadata
import importlib.util
import json
import os
import resource
import sys
import tempfile
import time
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    output = args.output.resolve()
    with tempfile.TemporaryDirectory(prefix='aps-installed-') as directory:
        os.chdir(directory)
        before = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        started = time.perf_counter()
        import planner
        elapsed = time.perf_counter() - started
        import_rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        assert Path(planner.__file__).resolve().is_relative_to(Path(sys.prefix).resolve())
        assert importlib.util.find_spec('aps_app') is None
        assert importlib.util.find_spec('mission_planner') is None
        for module in ('fastapi', 'uvicorn', 'torch', 'astropy', 'gds', 'soap_adapter'):
            assert importlib.util.find_spec(module) is None, module
        assert importlib.util.find_spec('httpx') is None
        from planner.client import RemotePlanner, WorkspaceHandle
        assert callable(WorkspaceHandle.submit_script) and callable(WorkspaceHandle.apply_workflow)
        assert 'httpx' not in sys.modules and 'aps_app' not in sys.modules
        try:
            RemotePlanner('https://example.invalid', project_id='example', token='not-a-live-token')
        except ImportError as error:
            assert '[remote]' in str(error)
        else:
            raise AssertionError('The optional HTTP dependency was not reported')
        from planner import MissionPlanner
        from planner.domain import DataProduct, EngineProfile, PipelineDefinition
        from planner.errors import PlannerError
        from planner.integration import Module
        from planner.storage.local_project_store import ProjectStore
        assert callable(Module)

        store = ProjectStore(Path(directory) / 'projects')
        project = store.create('installed')
        initial = project.to_dict()
        engine = MissionPlanner(project)
        assert engine.get_catalogue()['providers']['aps.builtin']['status'] == 'disabled'
        engine.configure(project, entity=DataProduct(name='input', format_id='user-measurement',
                                                     data={'flux_jy': 1.25}).to_dict())
        definition = PipelineDefinition(name='workflow', profile=EngineProfile(name='explicit'),
            steps={'read': {'operation': 'inspect', 'obj': '@input', 'get': 'data'}})
        result = engine.run_pipeline(definition, bindings={'input': 'input'})
        assert result.data['status'] == 'COMPLETE'
        assert result.data['steps']['read']['output']['value'] == {'flux_jy': 1.25}
        store.save(project.name, project)
        assert store.open(project.name).fingerprint() == project.fingerprint()
        from planner.storage.package_migration import migrate_project, resolve_type_alias
        assert resolve_type_alias('mission_planner.domain.data.DataProduct') is DataProduct
        migrated = migrate_project(store, project.name, 'copy', dry_run=False)
        assert not migrated['models_executed']
        assert store.open('copy').to_dict()['items'] == project.to_dict()['items']
        try:
            engine.registry.get('scheduler', 'gds')
        except PlannerError as error:
            assert error.code == '0376_ENGINE_UNAVAILABLE'
            assert 'models' in str(error.details)
        else:
            raise AssertionError('Missing provider was not rejected')
        # Replay a single configure request; the pipeline's result is checked above.
        from planner.domain import MissionProject
        restored = MissionProject.from_dict(initial)
        replay = MissionPlanner(restored)
        assert not replay.replay(engine.history()[:1]).failed
        assert restored.get_item('input').data == {'flux_jy': 1.25}
        replay.close()
        engine.close()
        measured = {'status': 'PASS', 'package': planner.__file__, 'python': sys.version,
                    'import_wall_s': elapsed,
                    'import_peak_rss_delta_bytes': (import_rss - before) * 1024,
                    'smoke_peak_rss_bytes': resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024,
                    'rss_method': 'ru_maxrss process high-water mark; distinct from cgroup memory.peak',
                    'distributions': {d.metadata['Name']: d.version for d in importlib.metadata.distributions()},
                    'assertions': ['installed_location', 'no_app_or_scientific_extras', 'default_facade',
                                   'catalogue_availability', 'configure', 'pipeline', 'storage', 'replay',
                                   'missing_provider_error', 'external_module_api', 'migration_copy', 'type_aliases',
                                   'remote_workspace_import_without_httpx'],
                    'physical_science': False}
    output.write_text(json.dumps(measured, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps(measured, ensure_ascii=False))


if __name__ == '__main__':
    main()
