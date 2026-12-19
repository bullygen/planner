# Учебный радиотелескоп: орбитальное состояние, маховики, геометрия SOAP и ресурсы.
# Начало задано по UTC. Интервал расчёта, шаг интегрирования и период
# записи телеметрии указаны в секундах. Сетку планирования задаёт L2.
# Геоцентрическое инерциальное состояние: x,y,z в km; vx,vy,vz в km/s.
# Начальная ориентация корпуса: кватернион [w,x,y,z], единичная норма.
# Программа наблюдений ниже может явно заменить его наведением на цель.
# angular_velocity. rad/s в осях корпуса.
# inertia_tensor. Главные моменты, kg*m^2.
# mass. Масса аппарата в сборе, кг.
# Плоские поверхности в осях корпуса: центры в m относительно центра
# масс, единичные нормали, площади в m^2. Оптические коэффициенты
# reflectivity/specularity безразмерны и не являются КПД батареи.
# Две панели: rai задаёт ось поворота SOAP (0=X, 1=Y, 2=Z; -1=неподвижна).
# Это геометрия для сил/моментов излучения. Электрический баланс
# определяется отдельными, явно заданными параметрами resources.
# Одна запись parameters описывает пирамиду из четырёх маховиков.
# Углы установки — deg; инерция ротора — kg*m^2; масса — kg.
# initial_speed. Четыре скорости, rad/s.
# speed_limit. rad/s; предел момента H=Izz*speed_limit.
# dump_speed. dH/dt при разгрузке и разгоне: N*m, несмотря на название *_speed.
# Ноль не означает выключение привода; задавайте параметры явно.
# control_order. Маховики; второй орган выключен.
# Команды stop/scan/slew/dump задаются программой опыта отдельно.
# Штатные имена таблиц установленного SOAP: поле Земли, ориентация Земли,
# секунды координации, эфемериды, гравитационные константы и магнитное поле.
# Имена радиоканалов и их RF/IF границы заданы в этом опыте явно.
# RF в GHz; максимальная мгновенная полоса в Hz, не частота отсчётов.
# Параметры питания, накопителей, тепловой модели и топлива:
# battery: заряд/ёмкость/резерв в Ah, напряжение в V, КПД безразмерны;
# storage: ёмкости в byte, mapping связывает полосы приёмников с накопителями;
# formatter/base_power_w: мощности в W; числа здесь — явные допущения примера;
# solar_array: эффективная электрическая площадь 8.17 m^2 задана отдельно
# от геометрических панелей SOAP; для своего аппарата согласуйте эти входы.
# thermal: температуры K, теплоёмкость J/K, площадь радиатора m^2, потоки W;
# initial_propellant_kg/propellant_reserve_kg: начальная масса и резерв топлива.
# cryogenic_receiver_groups. Явная зависимость этих каналов от охлаждения.
# Полоса 1 MHz разбита на 32 канала. У крайних каналов нет обоих соседей.
# Оба источника имеют заданные синтетические потоки. Разные направления
# требуют проверки фактического манёвра SOAP между экспозициями.
# Источник определяет направление. Смонтированный прибор задаёт единую
# схему записи и допуск наведения для всех экспозиций программы мира.
# Начальное состояние и связь с общим OFF задаются до расчёта.
# Поворот от OFF к ON рассчитывает SOAP из фактического состояния.
# Следующие условия относятся к программе ON/OFF при включённых разгрузках.
# После первой разгрузки давление света и гравитационный момент
# продолжают менять момент маховиков между наблюдениями.
# Начальное состояние из soap_configuration — покой. Измеряем накопление
# при разгоне, торможении и удержании под внешними моментами в самом опыте.
# Снять общий OFF первым, затем один раз навестись на источник.
# Две научные экспозиции разделены разгрузкой и восстановлением наведения.
# Очерёдность нужна для измерения влияния разгрузки между двумя ON.
# Смежность уже задана dump_and_stabilize.
# Координата центра правой секции в связанной системе корпуса.
# L1 двигает тот же центр в пределах допустимого семейства. Все прочие
# поля, цели и окна берутся из закреплённого исходного мира.
# Внешний цикл сравнивает бюджеты поиска. Внутренний NSGA меняет положение секции.
# При равном выигрыше относительно опорного экрана предпочитаем меньший бюджет.
# Грань в ЦМ задаёт ненулевую освещённую площадь и имеет нулевое плечо.
# В этом контроле установлена одна пирамида одинаковых роторов. SOAP
# прибавляет их массу к spacecraft.mass при чтении control_systems.
# S=1361 W/m² на 1 а.е.; эталон — момент на тело в правой системе.
# Численный контроль короткого шага, геометрия эталона задана на эпоху.
# Поглощающая площадка в ЦМ вносит ещё SA/c в силу. Для пары силовые вклады складываются.
# В конструкторе этот же вызов готовит переносимые научные входы проекта.
# Синтетическая чувствительность, постоянный поток и отклик каналов.
# Задать экспозиции по 4 s и запись 0,5 MB/s. Вариант ON/OFF содержит два ON и общий OFF.
#
# seed сохраняется в задаче. Динамика исполняется внешней SOAP только при
# последующем вызове планирования или моделирования, а не этой фабрикой.

