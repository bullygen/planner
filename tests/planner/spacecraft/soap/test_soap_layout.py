"""Separation of SOAP runtime, project inputs and history."""

import pytest

from soap_adapter import SoapSimulator
from soap_adapter.errors import SoapAdapterError


def test_local_status_and_rollback_distinguish_missing_files_and_corruption(tmp_path):
    from soap_adapter import SoapUnavailableError
    simulator = SoapSimulator(root=tmp_path, data_root=tmp_path / 'data')
    with pytest.raises(SoapUnavailableError, match='1838_SOAP_RUNTIME_UNAVAILABLE'):
        simulator.ensure_ready()
    with pytest.raises(SoapUnavailableError, match='2252_SOAP_ROLLBACK_UNAVAILABLE'):
        simulator.rollback()
    (tmp_path / 'status.json').write_text('[]')
    assert simulator.status()['code'] == '2263_SOAP_STATUS_INVALID'


@pytest.mark.parametrize('nested', [False, True])
def test_code_root_cannot_live_inside_data_root(tmp_path, nested):
    data = tmp_path / 'data'
    with pytest.raises(SoapAdapterError, match='SOAP_LAYOUT_INVALID'):
        SoapSimulator(root=data / 'runtime' if nested else data, data_root=data)
    assert not data.exists()
