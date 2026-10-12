"""Antennaarray: графики сохранённой науки; нет solver, L3 и повторной генерации.

ECDF ансамбля хранится отдельно от samples и загружается по собственному
artifact ref. Неопределённая информация Фишера/σ остаётся пропуском на графике.
"""

import numpy as np

from mission_planner.errors import PlannerError


SCIENCE_PLOTS = {'eop_information', 'eop_fisher', 'antenna_progress', 'antenna_scan_counts',
                 'antenna_sources', 'antenna_time', 'antenna_sky', 'antenna_participation', 'antenna_coverage_time'}


def error_distribution_data(entity):
    """Выбрать отдельную ECDF из EnsembleResult, PlanEvaluation или raw mapping."""
    if isinstance(entity, dict) and entity.get('schema') == 'eop-error-ecdf-1.0':
        return entity
    summary = getattr(entity, 'robustness', None) or getattr(entity, 'summary', None) or {}
    report = summary.get('inference', {}).get('error_distributions', {})
    if report.get('schema') != 'eop-error-ecdf-1.0':
        raise PlannerError('PLOT_EMPTY', 'Выберите ансамбль с сохранёнными распределениями ошибок ПВЗ')
    return report


def plot_subject(entity, kind):
    """Выбрать нужный малый объект ДО materialize, без попутной telemetry/samples."""
    if kind == 'eop_errors':
        return error_distribution_data(entity)
    if kind in SCIENCE_PLOTS:
        return getattr(entity, 'science', None) or entity
    return entity


def draw_information(figure, axis, entity, kind):
    """Показать causal prefix GLS, включая явно заданный prior и nuisance."""
    science = getattr(entity, 'science', None) or entity
    information = getattr(science, 'inference', {}).get('information_accumulation', {})
    curve = information.get('curve', [])
    if not curve:
        raise PlannerError('PLOT_EMPTY', 'Нужна научная оценка с сохранённой временной кривой ПВЗ')
    time = [r['time_s'] for r in curve]
    if kind == 'eop_fisher':
        if not any(r.get('fisher_logdet_scaled') is not None for r in curve):
            raise PlannerError('PLOT_EMPTY', 'Нет идентифицируемой информации ПВЗ; проверьте геометрию и prior')
        axis.step(time, [np.nan if r.get('fisher_logdet_scaled') is None else r['fisher_logdet_scaled'] for r in curve], where='post')
        axis.set(xlabel='Время завершения сканов от эпохи, с', ylabel='ln det F эффективной ПВЗ, scaled',
                 title='Накопленная информация ПВЗ: полный covariance, nuisance и заданный prior')
        return
    thresholds = information.get('thresholds', {})
    names = [('sigma_xp_rad', 'Полюс xp', 'rad'), ('sigma_yp_rad', 'Полюс yp', 'rad'), ('sigma_ut1_s', 'UT1', 's')]
    if thresholds:
        for key, label, unit in names:
            axis.step(time, [r['sigma'][key]/thresholds[key] if r.get('sigma') else np.nan for r in curve], where='post', label=label)
        axis.axhline(1., color='#a24b24', linestyle='--', label='Заданный предел')
        axis.set(xlabel='Время завершения сканов от эпохи, с', ylabel='σ / заданная предельная σ', title='Точность ПВЗ с учётом covariance и prior')
        axis.legend()
    else:
        axis.remove()
        axes = figure.subplots(3,1,sharex=True)
        for row, (key,label,unit) in zip(axes,names):
            row.step(time, [r['sigma'][key] if r.get('sigma') else np.nan for r in curve], where='post')
            row.set_ylabel(f'σ {label}, {unit}'); row.grid(alpha=.16)
        axes[0].set_title('Точность ПВЗ; целевые пороги не заданы')
        axes[-1].set_xlabel('Время завершения сканов от эпохи, с')


