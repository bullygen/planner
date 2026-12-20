"""КРСДБ §21: 18 заданных samples/3×3 beam, с полным native ARIADNA; без SOAP и длительных миссий."""

from tests.fixtures.svlbi_cases import geometry_execution


def test_public_msb_roundtrip_and_plots_need_no_snapshot_specific_operation(tmp_path):
    import runpy
    from planner import MissionPlanner
    from planner.storage.local_project_store import ProjectStore
    from planner.runtime.plots import render_plot
    from planner.plugins.science.views.visibility import provide_visibility_plot
    store = ProjectStore(tmp_path / 'data')
    planner = MissionPlanner(store.create('geometry'), artifact_store=store, run_directory=tmp_path/'run')
    source = geometry_execution()
    before = source.to_dict()
    example = runpy.run_path('tutorials/workflows/08_svlbi_geometry.py')['geometry_from_execution']
    dataset, result = example(planner, source, geometry=source.schedule.snapshot.config['science']['geometry'])
    assert source.to_dict() == before
    assert result.fidelity == dataset.fidelity == 'geometry_only'
    assert provide_visibility_plot(result, 'image') is None
    assert render_plot(result, 'uv').startswith(b'\x89PNG')
    assert render_plot(result, 'beam').startswith(b'\x89PNG')
    store.save(planner.project.name, planner.project)
    restored = store.open(planner.project.name).get_item(result.name)
    assert restored.to_dict() == result.to_dict()
