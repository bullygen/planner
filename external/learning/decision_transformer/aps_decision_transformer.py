"""Optional Decision Transformer provider for finite grid choices in VLBI scan windows.

Architecture: Chen et al., arXiv:2106.01345, via transformers.DecisionTransformerModel.
Only locally trained tensors are loaded. The installed GDS and antenna twin check the result.
"""
from copy import deepcopy
import math
import time

from planner.domain import Action, BenchmarkRun, DataProduct, ExperimentIntent, ScheduleCandidate
from planner.errors import PlannerError
from planner.integration import Module, ScenarioTask, evaluate_plan, object_schema, plugin, publish_json, verified_model
from planner.storage.local_project_store import digest

MODULE = 'vlbi-decision-transformer'
FORMAT = 'vlbi-slot-trajectories-1.0'
CASES = 'vlbi-heldout-sessions-1.0'
LEGACY_SLOT_COUNT = 5
MAX_SLOT_COUNT = 4096
FEATURES = ('sin_ra','cos_ra','sin_dec','cos_dec','start_over_horizon','duration_over_30s',
            'window_over_60s','time_since_last_end_over_200s','station_count_over_3',
            'settling_over_10s','slowest_az_speed_over_10deg_s')
RETURN_SCALE_S = 1.e-4
MAX_SCANS = 32


class OutsideDomain(ValueError):
    """The placement vocabulary does not describe this observing program."""


def scan_sequence(intent):
    scene=intent.scenario
    if scene.scenario!='antennaarray' or intent.blocks or intent.initial_schedule is not None:
        raise OutsideDomain('1613_UNSUPPORTED_PROGRAM')
    if scene.config.get('past_until_s',0.) or scene.config.get('locked_actions'):
        raise OutsideDomain('0463_FIXED_PREFIX')
    sources={v['source_id']:v for v in scene.config['sources']}
    stations={v['station_id']:v for v in scene.config['stations']}
    rows=[]
    for g in intent.goals.get_items():
        if (g.kind!='science_scan' or g.optional or len(g.windows)>1 or g.target_id not in sources
                or set(g.resources)!=set(stations) or not stations):
            raise OutsideDomain('1614_UNSUPPORTED_SCAN')
        start,end = (g.windows[0].start_s,g.windows[0].end_s) if g.windows else (0.,scene.horizon_s)
        first=math.ceil(start/scene.time_quantum_s)
        last=math.floor((end-g.duration_s)/scene.time_quantum_s)
        if not 1<=last-first+1<=MAX_SLOT_COUNT:
            raise OutsideDomain('1640_WINDOW_VOCABULARY')
        target=sources[g.target_id]
        rows.append((g,first,last,target['ra_rad'],target['dec_rad']))
    rows.sort(key=lambda row:(row[1],row[0].name))
    if not 1<=len(rows)<=MAX_SCANS:
        raise OutsideDomain('1191_SEQUENCE_LENGTH')
    return rows


def state_vector(scene,row,previous_end):
    goal,_,_,ra,dec=row
    start,end = (goal.windows[0].start_s,goal.windows[0].end_s) if goal.windows else (0.,scene.horizon_s)
    stations=scene.config['stations']
    return [math.sin(ra),math.cos(ra),math.sin(dec),math.cos(dec),start/scene.horizon_s,
            goal.duration_s/30.,(end-start)/60.,(start-previous_end)/200.,
            len(stations)/3.,max(s['settle_s'] for s in stations)/10.,
            min(s['max_az_speed_deg_s'] for s in stations)/10.]


