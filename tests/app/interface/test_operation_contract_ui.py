"""The generic constructor exposes an installed operation without an instrument-specific UI module."""

import subprocess


def test_unknown_operation_schema_and_visibility():
    result = subprocess.run(['gjs', 'tests/app/interface/operation_contract_ui.js'], capture_output=True, text=True,
                            timeout=20, check=False)
    assert result.returncode == 0, result.stdout + result.stderr
    assert 'Operation contracts UI: PASS' in result.stdout
