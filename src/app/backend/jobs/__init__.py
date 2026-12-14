"""The existing durable APS queue and worker lifecycle."""

import os

CONTAINER_EXECUTORS = ('podman', 'docker')
SCRIPT_EXECUTORS = (*CONTAINER_EXECUTORS, 'sandbox')
WORKER_EXECUTORS = ('connected', 'offline-process', *CONTAINER_EXECUTORS)


def executor_matches(required, executor):
    """Docker is opt-in. Existing unpinned jobs keep their previous workers."""
    if required == 'sandbox':
        return (executor in {'process', 'connected', 'offline-process'}
                and os.environ.get('APS_SCRIPT_EXECUTOR') == 'sandbox')
    return executor == required if required is not None else executor != 'docker'
