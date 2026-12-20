"""Read the observing recipe as an independent browser-test oracle; never create a project."""
import ast
import gzip
import json
from pathlib import Path
import sys


def single_function(text, expected):
    tree = ast.parse(text)
    definitions = [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda))]
    names = [getattr(n, 'name', 'lambda') for n in definitions]
    assert names == [expected] and isinstance(definitions[0], ast.FunctionDef), (expected, names)
    return definitions[0]


def operations(files):
    fn = single_function(files['main.py'], 'run_experiment')
    single_function(files['world.py'], 'make_world')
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
    final = fn.body[-1]
    assert isinstance(final, ast.Return)
    output = final.value
    return dict(ports=ports, steps=steps, outputs=[item.id for item in output.elts] if isinstance(output, ast.Tuple) else output.id)


def recipe(collection):
    case = collection.split('-', 1)[0]
    directory = Path('tutorials/scenarios') / case
    program = operations({name: (directory / name).read_text() for name in ('main.py', 'world.py')})
    bundle = json.loads(gzip.decompress(Path('tests/app/fixtures/benchmarks', case + '.json.gz').read_bytes()))
    project = bundle['project'] if case == collection else bundle['variants'][collection]
    items = project['items']
    worlds = {key: item['data'] for key, item in items.items() if item.get('format_id') == 'experiment-system-1.0'}
    models = {key: item for key, item in items.items() if key not in worlds}
    return dict(program, worlds=worlds, models=models, inputs=list(models))


if __name__ == '__main__':
    data = operations(json.load(sys.stdin)) if sys.argv[1] == '-' else recipe(sys.argv[1])
    print(json.dumps(data, ensure_ascii=False))
