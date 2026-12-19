"""Refresh the nine distributable input snapshots using the canonical tutorial preparation functions.

Run in the scientific environment with a completed S06 tutorial at --data-root.
S07 uses only the training trajectories and held-out cases prepared for S07.
No mission, solver or training is submitted by this script.
"""
import argparse
import gzip
import runpy
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from scripts.checks.build import app_source
from scripts.app.build_reference import project_digest, project_paths
from planner.domain.jobs import artifact_references
from planner.storage.local_project_store import ProjectStore, json_bytes


def main():
    from aps_app.projects.inputs.scenarios import SCENARIOS, VARIANTS
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data-root', required=True, type=Path)
    parser.add_argument('--transfer-packet', type=Path,
                        help='Use the selected S07 training and validation corpus from a saved project JSON')
    parser.add_argument('--output', type=Path, default=ROOT / 'src/app/backend/projects/scenario_inputs')
    parser.add_argument('--only', nargs='+', choices=SCENARIOS, help='Refresh only the specified collections')
    args = parser.parse_args()
    saved = ProjectStore(args.data_root).open('s06-graph-transformer')
    refs = saved.get_item('earth-rotation-session').scenario.to_dict()['config']['science']['delay_model']['file_refs']
    args.output.mkdir(parents=True, exist_ok=True)
    for key, (_, filename) in SCENARIOS.items():
        if args.only and key not in args.only:
            continue
        path = ROOT / 'tutorials/scenarios' / filename
        prepare = runpy.run_path(str(path))['make_project']
        if key == 'S07':
            if args.transfer_packet:
                project = prepare(packet=args.transfer_packet, file_refs=refs)
            else:
                project = prepare(source_root=args.data_root, file_refs=refs)
        elif key in {'S01', 'S03', 'S06', 'S09'}:
            project = prepare(file_refs=refs)
        else:
            project = prepare()
        data = project.to_dict()
        required = {ref.sha256 for ref in artifact_references(data)}
        selected = {name: ref for name, ref in refs.items() if ref['sha256'] in required}
        if required != {ref['sha256'] for ref in selected.values()}:
            raise ValueError(f'{key}: вход ссылается на объект вне поставки')
        sources = {item.name: item.read_bytes() for item in project_paths(path.parent)}
        bundle = {'project': data, 'source_sha256': project_digest(sources), 'files': selected}
        for variant, (_, parameters) in VARIANTS.items():
            if variant.partition('-')[0] != key:
                continue
            inputs = prepare(**parameters, **({'file_refs': refs} if selected else {})).to_dict()
            if {ref.sha256 for ref in artifact_references(inputs)} != required:
                raise ValueError(f'{variant}: набор научных файлов не совпадает с основным опытом')
            bundle.setdefault('variants', {})[variant] = inputs
        target = args.output / (key + '.json.gz')
        target.write_bytes(gzip.compress(json_bytes(bundle), mtime=0))
        print(key, len(data['items']), target.stat().st_size, flush=True)


if __name__ == '__main__':
    with app_source() as source:
        sys.path.insert(0, source)
        main()
