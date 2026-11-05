"""L3 spacecraft/svlbi: подготовка исходной OEM орбиты для SOAP.

Таблица исходных положений/скоростей интерполируется OrbitTable, переводится
EME2000→GCRS и сохраняется на точной сетке native интегратора. Это заданная
траектория, а не новая интеграция орбиты; происхождение и ограничения видны
в receipt. Антенная сеть не использует этот адаптер.
"""

from copy import deepcopy
import hashlib
import inspect
import math
from pathlib import Path
from uuid import uuid4

from astropy.time import TimeDelta
import numpy as np

from mission_planner.errors import PlannerError
from mission_planner.physics.spacecraft.orbits import OrbitTable
from mission_planner.storage.local_project_store import atomic_json, digest, file_digest


_ORBIT_WRITE_CHUNK_ROWS = 4096


def _grid_chunks(orbit, epoch, source_start_s, *, horizon_s, step_s, count):
    """Небольшие порции точной сетки; границы chunk не меняют время или физику."""
    try:
        civil_epoch = epoch.to_datetime()
    except ValueError as error:
        raise PlannerError('ORBIT_TIME_SCALE_UNSUPPORTED', 'SOAP grid не поддерживает leap second') from error
    previous_offset = None
    for begin in range(0, count, _ORBIT_WRITE_CHUNK_ROWS):
        offsets = np.minimum(np.arange(begin, min(begin + _ORBIT_WRITE_CHUNK_ROWS, count), dtype=float) * step_s, horizon_s)
        if (np.any(np.diff(offsets) < 2e-6)
                or previous_offset is not None and offsets[0] - previous_offset < 2e-6):
            raise PlannerError('ORBIT_GRID_INVALID', 'Шаг должен превышать точность сопоставления дат SOAP (2 microseconds)')
        previous_offset = offsets[-1]
        dates = epoch + TimeDelta(offsets, format='sec')
        try:
            civil = dates.to_datetime()
            elapsed = np.array([(t - civil_epoch).total_seconds() for t in civil])
        except ValueError as error:
            raise PlannerError('ORBIT_TIME_SCALE_UNSUPPORTED', 'SOAP grid не поддерживает leap second') from error
        # Сравнение с общей эпохой ловит leap second и между двумя порциями.
        if np.max(abs(elapsed - offsets)) > 2e-6:
            raise PlannerError('ORBIT_TIME_SCALE_UNSUPPORTED', 'SOAP grid пересекает leap second')
        position, velocity = orbit.sample(source_start_s + offsets)
        dates.precision = 9
        yield dates.utc.isot, np.column_stack((position, velocity)) / 1000.


def prepare_orbit_file(orbit, directory, *, epoch_utc, horizon_s, step_s, max_rows=2_000_000):
    """Создать OEM/GCRF с начальным состоянием и SHA256 из уже прочитанной орбиты.

Последний неполный шаг добавляется явно. Leap seconds и импульсные изменения
скорости внутри интервала пока отвергаются: текущая SOAP time axis и L4 Hermite
не должны сгладить или сдвинуть физическую границу. Ошибка интерполяции исходных
узлов не объявляется строгой гарантией между ними.
"""
    if not isinstance(orbit, OrbitTable):
        raise PlannerError('ORBIT_INPUT_INVALID', 'Нужен OrbitTable с подтверждёнными frame/time/units')
    if (any(isinstance(v, bool) or not math.isfinite(v) or v <= 0 for v in (horizon_s, step_s))
            or type(max_rows) is not int or max_rows < 2):
        raise PlannerError('ORBIT_GRID_INVALID', 'Нужны положительные horizon/step и max_rows >= 2')
    # Общий budget проверяется до сетки; фактическая запись идёт порциями.
    if horizon_s / step_s > max_rows - 1:
        raise PlannerError('ORBIT_GRID_BUDGET', 'Сетка превышает max_rows', max_rows=max_rows)
    count = math.ceil(horizon_s / step_s) + 1
    from mission_planner.physics.astrometry.time import utc_time
    epoch = utc_time(epoch_utc)
    bounds = epoch + TimeDelta([0., horizon_s], format='sec')
    bounds.precision = 9
    try:
        civil = bounds.to_datetime()
    except ValueError as error:
        raise PlannerError('ORBIT_TIME_SCALE_UNSUPPORTED', 'SOAP grid не поддерживает leap second') from error
    if abs((civil[-1] - civil[0]).total_seconds() - horizon_s) > 2e-6:
        raise PlannerError('ORBIT_TIME_SCALE_UNSUPPORTED', 'SOAP grid пересекает leap second')
    source_offsets = orbit.offsets(epoch_utc, [0., horizon_s])
    position, velocity = orbit.sample(source_offsets)
    for maneuver in orbit.maneuvers:
        if source_offsets[0] < maneuver['offset_s'] <= source_offsets[-1]:
            raise PlannerError('ORBIT_MANEUVER_UNSUPPORTED', 'Разделите участок у импульса скорости; L4 не должен его сгладить')
    labels = bounds.utc.isot
    initial_state = np.r_[position[0], velocity[0]] / 1000.
    parameters = {'source': deepcopy(orbit.provenance), 'epoch_utc': epoch.utc.isot + 'Z',
        'horizon_s': float(horizon_s), 'step_s': float(step_s), 'rows': count,
        'frame': 'GCRF', 'position_unit': 'km', 'velocity_unit': 'km/s',
        'frame_transform': 'inverse ERFA bp00 frame bias, EME2000 -> GCRS',
        'trajectory_kind': 'prescribed_ephemeris',
        'adapter_sha256': file_digest(Path(__file__)),
        'interpolator_sha256': file_digest(Path(inspect.getfile(OrbitTable)))}
    header = ['CCSDS_OEM_VERS = 2.0', 'ORIGINATOR = ASC_APS', 'META_START',
        'OBJECT_NAME = SPACECRAFT', 'CENTER_NAME = EARTH', 'REF_FRAME = GCRF',
        'TIME_SYSTEM = UTC', 'START_TIME = ' + labels[0], 'STOP_TIME = ' + labels[-1], 'META_STOP']
    directory = Path(directory).resolve()
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / ('orbit-' + digest(parameters) + '.oem')
    temporary = target.with_suffix('.' + uuid4().hex + '.tmp')
    content_hash = hashlib.sha256()
    try:
        with temporary.open('wb') as stream:
            data = ('\n'.join(header) + '\n').encode()
            stream.write(data)
            content_hash.update(data)
            for labels, values in _grid_chunks(orbit, epoch, source_offsets[0], horizon_s=horizon_s, step_s=step_s, count=count):
                data = ''.join(' '.join([label, *(format(float(v), '.17g') for v in row)]) + '\n'
                               for label, row in zip(labels, values)).encode()
                stream.write(data)
                content_hash.update(data)
        sha = content_hash.hexdigest()
        if target.exists():
            if file_digest(target) != sha:
                raise PlannerError('ORBIT_ARTIFACT_CHANGED', 'Сохранённая производная орбита изменена')
        else:
            temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)
    result = {'path': str(target), 'sha256': sha, 'initial_state_vector': initial_state.tolist(),
              'provenance': parameters}
    atomic_json(target.with_suffix('.json'), result)
    return result


