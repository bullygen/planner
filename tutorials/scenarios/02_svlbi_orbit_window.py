"""SVLBI: фактическая OEM → геометрические окна → точная таблица SOAP.

Нативная проверка ниже проверяет передачу орбиты на всём выбранном интервале.
Возмущения выключены явно; scan/calibration/downlink и научная приёмка L4
в этот пример не входят. M87/Sgr A координаты — статические каталожные лучи
для геометрического prefilter, не модель движения/переменности источника.
"""

import argparse
import json
from pathlib import Path
from tempfile import mkdtemp
from planner.storage.layout import default_root
from planner.plugins.twin.spacecraft.soap_storage import catalogue_root
import warnings

import astropy.units as u
from astropy.coordinates import SkyCoord
from astropy.time import TimeDelta
import erfa
import numpy as np

from planner.plugins.twin.spacecraft.soap_adapter import SoapAdapter
from planner.plugins.twin.spacecraft.soap_adapter import SoapSimulator
from planner.ports.simulator import SimulatorRequest
from planner.plugins.twin.spacecraft.soap_adapter.orbit_files import prepare_orbit_file
from planner.plugins.twin.spacecraft.soap_adapter.orbit_files import with_orbit_file
from soap_adapter.outputs import parse_table, parse_timestamp
from planner.physics.spacecraft.orbits import OrbitTable

TARGETS = {
    "M87": (
        "12h30m49.42338414s",
        "+12d23m28.0436859s",
        "https://simbad.cds.unistra.fr/simbad/sim-id?Ident=M87",
        "2020A&A...644A.159C",
    ),
    "SgrA": (
        "17h45m40.03599s",
        "-29d00m28.1699s",
        "https://simbad.cds.unistra.fr/simbad/sim-id?Ident=Sgr+A%2A",
        "2011AJ....142...35P",
    ),
}


