"""РСДБ: Python API полной внешней модели ARIADNA и чтение её полиномов.

Здесь нет модели задержки: коэффициенты вычисляет установленный внешний
модуль. Без него или обязательных входов научный запрос отклоняется.
"""

from dataclasses import dataclass
import importlib
from importlib.machinery import EXTENSION_SUFFIXES
from importlib.metadata import PackageNotFoundError, distribution, version
import math
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import threading

from planner.errors import PlannerError
from planner.plugins.science.astrometry.ariadna_inputs import CATALOGUES
from planner.ports.schema import finite_number

POLYNOMIAL_REFERENCE = {
    'station_reference': 'geocentre', 'baseline_convention': 'station_b_minus_station_a',
    'delay_unit': 's', 'uvw_unit': 's',
}
_LOCK = threading.RLock()
_EPHEMERIS = None


def runtime_manifest():
    """Необязательный установленный модуль входит в cache identity без импорта C++."""
    try:
        package = distribution('asc-ariadna-runtime')
    except PackageNotFoundError:
        return None
    return {'package': 'asc-ariadna-runtime', 'version': package.version,
            'files': {str(item): {key: value for key, value in file_identity(package.locate_file(item)).items() if key != 'path'}
                      for item in package.files or () if str(item).endswith(('.so', '.pyd', '.py', '.cat', '.CAT'))}}


def file_identity(path):
    """Фактические данные внешней модели входят в воспроизводимость результата."""
    try:
        path = Path(path).expanduser().resolve(strict=True)
    except (OSError, TypeError, ValueError) as error:
        raise PlannerError('DELAY_MODEL_INPUT_INVALID', 'Недоступен файл внешней модели', path=str(path)) from error
    if not path.is_file() or not path.stat().st_size:
        raise PlannerError('DELAY_MODEL_INPUT_INVALID', 'Требуется непустой файл', path=str(path))
    from planner.runtime.engines.implementation import content_hash
    digest = content_hash(path)
    return {'path': str(path), 'sha256': digest, 'size_bytes': path.stat().st_size}


@dataclass(frozen=True)
class PolynomialResult:
    """Сериализуемые коэффициенты, полученные непосредственно от ARIADNA."""

    stations: dict
    provenance: dict

    def sample(self, station, source, *, mjd, utc):
        """Вычислить опубликованные полиномы внутри их интервала, без экстраполяции."""
        if type(mjd) is not int or not math.isfinite(utc) or not 0 <= utc < 1:
            raise PlannerError('DELAY_MODEL_TIME_INVALID', 'Нужны целый MJD и UTC как доля суток')
        candidates = []
        for block in self.stations.get(station, []):
            if block['source'] != source:
                continue
            offset = (mjd - block['mjd']) * 86400. + (utc - block['utc_start']) * 86400.
            duration = (block['utc_stop'] - block['utc_start']) * 86400.
            if duration < 0:
                duration += 86400.
            if -1e-7 <= offset <= duration + 1e-7:
                candidates.append((block, min(max(offset, 0.), duration)))
        if not candidates:
            raise PlannerError('DELAY_MODEL_COVERAGE', 'ARIADNA не покрывает запрошенное наблюдение',
                               station=station, source=source, mjd=mjd, utc=utc)
        # На общей границе берём следующий блок; их физическую непрерывность задаёт ARIADNA.
        block, offset = candidates[-1]
        def evaluate(coefficients):
            result = 0.
            for coefficient in reversed(coefficients):
                result = result * offset + coefficient
            return result
        values = {key: evaluate(block[key]) for key in ('delay_s', 'u_s', 'v_s', 'w_s')}
        if not all(math.isfinite(value) for value in values.values()):
            raise PlannerError('DELAY_MODEL_RESULT_INVALID', 'Нефинитное значение полинома ARIADNA')
        return values

    def baseline(self, station_a, station_b, source, *, mjd, utc):
        """Разность геоцентрических станционных результатов: b−a, в секундах."""
        left = self.sample(station_a, source, mjd=mjd, utc=utc)
        right = self.sample(station_b, source, mjd=mjd, utc=utc)
        return {key: right[key] - left[key] for key in left}


