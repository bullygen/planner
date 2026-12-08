"""S07. Перенос Decision Transformer между семействами сеансов РСДБ.

Источником служит явно выбранный проект S06 с записанными действиями,
квитанциями L3 и научными исходами L4. В новом проекте хранятся собственные
входы, веса и результаты. Применение использует установленный внешний провайдер.
"""
import argparse
from copy import deepcopy
import json
import math
from pathlib import Path

from aps_decision_transformer import CASES, FEATURES, FORMAT, RETURN_SCALE_S, trajectory
from planner import MissionPlanner
from planner.client.project_inputs import apply_input_versions, preparation_context, write_prepared_inputs
from planner.client.project_inputs import version_changes
from planner.domain import ArtifactRef, BenchmarkRun, DataProduct, DatasetManifest, ExperimentIntent, MissionProject
from planner.errors import PlannerError
from planner.plugins.experiment.experiment_system import system_schema
from planner.plugins.science.astrometry.ariadna_inputs import references
from planner.plugins.training.graph_transformer.data.instance_contract import restore_intent
from planner.storage.local_project_store import ProjectStore, digest


def training_examples(source, project, dataset):
    """Вычитать только train. Неудача физического исполнения имеет явную цену −1."""
    def read(ref):
        return json.loads(source.read_artifact(project.name,ArtifactRef.from_dict(ref)))
    index,=[r for r in dataset.artifacts if r.role=='episodes-index']
    episodes=[]
    rejected=[]
    seen=set()
    with source.artifact_path(project.name,index).open() as stream:
        for line in stream:
            row=json.loads(line)
            if row['split']!='train':
                continue
            sample=read(row['reference'])
            family=sample['family_id']
            if (sample['split']!='train' or dataset.manifest['family_splits'].get(family)!='train'
                    or sample['instance_id']!=row['instance_id'] or sample['episode_id']!=row['episode_id']
                    or sample['episode_id'] in seen):
                raise ValueError('Нарушена привязка эпизода к обучающему семейству')
            seen.add(sample['episode_id'])
            if not sample['evaluation_ref']:
                rejected.append([sample['episode_id'],'NO_EVALUATION'])
                continue
            evidence=read(sample['evaluation_ref'])
            plan=read(sample['plan_ref'])
            instance=read(sample['instance_ref'])
            if (evidence['provenance']['plan_ref']!=sample['plan_ref'] or plan['instance_ref']!=sample['instance_ref']
                    or instance['instance_id']!=sample['instance_id'] or instance['split']!='train'
                    or instance['instance_family_id']!=family or plan['plan_id']!=sample['episode_id']):
                raise ValueError('Действия, исходные условия и оценка относятся к разным траекториям')
            if evidence.get('execution_ref'):
                execution=read(evidence['execution_ref'])
                if execution['success'] is not evidence['simulation_success']:
                    raise ValueError('Метка расходится с квитанцией физического исполнения')
            sigma=None
            if sample['simulation_success'] is True and evidence['simulation_success'] is True and evidence.get('status')=='complete':
                sigma=(evidence.get('objectives') or {}).get('ut1_uncertainty')
                if type(sigma) not in (int,float) or not math.isfinite(sigma) or sigma<=0 or evidence['objective_units'].get('ut1_uncertainty')!='s':
                    rejected.append([sample['episode_id'],'NO_UT1_PRECISION']);continue
                reward=1./(1.+sigma/RETURN_SCALE_S)
            elif (sample['simulation_success'] is False and evidence['simulation_success'] is False
                  and evidence.get('status')=='simulation_failure' and evidence.get('execution_ref')):
                reward=-1.
            else:
                rejected.append([sample['episode_id'],evidence.get('status')]);continue
            episodes.append({**trajectory(restore_intent(instance),plan['actions']),'split':'train','family_id':family,
                'episode_id':sample['episode_id'],'instance_id':sample['instance_id'],'return_to_go':reward,'sigma_ut1_s':sigma,
                'simulation_success':evidence['simulation_success'],'plan_sha256':sample['plan_ref']['sha256'],
                'evaluation_sha256':sample['evaluation_ref']['sha256'],'execution_sha256':evidence['execution_ref']['sha256']})
    return DataProduct(name='training-trajectories',format_id=FORMAT,data={'dataset_id':dataset.manifest['dataset_id'],
        'features':list(FEATURES),'return_scale_s':RETURN_SCALE_S,'episodes':episodes,'excluded':rejected,
        'episode_index_sha256':index.sha256})


