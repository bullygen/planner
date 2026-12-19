"""Archived single-file programs exercise the migration path for an existing user's revision."""

from pathlib import Path


def use_legacy_s02(monkeypatch):
    from aps_app.projects.code import physical_sources
    from aps_app.projects.code.embedded import declaration
    from aps_app.projects.code.project_source import parse
    from aps_app.projects.inputs import scenarios

    source = Path(__file__).with_name('S02.py').read_text()
    title, snapshot, _ = scenarios.load('S02')
    program = parse(declaration(source)[3], {'main.py': source}).document()
    monkeypatch.setattr(scenarios, 'load', lambda _: (title, snapshot, program))
    monkeypatch.setattr(physical_sources, 'canonical_program', lambda source, *args, **kwargs: source)