def draw_progress(figure, axis, entity, kind):
    """Сканы считаются один раз; delays — по пригодным L4 записям."""
    science = getattr(entity, 'science', None) or entity
    report = getattr(science, 'inference', {}).get('observation_progress') or getattr(entity, 'arrays', {}).get('observation_progress', {})
    if report.get('schema_version') != 'antenna-progress-1.0' or not report.get('scans'):
        raise PlannerError('PLOT_EMPTY', 'Нужна научная оценка с хронологией исполненных сканов')
    rows=report['scans']; times=[r['end_s'] for r in rows]
    if kind == 'antenna_time':
        curve=report.get('network_time',[])
        if not curve:raise PlannerError('PLOT_EMPTY','Нет сохранённой кривой занятости сети')
        for key,label in [('busy_s','Занятость'),('idle_s','Вне подтверждённой занятости'),('science_s','Наблюдения с данными')]:
            axis.plot([r['time_s'] for r in curve],[r[key] for r in curve],label=label)
        axis.set(xlabel='Время от эпохи, с',ylabel='Накопленная длительность, с',title='Время сети по подтверждённым действиям L3');axis.legend()
    elif kind == 'antenna_sources':
        sources=sorted({r['source_id'] for r in rows})
        for row in rows:
            axis.barh(sources.index(row['source_id']), row['end_s']-row['start_s'], left=row['start_s'],
                      color='#157a87' if row['successful'] else '#a63735', height=.6)
        from matplotlib.patches import Patch
        axis.legend(handles=[Patch(color='#157a87',label='Есть пригодные задержки'),Patch(color='#a63735',label='Нет пригодных данных')])
        axis.set(yticks=range(len(sources)),yticklabels=sources,xlabel='Время от эпохи, с',title='Наблюдения источников; сканы без данных во времени плана')
    elif kind == 'antenna_scan_counts':
        axis.plot(times,[len(r['station_ids']) for r in rows],'o',label='Назначено станций в скане')
        axis.plot(times,[r['baseline_delays'] for r in rows],'x',label='Получено базовых задержек')
        axis.set(xlabel='Время завершения скана, с',ylabel='Количество',title='Состав и измерения каждого скана');axis.legend()
    else:
        x=[0.,*times,report['horizon_s']]
        for values,label in (([1]*len(rows),'Запланированные сканы'),([int(r['successful']) for r in rows],'Сканы с данными'),
                             ([r['baseline_delays'] for r in rows],'Базовые задержки'),([int(not r['successful']) for r in rows],'Сканы без данных')):
            y=np.cumsum(values).tolist()
            axis.step(x,[0.,*y,y[-1]],where='post',label=label)
        axis.set(xlabel='Время завершения скана, с',ylabel='Накопленное количество',title='Наблюдения; отсутствие данных не означает отказ привода');axis.legend()


def draw_errors(figure, axis, entity):
    """Взвешенная эмпирическая CDF без histogram bins/нового Monte Carlo."""
    report=error_distribution_data(entity)
    parameters=report.get('parameters', {})
    keys=[('xp_rad','Полюс xp','rad'),('yp_rad','Полюс yp','rad'),('ut1_s','UT1','s')]
    if not all(key in parameters for key,_,_ in keys):
        raise PlannerError('PLOT_EMPTY', 'Нет сохранённых идентифицируемых ошибок xp, yp, UT1 с физическими единицами')
    axis.remove(); axes=figure.subplots(1,3,sharey=True)
    for row,(key,label,unit) in zip(axes,keys):
        values=parameters[key]; x=np.asarray(values['errors']); p=np.asarray(values['cumulative_probability'])
        if (values['unit'] != unit or x.ndim != 1 or not len(x) or x.shape != p.shape or not np.isfinite([x,p]).all()
                or np.any(np.diff(x)<=0) or np.any(np.diff(p)<0) or np.any(p<=0) or np.any(p>1) or p[-1]!=1.):
            raise PlannerError('EOP_ENSEMBLE_INVALID', 'Повреждены величины/единицы сохранённого распределения')
        row.step(np.r_[x[0],x],np.r_[0.,p],where='post')
        row.set(xlabel=f'Ошибка {label}, {unit}',ylim=(0.,1.02));row.grid(alpha=.16)
    axes[0].set_ylabel('Условная накопленная доля')
    figure.suptitle(f"Ошибки ПВЗ: масса идентифицируемых решений {report['identifiable_probability_mass']:.3g}; реализаций {report['sample_count']}")


def draw_retention(figure, axis, entity):
    """Сохранение науки по заданным recovery cases; null никогда не рисуется нулём."""
    summary=getattr(entity,'summary',None) or getattr(entity,'robustness',{})
    rows=getattr(entity,'samples',None) or summary.get('samples',[])
    if summary.get('schema')!='antenna-recovery-1.0' or not rows:
        raise PlannerError('PLOT_EMPTY','Выберите результат оценки восстановления с сохранёнными событиями')
    for index,row in enumerate(rows):
        value=row.get('science_retention')
        if value is None:
            axis.annotate('Не определено',(index,0),rotation=90,va='bottom',ha='center')
        elif type(value) not in (int,float) or not np.isfinite(value) or value<0:
            raise PlannerError('RECOVERY_METRIC_INVALID','Нужно конечное неотрицательное отношение информации')
        else:axis.bar(index,value,color='#157a87')
    axis.set(xticks=range(len(rows)),xticklabels=[r['case'] for r in rows],ylabel='det F после / det F до',
             title='Сохранение информации ПВЗ по событиям; это не вероятность')
    axis.tick_params(axis='x',labelrotation=25)
