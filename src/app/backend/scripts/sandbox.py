"""Constrain the single-threaded Python child before importing any project code.

Landlock restricts file content and directory listing. A seccomp allowlist
excludes sockets, new processes, signals to peers and kernel control interfaces.
An unavailable restriction aborts startup. Never fall back to plain Python.
"""

import ctypes as c
import errno
import os
import resource
import signal
import sys
import sysconfig
import time
from pathlib import Path

# linux/landlock.h, ABI 3 includes TRUNCATE (also applies to O_RDONLY|O_TRUNC).
CREATE_RULESET, ADD_RULE, RESTRICT_SELF = 444, 445, 446
READ_FILE, READ_DIR = 1 << 2, 1 << 3
WRITE_FILE, REMOVE_DIR, REMOVE_FILE = 1 << 1, 1 << 4, 1 << 5
MAKE_DIR, MAKE_REG, TRUNCATE = 1 << 7, 1 << 8, 1 << 14
SCRATCH = READ_FILE | READ_DIR | WRITE_FILE | REMOVE_DIR | REMOVE_FILE | MAKE_DIR | MAKE_REG | TRUNCATE


class PathBeneath(c.Structure):
    _pack_ = 1
    _fields_ = [('allowed_access', c.c_uint64), ('parent_fd', c.c_int32)]


def checked(result):
    if result < 0:
        code = c.get_errno()
        raise OSError(code, os.strerror(code))
    return result


def files(libc, context, value):
    if os.uname().machine not in ('x86_64', 'aarch64') or checked(libc.syscall(CREATE_RULESET, 0, 0, 1)) < 3:
        raise RuntimeError('2607_SCRIPT_LANDLOCK_UNAVAILABLE: Требуется Linux x86_64 или aarch64 с Landlock ABI 3')
    handled = c.c_uint64((1 << 15) - 1)
    rules = checked(libc.syscall(CREATE_RULESET, c.byref(handled), c.sizeof(handled), 0))

    def allow(path, access):
        fd = os.open(path, os.O_PATH | os.O_CLOEXEC)
        try:
            checked(libc.syscall(ADD_RULE, rules, 1, c.byref(PathBeneath(access, fd)), 0))
        finally:
            os.close(fd)

    try:
        # Only the installed interpreter and its packages, never a checkout or HOME.
        libraries = {Path(sysconfig.get_path('stdlib')), Path(value['code_directory']),
                     Path('/usr/lib') / sysconfig.get_config_var('MULTIARCH')}
        libraries.update(Path(path) for path in sys.path if Path(path).name in ('site-packages', 'dist-packages'))
        for path in libraries:
            allow(path, READ_FILE | READ_DIR)
        for directory in ('/usr/share/fonts', '/etc/fonts', '/usr/share/zoneinfo'):
            if Path(directory).is_dir():
                allow(directory, READ_FILE | READ_DIR)
        for path in (context, *value['inputs'].values()):
            allow(path, READ_FILE)
        for result in value['results'].values():
            for path in result['payloads'].values():
                allow(path, READ_FILE)
        allow(context.parent / 'outputs', SCRATCH)
        allow(context.parent / 'tmp', SCRATCH)
        checked(libc.syscall(RESTRICT_SELF, rules, 0))
    finally:
        os.close(rules)


def syscalls(lib):
    # libseccomp resolves the native syscall table and validates the ABI.
    lib.seccomp_init.restype = c.c_void_p
    denied, allowed = 0x00050000 | errno.EPERM, 0x7fff0000
    policy = c.c_void_p(lib.seccomp_init(denied))
    if not policy:
        raise RuntimeError('2609_SCRIPT_SECCOMP_UNAVAILABLE: seccomp_init')
    try:
        for name in b"""
            read write readv writev pread64 pwrite64 lseek close fstat stat lstat newfstatat statx
            open openat getdents64 readlink readlinkat access faccessat faccessat2 getcwd chdir fchdir
            mkdir mkdirat unlink unlinkat rmdir rename renameat renameat2 ftruncate fsync fdatasync
            dup dup2 dup3 brk mmap munmap mprotect mremap madvise msync
            rt_sigaction rt_sigprocmask rt_sigreturn sigaltstack exit exit_group
            clock_gettime clock_getres gettimeofday time nanosleep clock_nanosleep getrusage times
            getpid getppid gettid getuid geteuid getgid getegid uname getrandom
            futex sched_yield sched_getaffinity poll ppoll select pselect6
        """.split():
            number = lib.seccomp_syscall_resolve_name(name)
            if number >= 0 and lib.seccomp_rule_add(policy, allowed, number, 0):
                raise RuntimeError('2609_SCRIPT_SECCOMP_UNAVAILABLE: seccomp_rule_add: ' + name.decode())
        if lib.seccomp_load(policy):
            raise RuntimeError('2609_SCRIPT_SECCOMP_UNAVAILABLE: seccomp_load')
    finally:
        lib.seccomp_release(policy)


def wait_for_single_thread():
    # FontManager cancels its timer without joining it. On one CPU the timer
    # may still be exiting. Never install per-thread restrictions while it lives.
    deadline = time.monotonic() + 0.5
    while len(os.listdir('/proc/self/task')) != 1:
        if time.monotonic() >= deadline:
            raise RuntimeError('2610_SCRIPT_THREADS_ACTIVE: Для изоляции нужен один поток')
        time.sleep(0.005)


def confine(context, value, parent, disk_bytes):
    # Matplotlib starts a timer thread to build its font index. Complete this
    # in the private cache before locking the child down to one thread.
    import matplotlib.font_manager  # noqa: F401

    libc = c.CDLL(None, use_errno=True)
    lib = c.CDLL('libseccomp.so.2')
    wait_for_single_thread()
    os.closerange(3, max(map(int, os.listdir('/proc/self/fd'))) + 1)
    checked(libc.prctl(38, 1, 0, 0, 0))  # PR_SET_NO_NEW_PRIVS
    # Clear effective, permitted and inheritable capabilities even in rootful containers.
    checked(libc.capset((c.c_uint32 * 2)(0x20080522, 0), (c.c_uint32 * 6)()))
    checked(libc.prctl(1, signal.SIGKILL, 0, 0, 0))  # PR_SET_PDEATHSIG
    if os.getppid() != parent:
        raise RuntimeError('2608_SCRIPT_PARENT_STOPPED: Исполнитель остановлен')
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_FSIZE, (disk_bytes, disk_bytes))
    files(libc, context, value)
    syscalls(lib)
