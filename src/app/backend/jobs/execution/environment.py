"""Pin the installed executor separately from the independent numerical library."""

from importlib import metadata
import tomllib

from packaging.requirements import Requirement

from aps_app import PACKAGE_ROOT
from planner.runtime.provenance import content_hash, requirement_versions
from planner.domain.content import digest


def application_dependencies():
    """Read installed dependency metadata; source development uses its owned pyproject."""
    try:
        initial = metadata.requires('aps-app') or []
    except metadata.PackageNotFoundError:
        manifest = PACKAGE_ROOT.parent / 'pyproject.toml'
        if not manifest.is_file():
            return {'aps-app': None}
        project = tomllib.loads(manifest.read_text())['project']
        if project['name'] != 'aps-app':
            raise RuntimeError('Unexpected application packaging manifest')
        initial = project['dependencies']
    return requirement_versions(map(Requirement, initial))


def executor_manifest():
    try:
        version = metadata.version('aps-app')
    except metadata.PackageNotFoundError:
        version = None
    return {'schema': 'aps-executor-1.0', 'version': version, 'packages': application_dependencies(),
            'source_sha256': digest({str(path.relative_to(PACKAGE_ROOT)): content_hash(path)
                                    for path in sorted(PACKAGE_ROOT.rglob('*.py'))})}


def environment_digest(versions, executor=None):
    """Legacy envelopes pin only the old unified package; never rewrite their identity."""
    return digest(versions if executor is None else {'planner': versions, 'executor': executor})
