"""Enumerate unchanged upstream sources without treating checkout path brackets as glob syntax."""

from pathlib import Path
import sys

root, destination = map(Path, sys.argv[1:])
groups = {
    'ARIADNA_MODEL': sorted((root / 'src').glob('*.cpp')),
    'SOFA_MODEL': [path for path in sorted((root / 'external/sofa/20190722/c/src').glob('*.c'))
                   if path.name != 't_sofa_c.c'],
}
lines = []
for name, sources in groups.items():
    if not sources:
        raise RuntimeError(f'Missing upstream sources: {name}')
    lines.append(f'set({name}')
    for path in sources:
        if ']===]' in str(path):
            raise ValueError('Unsupported CMake path delimiter')
        lines.append(f'  [===[{path.as_posix()}]===]')
    lines.append(')')
destination.write_text('\n'.join(lines) + '\n')
