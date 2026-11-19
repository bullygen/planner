"""Предметные представления и примеры подключаются без изменений общей оболочки."""

from types import SimpleNamespace as NS

import pytest
from fastapi.testclient import TestClient

from aps_app.adapters.web.api import create_app
from aps_app.adapters.web.plots import render_plot
from aps_app.adapters.web.telemetry import telemetry_series, telemetry_summary
from planner.runtime.extensions import ApplicationPlugin, ExampleTemplate, TelemetryView
from planner.runtime.registry import EngineRegistry
from planner.domain import DataProduct, ScienceEvaluation
from planner.errors import PlannerError


def example(*, seed=42, gain=1.):
    return DataProduct(name='laboratory-input', format_id='laboratory-1.0', data={'seed': seed, 'gain': gain})


EXAMPLE = ApplicationPlugin(name='laboratory', examples={
    'laboratory-example': ExampleTemplate(title='Лабораторный прибор', factory=example,
        instruction='Проверьте коэффициент измерений.', default=True)}, scenario_labels={'laboratory': 'Лаборатория'})


def test_unknown_instrument_owns_units_clock_and_channels():
    def provider(scenario):
        if scenario.scenario != 'laboratory':
            return None
        return TelemetryView(describe=lambda name, scenario: {'unit': 'V', 'time_field': 'sample_at_s'},
            group=lambda row, component: ((row['sensor'], component), {'label': row['sensor'], 'component': component}),
            excluded_fields=('time_s', 'sample_at_s'), preferred_fields=('voltage',))

    plugin = ApplicationPlugin(name='laboratory', telemetry_providers=(provider,))
    item = NS(state_trace=[{'time_s': 0., 'sample_at_s': 2., 'sensor': 'a', 'voltage': 3.},
                           {'time_s': 0., 'sample_at_s': 4., 'sensor': 'b', 'voltage': 5.}],
              violations=[], scenario=NS(scenario='laboratory', epoch_utc='2026-01-01T00:00:00Z'))
    report = telemetry_summary(item, plugins=(plugin,))
    assert len(report['fields']) == 1 and report['fields'][0]['unit'] == 'V'
    description, groups = telemetry_series(item, plugins=(plugin,))
    assert description['field'] == 'voltage'
    assert groups == [{'label': 'a', 'points': [(2., 3.)]}, {'label': 'b', 'points': [(4., 5.)]}]
    assert render_plot(item, 'resources', plugins=(plugin,)).startswith(b'\x89PNG')
    raw = telemetry_summary(item, plugins=())
    assert all(field['unit'] is None and not field['zero_limit'] for field in raw['fields'])


def test_duplicate_telemetry_owner_is_rejected():
    provider = lambda scene: TelemetryView(describe=lambda field, scene: {}, group=lambda row, index: ((), {}))
    item = NS(state_trace=[], violations=[], scenario=NS(scenario='laboratory'))
    with pytest.raises(PlannerError, match='PLUGIN_VIEW_DUPLICATE'):
        telemetry_summary(item, plugins=(ApplicationPlugin(name='one', telemetry_providers=(provider,)),
                                         ApplicationPlugin(name='two', telemetry_providers=(provider,))))


def test_saved_visibility_images_use_their_provider_not_a_core_unit_guess():
    result = ScienceEvaluation(name='saved', fidelity='visibility_and_image',
        inference={'reconstructed_image': [[1., 0.], [0., 1.]], 'dirty_beam': [[1., .1], [.1, 1.]], 'uv_lambda': [[1., 2.]]})
    for kind in ('image', 'beam', 'uv'):
        assert render_plot(result, kind).startswith(b'\x89PNG')
    with pytest.raises(PlannerError, match='PLOT_KIND_INVALID'):
        render_plot(result, 'image', plugins=())
    result.fidelity = 'laboratory-matrix'
    with pytest.raises(PlannerError, match='PLOT_KIND_INVALID'):
        render_plot(result, 'image')


def test_custom_example_appears_in_authenticated_api_and_uses_its_factory(tmp_path):
    app = create_app(tmp_path, plugins=(EXAMPLE,), allow_insecure_lan=True, allowed_hosts=['testserver'])
    app.state.auth.create_user('operator', 'test-password-with-length', 'admin', bootstrap=True)
    with TestClient(app) as client:
        login = client.post('/api/session/login', json={'username': 'operator', 'password': 'test-password-with-length'})
        client.headers['x-csrf-token'] = login.json()['csrf_token']
        catalogue = client.get('/api/catalogue').json()
        assert set(catalogue['examples']) == {'laboratory-example'}
        assert catalogue['default_example'] == 'laboratory-example'
        assert catalogue['scenario_labels'] == {'laboratory': 'Лаборатория'}
        assert client.post('/api/projects', json={'id': 'laboratory'}).status_code == 200
        fingerprint = client.get('/api/projects/laboratory').json()['fingerprint']
        response = client.post('/api/projects/laboratory/demo', json={
            'fingerprint': fingerprint, 'seed': 7, 'options': {'gain': 2.}})
        assert response.status_code == 200, response.text
        assert response.json()['result']['data'] == {'seed': 7, 'gain': 2.}
    with pytest.raises(PlannerError, match='SCENARIO_UNAVAILABLE'):
        EngineRegistry(plugins=()).make_example()