def with_orbit_file(payload, prepared):
    """Привязать таблицу к совпадающим эпохе/шагу; prefix может быть короче таблицы."""
    result = deepcopy(payload)
    simulation = result['simulation']
    info = prepared['provenance']
    from mission_planner.physics.astrometry.time import utc_time
    if (abs(float((utc_time(simulation['start_time'], explicit=False) - utc_time(info['epoch_utc'])).to_value('sec'))) > 1e-8
            or simulation['step'] != info['step_s'] or not 0 <= simulation['interval'] <= info['horizon_s']):
        raise PlannerError('ORBIT_GRID_MISMATCH', 'Эпоха, шаг или горизонт payload не совпадают с таблицей')
    ratio = simulation['interval'] / simulation['step']
    if simulation['interval'] != info['horizon_s'] and abs(ratio - round(ratio)) > 1e-8:
        raise PlannerError('ORBIT_GRID_MISMATCH', 'Конец prefix отсутствует на сетке таблицы')
    if file_digest(Path(prepared['path'])) != prepared['sha256']:
        raise PlannerError('ORBIT_ARTIFACT_CHANGED', 'SHA256 производной орбиты не совпадает')
    simulation['orbit_file'] = str(Path(prepared['path']).resolve())
    result['spacecraft']['state_vector'] = list(prepared['initial_state_vector'])
    return result


def artifact_orbit_payload(payload, prepared, store, project_id):
    """Разрешить переносимую OEM-ссылку только в текущем проекте перед native run.

    В сохраняемой конфигурации нет абсолютного пути рабочей машины. Проверяются
    размер/SHA и сетка; новый data root после импорта не меняет научный snapshot.
    """
    from mission_planner.domain import ArtifactRef
    from mission_planner.storage.local_project_store import safe_path

    if store is None or not project_id:
        raise PlannerError('ORBIT_STORE_REQUIRED', 'Для переносимой орбиты нужен ProjectStore текущего проекта')
    reference = prepared['artifact']
    if isinstance(reference, dict):
        reference = ArtifactRef.from_dict(reference)
    if not isinstance(reference, ArtifactRef):
        raise PlannerError('ORBIT_INPUT_INVALID', 'Нужна ArtifactRef производной OEM')
    path = safe_path(store.project_path(project_id), reference.relative_path)
    if path.stat().st_size != reference.size_bytes:
        raise PlannerError('ORBIT_ARTIFACT_CHANGED', 'Размер производной OEM не совпадает')
    return with_orbit_file(payload, {'path': str(path), 'sha256': reference.sha256,
        'provenance': prepared['provenance'], 'initial_state_vector': prepared['initial_state_vector']})
