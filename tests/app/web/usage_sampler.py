"""Record this fixture cgroup only; preserve evidence even if the group is killed."""

import json
import os
import sys
import time
from pathlib import Path

line = next(line for line in Path('/proc/self/cgroup').read_text().splitlines() if line.startswith('0::/'))
root = Path('/sys/fs/cgroup') / line[3:].lstrip('/')
if 'aps-local-check-' not in str(root):
    raise SystemExit('Fixture sampler requires local_check')
with Path(sys.argv[1]).open('w') as stream:
    while True:
        rows = []
        for raw in (root / 'cgroup.procs').read_text().split():
            try:
                directory = Path('/proc') / raw
                fields = (directory / 'stat').read_text().rsplit(')', 1)[1].split()
                rows.append({'pid': int(raw), 'ppid': int(fields[1]), 'name': (directory / 'comm').read_text().strip(),
                    'executable': Path(os.readlink(directory / 'exe')).name,
                    'rss': int((directory / 'statm').read_text().split()[1]) * os.sysconf('SC_PAGE_SIZE')})
            except (FileNotFoundError, ProcessLookupError):
                pass
        stream.write(json.dumps({'time': time.time(), 'current': int((root / 'memory.current').read_text()),
            'peak': int((root / 'memory.peak').read_text()), 'processes': rows}) + '\n')
        stream.flush()
        time.sleep(.2)
