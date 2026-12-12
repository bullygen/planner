"""Pin the installed executor separately from the independent numerical library."""

from importlib import metadata
import tomllib

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

from aps_app import PACKAGE_ROOT
from planner.runtime.provenance import content_hash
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
    pending = [Requirement(value) for value in initial]
    seen, versions = set(), {}
    while pending:
        requirement = pending.pop()
        name, extras = canonicalize_name(requirement.name), frozenset(requirement.extras)
        if (name, extras) in seen:
            continue
        seen.add((name, extras))
        try:
            versions[name] = metadata.version(name)
            children = metadata.requires(name) or []
        except metadata.PackageNotFoundError:
            versions[name] = None
            continue
        for raw in children:
            child = Requirement(raw)
            if child.marker is None or any(child.marker.evaluate({'extra': extra}) for extra in ('', *extras)):
                pending.append(child)
    return dict(sorted(versions.items()))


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