def heldout_cases(source, project, reference):
    """Закрепить те же задачи и сохранённые предложения встроенного Transformer."""
    cases=[]
    base=None
    for row in reference.to_dict()['records']:
        instance=json.loads(source.read_artifact(project.name,ArtifactRef.from_dict(row['instance_ref'])))
        if (row['split'] not in ('test','ood_test') or row['instance_id']!=instance['instance_id']
                or row['family_id']!=instance['instance_family_id'] or row['split']!=instance['split']):
            raise ValueError('Проверка требует отдельного контрольного семейства')
        plan_ref=row['learned']['plan_ref']
        original=json.loads(source.read_artifact(project.name,ArtifactRef.from_dict(plan_ref)))
        intent=restore_intent(instance)
        # GDS repair serializes an empty list of locks even for an unlocked source.
        def scenario_identity(scene):
            value=deepcopy(scene)
            value['config'].setdefault('locked_actions',[])
            return digest(value)
        if scenario_identity(original['scenario'])!=scenario_identity(intent.scenario.to_dict()):
            raise ValueError('План сравнения относится к другой физической задаче')
        native=intent.to_dict()
        if original['goals']!=native['goals'] or original['blocks']!=native['blocks']:
            raise ValueError('Набор целей архивного предложения отличается от контрольного сеанса')
        if base is None:
            base=native
        choice={key:original[key] for key in ('actions','status','violations','name')}
        search=row['learned'].get('search') or {}
        cases.append({'instance_id':row['instance_id'],'family_id':row['family_id'],'split':row['split'],'seed':row['seed'],
                      'intent_changes':version_changes(base,native),'intent_sha256':digest(native),
                      'graph_choice':choice,'choice_sha256':digest(choice),'graph_plan_sha256':plan_ref['sha256'],
                      'graph_outcome':{**{key:row['learned'].get(key) for key in ('structural_feasible','simulation_success','objectives')},
                                       'search':{k:search[k] for k in ('model_id','mode','fallback','repair_calls') if k in search}},
                      'gds_outcome':{key:row['gds'].get(key) for key in ('structural_feasible','simulation_success','objectives')}})
    return DataProduct(name='transfer-holdouts',format_id=CASES,data={'base_intent':base,'cases':cases,'graph_weights_sha256':reference.model_hash,
                            'dataset_id':reference.dataset_hash})


def prepare_new_session(project):
    """Построить сеанс на той же сети. Метки и контрольные случаи хранят условия исходного обучения."""
    session = project.get_item('earth-rotation-session')
    session.initial_schedule = None
    for goal in session.goals.get_items():
        goal.windows = []
    world = project.get_item('network-world')
    world.data_schema = system_schema()
    for observation in world.data['observations']:
        observation.pop('window_s', None)
    return apply_input_versions(project, INPUT_VERSIONS)