def trajectory(intent,actions):
    rows=scan_sequence(intent)
    by_goal={a['goal_id']:a for a in actions}
    if len(by_goal)!=len(actions) or set(by_goal)!={g.name for g,*_ in rows}:
        raise OutsideDomain('0495_INCOMPLETE_TRAJECTORY')
    states,choices,counts=[],[],[]
    end=0.
    for row in rows:
        g,first,last,_,_=row; action=by_goal[g.name]
        slot=round(action['start_s']/intent.scenario.time_quantum_s)
        if (not math.isclose(slot*intent.scenario.time_quantum_s,action['start_s'],rel_tol=0.,abs_tol=1e-8)
                or not first<=slot<=last or action['target_id']!=g.target_id or action['duration_s']!=g.duration_s
                or action['kind']!=g.kind or set(action['resources'])!=set(g.resources)):
            raise OutsideDomain('0010_ACTION_OUTSIDE_CONTRACT')
        states.append(state_vector(intent.scenario,row,end))
        choices.append(slot-first);counts.append(last-first+1)
        end=action['start_s']+g.duration_s
    return {'states':states,'slots':choices,'slot_counts':counts}


def network(slot_count=LEGACY_SLOT_COUNT):
    from transformers import DecisionTransformerConfig, DecisionTransformerModel
    config=DecisionTransformerConfig(state_dim=len(FEATURES),act_dim=slot_count,hidden_size=32,n_layer=2,n_head=4,
        n_positions=3*MAX_SCANS,max_ep_len=MAX_SCANS,action_tanh=False,use_cache=False,
        resid_pdrop=0.,attn_pdrop=0.,embd_pdrop=0.)
    return DecisionTransformerModel(config)


def logits(model,states,slots,desired):
    import torch
    from torch.nn.functional import one_hot
    # The state token predicts the action of the same step; causal attention masks
    # the current action and all later tokens. Rewards are terminal, so RtG is constant.
    n=len(states)
    return model(states=torch.tensor(states,dtype=torch.float32)[None],
        actions=one_hot(torch.tensor(slots),model.config.act_dim).float()[None],
        rewards=torch.zeros((1,n,1)),returns_to_go=torch.full((1,n,1),float(desired)),
        timesteps=torch.arange(n)[None],attention_mask=torch.ones((1,n),dtype=torch.long)
        ).action_preds[0]


