"""Owned function regions are static and retain the surrounding user program."""

from copy import deepcopy
from pathlib import Path

import pytest
from aps_app.code.project_source import parse, patch

from planner.errors import PlannerError


def manifest():
    return {'format_id': 'aps-project-code-2.0', 'entrypoint': 'main.py:main', 'sections': {
        'world': {'symbol': 'main.py:build_world', 'projection': 'snapshot'},
        'goals': {'symbol': 'main.py:build_goals', 'projection': 'collection',
            'target': {'entity': 'user-program', 'path': '/data/observations', 'id_field': 'id'}},
        'project': {'symbol': 'main.py:build_project', 'projection': 'snapshot'},
        'program': {'symbol': 'main.py:run_experiment', 'projection': 'regions',
            'planner_parameter': 'planner', 'project_parameter': 'project',
            'inputs': {'system': {'entity': 'user-program'}}}}}


def tutorial():
    return Path('tutorials/antenna/19_instruments.py').read_text()


def test_real_tutorial_function_has_stable_ids_and_explicit_order_without_importing_it():
    text = tutorial()
    parsed = parse(manifest(), {'main.py': text}, graph_name='experiment')
    assert list(parsed.entity['steps']) == ['bind', 'compile', 'plan', 'execute']
    assert parsed.entity['steps']['bind']['operation'] == 'run_task'
    assert parsed.entity['steps']['bind']['obj'] == '@system'
    assert parsed.entity['steps']['compile']['obj'] == '@bind'
    assert parsed.entity['steps']['execute']['after'] == ['plan']
    assert parsed.bindings == {'system': 'user-program'}
    assert parsed.text == text and parsed.opaque_ranges
    assert parsed.document()['scope'] == 'selected_function_region'
    renamed = text.replace('bound = planner.', 'attached = planner.').replace('planner.run_task(bound,', 'planner.run_task(attached,')
    assert parse(manifest(), {'main.py': renamed}, graph_name='experiment').entity == parsed.entity


def test_free_code_and_multiple_files_are_never_executed(tmp_path):
    marker = tmp_path / 'not-created'
    text = tutorial() + f'\nopen({str(marker)!r}, "w").write("never")\n'
    value = manifest()
    value['sections']['analysis'] = {'symbol': 'analysis.py:analyze', 'projection': 'opaque'}
    extra = 'import package_that_is_not_installed\ndef analyze(data):\n    return arbitrary_processing(data)\n'
    parsed = parse(value, {'main.py': text, 'analysis.py': extra})
    assert parsed.files['analysis.py'] == extra
    assert not marker.exists()
    assert any(row['path'] == 'analysis.py' for row in parsed.opaque_ranges)


@pytest.mark.parametrize('replace', [
    lambda text: text.replace('bound = planner.run_task', 'bound = unknown.run_task'),
    lambda text: text.replace("task='bind_experiment_system'", '**user_keywords'),
    lambda text: text.replace('# aps:node compile', '# aps:node bind'),
    lambda text: text.replace("system = project.get_item('user-program')", 'system = make_unchecked_input()'),
    lambda text: text.replace('program = planner.run_task(bound,', 'program = planner.run_task(execution,'),
    lambda text: text.replace('# aps:end simulation', '# aps:end other'),
    lambda text: text.replace("system = project.get_item('user-program')", "system = project.get_item('user-program')\n    planner = another_planner"),
    lambda text: text.replace("system = project.get_item('user-program')", "system = project.get_item('user-program')\n    if option:\n        system = other"),
])
def test_unsupported_or_ambiguous_code_stays_out_of_the_graph(replace):
    with pytest.raises(PlannerError):
        parse(manifest(), {'main.py': replace(tutorial())})


def test_manifest_paths_and_required_symbols_cannot_be_inferred_or_escape():
    for symbol in ('../private.py:main', '.aps/key.py:main', '/etc/passwd:main', 'main.py:absent'):
        value = deepcopy(manifest()); value['entrypoint'] = symbol
        with pytest.raises(PlannerError): parse(value, {'main.py': tutorial()})


def test_parameter_edit_keeps_full_builders_free_analysis_comments_and_input_binding():
    text = tutorial().replace("task='compile_experiment_system'", "task='compile_experiment_system',\n        # User seed explanation\n        seed=17")
    parsed = parse(manifest(), {'main.py': text})
    assert patch(parsed.manifest, parsed.files, parsed.entity).text == text
    changed = deepcopy(parsed.entity)
    changed['name'] = 'revised'
    changed['steps']['compile']['attributes']['seed'] = 19
    result = patch(parsed.manifest, parsed.files, changed)
    assert 'seed=19' in result.text
    assert '# User seed explanation' in result.text
    assert result.text[:result.text.index('    # aps:region')] == text[:text.index('    # aps:region')]
    assert result.text[result.text.index('    # aps:end'):] == text[text.index('    # aps:end'):]
    assert result.bindings == parsed.bindings and result.entity == changed


def test_wrapped_calls_inline_comments_and_an_independent_script_survive_graph_edits():
    import json
    text = tutorial().replace("bound = planner.run_task(system, task='bind_experiment_system')", """bound = planner.run_task(
        task='bind_experiment_system',
        obj=system,  # the selected world
        seed=17,  # user's seed comment
    )""")
    declaration = manifest(); declaration['dependencies'] = ['own_analysis.py']
    independent = '# My independent program\nraise RuntimeError("must not execute on graph edit")\n'
    parsed = parse(declaration, {'main.py': text, 'own_analysis.py': independent})
    changed = json.loads(json.dumps(parsed.entity, sort_keys=True))
    changed['steps']['bind']['attributes']['seed'] = 19
    result = patch(declaration, parsed.files, changed)
    assert result.files['own_analysis.py'] == independent
    assert result.text == text.replace('seed=17,', 'seed=19,')
    assert parse(result.manifest, result.files).entity == changed


def test_control_edges_survive_sorted_json_and_new_steps_without_rewriting_other_functions():
    import json
    parsed = parse(manifest(), {'main.py': tutorial()})
    desired = json.loads(json.dumps(parsed.entity, sort_keys=True))
    desired['steps']['report'] = {'operation': 'inspect', 'obj': '@execute',
        'attributes': {'get': 'name'}, 'after': ['execute']}
    result = patch(parsed.manifest, parsed.files, desired)
    assert list(result.entity['steps']) == ['bind', 'compile', 'plan', 'execute', 'report']
    assert '# aps:node report' in result.text and 'def analyze_results' in result.text
    assert set(result.source_map) == set(desired['steps'])
    # The added result is not used in free code and can be removed again.
    back = patch(result.manifest, result.files, parsed.entity)
    assert back.entity == parsed.entity


def test_removal_referenced_by_free_code_and_parallel_control_flow_are_not_silently_changed():
    parsed = parse(manifest(), {'main.py': tutorial()})
    desired = deepcopy(parsed.entity); desired['steps'].pop('execute')
    with pytest.raises(PlannerError, match='SOURCE_OPAQUE_REFERENCE'):
        patch(parsed.manifest, parsed.files, desired)
    desired = deepcopy(parsed.entity); desired['steps']['execute']['after'] = []
    with pytest.raises(PlannerError, match='SOURCE_ORDER_UNSUPPORTED'):
        patch(parsed.manifest, parsed.files, desired)
