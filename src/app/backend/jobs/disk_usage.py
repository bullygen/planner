"""Bounded logical disk monitoring; never advertised as a filesystem hard quota."""

import os
import stat

from planner.errors import PlannerError


def measure(roots, *, limit, max_entries=100000):
    total = count = 0
    def visit(descriptor, depth):
        nonlocal total, count
        if depth > 64:
            raise PlannerError('JOB_DISK_LIMIT', 'Слишком глубокое дерево рабочего каталога')
        with os.scandir(descriptor) as entries:
            for entry in entries:
                count += 1
                if count > max_entries:
                    raise PlannerError('JOB_DISK_LIMIT', 'Превышен предел числа файлов задания')
                try:
                    mode = os.stat(entry.name, dir_fd=descriptor, follow_symlinks=False)
                    if stat.S_ISREG(mode.st_mode):
                        total += mode.st_size
                        if total > limit:
                            return False
                    elif stat.S_ISDIR(mode.st_mode):
                        child = os.open(entry.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=descriptor)
                        try:
                            if not visit(child, depth + 1):
                                return False
                        finally:
                            os.close(child)
                except FileNotFoundError:
                    continue  # A running job may remove its own temporary files.
                except OSError as error:
                    raise PlannerError('JOB_DISK_UNCONFIRMED', 'Не удалось безопасно измерить рабочие файлы') from error
        return True
    for root in roots:
        descriptor = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            if not visit(descriptor, 0):
                break
        finally:
            os.close(descriptor)
    return {'logical_bytes': total, 'entries': count, 'over_limit': total > limit,
            'accounting': 'observed logical sizes; includes input/work files, counts hardlinks separately; no hard quota'}