def train(intent,context):
    import torch
    from safetensors.torch import load_file,save_file
    corpus=context.training_data
    if not isinstance(corpus,DataProduct) or corpus.format_id!=FORMAT or corpus.data.get('features')!=list(FEATURES):
        raise PlannerError('DECISION_DATA_REQUIRED','Нужны траектории с совместимой схемой состояний')
    samples=corpus.data['episodes']
    if not isinstance(samples,list) or not samples or any(s['split']!='train' for s in samples):
        raise PlannerError('DECISION_SPLIT_INVALID','В обучение входят только явно выделенные train-траектории')
    family=context.parameters['family']
    batch=[s for s in samples if s['family_id']==family]
    if not batch:
        raise PlannerError('DECISION_SPLIT_INVALID','Обучающее семейство отсутствует')
    slot_count=LEGACY_SLOT_COUNT
    for sample in samples:
        states,slots,counts=sample['states'],sample['slots'],sample['slot_counts']
        if (not 1<=len(states)==len(slots)==len(counts)<=MAX_SCANS
                or any(len(v)!=len(FEATURES) or any(type(x) not in (int,float) or not math.isfinite(x) for x in v) for v in states)
                or any(type(a) is not int or type(c) is not int or not 0<=a<c<=MAX_SLOT_COUNT for a,c in zip(slots,counts))
                or type(sample['return_to_go']) not in (int,float) or not -1.<=sample['return_to_go']<=1.):
            raise PlannerError('DECISION_TRAJECTORY_INVALID','Несовместимые состояния, действия, маски или награда')
        slot_count=max(slot_count,max(counts))
    old_threads=torch.get_num_threads()
    try:
        torch.set_num_threads(1)
        with torch.random.fork_rng(devices=[]):
            torch.manual_seed(intent.seed)
            model=network(slot_count)
            parent_steps=0
            if context.initial_files:
                parent=context.initial_metadata
                if (parent['features']!=list(FEATURES) or parent['slot_count']!=slot_count
                        or parent['dataset_id']!=corpus.data['dataset_id'] or parent['family']==family):
                    raise PlannerError('DECISION_TRANSFER_INCOMPATIBLE','Нужны совместимые веса другого обучающего семейства')
                model.load_state_dict(load_file(context.initial_files['weights'].as_posix()))
                parent_steps=parent['total_updates']
            model.train()
            optimizer=torch.optim.AdamW(model.parameters(),lr=context.parameters['learning_rate'],foreach=False)
            losses=[]
            for update in range(context.parameters['updates']):
                context.check()
                sample=batch[update%len(batch)]
                scores=logits(model,sample['states'],sample['slots'],sample['return_to_go'])
                mask=torch.arange(slot_count)[None,:]>=torch.tensor(sample['slot_counts'])[:,None]
                loss=torch.nn.functional.cross_entropy(scores.masked_fill(mask,-torch.inf),torch.tensor(sample['slots']))
                optimizer.zero_grad()
                loss.backward()
                torch.nn.utils.clip_grad_norm_(model.parameters(),1.,error_if_nonfinite=True)
                optimizer.step()
                losses.append(float(loss.detach()))
            path=context.directory/'policy.safetensors'
            save_file(model.state_dict(),str(path))
            return context.model({'weights':path},steps=len(losses),metadata={
                'architecture':'transformers.DecisionTransformerModel','architecture_source':'https://arxiv.org/abs/2106.01345',
                'features':list(FEATURES),'slot_count':slot_count,'family':family,'dataset_id':corpus.data['dataset_id'],
                'train_episodes':[s['episode_id'] for s in batch],
                'training_families':sorted({family,*context.initial_metadata.get('training_families',[])}),
                'training_instances':sorted({*(s['instance_id'] for s in batch),*context.initial_metadata.get('training_instances',[])}),
                'maximum_scans':max(len(s['slots']) for s in batch),
                'return_scale_s':RETURN_SCALE_S,'updates':len(losses),'total_updates':parent_steps+len(losses),
                'loss_first':losses[0],'loss_last':losses[-1],'parameters':sum(p.numel() for p in model.parameters()),
                'weights_origin':'local supervised fitting','external_pretrained_weights':False})
    finally:
        torch.set_num_threads(old_threads)


def predict(intent,context):
    import torch
    from safetensors.torch import load_file
    desired=context.parameters['desired_return']
    info={'mode':'return_conditioned_slots','desired_return':desired,'fallback':{'used':False,'reason':None}}
    try:
        rows=scan_sequence(intent)
        slot_count=context.metadata['slot_count']
        if not 1<=slot_count<=MAX_SLOT_COUNT or any(last-first+1>slot_count for _,first,last,_,_ in rows):
            raise OutsideDomain('0717_MODEL_SLOT_VOCABULARY')
        if len(rows)>context.metadata['maximum_scans']:
            raise OutsideDomain('1192_SEQUENCE_LONGER_THAN_TRAINING')
    except OutsideDomain as error:
        result=context.planner.schedule(intent)
        info['fallback']={'used':True,'reason':str(error)}
    else:
        old_threads=torch.get_num_threads()
        try:
            torch.set_num_threads(1)
            with torch.random.fork_rng(devices=[]),torch.inference_mode():
                model=network(slot_count)
                model.load_state_dict(load_file(context.files['weights'].as_posix()))
                model.eval()
                actions,states,choices=[],[],[]
                contrasts=[]
                end=0.
                for row in rows:
                    context.check()
                    g,first,last,_,_=row
                    states.append(state_vector(intent.scenario,row,end))
                    scores=logits(model,states,[*choices,0],desired)[-1,:last-first+1]
                    if not torch.isfinite(scores).all():
                        raise PlannerError('DECISION_PREDICTION_INVALID','Логиты выбора старта должны быть конечными')
                    selected=int(scores.argmax())
                    if 'contrast_return' in context.parameters:
                        alternate=logits(model,states,[*choices,0],context.parameters['contrast_return'])[-1,:last-first+1]
                        contrasts.append({'goal':g.name,'counterfactual_slot':int(alternate.argmax()),
                            'max_probability_change':float((scores.softmax(0)-alternate.softmax(0)).abs().max())})
                    start=(first+selected)*intent.scenario.time_quantum_s
                    choices.append(selected)
                    actions.append(Action(name=g.name,goal_id=g.name,kind=g.kind,target_id=g.target_id,
                        resources=list(g.resources),start_s=start,duration_s=g.duration_s,parameters=deepcopy(g.parameters)))
                    end=start+g.duration_s
                info['slot_offsets']=choices
                if contrasts:
                    info['same_prefix_contrast']={'return':context.parameters['contrast_return'],'steps':contrasts}
                result=context.schedule(actions)
        finally:
            torch.set_num_threads(old_threads)
    result=result.clone()
    result.provenance['decision_proposal']=info
    return result