def compute_polynomials(*, cfx_path, ephemeris_path, eop_path, orbit_path=None,
                        block_s=60., degree=5, sample_s=6., tropo=True):
    """Вызвать полный внешний compute_task_polys; никакого резервного вычислителя."""
    global _EPHEMERIS
    if (any(not finite_number(value) or value <= 0
            for value in (block_s, sample_s)) or block_s >= 86400 or type(degree) is not int or degree < 0 or type(tropo) is not bool):
        raise PlannerError('DELAY_MODEL_CONFIG_INVALID', 'Нужны положительные шаги, целая степень и явный tropo')
    try:
        native = importlib.import_module('ariadna')
        data = importlib.import_module('ariadna_data')
    except ImportError as error:
        raise PlannerError('DELAY_MODEL_UNAVAILABLE', 'Научный режим требует полного Python-модуля ARIADNA') from error
    if (not str(native.__file__).endswith(tuple(EXTENSION_SUFFIXES)) or
            not all(callable(getattr(native, method, None)) for method in ('init_ephemeris', 'compute_task_polys'))):
        raise PlannerError('DELAY_MODEL_UNAVAILABLE', 'Импортирован несовместимый модуль ariadna')
    paths = {'cfx': cfx_path, 'ephemeris': ephemeris_path, 'eop': eop_path}
    catalogue = Path(eop_path).expanduser().resolve().parent
    for name in CATALOGUES:
        paths[name] = catalogue / name
    if orbit_path is not None:
        paths['orbit'] = orbit_path
    try:
        with Path(ephemeris_path).open('rb') as stream:
            if stream.read(8).startswith((b'DAF/SPK', b'NAIF/DAF')):
                raise PlannerError('DELAY_MODEL_INPUT_INVALID', 'Для ARIADNA требуется бинарная эфемерида JPL прямого доступа (linux_p1550p2650.440t). Получен SPICE SPK.')
        inputs = {key: file_identity(path) for key, path in paths.items()}
    except (OSError, ValueError) as error:
        raise PlannerError('DELAY_MODEL_INPUT_INVALID', 'Не доступны обязательные данные ARIADNA') from error
    if len(inputs['eop']['path'].encode()) > 255 or any(len(str(paths[key]).encode()) > 255 for key in CATALOGUES):
        raise PlannerError('DELAY_MODEL_INPUT_INVALID', 'Путь каталога превышает границу API ARIADNA')
    cfx = Path(inputs['cfx']['path']).read_text()
    if ('orb_file' in cfx.lower() or 'rastron' in cfx.lower()) and orbit_path is None:
        raise PlannerError('DELAY_MODEL_INPUT_INVALID', 'Для космической станции задайте явный локальный SCF')
    from planner.ports.runtime_budget import consume_simulator_call
    with _LOCK:
        identity = inputs['ephemeris']['sha256']
        if _EPHEMERIS != identity:
            _EPHEMERIS = None
            native.init_ephemeris(inputs['ephemeris']['path'])
            _EPHEMERIS = identity
        consume_simulator_call()
        result = native.compute_task_polys(inputs['cfx']['path'], inputs.get('orbit', {}).get('path', ''),
            eop=inputs['eop']['path'], block=block_s, degree=degree, sample=sample_s, tropo=tropo)
        stations = {}
        if len(result.delay) != len(result.uvw) or not result.delay:
            raise PlannerError('DELAY_MODEL_RESULT_INVALID', 'Неполный результат ARIADNA')
        for delays, coordinates in zip(result.delay, result.uvw, strict=True):
            if (delays.telescope != coordinates.telescope or delays.telescope in stations or
                    len(delays.blocks) != len(coordinates.blocks)):
                raise PlannerError('DELAY_MODEL_RESULT_INVALID', 'Несогласованные станционные блоки ARIADNA')
            blocks = stations[delays.telescope] = []
            for delay, uvw in zip(delays.blocks, coordinates.blocks, strict=True):
                keys = ('mjd', 'utc_start', 'utc_stop', 'source')
                if any(getattr(delay, key) != getattr(uvw, key) for key in keys):
                    raise PlannerError('DELAY_MODEL_RESULT_INVALID', 'Сетки delay/uvw различаются')
                block = {key: getattr(delay, key) for key in keys}
                block.update(delay_s=list(delay.coef), u_s=list(uvw.u), v_s=list(uvw.v), w_s=list(uvw.w))
                if any(len(block[key]) != degree + 1 or not all(math.isfinite(v) for v in block[key])
                       for key in ('delay_s', 'u_s', 'v_s', 'w_s')):
                    raise PlannerError('DELAY_MODEL_RESULT_INVALID', 'Неверные коэффициенты ARIADNA')
                blocks.append(block)
        if any(file_identity(path) != inputs[key] for key, path in paths.items()):
            raise PlannerError('DELAY_MODEL_INPUT_CHANGED', 'Входы ARIADNA изменились во время расчёта')
    return PolynomialResult(stations, {
        'model': 'Interferometer_Delay_Model', 'upstream_commit': data.UPSTREAM_COMMIT,
        'python_package': version('asc-ariadna-runtime'), 'module': file_identity(native.__file__),
        'inputs': inputs, 'settings': {'block_s': block_s, 'degree': degree, 'sample_s': sample_s, 'tropo': tropo},
        **POLYNOMIAL_REFERENCE,
    })


def calculate_program(cfx_text, configuration, paths, *, eop_rows=None, write_orbit=None):
    """Отдельный каталог на каждый вызов. Внешняя модель открывает каталоги рядом с EOP."""
    with TemporaryDirectory(prefix='ariadna-') as temporary:
        root = Path(temporary)
        cfx = root / 'execution.cfx'
        cfx.write_text(cfx_text)
        orbit = None
        if write_orbit is not None:
            orbit = root / 'execution.scf'
            write_orbit(orbit)
        eop = paths['eop']
        if eop_rows is not None or 'file_refs' in configuration:
            eop = root / 'EOPC04.cat'
            if eop_rows is None:
                shutil.copyfile(paths['eop'], eop)
            else:
                eop.write_text(''.join(eop_rows))
            for name in CATALOGUES:
                (root / name).symlink_to(paths[name])
        options = {key: configuration[key] for key in ('block_s', 'degree', 'sample_s', 'tropo') if key in configuration}
        result = compute_polynomials(cfx_path=cfx, ephemeris_path=paths['ephemeris'],
                                     eop_path=eop, orbit_path=orbit, **options)
        inputs = {key: dict(value) for key, value in result.provenance['inputs'].items()}
        inputs['cfx']['path'] = 'generated:execution.cfx'
        if orbit is not None:
            inputs['orbit']['path'] = 'generated:execution.scf'
        if eop_rows is not None:
            inputs['eop']['path'] = 'generated:EOPC04.cat'
        for name, ref in configuration.get('file_refs', {}).items():
            if name == 'eop' and eop_rows is not None:
                continue  # Производная рассчитана с заданным сдвигом исходных EOP.
            if inputs[name]['sha256'] != ref['sha256']:
                raise PlannerError('DELAY_MODEL_INPUT_CHANGED', 'Внешний расчёт использовал другой вход', input=name)
            inputs[name]['path'] = 'sha256:' + ref['sha256']
        return result, inputs
