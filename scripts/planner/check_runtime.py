"""Verify the installed planner API and optional numerical providers, without app."""

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from scripts.checks.installed import installed_files


def check(*, models=False, expected_revision=None):
    if not sys.flags.isolated:
        raise RuntimeError('Use python -I with an installed planner wheel')
    version, files = installed_files('asc-mission-planner')
    import planner
    from planner import MissionPlanner
    from planner.domain import MissionProject
    from planner.runtime.source_version import source_version
    package = Path(planner.__file__).resolve().parent
    if Path(planner.__file__).resolve() not in files:
        raise RuntimeError('planner imported outside its installed wheel')
    for retired in ('scenarios', 'plugins/twin/spacecraft/navigator_profiles.py',
                    'plugins/science/spacecraft/spacecraft_mission.py',
                    'plugins/scheduler/spacecraft/spacecraft_sessions.py',
                    'plugins/twin/spacecraft/spacecraft_post_cryo.py'):
        if (package / retired).exists():
            raise RuntimeError('Retired built-in scenario artifact: ' + retired)
    if list((package / 'plugins/experiment').rglob('*-plan-result-*.schema.json')):
        raise RuntimeError('Experiment-specific result schema in planner')
    source = source_version()
    if package / 'data/build-source.json' not in files:
        raise RuntimeError('Missing library build provenance')
    if expected_revision is not None and source['git_commit'] != expected_revision:
        raise RuntimeError('planner revision differs from the requested library revision')
    providers = {}
    if models:
        from importlib.metadata import requires
        from packaging.requirements import Requirement

        import gds
        import gds._core
        import soap_adapter
        gds_version, gds_files = installed_files('asc-gds')
        soap_version, soap_files = installed_files('asc-soap-adapter')
        models_required = {dep.name: dep.specifier for dep in map(Requirement, requires('asc-mission-planner'))
                           if dep.marker is None or dep.marker.evaluate({'extra': 'models'})}
        for name, actual in (('asc-gds', gds_version), ('asc-soap-adapter', soap_version)):
            expected = models_required[name]
            if actual not in expected:
                raise RuntimeError(f'planner requires {name}{expected}, found {actual}')
        assert Path(gds._core.__file__).resolve() in gds_files
        assert Path(soap_adapter.__file__).resolve() in soap_files
        required = {'search_statistics': 1, 'schedule_validator': 1, 'placement_suitability': 1,
            'duration_context': 1, 'network_weights': 2, 'initial_assignment': 1,
            'empty_domain_error': 1, 'run_diagnostics': 1, 'comparison_policy': 1}
        assert gds.API_VERSION == 2 and all(gds.capabilities().get(key, 0) >= value for key, value in required.items())
        assert all(callable(getattr(gds.CompiledProblem, name, None))
                   for name in ('evaluate_summary', 'domain_columns', 'placement', 'cache_memory'))
        lock = json.loads((package / 'data/sources.lock.json').read_text())
        assert gds_version == lock['repositories']['gds']['package_version']
        from planner.plugins.builtin import application_plugin
        builtin = application_plugin()
        assert not builtin.examples and not builtin.operation_defaults
        providers = {'gds': gds_version, 'soap_adapter': soap_version}
    api = MissionPlanner(MissionProject(name='installed-library-check'))
    try:
        assert {'run_pipeline', 'inspect', 'configure'} <= api.get_catalogue()['operations'].keys()
    finally:
        api.close()
    assert not any(name == 'aps_app' or name.startswith('aps_app.') for name in sys.modules)
    return {'status': 'passed', 'package': str(package), 'version': version, 'source': source,
            'files_verified': len(files), 'providers': providers, 'application_loaded': False,
            'scientific_jobs_started': 0}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--models', action='store_true')
    parser.add_argument('--expected-revision')
    args = parser.parse_args()
    print(json.dumps(check(models=args.models, expected_revision=args.expected_revision), indent=2))
