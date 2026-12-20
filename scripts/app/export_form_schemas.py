"""Export form metadata from an installed planner for CSP-safe build-time Ajv."""

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from scripts.checks.installed import installed_files
from scripts.checks.build import app_source


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    version, files = installed_files('asc-mission-planner')
    import planner as core
    if Path(core.__file__).resolve() not in files or Path(core.__file__).resolve().is_relative_to(ROOT / 'src'):
        raise RuntimeError('2456_BUILD_PLANNER_WHEEL_REQUIRED: Form metadata requires an installed planner wheel')
    from aps_app.projects.catalogue.forms import form_schemas
    from planner.catalogue import catalogue_snapshot
    from aps_app.scripts.operation import application_plugin

    from planner import MissionPlanner
    from planner.domain import MissionProject
    from planner.runtime.extensions import installed_plugins
    plugins = list(installed_plugins())
    if not any(plugin.name == 'aps.scripts' for plugin in plugins):
        plugins.append(application_plugin())
    with MissionPlanner(MissionProject(name='build-form-metadata'), plugins=plugins) as planner:
        catalogue, public = catalogue_snapshot(planner)
        forms = form_schemas(public, catalogue)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps({'planner_version': version, 'forms': forms}, ensure_ascii=False) + '\n')
    print(json.dumps({'forms': len(forms), 'planner': core.__file__}))


if __name__ == '__main__':
    with app_source() as source:
        sys.path.insert(0, source)
        main()
