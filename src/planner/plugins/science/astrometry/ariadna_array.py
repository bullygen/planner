"""Несколько орбит через обычные последовательные вызовы полной ARIADNA.

Каждый вызов имеет один RASTRON и собственный SCF. Внешняя библиотека считает
станционные геоцентрические полиномы; здесь меняются только ключи участников.
Базы используют тот же PolynomialResult.baseline, без новой модели задержки.
"""
from copy import deepcopy
from pathlib import Path

from planner.errors import PlannerError
from planner.plugins.science.astrometry.ariadna import PolynomialResult
from planner.plugins.science.astrometry.ariadna_cfx import instant
from planner.plugins.science.spacecraft.ariadna_orbit import AriadnaSpaceProgram
from planner.ports.runtime_budget import check_budget


def _settings(program):
    """Общие настройки полной модели; допустимый шаг самой орбиты индивидуален."""
    config = program.configuration
    files = ({'file_refs': config['file_refs']} if 'file_refs' in config else
             {name: str(Path(config[name]).expanduser().resolve()) for name in ('ephemeris_path', 'eop_path')})
    return {**files,
            'block_s': config.get('block_s', 60.), 'degree': config.get('degree', 5),
            'sample_s': config.get('sample_s', 6.), 'tropo': config.get('tropo', True)}


def _native_identity(provenance):
    """Не объединять результаты, если общие файлы/модель изменились между вызовами."""
    return {key: deepcopy(provenance[key]) for key in (
        'model', 'upstream_commit', 'python_package', 'module', 'settings',
        'station_reference', 'baseline_convention', 'delay_unit', 'uvw_unit')} | {
        'inputs': {name: {key: entry[key] for key in ('sha256','size_bytes')}
                   for name, entry in provenance['inputs'].items() if name != 'orbit'}}


