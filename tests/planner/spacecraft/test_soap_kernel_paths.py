"""Native path limits are installation diagnostics, including for nested design jobs."""
from planner.errors import PlannerError
from planner.plugins.twin.spacecraft.soap_storage import check_spice_paths
import pytest


def test_spice_kernel_uses_the_actual_private_files_path(tmp_path):
    long = tmp_path / ('a'*90) / ('b'*90) / ('c'*90) / 'Files'
    long.mkdir(parents=True)
    (long/'orbit.bsp').write_bytes(b'test')
    with pytest.raises(PlannerError,match='SOAP_KERNEL_PATH_LIMIT'):
        check_spice_paths(long,{'eph_path':'orbit.bsp'})
    check_spice_paths(tmp_path,{'eph_path':'orbit.bsp'})
    check_spice_paths(None,{'eph_path':'orbit.bsp'})
