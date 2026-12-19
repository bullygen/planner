"""Read the observing recipe as an independent browser-test oracle; never create a project."""
import ast
import gzip
import json
from pathlib import Path
import sys


def operations(text):
    tree = ast.parse(text)
    fn = next(node for node in tree.body if getattr(node, 'name', None) == 'run_experiment')
    ports, steps = {}, []
    for statement in fn.body:
        if not isinstance(statement, ast.Assign):
            continue
        dest = statement.targets[0].id
        obj = statement.value
        assert isinstance(obj, ast.Call) and isinstance(obj.func, ast.Attribute), dest
        if obj.func.value.id == 'project' and obj.func.attr == 'get_item':
            ports[dest] = ast.literal_eval(obj.args[0])
            continue
        assert obj.func.value.id == 'planner' and len(obj.args) == 1, dest
        params, links = {}, {}
        for arg in obj.keywords:
            if isinstance(arg.value, ast.Name):
                links[arg.arg] = arg.value.id
            else:
                params[arg.arg] = ast.literal_eval(arg.value)
        steps.append({'id': dest, 'op': obj.func.attr, 'task': params.pop('task', None),
                      'obj': obj.args[0].id, 'params': params, 'links': links})
    assert steps, 'В run_experiment нет вызовов planner'
    l1 = next((ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign)
               and getattr(node.targets[0], 'id', None) == 'L1_SEARCH'), None)
    algorithm = next((ast.get_source_segment(text, node) for node in tree.body if isinstance(node, ast.FunctionDef)
                      and node.name == 'next_population'), None)
    assert bool(l1) == bool(algorithm)
    return dict(ports=ports, steps=steps, l1=l1, algorithm=algorithm)


def recipe(collection):
    case = collection.split('-', 1)[0]
    program = operations((Path('tutorials/scenarios') / case / 'main.py').read_text())
    bundle = json.loads(gzip.decompress(Path('tests/app/fixtures/benchmarks', case + '.json.gz').read_bytes()))
    project = bundle['project'] if case == collection else bundle['variants'][collection]
    items = project['items']
    worlds = {key: item['data'] for key, item in items.items() if item.get('format_id') == 'experiment-system-1.0'}
    models = {key: item for key, item in items.items() if key not in worlds}
    return dict(program, worlds=worlds, models=models, inputs=list(models))


if __name__ == '__main__':
    data = operations(sys.stdin.read()) if sys.argv[1] == '-' else recipe(sys.argv[1])
    print(json.dumps(data, ensure_ascii=False))
