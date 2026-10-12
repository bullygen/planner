"""Композиция CLI встроенных экспериментов и явного каталога SOAP."""

import os
from pathlib import Path

from mission_planner.app.scenario_runner import main as run_cli
from mission_planner.scenarios import demo


def main(scenario):
    """Физические опции объявляет поставка моделей; общая очередь их не интерпретирует."""
    from mission_planner.scenarios.training import smoke_training_configuration

    def configure(parser):
        parser.add_argument("--soap-root", type=Path, help="Явный каталог установленного/сертифицированного SOAP")

    def environment(args):
        if args.soap_root:
            os.environ["MISSION_PLANNER_SOAP_ROOT"] = str(args.soap_root.resolve())

    run_cli(scenario, demo=demo, configure_parser=configure if scenario in ("spacecraft", "svlbi", "training") else None,
            prepare_environment=environment if scenario in ("spacecraft", "svlbi", "training") else None,
            default_training=smoke_training_configuration if scenario == "training" else None)
