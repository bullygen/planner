"""Rebuild only the three optional component collections for the palette.

The nine projects are read directly from the Python files in the reference book.
This utility is optional and runs only on the maintainer's trusted source checkout.
"""

import argparse
import gzip
import json
from pathlib import Path
import runpy
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from scripts.checks.build import app_source
from planner.domain.jobs import artifact_references
from planner.world_source import world_inputs_from_source


def main():
    from aps_app.projects.inputs.scenarios import VARIANTS

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=ROOT / 'src/app/backend/projects/component_variants')
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    for name, (_, options) in VARIANTS.items():
        folder = ROOT / 'tutorials/scenarios' / name.partition('-')[0]
        build = runpy.run_path(str(folder / 'variants.py'))['make_variant']
        inputs = world_inputs_from_source((folder / 'world.py').read_text(encoding='utf-8'))
        refs = inputs.get('input_files', {})
        data = build(**options, **({'file_refs': refs} if refs else {})).to_dict()
        if {ref.sha256 for ref in artifact_references(data)} != {ref['sha256'] for ref in refs.values()}:
            raise ValueError(f'{name}: проверьте набор научных файлов коллекции')
        raw = json.dumps(data, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(',', ':')).encode()
        target = args.output / (name + '.json.gz')
        target.write_bytes(gzip.compress(raw, mtime=0))
        print(name, len(data['items']), target.stat().st_size, flush=True)


if __name__ == '__main__':
    with app_source() as source:
        sys.path.insert(0, source)
        main()
