"""Rebuild only the three optional component collections for the palette.

The nine projects are read directly from the Python files in the reference book.
This utility is optional and runs only on the maintainer's trusted source checkout.
"""

import argparse
import gzip
import json
from pathlib import Path
import runpy

ROOT = Path(__file__).resolve().parents[2]
from planner.domain.jobs import artifact_references
from planner.world_source import world_inputs_from_source


def main():

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=ROOT / 'src/app/backend/projects/component_variants')
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    for path in sorted((ROOT / 'tutorials/scenarios').glob('*/variants.py')):
        module = runpy.run_path(str(path))
        for key, (title, options) in module.get('COMPONENTS', {}).items():
            name = path.parent.name + '-' + key
            inputs = world_inputs_from_source((path.parent / 'world.py').read_text(encoding='utf-8'))
            refs = inputs.get('input_files', {})
            data = module['make_variant'](**options, **({'file_refs': refs} if refs else {})).to_dict()
            data['name'] = title
            if {ref.sha256 for ref in artifact_references(data)} != {ref['sha256'] for ref in refs.values()}:
                raise ValueError(f'2450_BUILD_EXAMPLE_INPUTS: {name}: проверьте набор научных файлов коллекции')
            raw = json.dumps(data, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(',', ':')).encode()
            target = args.output / (name + '.json.gz')
            target.write_bytes(gzip.compress(raw, mtime=0))
            print(name, len(data['items']), target.stat().st_size, flush=True)


if __name__ == '__main__':
    main()
