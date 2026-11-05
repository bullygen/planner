"""CLI entrypoint for installed scenario workflow declarations."""

from mission_planner.app.scenario_runner import main as run_cli


def main(scenario):
    run_cli(scenario)
