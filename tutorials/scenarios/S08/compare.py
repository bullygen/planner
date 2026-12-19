import json
from planner.client.script import output_path, read_result


def compare(plan, execution, measurements, estimate, reference_plan, reference_execution,
            reference_measurements, reference_estimate, search):
    """Сравнить два исполнения одной программы. Разность равна рабочему значению минус опорное."""
    import json
    from planner.errors import PlannerError

    def commands(actions):
        fields = ('name', 'goal_id', 'kind', 'target_id', 'start_s', 'duration_s', 'resources', 'parameters')
        return [tuple(action[key] for key in fields) for action in actions]

    def screen(checked, twin, data, science):
        if checked['status'] != 'FEASIBLE' or not twin['success']:
            raise PlannerError('EXAMPLE_EXECUTION_FAILED', 'Для сравнения нужны два подтверждённых исполнения SOAP')
        identity = checked['checked_hash']
        if (not identity or twin['schedule']['checked_hash'] != identity or data['schedule_hash'] != identity
                or science['provenance']['schedule_hash'] != identity
                or science['provenance']['measurement_hash'] != data['provenance']['measurement_hash']):
            raise PlannerError('SUNSHADE_RESULTS_MISMATCH', 'План, исполнение, измерения и оценка должны относиться к одному опыту')
        if commands(twin['executed_actions']) != commands(checked['actions']):
            raise PlannerError('EXAMPLE_EXECUTION_FAILED', 'SOAP не подтвердил все команды плана')
        section = checked['scenario']['config']['soap_payload']['geometry']['polygons']['parameters'][1]
        peak = 'maximum_wheel_momentum_fraction'
        if twin['metric_units'].get(peak) != '1' or twin['metrics'].get(peak) is None:
            raise PlannerError('SUNSHADE_LOAD_MISSING', 'Нет безразмерной оценки нагрузки маховиков')
        row = next((sample for sample in twin['telemetry'] if 'torque_x' in sample), None)

        def vector(field, unit):
            keys = [field + '_' + axis for axis in 'xyz']
            if row is not None and all(twin['telemetry_units'].get(k) == unit and row.get(k) is not None for k in keys):
                return [row[k] for k in keys]

        metrics = science['metrics']
        result = {
            'Положение секции, м': section['position'],
            'Нормаль секции': section['normal'],
            load: twin['metrics'][peak],
            'Первый отсчёт SOAP, с': row['time_s'] if row else None,
            'Центр давления, м': vector('center_of_pressure', 'm'),
            'Момент, Н·м': vector('torque', 'N m'),
            'Записей измерений': len(data['records']),
            'Параметры определимы': metrics['identifiable'],
        }
        for key, title, unit in [('line_amplitude_sigma_jy', 'СКО амплитуды линии, Ян', 'Jy'),
                                 ('line_center_sigma_hz', 'СКО центра линии, Гц', 'Hz'),
                                 ('line_width_sigma_hz', 'СКО ширины линии, Гц', 'Hz'),
                                 ('worst_flux_sigma_jy', 'Наибольшее СКО потока, Ян', 'Jy')]:
            if key in metrics and science['metric_units'].get(key) == unit:
                result[title] = metrics[key]
        return result

    if (not plan['actions'] or commands(plan['actions']) != commands(reference_plan['actions'])
            or any(plan['scenario'][key] != reference_plan['scenario'][key] for key in ('epoch_utc', 'horizon_s'))):
        raise PlannerError('SUNSHADE_COMMANDS_MISMATCH', 'Для сравнения нужны одинаковые команды и интервалы')
    load = 'Пиковая доля кинетического момента маховиков'
    trial = screen(plan, execution, measurements, estimate)
    reference = screen(reference_plan, reference_execution, reference_measurements, reference_estimate)
    binding = plan['scenario']['provenance']['system_program']['binding_hash']
    if (search['provenance']['system_design']['binding_hash'] != binding
            or search['results']['objective_units'].get('wheel_peak') != '1'):
        raise PlannerError('SUNSHADE_SEARCH_MISMATCH', 'Нужен поиск L1 для рабочего мира по доле кинетического момента')
    report = {
        'Команд': len(plan['actions']),
        'Опорный экран': reference,
        'Рабочий экран': trial,
        'Изменение пиковой доли': trial[load] - reference[load],
        'Поиск L1': [{'Y, м': p['values']['right_y_m'], load: p['objectives']['wheel_peak']}
                     for p in search['results']['front']],
        'Ограничение модели': 'Контроль оптики выявил расхождение знака момента и направления ускорения. '
                             'Проверьте соглашения SOAP. Тепловой режим и взаимозатенение неизвестны.',
    }
    json.dumps(report, allow_nan=False)
    return report


if __name__ == "__main__":
    report = compare(
        plan=read_result('plan'),
        execution=read_result('execution'),
        measurements=read_result('measurements'),
        estimate=read_result('estimate'),
        reference_plan=read_result('reference_plan'),
        reference_execution=read_result('reference_execution'),
        reference_measurements=read_result('reference_measurements'),
        reference_estimate=read_result('reference_estimate'),
        search=read_result('search'),
    )
    output_path("report").write_text(
        json.dumps(report, ensure_ascii=False, allow_nan=False, indent=2), encoding="utf-8"
    )