def make_project(*, source_root=None, source_project='s06-graph-transformer', file_refs=None, packet=None):
    """Скопировать измеренные обучающие последовательности и физические входы независимых сеансов."""
    if packet is not None:
        if source_root is not None:
            raise ValueError('Выберите один источник входов опыта')
        project=MissionProject.from_dict(json.loads(Path(packet).read_bytes()))
        for name, format_id in (('training-trajectories', FORMAT), ('transfer-holdouts', CASES),
                                ('network-world', 'experiment-system-1.0')):
            product = project.get_item(name)
            if not isinstance(product, DataProduct) or product.format_id != format_id:
                raise PlannerError('INPUTS_REQUIRED', f'В пакете нужен объект {name} формата {format_id}')
        corpus = project.get_item('training-trajectories')
        cases = project.get_item('transfer-holdouts')
        if not corpus.data.get('dataset_id') or corpus.data['dataset_id'] != cases.data.get('dataset_id'):
            raise ValueError('Траектории и контрольные случаи должны ссылаться на один исходный набор S06')
        session = project.get_item('earth-rotation-session')
        if not isinstance(session, ExperimentIntent):
            raise PlannerError('INPUTS_REQUIRED', 'В пакете нужен сеанс earth-rotation-session типа ExperimentIntent')
        science = session.scenario.to_dict()['config'].get('science')
        if not isinstance(science, dict) or not isinstance(science.get('delay_model'), dict):
            raise PlannerError('INPUTS_REQUIRED', 'Для сеанса в пакете нужна модель задержек ARIADNA')
        pinned = references(science['delay_model'])
        if {key: ref.to_dict() for key, ref in pinned.items()} != file_refs:
            raise ValueError('Для подготовки нужны те же закреплённые файлы ARIADNA, что и в пакете S06')
        return prepare_new_session(project)
    if source_root is None:
        raise ValueError('Для создания входов передайте хранилище S06 или закреплённый пакет')
    store=ProjectStore(source_root); original=store.open(source_project)
    dataset,=[v for v in original.get_items() if isinstance(v,DatasetManifest)]
    bench,=[v for v in original.get_items() if isinstance(v,BenchmarkRun) and v.dataset_hash==dataset.manifest['dataset_id']]
    with MissionPlanner(original,artifact_store=store) as reader:
        corpus=training_examples(store,original,reader.materialize(dataset))
        holdouts=heldout_cases(store,original,reader.materialize(bench))
    physical=original.get_item('earth-rotation-session').clone()
    if file_refs is not None and file_refs!=physical.scenario.to_dict()['config']['science']['delay_model']['file_refs']:
        raise ValueError('Нужны те же версии файлов астрометрии, что и при разметке')
    world=original.get_item('network-world').clone()
    project=MissionProject(name='return-conditioned-sessions')
    for item in (physical,world,corpus,holdouts):
        project.add_item(item)
    return prepare_new_session(project)


INPUT_VERSIONS = {}

PROJECT_CODE = {'format_id':'aps-project-code-2.0','entrypoint':'main.py:main','sections':{
    'project':{'symbol':'main.py:make_project','projection':'snapshot','versions':'INPUT_VERSIONS'},
    'program':{'symbol':'main.py:run_experiment','projection':'regions','region':'transfer',
        'planner_parameter':'planner','project_parameter':'project','graph_name':'decision-transfer',
        'inputs':{'world':{'entity':'network-world'},'trajectories':{'entity':'training-trajectories'},
                  'holdouts':{'entity':'transfer-holdouts'}}}}}


def run_experiment(planner,project):
    """Два бюджета по 32 обновления. Исходные train-веса проходят отдельный этап адаптации."""
    world=project.get_item('network-world')
    trajectories=project.get_item('training-trajectories')
    holdouts=project.get_item('transfer-holdouts')
    # aps:region transfer v2
    # aps:node bind
    bound=planner.run_task(world,task='bind_experiment_system')
    # aps:node program
    intent=planner.run_task(bound,task='compile_experiment_system')
    # aps:node pretrain
    base=planner.train(intent,module='vlbi-decision-transformer',training_data=trajectories,
        parameters={'family':'sweep-east','updates':16,'learning_rate':0.001,'desired_return':0.35,'contrast_return':-1.})
    # aps:node scratch
    scratch=planner.train(intent,module='vlbi-decision-transformer',training_data=trajectories,
        parameters={'family':'paired-arcs','updates':32,'learning_rate':0.001,'desired_return':0.35,'contrast_return':-1.})
    # aps:node adapt
    adapted=planner.train(intent,module='vlbi-decision-transformer',training_data=trajectories,initial_model=base,
        parameters={'family':'paired-arcs','updates':16,'learning_rate':0.001,'desired_return':0.35,'contrast_return':-1.})
    # aps:node proposal
    proposal=planner.propose(intent,model_entry=adapted,sandbox=True)
    # aps:node repair
    repaired=planner.repair(proposal)
    # aps:node check
    checked=planner.check(repaired)
    # aps:node execute
    execution=planner.simulate(checked, seed=42)
    # aps:node measure
    delays=planner.synthesize(execution,seed=42)
    # aps:node estimate
    estimate=planner.infer(delays)
    # aps:node comparison
    comparison=planner.run_task(holdouts,task='compare_decision_policies',scratch=scratch,adapted=adapted)
    # aps:end transfer
    return checked,execution,delays,estimate,base,scratch,adapted,proposal,comparison