PARAMETERS=object_schema({'family':{'type':'string','minLength':1},'updates':{'type':'integer','minimum':1,'maximum':2048},
    'learning_rate':{'type':'number','exclusiveMinimum':0,'maximum':0.1},
    'desired_return':{'type':'number','minimum':-1,'maximum':1},'contrast_return':{'type':'number','minimum':-1,'maximum':1}},
    required=('family','updates','learning_rate','desired_return'))
module=Module(MODULE,'L5',train,('antennaarray',),predict=predict,parameters=PARAMETERS,
              packages=('torch','transformers','safetensors'), compatible_weight_sources=(
                  # Fixed five-slot policy, variable slots, then numbered diagnostics.
                  'b2420ef84779fbf2db02c2fc05cda9456d3cf54684f066eef5ed9a27fb5b8fbb',
                  '9a318cb003e9135590fa617a0b008fe4e21b72b2d7412d8975a79397a476b47d',
                  '62657bac17fc6fc68b40e7ad0f92a351ad13bbfc3452722b1da27c749c0cc47f',
              ))



class ComparePolicies(ScenarioTask):
    """Compare a transferred and a scratch policy on the same immutable held-out sessions."""
    TASK='compare_decision_policies'
    EXECUTION_KIND='trainer'
    INPUT_FORMATS={'dataproduct':(CASES,)}
    PARAMETERS_SCHEMA=object_schema({'scratch':{'type':['object','string']},'adapted':{'type':['object','string']}},
                                  required=('scratch','adapted'))
    RESULT_TYPES=(BenchmarkRun,)

    def run_dataproduct(self,obj,attributes):
        from planner.client.project_inputs import version_data
        cases=self.planner.materialize(obj).to_dict()['data']
        models={}
        engine=self.planner.registry.get('training',MODULE)
        for method,key in [('scratch','scratch'),('learned','adapted')]:
            run=attributes[key]
            run,contract,files=verified_model(self.planner,run,engine,for_prediction=True)
            models[method]=(run,contract,files['weights'].sha256)
        scratch,adapted=models['scratch'][1],models['learned'][1]
        if ('initial_model_contract' in scratch or 'initial_model_contract' not in adapted
                or scratch['metadata']['total_updates']!=adapted['metadata']['total_updates']
                or scratch['metadata']['train_episodes']!=adapted['metadata']['train_episodes']
                or any(v['metadata']['dataset_id']!=cases['dataset_id'] for v in (scratch,adapted))):
            raise PlannerError('DECISION_COMPARISON_INVALID','Нужны закреплённые модели с равным бюджетом и одним целевым семейством')
        rows=[]
        base=ExperimentIntent.from_dict(cases['base_intent'])
        for case in cases['cases']:
            if (case['split'] not in ('test','ood_test') or case['family_id'] in adapted['metadata']['training_families']
                    or case['instance_id'] in adapted['metadata']['training_instances']):
                raise PlannerError('DECISION_SPLIT_INVALID','Сравнение требует отдельного семейства')
            restored=version_data({'base':base.name,'changes':case['intent_changes']},lambda name:base)
            if digest(restored)!=case['intent_sha256']:
                raise PlannerError('DECISION_COMPARISON_INVALID','Сохранённая физическая задача изменилась')
            intent=ExperimentIntent.from_dict(restored)
            if not intent.scenario.sandbox or intent.seed!=case['seed'] or intent.scenario.profile.scheduler!='gds':
                raise PlannerError('DECISION_COMPARISON_INVALID','Требуется закреплённый учебный сеанс и его seed')
            twin=self.planner.registry.resolve('twin',intent.scenario)
            row={k:case[k] for k in ('instance_id','family_id','split','seed')}
            order=['gds','graph','scratch','learned']
            if len(rows)%2:order.reverse()
            row['execution_order']=list(order)
            for method in order:
                if self.planner.control:self.planner.control()
                started=time.monotonic()
                if method=='gds':
                    proposal=self.planner.schedule(intent)
                elif method=='graph':
                    recorded=case['graph_choice']
                    if digest(recorded)!=case['choice_sha256']:
                        raise PlannerError('DECISION_COMPARISON_INVALID','Сохранённая версия предложения S06 изменилась')
                    original=ScheduleCandidate.from_dict({**recorded,'scenario':restored['scenario'],
                                                         'goals':restored['goals'],'blocks':restored['blocks']})
                    proposal=self.planner.check(original) if original.status=='FEASIBLE' else original
                else:
                    proposal=self.planner.propose(intent,model_entry=models[method][0],sandbox=True)
                decision=proposal.provenance.get('decision_proposal',{})
                repaired=method in models and proposal.status=='INFEASIBLE' and decision.get('fallback',{}).get('used') is False
                plan=self.planner.repair(proposal) if repaired else proposal
                outcome=evaluate_plan(self.planner,plan,intent.seed,twin)
                timing=time.monotonic()-started
                outcome.update(initial_status=proposal.status,original_slots=decision.get('slot_offsets'),
                    initial_starts={a.goal_id:a.start_s for a in proposal.actions},
                    final_starts={a.goal_id:a.start_s for a in plan.actions},repairs=int(repaired),
                    search=case['graph_outcome'].get('search') if method=='graph' else decision or None,
                    wall_s=None if method=='graph' else timing, verification_wall_s=timing if method=='graph' else None)
                row[method]=outcome
            rows.append(row)
        labels={'gds':'GDS','graph':'Графовый Transformer S06, сохранённый план',
                'scratch':'Decision Transformer, с нуля','learned':'Decision Transformer, перенос'}
        evidence={'records':rows,'dataset_id':cases['dataset_id'],'models':{k:v[2] for k,v in models.items()},
                  'graph_weights_sha256':cases['graph_weights_sha256']}
        differences={}
        for row in rows:
            new=row['learned'].get('objectives') or {}
            old=row['scratch'].get('objectives') or {}
            if 'ut1_uncertainty' in new and 'ut1_uncertainty' in old:
                differences[row['instance_id']]=new['ut1_uncertainty']-old['ut1_uncertainty']
        ref=publish_json(self.planner,'decision-transfer-comparison',evidence)
        return self.keep(BenchmarkRun(name='decision-transfer',model_hash=models['learned'][2],dataset_hash=cases['dataset_id'],
            configuration={'role':'l2','method_labels':labels,'desired_return':adapted['parameters']['desired_return'],
                'repair_policy':'one GDS repair for a rejected in-domain proposal',
                'total_updates':adapted['metadata']['total_updates']},
            metrics={'passed':None,'gates':{},'adapted_minus_scratch_sigma_ut1_s':differences,
                     'research_scope':'descriptive paired comparison; independent scientific acceptance open'},
            records=rows,artifacts=[ref],provenance={'results_ref':ref.to_dict(),'objective_definitions':{
                'ut1_uncertainty':{'direction':'min','unit':'s'}},'models':evidence['models'],
                'graph_weights_sha256':cases['graph_weights_sha256']}))


application_plugin=plugin(module,name='aps.decision-transformer',version='0.1.1',tasks=(ComparePolicies,))