def test_web_extension_serves_only_declared_installed_assets_after_login(tmp_path):
    from planner.runtime.extensions import WebExtension, validate_plugins
    script = tmp_path / 'instrument.js'
    script.write_text('export function install(host) {return {plots: {voltage: "Напряжение"}};}')
    page = tmp_path / 'panel.html'
    page.write_text('<p>Проверьте напряжение.</p>')
    view = WebExtension(name='laboratory', assets={'instrument.js': script, 'panel.html': page},
                        module='instrument.js', fragments={'science-details': 'panel.html'})
    plugin = ApplicationPlugin(name='laboratory', web_extensions=(view,))
    app = create_app(tmp_path / 'server', plugins=(plugin,), allow_insecure_lan=True, allowed_hosts=['testserver'])
    app.state.auth.create_user('operator', 'test-password-with-length', 'admin', bootstrap=True)
    with TestClient(app) as client:
        url = '/api/extensions/laboratory/instrument.js'
        assert client.get(url).status_code == 401
        client.post('/api/session/login', json={'username': 'operator', 'password': 'test-password-with-length'})
        metadata = client.get('/api/catalogue').json()['web_extensions']
        assert metadata == [{'name': 'laboratory', 'module': url,
                             'fragments': {'science-details': '/api/extensions/laboratory/panel.html'}}]
        assert client.get(url).text == script.read_text()
        assert client.get('/api/extensions/laboratory/panel.html').text == page.read_text()
        assert client.get('/api/extensions/laboratory/unlisted.js').json()['code'] == 'ARTIFACT_FORBIDDEN'
        assert client.get('/api/extensions/other/instrument.js').json()['code'] == 'ARTIFACT_FORBIDDEN'
    with pytest.raises(PlannerError, match='PLUGIN_WEB_INVALID'):
        validate_plugins((plugin, ApplicationPlugin(name='duplicate', web_extensions=(view,))))


def test_read_only_task_arguments_cannot_override_dispatch(tmp_path):
    from planner.ports.tasks import ScenarioTask
    class Read(ScenarioTask):
        TASK = 'read_laboratory'
        READ_ONLY = True
        RESULT_TYPES = (dict,)
        from planner.ports.operation import object_schema
        PARAMETERS_SCHEMA = object_schema({'value': {'type': 'string'}})
        def run_missionproject(self, obj, attributes):
            return {'name': obj.name, 'value': attributes.get('value')}
    Read.run_projectmetadata = Read.run_missionproject
    app = create_app(tmp_path, plugins=(ApplicationPlugin(name='lab', tasks=(Read,)),),
        allow_insecure_lan=True, allowed_hosts=['testserver'])
    app.state.auth.create_user('operator', 'test-password-with-length', 'admin', bootstrap=True)
    with TestClient(app) as client:
        response = client.post('/api/session/login', json={'username': 'operator', 'password': 'test-password-with-length'})
        client.headers['x-csrf-token'] = response.json()['csrf_token']
        client.post('/api/projects', json={'id': 'laboratory'})
        # metadata — уже сохранённый общий объект, не научный сценарий.
        Read.run_projectmetadata = Read.run_missionproject
        url = '/api/projects/laboratory/objects/metadata/tasks/read_laboratory'
        assert client.get(url + '?value=17').json()['value'] == '17'
        for key in ('task', 'obj', 'operation', 'method', 'raise_on_error'):
            result = client.get(url, params={key: 'override'})
            assert result.json()['code'] == 'TASK_ARGUMENT_INVALID'


def test_shell_and_plugin_fragments_have_complete_unique_dom_targets():
    """Перенос панелей сохраняет настройки сервера и все обработчики клиента."""
    from html.parser import HTMLParser
    from pathlib import Path
    import re
    root = Path(__file__).parents[3] / 'src/app/backend/aps_app'
    ids = []
    class Structure(HTMLParser):
        def __init__(self, text):
            super().__init__()
            self.stack = []
            self.feed(text)
            assert not self.stack
        def handle_starttag(self, tag, attrs):
            identifier = dict(attrs).get('id')
            if identifier:
                ids.append(identifier)
            if tag not in {'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link', 'meta', 'param', 'source', 'track', 'wbr'}:
                self.stack.append(tag)
        def handle_endtag(self, tag):
            assert self.stack.pop() == tag
    from aps_app.views import extensions
    assets = {path for extension in extensions() for path in extension.assets.values()}
    for path in [root / 'ui/index.html', *sorted(path for path in assets if path.suffix == '.html')]:
        Structure(path.read_text())
    assert len(ids) == len(set(ids))
    assert {'resource-policy-form', 'new-user-form', 'user-list', 'audit', 'plot-kind'} <= set(ids)
    for path in [root / 'ui/app.js', *sorted(path for path in assets if path.suffix == '.js')]:
        targets = set(re.findall(r"\$\('([^']+)'\)", path.read_text()))
        assert targets <= set(ids), (path, targets - set(ids))


def test_catalogue_plot_accepts_its_saved_frame_and_rejects_other_instruments():
    from planner.runtime.extensions import plot_view
    scene = NS(scenario="spacecraft", config={"sources": [{"frame": "ICRF", "ra_rad": 0., "dec_rad": 0.}]})
    intent = NS(scenario=scene)
    assert plot_view(intent, "sky").subject(intent, "sky") is scene
    assert render_plot(intent, "sky").startswith(b"\x89PNG")
    scene.scenario = "laboratory"
    with pytest.raises(PlannerError, match="PLOT_KIND_INVALID"):
        render_plot(intent, "sky")