def soap_configuration(*, interval_s=5.0, step_s=1.0, output_step_s=1.0):
    """Физический вход этого примера: все параметры аппарата заданы здесь.

    Это контрольные инженерные числа, а не подтверждённый паспорт аппарата.
    Заменяйте начальное состояние, массу, геометрию и приводы согласованно.
    Внешние файлы ниже содержат научные таблицы; конфигурация аппарата из них
    не загружается. SoapAdapter проверяет наличие файлов в своей папке Files.
    """
    return {
        # UTC; interval — горизонт физического расчёта, step — шаг интегратора,
        # output_step — период сохранения телеметрии. Все три величины в секундах.
        # Шаг L2 задаётся отдельно: он не заменяет шаг интегрирования SOAP.
        "simulation": {
            "start_time": "2014-08-23T08:29:43.000",
            "interval": interval_s,
            "step": step_s,
            "output_step": output_step_s,
            "input_statistics": False,
        },
        "spacecraft": {
            # Геоцентрическое инерциальное состояние: x,y,z в km; vx,vy,vz в km/s.
            "state_vector": [-81992.508, 284161.026, -51280.062, -0.412511, 0.287488, 0.34501],
            # Начальная ориентация корпуса: кватернион [w,x,y,z], единичная норма.
            # Программа наблюдений ниже может явно заменить его наведением на цель.
            "quaternion": [0.1260455, -0.933031, 0.2089708, 0.2643803],
            "angular_velocity": [0.0, 0.0, 0.0],  # rad/s в осях корпуса.
            "inertia_tensor": [15560.0, 17560.0, 20560.0],  # Главные моменты, kg*m^2.
            "mass": 3236.0,  # Масса расчётного тела, kg; не масса отдельного прибора.
        },
        "geometry": {
            # Плоские поверхности в осях корпуса: центры в m относительно центра
            # масс, единичные нормали, площади в m^2. Оптические коэффициенты
            # reflectivity/specularity безразмерны и не являются КПД батареи.
            "polygons": {
                "count": 3,
                "parameters": [
                    {
                        "position": [-1.025, 0.0, 0.0],
                        "normal": [-1.0, 0.0, 0.0],
                        "area": 6.4,
                        "reflectivity": 0.8656,
                        "specularity": 0.134,
                    },
                    {
                        "position": [0.0, 0.0, 1.265],
                        "normal": [0.0, 0.0, 1.0],
                        "area": 5.2,
                        "reflectivity": 0.8656,
                        "specularity": 0.134,
                    },
                    {
                        "position": [0.0, 0.0, 2.931],
                        "normal": [-1.0, 0.0, 0.0],
                        "area": 21.7,
                        "reflectivity": 0.8656,
                        "specularity": 0.134,
                    },
                ],
            },
            # Две панели: rai задаёт ось поворота SOAP (0=X, 1=Y, 2=Z; -1=неподвижна).
            # Это геометрия для сил/моментов излучения. Электрический баланс
            # определяется отдельными, явно заданными параметрами resources.
            "solar_panels": {
                "count": 2,
                "parameters": [
                    {
                        "position": [0.0, y, 0.0],
                        "normal": [-1.0, 0.0, 0.0],
                        "area": 14.86,
                        "reflectivity": 0.09,
                        "specularity": 1.0,
                        "rai": 1,
                    }
                    for y in (-4.89, 4.89)
                ],
            },
        },
        "control_systems": {
            # Одна запись parameters описывает пирамиду из четырёх маховиков.
            # Углы установки — deg; инерция ротора — kg*m^2; масса — kg.
            "reaction_wheels": {
                "count": 4,
                "parameters": [
                    {
                        "location": [0.0, 0.0, 0.0],
                        "angles": [30.0, -90.0],
                        "inertia": [0.013, 0.013, 0.02388],
                        "mass": 5.0,
                        "initial_speed": [0.0, 0.0, 0.0, 0.0],  # Четыре скорости, rad/s.
                        "speed_limit": 6280.0,  # rad/s; предел момента H=Izz*speed_limit.
                        "pyramid_apex": "X",
                        # dH/dt при разгрузке и разгоне: N*m, несмотря на название *_speed.
                        # Ноль не означает выключение привода; задавайте параметры явно.
                        "dump_speed": 100.0,
                        "acc_speed": 1.0,
                    }
                ],
            },
            "control_order": {"first": "r", "second": "0"},  # Маховики; второй орган выключен.
        },
        # Команды stop/scan/slew/dump задаются программой опыта отдельно.
        "attitude_modes": {},
        "forces": {
            "gravity_force": True,
            "outer_gravity": True,
            "solar_pressure_force": True,
            "gravity_torque": True,
            "solar_pressure_torque": True,
            "magnetic_torque": False,
        },
        # Штатные имена таблиц установленного SOAP: поле Земли, ориентация Земли,
        # секунды координации, эфемериды, гравитационные константы и магнитное поле.
        "filenames": {
            "egm_path": "EGM2008.dat",
            "eop_path": "eop.txt",
            "tls_path": "naif0012.tls",
            "eph_path": "de440.bsp",
            "gm_path": "gm_de440.tpc",
            "igrf_path": "2015_2020_2025_igrf.dat",
        },
    }