class AriadnaArrayProgram:
    """Общая программа сканов нескольких КА и необязательных наземных станций.

    Словарь programs связывает каждый component_id с его AriadnaSpaceProgram. У программ должны
    совпадать эпоха, источники, интервалы CFX, наземные станции и настройки
    модели. Различаются только орбиты и допустимый шаг их исходных отсчётов.
    Конструктор не запускает физику. calculate выполняет по одному полному
    внешнему вызову на КА; каждый сохраняет собственную орбиту и её покрытие.

    Сохраняется соглашение внешнего API: нуль накопленного хода бортовых часов
    в начале каждого общего скана. Реальные смещения часов и качество их
    калибровки этим классом не удостоверяются. Происхождение от совместного L3
    и доступность научных записей проверяет вызывающий научный модуль.
    """

    def __init__(self, programs):
        if (not isinstance(programs, dict) or len(programs) < 2
                or any(not isinstance(name,str) or not name.strip()
                       or not isinstance(program,AriadnaSpaceProgram) for name,program in programs.items())):
            raise PlannerError('DELAY_MODEL_ARRAY_CONFIG', 'Нужны именованные программы минимум двух аппаратов')
        self.programs = deepcopy(programs)
        first = next(iter(self.programs.values()))
        self.epoch = first.program.epoch.copy()
        self.source_names = deepcopy(first.program.source_names)
        self.ground_names = deepcopy(first.program.station_names)
        if set(programs) & set(self.ground_names):
            raise PlannerError('DELAY_MODEL_ARRAY_CONFIG', 'Имена бортов и наземных станций должны различаться')
        for program in self.programs.values():
            if (program.program.cfx != first.program.cfx
                    or program.program.epoch != self.epoch
                    or program.program.source_names != self.source_names
                    or program.program.station_names != self.ground_names
                    or _settings(program) != _settings(first)):
                raise PlannerError('DELAY_MODEL_ARRAY_CONTEXT',
                    'Для разности станционных задержек нужны общие источники, сканы, эпоха, станции и настройки ARIADNA')
        self.provenance = None
        self.system_execution = None

    @classmethod
    def from_system(cls, planner, execution, *, input_refs, configuration, observation_ids=None, ground_participants=None):
        """Подготовить космос–космос по сохранённым исполнениям одного общего опыта.

        input_refs задаёт список бортовых входов или словарь имён участников
        с именами входов в качестве значений.
        configuration задаёт общие файлы, шаги и параметры CFX. Наземные
        антенны перечисляются в ground_participants с именем нативного входа и station_id.
        Используются координаты антенны, которая исполнила те же сканы.
        Выбираются полностью исполненные общие наблюдения, а локальные ID
        источников переводятся в ID компонентов. Доставка/шум/калибровка
        научных записей этим методом не оцениваются.
        """
        from planner.runtime.system_science import iter_system_executions
        from planner.domain.simulation.science import science_identity
        ground_participants = {} if ground_participants is None else ground_participants
        if (not isinstance(ground_participants,dict) or not isinstance(configuration,dict)
                or not isinstance(configuration.get('stations'),dict) or set(configuration['stations'])!=set(ground_participants)):
            raise PlannerError('DELAY_MODEL_ARRAY_CONFIG', 'Станционные параметры CFX требуются именно для выбранных наземных участников')
        if any(not isinstance(row,dict) or any(not isinstance(row.get(k),str) or not row[k] for k in ('input_ref','station_id'))
               for row in ground_participants.values()):
            raise PlannerError('DELAY_MODEL_ARRAY_CONFIG','Для наземной антенны нужны input_ref и station_id')
        common = planner.materialize(execution)
        from planner.domain import TwinRunResult
        from planner.plugins.experiment.design.programs import SYSTEM_SCENARIO
        if not isinstance(common,TwinRunResult) or common.schedule.scenario.scenario!=SYSTEM_SCENARIO:
            raise PlannerError('SYSTEM_SCIENCE_CONTEXT','Требуется исполнение составной программы')
        available = {action.goal_id:action for action in common.executed_actions if action.kind=='system_observation'}
        ids = list(available) if observation_ids is None else observation_ids
        if (not isinstance(ids,(list,tuple)) or not ids or any(not isinstance(key,str) or key not in available for key in ids)
                or len(set(ids))!=len(ids)):
            raise PlannerError('DELAY_MODEL_ARRAY_OBSERVATIONS', 'Нужны ID полностью исполненных общих наблюдений')
        selected = [available[key] for key in ids]
        ground_stations, ground_sources = {}, {}
        if ground_participants:
            from planner.physics.astrometry.geometry import source_coordinates
            refs = sorted({row['input_ref'] for row in ground_participants.values()})
            for name, native, mapping in iter_system_executions(planner, common, input_refs=refs):
                scene = native.schedule.scenario
                stations = {s['station_id']:s for s in scene.config.get('stations',[])}
                catalogue = {s['source_id']:s for s in scene.config.get('sources',[])}
                confirmed = {a.goal_id:a for a in native.executed_actions if a.kind=='science_scan'}
                for aperture, specification in ground_participants.items():
                    if specification['input_ref']!=name:
                        continue
                    sid = specification['station_id']
                    if scene.scenario!='antennaarray' or sid not in stations:
                        raise PlannerError('DELAY_MODEL_ARRAY_CONTEXT','Не найдено исполнение выбранной наземной антенны',station=sid)
                    ground_stations[aperture]=deepcopy(stations[sid])
                    for action in selected:
                        names=mapping.get(action.goal_id,[])
                        scan=confirmed.get(names[0]) if len(names)==1 else None
                        if (scan is None or sid not in scan.resources or scan.start_s!=action.start_s
                                or scan.duration_s!=action.duration_s or scan.target_id not in catalogue):
                            raise PlannerError('DELAY_MODEL_ARRAY_OBSERVATIONS','Станция не исполнила тот же общий скан',station=sid)
                        coords=source_coordinates(catalogue[scan.target_id])
                        if ground_sources.setdefault(action.target_id,coords)!=coords:
                            raise PlannerError('DELAY_MODEL_ARRAY_CONTEXT','Не совпадают направления станционных фазовых центров')
        programs = {}
        aliases = {}
        if isinstance(input_refs, dict):
            if any(not isinstance(ref, str) for ref in input_refs.values()):
                raise PlannerError('SYSTEM_SCIENCE_INPUTS', 'Укажите имена входов аппаратов')
            aliases = {ref:key for key, ref in input_refs.items()}
            input_refs = list(input_refs.values())
        for name,native,mapping in iter_system_executions(planner,common,input_refs=input_refs):
            catalogue = {row['source_id']:row for row in native.schedule.scenario.config.get('sources',[])}
            actions,sources = [],{}
            for action in selected:
                ids = mapping.get(action.goal_id,[])
                matches = [row for row in native.executed_actions if row.goal_id in ids]
                if (len(ids)!=1 or len(matches)!=1 or matches[0].start_s!=action.start_s
                        or matches[0].duration_s!=action.duration_s or matches[0].target_id not in catalogue):
                    raise PlannerError('DELAY_MODEL_ARRAY_OBSERVATIONS',
                        'Каждый борт должен исполнить выбранный общий скан с теми же временем и длительностью', input_ref=name)
                source = catalogue[matches[0].target_id]
                if action.target_id in sources and sources[action.target_id] != source:
                    raise PlannerError('DELAY_MODEL_ARRAY_CONTEXT', 'Один общий источник получил разные определения')
                if ground_sources and ground_sources[action.target_id] != source_coordinates(source):
                    raise PlannerError('DELAY_MODEL_ARRAY_CONTEXT','Направления фазовых центров КА и земли различаются')
                sources[action.target_id] = deepcopy(source)
                local = matches[0].clone()
                local.name,local.target_id = action.name,action.target_id
                actions.append(local)
            programs[aliases.get(name, name)] = AriadnaSpaceProgram(native,actions,configuration=configuration,sources=sources,
                                                  station_members={action.name:list(ground_stations) for action in actions},
                                                  ground_stations=ground_stations,
                                                  artifact_store=planner.artifact_store, project_id=planner.project.name)
        result = cls(programs)
        result.system_execution = {'name':common.name,'identity':science_identity(common),
            'input_refs':list(input_refs),'ground_participants':deepcopy(ground_participants),'observation_ids':[action.goal_id for action in selected],
            'record_availability_checked':False}
        return result

    def calculate(self):
        """Получить полиномы в едином геоцентрическом соглашении внешней модели.

        Наземные полиномы сохраняются один раз; их совпадение во всех вызовах
        проверяется. Частичный набор станций при отказе одного вызова не выдаётся.
        """
        self.provenance = None
        stations, native_calls, identity, ground = {}, {}, None, None
        for name, program in self.programs.items():
            check_budget()
            result = program.calculate()
            provenance = program.provenance
            current = _native_identity(provenance)
            if (provenance['station_reference'] != 'geocentre'
                    or provenance['baseline_convention'] != 'station_b_minus_station_a'
                    or provenance['delay_unit'] != 's' or provenance['uvw_unit'] != 's'):
                raise PlannerError('DELAY_MODEL_ARRAY_REFERENCE', 'Несовместимое соглашение станционных полиномов')
            if identity is not None and current != identity:
                raise PlannerError('DELAY_MODEL_ARRAY_INPUT_CHANGED', 'Общие входы ARIADNA изменились между расчётами бортов')
            identity = current
            expected = {'RASTRON', *self.ground_names.values()}
            if set(result.stations) != expected:
                raise PlannerError('DELAY_MODEL_ARRAY_RESULT', 'Полная модель вернула другой состав станций')
            current_ground = {key: result.stations[api_name] for key,api_name in self.ground_names.items()}
            if ground is not None and ground != current_ground:
                raise PlannerError('DELAY_MODEL_ARRAY_REFERENCE', 'Наземные результаты разных вызовов не совпали')
            ground = deepcopy(current_ground)
            stations[name] = deepcopy(result.stations['RASTRON'])
            native_calls[name] = deepcopy(provenance)
        stations.update(ground)
        self.provenance = {
            'model': 'Interferometer_Delay_Model', 'station_reference': 'geocentre',
            'baseline_convention': 'station_b_minus_station_a', 'delay_unit': 's', 'uvw_unit': 's',
            'spacecraft_ids': list(self.programs), 'ground_station_ids': list(self.ground_names),
            'source_names': deepcopy(self.source_names), 'native_calls': native_calls,
            'clock_anchor': 'native_zero_accumulated_space_clock_at_common_scan_start',
            'combination': 'native_station_polynomials_separate_orbits_common_cfx',
            **({'system_execution':deepcopy(self.system_execution)} if self.system_execution is not None else {}),
        }
        return PolynomialResult(stations, deepcopy(self.provenance))

    def baseline(self, result, source_id, station_a, station_b, time_s):
        """Прочитать b−a в секундах: космос–космос, космос–Земля либо Земля–Земля."""
        if self.provenance is None or result.provenance != self.provenance:
            raise PlannerError('DELAY_MODEL_ARRAY_RESULT', 'Результат не принадлежит этому общему расчёту')
        if source_id not in self.source_names:
            raise PlannerError('DELAY_MODEL_SOURCE', 'Источник отсутствует в общей программе')
        mjd, utc, _, _ = instant(self.epoch, time_s)
        return result.baseline(station_a, station_b, self.source_names[source_id], mjd=mjd, utc=utc)
