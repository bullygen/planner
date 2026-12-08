"""Public failures have a stable lookup key. Old scientific snapshots keep their identity."""

import json
import re
from importlib.resources import files
from pathlib import Path

from planner.domain import Violation
from planner.errors import PlannerError


def test_numbered_error_survives_transport_and_legacy_violation_roundtrips():
    refused = PlannerError('INPUT_INVALID', 'Укажите длительность', unit='s')
    assert re.fullmatch(r'[0-9]{4}_INPUT_INVALID', refused.code)
    assert refused.to_dict() == {'code': refused.code, 'message': 'Укажите длительность', 'details': {'unit': 's'}}
    assert str(refused).startswith(refused.code)
    assert PlannerError(refused.code, refused.message).code == refused.code
    assert PlannerError('9999_INPUT_INVALID', refused.message).code == refused.code
    assert PlannerError('9876_FUTURE_PROVIDER_ERROR', refused.message).code == '9876_FUTURE_PROVIDER_ERROR'

    old = {'type': 'Violation', 'name': 'old', 'code': 'GDS_DOMAIN_EMPTY', 'message': 'Нет доступного времени'}
    restored = Violation.from_dict(old)
    assert restored.to_dict()['code'] == old['code']
    assert Violation.from_dict(restored.to_dict()).fingerprint() == restored.fingerprint()

    from astropy import units as u
    import pytest
    from planner import World

    with pytest.raises(PlannerError) as invalid_channels:
        World.draft("лаборатория").frequency_edges(first=1 * u.GHz, spacing=1 * u.MHz, count=0)
    assert re.fullmatch(r'[0-9]{4}_SPECTRUM_INPUT', invalid_channels.value.code)

    foreign = PlannerError('INSTRUMENT_VENDOR', 'Ошибка внешнего прибора')
    assert foreign.to_dict()['code'] == '0000_EXTERNAL_ERROR'
    assert foreign.details['source_code'] == 'INSTRUMENT_VENDOR'
    assert 'INSTRUMENT_VENDOR' in str(foreign)

    from planner.plugins.twin.spacecraft.soap_adapter.adapter import soap_issue
    native = {'severity': 'error', 'code': '01', 'message': '#01 No json file found with name: x',
              'description': 'Не удалось прочитать файл'}
    issue = soap_issue(native).to_dict()
    assert re.fullmatch(r'[0-9]{4}_SOAP_NATIVE_01', issue['code'])
    assert issue['source_code'] == '01'
    assert issue['message'] == native['message']

    from soap_adapter.issues import parse_soap_issues
    for raw, public in [('SRP_UNAVAILABLE', '1312_SRP_UNAVAILABLE'), ('ORBIT_GRID', '0829_ORBIT_GRID'),
                        ('ORBIT_FORMAT', '0826_ORBIT_FORMAT'), ('THRUSTER_ALLOCATION', '1502_THRUSTER_ALLOCATION')]:
        native_issue, = parse_soap_issues('', f'#{raw} diagnostic', exit_code=1)
        assert native_issue.code == raw
        issue = soap_issue(native_issue.to_dict()).to_dict()
        assert (issue['code'], issue['source_code']) == (public, raw)

    catalogue = json.loads(files('planner').joinpath('data/error_codes.json').read_text())
    assert len({key[:4] for key in catalogue}) == len({key[5:] for key in catalogue}) == len(catalogue)
    reference = (Path(__file__).resolve().parents[3] / 'docs/planner/architecture/ERRORS.md').read_text()
    documented = re.findall(r'^\| `([0-9]{4}_[A-Z0-9_]+)` \| (.+?) \|$', reference, re.MULTILINE)
    assert {key for key, explanation in documented if explanation} == set(catalogue)


def test_current_diagnostic_emitters_use_registered_names():
    import ast

    root = Path(__file__).resolve().parents[3]
    directories = ('src/planner', 'src/app/backend', 'external/spacecraft/soap_adapter/src',
                   'external/learning/decision_transformer', 'tutorials')
    catalogue = json.loads(files('planner').joinpath('data/error_codes.json').read_text())
    registered = {*catalogue, *(key[5:] for key in catalogue)}
    missing = []
    for directory in directories:
        for path in (root / directory).rglob('*.py'):
            if 'build' in path.relative_to(root).parts:
                continue
            for node in ast.walk(ast.parse(path.read_text())):
                if isinstance(node, ast.Constant) and isinstance(node.value, str):
                    prefix = re.match(r'^((?:[0-9]{4}_)?[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+):(?:\s|$)', node.value)
                    if prefix and prefix[1] not in catalogue:
                        missing.append((str(path.relative_to(root)), node.lineno, prefix[1]))
                if isinstance(node, ast.Call):
                    fields = [kw.value for kw in node.keywords if kw.arg in ('code', 'error_code', 'reason_code')]
                    if isinstance(node.func, ast.Name) and node.func.id in ('PlannerError', 'RemoteError', 'SoapAdapterError', 'make_issue'):
                        fields.extend(node.args[:1])
                elif isinstance(node, ast.Dict):
                    fields = [value for key, value in zip(node.keys, node.values)
                              if isinstance(key, ast.Constant) and key.value in ('code', 'error_code', 'reason_code')]
                else:
                    continue
                for field in fields:
                    if isinstance(field, ast.Constant) and isinstance(field.value, str):
                        if re.fullmatch(r'(?:[0-9]{4}_)?[A-Z][A-Z0-9_]*', field.value) and field.value not in registered:
                            missing.append((str(path.relative_to(root)), field.lineno, field.value))
    assert not missing, missing