def main(args):
    """Интервал поиска и порог задаёт оператор; статья не подставляет готовую дату."""
    orbit = OrbitTable(args.orbit, max_gap_s=args.max_gap_s)
    ra, dec, url, reference = TARGETS[args.target]
    point = SkyCoord(ra, dec, frame="icrs")
    source = {
        "source_id": args.target,
        "frame": "ICRF",
        "ra_rad": point.ra.to_value(u.rad),
        "dec_rad": point.dec.to_value(u.rad),
        "catalogue_url": url,
        "reference": reference,
        "coordinate_epoch": "J2000",
        "proper_motion": "not applied: static geometric prefilter",
        "verified_date": "2026-10-09",
    }
    with warnings.catch_warnings(record=True) as time_warnings:
        warnings.simplefilter("always", erfa.ErfaWarning)
        search = [float(orbit.offsets(t, [0.0])[0]) for t in (args.search_start_utc, args.search_end_utc)]
        windows = orbit.projected_windows(
            source,
            window_s=args.window_s,
            step_s=args.search_step_s,
            max_mean_projected_baseline_m=args.max_mean_projection_m,
            start_offset_s=search[0],
            end_offset_s=search[1],
        )
        if not windows:
            raise RuntimeError("Нет окон в заданном интервале и при данном пороге")
        chosen = windows[args.candidate_index]
        epoch = orbit.epoch + TimeDelta(chosen["start_offset_s"], format="sec")
        epoch.precision = 6
        epoch_utc = epoch.utc.isot + "Z"
        prepared = prepare_orbit_file(
            orbit,
            args.output.parent / "orbit-tables",
            epoch_utc=epoch_utc,
            horizon_s=args.window_s,
            step_s=args.soap_step_s,
        )
    evidence = {
        "source": orbit.provenance,
        "target": source,
        "search_interval_utc": [args.search_start_utc, args.search_end_utc],
        "candidate_count": len(windows),
        "candidate_index": args.candidate_index,
        "selected": chosen,
        "epoch_utc": epoch_utc,
        "prepared_orbit": prepared,
        "time_warnings": sorted({str(w.message) for w in time_warnings}),
        "applicability": [
            "geocentric projection prefilter, not image quality",
            "native test covers ephemeris input, not mission resources/attitude/science",
        ],
        "interpolation_diagnostics": orbit.interpolation_diagnostics(stride=100),
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(evidence, ensure_ascii=False, indent=2))
    if args.native:
        payload = soap_configuration()
        payload["simulation"].update(
            start_time=epoch_utc.removesuffix("Z"),
            interval=args.window_s,
            step=args.soap_step_s,
            output_step=args.soap_step_s,
        )
        payload["forces"] = {key: False for key in payload["forces"]}
        payload["spacecraft"]["angular_velocity"] = [0.0, 0.0, 0.0]
        payload = with_orbit_file(payload, prepared)
        # SOAP reads the installation's scientific tables. Keep this run's
        # input and output history beside the receipt selected by the user.
        inputs = (catalogue_root(default_root()) / "Files").resolve(strict=True)
        native_root = Path(mkdtemp(prefix="orbit-soap-", dir=args.output.parent))
        (native_root / "Files").symlink_to(inputs, target_is_directory=True)
        simulator = SoapSimulator(data_root=native_root, auto_update=False)
        result = SoapAdapter(simulator).run(
            SimulatorRequest(
                simulator="soap",
                operation="propagate",
                payload=payload,
                options={"timeout_seconds": args.timeout_s},
            )
        )
        evidence["native"] = result.to_dict()
        args.output.write_text(json.dumps(evidence, ensure_ascii=False, indent=2))
        if not result.ok:
            raise RuntimeError([i.to_dict() for i in result.issues])
        table = parse_table(Path(result.artifacts["ephemeris"]))
        origin = parse_timestamp(epoch_utc)
        offsets = np.array([(t - origin).total_seconds() for t in table.timestamps])
        positions, velocities = orbit.sample(orbit.offsets(epoch_utc, offsets))
        actual = np.array([table.column("coord_" + axis) for axis in "xyz"]).T * 1000.0
        actual_velocity = np.array([table.column("vel_" + axis) for axis in "xyz"]).T * 1000.0
        error_m = float(np.max(np.linalg.norm(actual - positions, axis=1)))
        speed_error = float(np.max(np.linalg.norm(actual_velocity - velocities, axis=1)))
        evidence["comparison"] = {
            "rows": len(offsets),
            "max_position_error_m": error_m,
            "max_velocity_error_m_s": speed_error,
            "native_timeline_end_s": float(offsets[-1]),
            "position_tolerance_m": 0.01,
            "velocity_tolerance_m_s": 1e-5,
        }
        args.output.write_text(json.dumps(evidence, ensure_ascii=False, indent=2))
        if error_m > 0.01 or speed_error > 1e-5 or abs(offsets[-1] - args.window_s) > 1e-5:
            raise RuntimeError("Native орбита не совпадает с подготовленной таблицей")
    print(
        json.dumps(
            {key: evidence.get(key) for key in ("candidate_count", "epoch_utc", "selected", "comparison")},
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--orbit", type=Path, default=catalogue_root(default_root()) / "Files/final_orbit370.txt"
    )
    parser.add_argument("--target", choices=tuple(TARGETS), default="M87")
    parser.add_argument("--search-start-utc", required=True)
    parser.add_argument("--search-end-utc", required=True)
    parser.add_argument("--max-mean-projection-m", required=True, type=float)
    parser.add_argument("--search-step-s", type=float, default=3600.0)
    parser.add_argument("--window-s", type=float, default=259200.0)
    parser.add_argument("--soap-step-s", type=float, default=1.0)
    parser.add_argument("--max-gap-s", type=float, default=3600.01)
    parser.add_argument("--candidate-index", type=int, default=0)
    parser.add_argument("--native", action="store_true")
    parser.add_argument("--timeout-s", type=float, default=600.0)
    parser.add_argument("--output", type=Path, default=Path("build/certification/svlbi-orbit-window.json"))
    main(parser.parse_args())
