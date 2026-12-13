"""The existing durable APS queue and worker lifecycle."""

CONTAINER_EXECUTORS = ('podman', 'docker')
WORKER_EXECUTORS = ('connected', 'offline-process', *CONTAINER_EXECUTORS)


def executor_matches(required, executor):
    """Docker is opt-in. Existing unpinned jobs keep their previous workers."""
    return executor == required if required is not None else executor != 'docker'