def stage_inputs(store,name,project_root,source_name):
    source=ProjectStore(project_root)
    inputs=make_project(source_root=project_root,source_project=source_name)
    refs=inputs.get_item('earth-rotation-session').scenario.to_dict()['config']['science']['delay_model']['file_refs']
    for raw in refs.values():
        ref=ArtifactRef.from_dict(raw)
        store.put_artifact_file(name,source.artifact_path(source_name,ref),role=ref.role,media_type=ref.media_type,expected_reference=ref)
    return inputs


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data-root',type=Path,required=True)
    parser.add_argument('--project',default='s07-decision-transformer')
    parser.add_argument('--source-root',type=Path,help='Хранилище с траекториями для нового опыта')
    parser.add_argument('--source-project',default='s06-graph-transformer')
    parser.add_argument('--export-inputs',type=Path,help='Выгрузить только конфигурации для ограниченной подготовки в приложении')
    parser.add_argument('--output',type=Path)
    args=parser.parse_args()
    if args.export_inputs is not None:
        if args.source_root is not None:
            inputs=make_project(source_root=args.source_root,source_project=args.source_project)
        else:
            saved=ProjectStore(args.data_root).open(args.project)
            bindings=PROJECT_CODE['sections']['program']['inputs']
            names={item['entity'] for item in bindings.values()}
            names.update(item['input_ref'] for item in saved.get_item(bindings['world']['entity']).data['model_bindings'])
            inputs=MissionProject(name='return-conditioned-sessions')
            for name in sorted(names):
                inputs.add_item(saved.get_item(name).clone())
        args.export_inputs.write_text(json.dumps(inputs.to_dict(),ensure_ascii=False))
        return
    store=ProjectStore(args.data_root); name=args.project
    if not store.project_path(name).is_dir() and args.source_root is None:
        parser.error('Для нового проекта укажите --source-root с исходными траекториями')
    project=store.open(name) if store.project_path(name).exists() else store.create(name)
    if args.source_root:
        inputs=stage_inputs(store,name,args.source_root,args.source_project)
        for item in inputs.get_items():
            if item.name=='metadata':continue
            old=project.get_item(item.name)
            if old is None:project.add_item(item)
            elif old.fingerprint()!=item.fingerprint():raise ValueError('В проекте уже другая постановка. Выберите новое имя.')
    directory=store.project_path(name)/'runs'/'decision-transfer'
    directory.mkdir(parents=True,exist_ok=True)
    with MissionPlanner(project,artifact_store=store,run_directory=directory) as planner:
        result=run_experiment(planner,project)
        values={key:planner.materialize(v).to_dict() for key,v in zip(
            ('plan','execution','measurements','estimate','base','scratch','adapted','proposal','benchmark'),result,strict=True)}
    store.save(name,project)
    print('Контрольные сеансы:',[(r['family_id'],{m:r[m].get('objectives') for m in ('gds','graph','scratch','learned')})
                                 for r in values['benchmark']['records']])
    if args.output:
        args.output.write_text(json.dumps(values,ensure_ascii=False))


if __name__=='__main__':
    if (context:=preparation_context()) is not None:
        options=json.loads(context['argv'][1]) if len(context['argv'])==2 else {}
        if 'study' in context.get('inputs',{}):
            options['packet']=context['inputs']['study']
            options['file_refs']={k:v for k,v in context['input_refs'].items() if k!='study'}
        project=make_project(**options)
        write_prepared_inputs(project,context,{k:v['entity'] for k,v in PROJECT_CODE['sections']['program']['inputs'].items()})
    else:
        main()
