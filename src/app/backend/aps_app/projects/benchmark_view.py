"""Read held-out comparisons from one published job without loading models or rerunning L3."""
from itertools import islice

from planner.domain import BenchmarkRun
from planner.domain.run_outputs import recorded_output
from planner.errors import PlannerError
from planner.runtime.pipelines import FORMAT


def benchmark_steps(output):
    if isinstance(output,BenchmarkRun):
        return [None]
    if getattr(output,'format_id',None)!=FORMAT:
        return []
    steps=[]
    for key,row in output.data.get('steps',{}).items():
        entry=row.get('output')
        if row.get('status')!='COMPLETE' or not isinstance(entry,dict):
            continue
        value=entry.get('value',entry)
        if isinstance(value,dict) and value.get('type')=='BenchmarkRun':
            steps.append(key)
    return steps



def benchmark_page(store, project, publications, output, operation, step, offset, limit):
    from aps_app.projects.calendar_series import saved_rows
    _,run=recorded_output(project,publications,output,operation=operation,step=step)
    if isinstance(run,dict) and run.get('type')=='BenchmarkRun':
        run=BenchmarkRun.from_dict(run)
    if not isinstance(run,BenchmarkRun):
        raise PlannerError('RUN_STEP_UNAVAILABLE','Выберите опубликованное сравнение моделей')
    role=run.configuration.get('role','l2')
    declared=run.configuration.get('method_labels',{})
    labels={name:title for name,title in declared.items() if isinstance(name,str) and isinstance(title,str)} if isinstance(declared,dict) else {}
    rows=[]
    if role=='l2':
        for row in islice(saved_rows(store,project.name,run,'records'),offset,offset+limit+1):
            methods={}
            for method in dict.fromkeys([*labels,'gds','learned','previous']):
                result=row.get(method)
                if not isinstance(result,dict):
                    continue
                methods[method]={key:result.get(key) for key in ('structural_feasible','simulation_success','objectives',
                                'objective_units','wall_s','error','error_stage','initial_status','repairs','verification_wall_s')}
                methods[method]['fallback']=(result.get('search') or {}).get('fallback')
                methods[method]['violations']=[v['code'] for v in result.get('violations',[])[:5]]
            rows.append({'family':row.get('family_id'),'split':row.get('split'),'instance':row.get('instance_id'),'methods':methods})
    return {'step':step,'role':role,'model_hash':run.model_hash,'dataset_hash':run.dataset_hash,'method_labels':labels,
            'passed':run.metrics.get('passed'),'gates':run.metrics.get('gates',{}),
            'rows':rows[:limit],'next_offset':offset+limit if len(rows)>limit else None}
