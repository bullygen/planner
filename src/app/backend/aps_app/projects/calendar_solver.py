"""Read native search evidence from a published plan without invoking a solver."""

def rule_sources(plan):
    """Resolve recorded identities against this plan's own input snapshot."""
    rules={}
    entries=plan.scenario.config.get('constraints') or []
    for index,entry in enumerate(entries if isinstance(entries,(list,tuple)) else []):
        item=entry.to_dict() if hasattr(entry,'to_dict') else entry
        if isinstance(item,dict) and item.get('name'):
            rules[item['name']]=item
            rules[f"config.constraints[{index}]:{item['name']}"]=item
    return rules


def origins(plan):
    diag = plan.diagnostics
    view = diag.get('gds_search_view') or {}
    if not isinstance(view,dict) or view.get('schema')!='gds-search-view-1':
        view={}
    engine = diag.get('engine') or {}
    if hasattr(engine,'to_dict'):
        engine=engine.to_dict()
    if not isinstance(engine,dict):
        engine={'name':engine} if isinstance(engine,str) else {}
    methods = view.get('methods') or diag.get('solver_calls') or []
    if not isinstance(methods,list):
        methods=[]
    module=diag.get('module')
    assignment=diag.get('assignment')
    if not methods and isinstance(assignment,dict) and isinstance(assignment.get('algorithm'),str):
        methods=[assignment['algorithm']]
    counts = diag.get('gds_counters') or {}
    if not methods and counts.get('native_solver_invocations') == counts.get('solve_gds_calls') and counts.get('solve_gds_calls'):
        methods = ['solve_gds']
    overlay = plan.provenance.get('calendar_overlay') or {}
    proposal = diag.get('learned')
    learned = {}
    parent = plan.provenance.get('model_proposal_origin') or {}
    model = parent.get('external_model') or plan.provenance.get('external_model')
    if isinstance(model,dict):
        decision=parent.get('decision') or plan.provenance.get('decision_proposal') or {}
        learned['external']={'module':model.get('module'),'model':model.get('model'),
            'initial_status':parent.get('status'),'repaired':bool(parent),
            'fallback':(decision.get('fallback') or {}).get('reason')}
    if isinstance(proposal,dict) and isinstance(proposal.get('model_id'),str):
        fallback=proposal.get('fallback') or {}
        learned={'learned':{'model_id':proposal['model_id'],'mode':proposal.get('mode'),
                 'fallback':fallback.get('used'),'reason':fallback.get('reason'),
                 'repair_calls':proposal.get('repair_calls')}}
    return {'engine':engine.get('plugin_id') or engine.get('name') or (module.get('id') if isinstance(module,dict) else None), 'methods':methods,
            **learned,
            'network_available':bool((view.get('network') or {}).get('nodes') or (view.get('weight_callback') or {}).get('frames')),
            'version':view.get('version'),'compiled':bool(view),'partial':view.get('partial',False),
            **({'candidates_only':True} if view and getattr(plan,'status',None) in ('TIMEOUT','INFEASIBLE') and not plan.actions else {}),
            'empty':diag.get('empty_domain'),'edited':bool(overlay.get('changes')) and not diag.get('repair_receipt')}


def domain_bands(view, start, end):
    if not isinstance(view,dict) or view.get('schema')!='gds-search-view-1':
        return []
    quantum=view['quantum_s']
    bands=[]
    for row in view['goals']:
        starts=sorted({p['start_s'] for p in row['values'] if not p['omitted'] and
                       p['start_s'] < end and start < p['start_s'] + quantum})
        intervals=[]
        for t in starts:
            if intervals and abs(t-intervals[-1][1]) < quantum*1e-7:
                intervals[-1][1]=t+quantum
            else:
                intervals.append([t,t+quantum])
        if intervals:
            bands.append({'goal':row['goal'],'resources':row['resources'],'starts':intervals})
    return bands


def inspector(plan, *, section='both', goal=None):
    trace=plan.diagnostics.get('gds_suitability') or {}
    physical=plan.diagnostics.get('gds_visibility') or {}
    search=plan.diagnostics.get('gds_search_view')
    if not isinstance(search,dict) or search.get('schema')!='gds-search-view-1':
        search=None
    goals=getattr(getattr(plan,'goals',None),'items',{})
    input_goals=[{'goal':g.name,'resources':list(g.resources),'windows':[[w.start_s,w.end_s] for w in g.windows],
                  'duration_s':g.duration_s} for g in list(goals.values())[:256]] if section!='network' else []
    if goal is not None:
        g=goals.get(goal)
        input_goals=[{'goal':g.name,'resources':list(g.resources),'windows':[[w.start_s,w.end_s] for w in g.windows],
                      'duration_s':g.duration_s}] if g is not None and section!='network' else []
    if section=='network':
        return {'origin':origins(plan),'search':search,'rules':[],'violations':[],'input_goals':[]}
    if section=='rules' and search:
        search={k:v for k,v in search.items() if k not in ('network','weight_callback')}
        if goal is not None:
            search['goals']=[r for r in search['goals'] if r['goal']==goal]
    times={row['goal']:p['start_s'] for row in (search or {}).get('goals',[])
           for p in row['values'] if p['index']==row['selected'] and not p['omitted']}
    sources=rule_sources(plan)
    rules=[]
    for row in [*trace.get('series',[]),*physical.get('series',[])]:
        visibility=row['source']=='elevation_margin_deg'
        t=times.get(row['goal'])
        matched=next((v for at,v in row['points'] if at==t),None)
        entry=sources.get(row['constraint'],{})
        rules.append({'name':'Запас над горизонтом · '+row['constraint'] if visibility else entry.get('name',row['constraint']),
                      'goal':row['goal'],'source':row['source'],'unit':'°' if visibility else '1',
                      'value':matched,'limit':0 if visibility else None,'expression':entry.get('expression',{}).get('source')})
    recorded={(r['name'],r['goal']) for r in rules}
    for ref,entry in sources.items():
        if ref!=entry.get('name'):
            continue
        expression=entry.get('expression') or {}
        targets=expression.get('goal_ids') if isinstance(expression,dict) else None
        if targets is None and isinstance(expression,dict) and expression.get('kind')=='precedence':
            targets=[expression.get('before'),expression.get('after')]
        for key in (targets if isinstance(targets,list) else ['*']):
            if key and (ref,key) not in recorded and len(rules)<8192:
                rules.append({'name':ref,'goal':key,'source':'configuration','unit':None,'value':None,'limit':None,
                              'expression':expression.get('source') or expression.get('kind') if isinstance(expression,dict) else None})
    return {'origin':origins(plan),'search':search,'rules':[r for r in rules if goal is None or r['goal'] in (goal,'*')],'input_goals':input_goals,
            'violations':[v.to_dict() for v in plan.violations[:100]]}
