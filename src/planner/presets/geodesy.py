"""Station coordinates and Earth orientation for a geodetic session."""
import math

from astropy.time import Time
from planner.errors import PlannerError
from planner.plugins.science.astrometry.ariadna_cfx import eop_window


# Координаты XYZ (м), скорость (м/год), смещение оси (м), эпоха MJD и тип
# монтировки BADARY и KALYAZIN взяты из примера GVLBI_RAKS01A0_C, HART15M — из ITRF2014/IVS. У KALYAZIN
# скорость в этом входе нулевая, поэтому выбор опорной эпохи её не меняет.
STATIONS = [
    ('BADARY',[-838200.9324,3865751.5664,4987670.908],[-.02696,-.00142,-.0035],-.004,54466.,'AZEL'),
    ('KALYAZIN',[2731190.445,2126198.279,5339535.645],[0.,0.,0.],0.,51544.5,'AZEL'),
    ('HART15M',[5085490.8006,2668161.4281,-2768692.6691],[-.0011,.0193,.0163],1.495,55197.,'AZEL'),
]


def c04_orientation(epoch, path, *, file_refs=None):
    """Interpolate C04 on the epoch used for geometry and check the file shared with ARIADNA."""
    mjd = Time(epoch, scale='utc').mjd
    day = math.floor(mjd)
    identity, _, rows = eop_window(path, [day])
    if file_refs is not None and identity['sha256'] != file_refs['eop']['sha256']:
        raise PlannerError('C04_REFERENCE_MISMATCH', 'Геометрия и модель задержек требуют одного файла C04')
    daily = {int(row[3]): row for row in rows}
    fraction = mjd - day
    x, y, dut1 = [(1. - fraction) * float(daily[day][i]) + fraction * float(daily[day + 1][i]) for i in (4, 5, 6)]
    return dict(xp_rad=math.radians(x/3600.), yp_rad=math.radians(y/3600.), dut1_s=dut1), identity
