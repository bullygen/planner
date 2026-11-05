"""Explicit relocation of an installed bundle; scientific I/O stays in place."""

from contextlib import ExitStack
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile

from soap_adapter.paths import separate_roots


def relocate_installation(*, old_root, runtime, data_root):
    """Move only known installed-code entries, with reversible moves and hash checks.

    No input/history files are rewritten. The caller explicitly requests this
    operation; imports and ordinary simulations never migrate installations.
    """
    old_root = Path(old_root).resolve()
    runtime, data_root = separate_roots(runtime, data_root)
    if old_root == runtime:
        raise ValueError('Исходная и конечная установки совпадают')
    names = ('source', 'build', 'libs', 'previous', '.prepared-build', '.staging', 'status.json')
    with ExitStack() as locks:
        for root in sorted({old_root, runtime}):
            digest = hashlib.sha256(str(root).encode()).hexdigest()[:16]
            stream = locks.enter_context((Path(tempfile.gettempdir()) / f'spacecraft-soap-{digest}.lock').open('a+'))
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX)
        status = json.loads((old_root / 'status.json').read_text())
        expected = (status.get('active') or {}).get('binary_sha256')
        binary = old_root / 'build/soap'
        with binary.open('rb') as stream:
            actual = hashlib.file_digest(stream, 'sha256').hexdigest()
        if not expected or actual != expected:
            raise ValueError('Binary hash установленного SOAP не совпадает с receipt')
        for executable in Path('/proc').glob('[0-9]*/exe'):
            try:
                target = executable.resolve(strict=True)
            except (OSError, RuntimeError):
                continue
            if target == binary or target.is_relative_to(old_root / 'previous'):
                raise RuntimeError(f'SOAP ещё исполняется: PID {executable.parent.name}')
        entries = [name for name in names if (old_root / name).exists()]
        if any((runtime / name).exists() for name in entries):
            raise FileExistsError('Конечная установка уже содержит переносимые файлы')
        runtime.mkdir(parents=True, exist_ok=True)
        moved, links = [], []
        try:
            for name in entries:
                shutil.move(str(old_root / name), str(runtime / name))
                moved.append(name)
            for source in (runtime / 'source', runtime / 'previous/source'):
                for name in ('Files', 'libs'):
                    link = source / name
                    if link.is_symlink():
                        links.append((link, os.readlink(link)))
                        link.unlink()
                        link.symlink_to((data_root if name == 'Files' else runtime) / name, target_is_directory=True)
            with (runtime / 'build/soap').open('rb') as stream:
                if hashlib.file_digest(stream, 'sha256').hexdigest() != actual:
                    raise RuntimeError('Binary изменился при переносе')
            receipt = {'schema': 'soap-installation-layout-1.0', 'runtime_root': str(runtime),
                       'data_root': str(data_root), 'binary_sha256': actual, 'moved_entries': moved}
            temporary = runtime / 'layout.json.tmp'
            temporary.write_text(json.dumps(receipt, indent=2) + '\n')
            temporary.replace(runtime / 'layout.json')
        except BaseException:
            for link, target in reversed(links):
                if link.is_symlink():
                    link.unlink()
                link.symlink_to(target, target_is_directory=True)
            for name in reversed(moved):
                shutil.move(str(runtime / name), str(old_root / name))
            raise
        return receipt