from copy import deepcopy
from astropy import units as u
from planner import World


def make_world():
    world = World.draft('screen-trial', inputs=world_inputs(), source=__file__)
    world.settings(
        system_id='Телескоп с двухсекционным экраном',
        epoch_utc='2014-08-23T08:29:43.000Z',
        horizon_s=88.0,
    )
    world.use(
        'telescope.py',
        model_name='telescope-trial',
        panel_position_m=[-1.025, 4.0, 0.0],
        panel_normal=[-1.0, 0.0, 0.0],
        exposure=4.0 * u.s,
    )
    world.place()
    world.place(
        instrument='radiometer',
        on='spacecraft',
    )
    world.place(source='synthetic-point')
    world.place(source='reference-direction')
    world.observe_goals(
        goals=['point-0', 'point-1', 'point-2'],
        instrument_ids=['radiometer'],
    )
    world.settings(
        optimization={
            'engine': 'nsga',
            'mode': 'pareto',
            'parameters': {'generations': 1, 'population': 4},
            'repair_limit': 0,
            'variables': [
                {
                    'bounds': [2.0, 4.0],
                    'name': 'right_y_m',
                    'step': 2.0,
                    'targets': [
                        {
                            'input_ref': 'telescope-trial',
                            'path': [
                                'scenario',
                                'config',
                                'soap_payload',
                                'geometry',
                                'polygons',
                                'parameters',
                                1,
                                'position',
                                1,
                            ],
                        },
                    ],
                },
            ],
        },
    )
    return world


def world_inputs():
    return {
        'calibrations': {
            'tutorial-radiometer': {
                'registry': {
                    'configuration_id': 'tutorial-radiometer',
                    'registry_id': 'tutorial-radiometer',
                    'revision': 1,
                    'schema_version': 'parameter-registry-1.0',
                },
                'defaults': {
                    'confirmation_ref': None,
                    'coverage': ['tutorial-radiometer'],
                    'retrieval_date': '2026-11-22',
                    'source_kind': 'synthetic',
                    'source_url_or_ref': 'declared-radiometer-example',
                },
                'parameters': {
                    'sefd': {'label': 'sefd', 'quantity': 'flux_density', 'unit': 'Jy'},
                    'bandwidth': {'label': 'bandwidth', 'quantity': 'frequency', 'unit': 'Hz'},
                    'polarizations': {'label': 'polarizations', 'quantity': 'count', 'unit': '1'},
                    'efficiency': {'label': 'efficiency', 'quantity': 'dimensionless', 'unit': '1'},
                    'flux': {'label': 'flux', 'quantity': 'flux_density', 'unit': 'Jy'},
                    'reference_flux': {'label': 'reference_flux', 'quantity': 'flux_density', 'unit': 'Jy'},
                    'amplitude': {'label': 'amplitude', 'quantity': 'flux_density', 'unit': 'Jy'},
                    'center': {'label': 'center', 'quantity': 'frequency', 'unit': 'Hz'},
                    'sigma': {'label': 'sigma', 'quantity': 'frequency', 'unit': 'Hz'},
                    'source_slope': {'label': 'source_slope', 'quantity': 'flux_density', 'unit': 'Jy'},
                    'reference_slope': {'label': 'reference_slope', 'quantity': 'flux_density', 'unit': 'Jy'},
                },
            },
        },
        'precedence': {
            'point-2': {
                'point-0': {'kind': 'hard', 'name': 'reference-before-point-0'},
                'point-1': {'kind': 'hard', 'name': 'reference-before-point-1'},
            },
        },
        'model_headers': {
            'telescope-trial': {
                'model': {
                    'provenance': {
                        'instrument_inputs': 'receiver-frame line and linear continua, synthetic thermal noise',
                        'production_configuration': False,
                        'purpose': 'sunshade_geometry',
                        'screen': {
                            'base_source_sha256': '8354c6dcb3a59adb8f09fa130b969606a6e050e7abf377691c9c08b9adc96f14',
                            'generator': 'trial_geometry',
                            'source_sha256': '90b284e10b33845fdf46c669f5ffc43dd0609957c401c74b29b5167565881d38',
                        },
                    },
                },
                'scenario': {
                    'name': 'spacecraft-demo',
                    'goal_reference_fields': {
                        'batch_anchor_goal_id': 'one',
                        'calibrates_goal_id': 'one',
                        'calibrates_goal_ids': 'many',
                        'calibration_goal_id': 'one',
                        'dump_goal_id': 'one',
                        'hold_for': 'one',
                        'service_goal_id': 'one',
                        'services_goal_id': 'one',
                        'stabilization_goal_id': 'one',
                        'transition_to': 'one',
                    },
                },
                'profile': {'name': 'spacecraft'},
                'collection': {'name': 'spacecraft-demo-goals'},
                'configuration': {'radiometer': 'single-dish-radiometry-1.0'},
            },
        },
    }


if __name__ == "__main__":
    world = make_world()
