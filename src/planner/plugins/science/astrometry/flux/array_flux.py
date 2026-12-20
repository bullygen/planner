"""Fit unresolved source fluxes and shared station nuisance parameters to complex visibilities."""
import math

import numpy as np
from scipy.constants import c
from scipy.optimize import least_squares

from planner.domain import ScienceEvaluation
from planner.errors import PlannerError
from planner.plugins.experiment.design.programs import SYSTEM_SCENARIO
from planner.plugins.science.astrometry.flux.array_visibility import FORMAT, configuration, station_scales
from planner.ports.runtime_budget import check_budget
from planner.ports.schema import finite_number
from planner.runtime.engines.implementation import engine_spec


class ArrayFluxEngine:
    SCENARIOS = (SYSTEM_SCENARIO,)
    IMPLEMENTATION_PACKAGES = ('scipy','numpy')
    IMPLEMENTATION_FILES = {'station_model':'array_visibility.py'}

    def __init__(self):
        self.spec = engine_spec(type(self),'science','array_point_flux', shared_station_errors=True,
            world_model={'title':'Поток точечного источника',
                'description':'Совместная оценка потока по комплексным видностям и записям калибратора.'})

    def infer(self, data):
        if data.provenance.get('format_id') != FORMAT:
            raise PlannerError('ARRAY_VISIBILITY_DATASET','Требуются совместные комплексные видности')
        cfg = configuration(data.scenario,generating=False)
        rows = data.records
        seen = set()
        for r in rows:
            if not isinstance(r,dict):
                raise PlannerError('ARRAY_VISIBILITY_DATASET','Нужна запись видности')
            a,b = r.get('station_a'),r.get('station_b')
            key = (r.get('observation_id'),a,b,r.get('start_s'),r.get('end_s'),r.get('frequency_hz'),r.get('polarization'))
            if (not all(isinstance(x,str) and x for x in (a,b,key[0],key[-1],r.get('target_id')))
                    or a>=b or a not in cfg['participants'] or b not in cfg['participants']
                    or r['target_id'] not in cfg['point_sources'] or r.get('role')!=cfg['point_sources'][r['target_id']]['role']
                    or key[0] not in cfg['observation_ids'] or any(type(r.get(k)) not in (int,float) or not math.isfinite(r[k])
                        for k in ('visibility_real','visibility_imag','sigma_visibility','frequency_hz','available_at_s','start_s','end_s'))
                    or r['start_s']>=r['end_s'] or r['end_s']>r['available_at_s'] or r['frequency_hz']<=0 or r['sigma_visibility']<=0 or r['available_at_s']>cfg['as_of_s']
                    or not isinstance(r.get('direction_icrf'),list) or len(r['direction_icrf'])!=3
                    or any(not finite_number(v) for v in r['direction_icrf'])
                    or not math.isclose(math.hypot(*r['direction_icrf']),1.,abs_tol=1e-10,rel_tol=0) or key in seen):
                raise PlannerError('ARRAY_VISIBILITY_DATASET','Нарушены контракт источника, базы, шума, времени или идентичности записи')
            receipts = r.get('receipts')
            if (not isinstance(receipts,dict) or set(receipts)!={a,b}
                    or any(not isinstance(v,dict) or v.get('status')!='DELIVERED' or type(v.get('received_at_s')) not in (int,float)
                           or not math.isfinite(v['received_at_s']) for v in receipts.values())
                    or max(v['received_at_s'] for v in receipts.values())!=r['available_at_s']
                    or r.get('receiver_id')!=cfg['receiver_id']):
                raise PlannerError('ARRAY_VISIBILITY_DATASET','Квитанции пары не подтверждают доступность видности')
            if 'processing' in cfg and (r.get('correlation_ready_s')!=r['available_at_s']+cfg['processing']['correlation_latency_s']
                                        or r['correlation_ready_s']>cfg['as_of_s']):
                raise PlannerError('ARRAY_VISIBILITY_DATASET','Видность не готова к выбранному моменту')
            seen.add(key)
        targets = sorted({r['target_id'] for r in rows if r['role']=='science'})
        calibrators = sorted({r['target_id'] for r in rows if r['role']=='calibrator'})
        result = ScienceEvaluation(name='point-source-fit', fidelity='synthetic',
            metrics={'visibility_count':len(rows)},metric_units={'visibility_count':'1'},
            provenance={'engine':self.spec.clone(), 'dataset_ref':data.name,'schedule_hash':data.schedule_hash},
            applicability=['Неразрешённые источники в фазовом центре; постоянные станционные ошибки в пределах сеанса.',
                           'Неопределённости локально линеаризованы при заданном тепловом шуме и априорных ошибках станций.'])
        if not targets or not calibrators:
            result.inference = {'status':'0182_CALIBRATION_MISSING' if targets else 'NO_SCIENCE_DATA',
                                'calibrators':calibrators,'science_targets':targets}
            return result
        result_ready = max(r['correlation_ready_s'] for r in rows)+cfg['processing']['fit_latency_s'] if 'processing' in cfg else None
        if result_ready is not None and result_ready>cfg['as_of_s']:
            result.inference = {'status':'PROCESSING_PENDING','result_ready_s':result_ready}
            return result
        refs = sorted(cfg['participants'])
        scales = {s:station_scales(cfg['participants'][s]) for s in refs}
        parameters = [(s,k) for s in refs for k,scale in enumerate(scales[s]) if scale>0]
        columns = {par:i+len(targets) for i,par in enumerate(parameters)}
        # One shared column per station/error, independent of the number of incident baselines.
        design = np.zeros((len(rows),len(targets)+len(parameters)),dtype=complex)
        amplitude = np.ones(len(rows))
        observed = np.array([complex(r['visibility_real'],r['visibility_imag']) for r in rows])
        sigma = np.array([r['sigma_visibility'] for r in rows])
        for i,r in enumerate(rows):
            if r['role']=='calibrator':
                amplitude[i] = cfg['point_sources'][r['target_id']]['flux_jy']
            else:
                design[i,targets.index(r['target_id'])] = 1.
            omega = 2*math.pi*r['frequency_hz']
            for ref,sign in [(r['station_a'],-1.),(r['station_b'],1.)]:
                coefficients = [1., sign*1j, sign*1j*omega, *(-sign*1j*omega*np.array(r['direction_icrf'])/c)]
                for k,coef in enumerate(coefficients):
                    if (ref,k) in columns:
                        design[i,columns[ref,k]] = coef*scales[ref][k]
        nf = len(targets)
        prior = np.eye(design.shape[1])[nf:]
        def residual(x):
            check_budget()
            delta = (amplitude*np.exp(design@x)-observed)/sigma
            return np.r_[delta.real,delta.imag,x[nf:]]
        def jacobian(x):
            weighted = (amplitude*np.exp(design@x)/sigma)[:,None]*design
            return np.vstack([weighted.real,weighted.imag,prior])
        x0 = np.zeros(design.shape[1])
        for i,target in enumerate(targets):
            x0[i] = np.log(max(float(np.median([abs(v) for v,r in zip(observed,rows) if r['target_id']==target])),
                               np.finfo(float).tiny))
        fit = least_squares(residual,x0,jac=jacobian)
        if not fit.success or not np.isfinite(fit.x).all():
            raise PlannerError('ARRAY_FLUX_FIT_FAILED','Оценка параметров не сошлась')
        data_jac = fit.jac[:2*len(rows)]
        rank = int(np.linalg.matrix_rank(data_jac))
        nuisance_rank = int(np.linalg.matrix_rank(data_jac[:,nf:])) if parameters else 0
        _,singular,vh = np.linalg.svd(fit.jac,full_matrices=False)
        if singular[-1] <= singular[0]*max(fit.jac.shape)*np.finfo(float).eps:
            result.inference = {'status':'SINGULAR','data_rank':rank}
            return result
        covariance = (vh.T/singular**2)@vh
        flux = np.exp(fit.x[:nf])
        flux_cov = covariance[:nf,:nf]*np.outer(flux,flux)
        result.metrics.update(flux_jy=dict(zip(targets,flux.tolist())),
                              flux_std_jy=dict(zip(targets,np.sqrt(np.diag(flux_cov)).tolist())),
                              data_rank=rank)
        result.metric_units.update(flux_jy='Jy',flux_std_jy='Jy',data_rank='1')
        if rank-nuisance_rank==nf:
            result.metrics['max_flux_std_jy'] = float(np.sqrt(np.diag(flux_cov)).max())
            result.metric_units['max_flux_std_jy'] = 'Jy'
        result.inference = {'status':'FITTED' if rank-nuisance_rank==nf else 'PRIOR_DEPENDENT',
                            'targets':targets,'calibrators':calibrators,'flux_covariance_jy2':flux_cov.tolist(),
                            'station_nuisance_columns':[list(col) for col in parameters],
                            'data_rank':rank,'posterior_rank':len(singular),'observation_count':len(rows),
                            'last_data_available_s':max(r['available_at_s'] for r in rows),'result_ready_s':result_ready,
                            'processing_clock':cfg.get('processing')}
        return result
