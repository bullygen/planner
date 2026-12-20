"""One locked checkout, no network source during use or rollback."""

from concurrent.futures import ThreadPoolExecutor
import json

import pytest

from soap_adapter import SoapUnavailableError
from soap_adapter.lifecycle import SoapLifecycle
from tests.planner.spacecraft.soap.test_soap_dependency_install import installation, upload


def test_concurrent_install_promotes_exactly_one_candidate(installation):
    module, lock, runtime, contents, calls = installation
    upload(runtime, contents)
    with ThreadPoolExecutor(max_workers=2) as pool:
        a, b = pool.map(lambda _: module.build_soap(lock, runtime, data_root=runtime / 'data'), range(2))
    assert a == b == SoapLifecycle(runtime).ensure_ready()
    assert calls == ['compile', 'certify']


def test_rollback_rejects_bad_receipt_then_restores_certified_copy(installation):
    module, lock, runtime, contents, calls = installation
    upload(runtime, contents)
    first = module.build_soap(lock, runtime, data_root=runtime / 'data')['active']
    (runtime / 'data/Files/EGM2008.dat').write_bytes(b'different fixture')
    second = module.build_soap(lock, runtime, data_root=runtime / 'data')['active']
    assert calls == ['compile', 'certify', 'certify'] and first != second
    lifecycle = SoapLifecycle(runtime)
    status = lifecycle.status()
    lifecycle.status_path.write_text(json.dumps(status | {'previous': first | {'source_policy': 'unverified'}}))
    with pytest.raises(SoapUnavailableError, match='2262_SOAP_SOURCE_RECEIPT_INVALID'):
        lifecycle.rollback()
    assert lifecycle.ensure_ready()['active'] == second
    lifecycle.status_path.write_text(json.dumps(status))
    restored = lifecycle.rollback()
    assert restored['active'] == first and restored['previous'] == second
    assert (runtime / 'source/Files').resolve() == (runtime / 'data/Files').resolve()
    lifecycle.status_path.write_text(json.dumps(status | {'active': second | {'certified': False}}))
    with pytest.raises(SoapUnavailableError, match='2262_SOAP_SOURCE_RECEIPT_INVALID'):
        lifecycle.ensure_ready()
