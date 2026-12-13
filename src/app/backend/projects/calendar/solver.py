"""Read native search evidence from a published plan without invoking a solver."""

from itertools import islice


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


def rule_label(row, sources, *, visibility):
    ref = row['constraint']
    if visibility:
        return 'Запас над горизонтом, ' + ref, '°'
    return sources.get(ref, {}).get('name', ref), '1'


def solver_metadata(plan):
    """Read the origin, search view and engine from the same published snapshot."""
    diag = plan.diagnostics
    view = diag.get('gds_search_view')
    if not isinstance(view, dict) or view.get('schema') != 'gds-search-view-1':
        view = {}
    engine = diag.get('engine')
    if hasattr(engine, 'to_dict'):
        engine = engine.to_dict()
    name = engine if isinstance(engine, str) else None
    if isinstance(engine, dict):
        name = engine.get('plugin_id') or engine.get('name')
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
    origin = {'engine': name or (module.get('id') if isinstance(module, dict) else None), 'methods': methods,
            **learned,
            'network_available':'solve_gds' in methods and bool(view.get('goals')),
            'version':view.get('version'),'compiled':bool(view),'partial':view.get('partial',False),
            **({'candidates_only':True} if view and getattr(plan,'status',None) in ('TIMEOUT','INFEASIBLE') and not plan.actions else {}),
            'empty':diag.get('empty_domain'),'edited':bool(overlay.get('changes')) and not diag.get('repair_receipt')}
    return origin, view, engine


def inspector(plan, *, section='both', goal=None):
    origin, view, _ = solver_metadata(plan)
    search = {k: v for k, v in view.items() if k not in ('network', 'weight_callback')} or None
    if section=='network':
        return {'origin':origin,'search':search,'rules':[],'violations':[],'input_goals':[]}
    goals = getattr(getattr(plan, 'goals', None), 'items', {})
    selected = islice(goals.values(), 256) if goal is None else (goals.get(goal),)
    input_goals = [{'goal': g.name, 'resources': list(g.resources), 'duration_s': g.duration_s,
                    'windows': [[w.start_s, w.end_s] for w in g.windows]} for g in selected if g is not None]
    if section=='rules' and search and goal is not None:
        search['goals']=[r for r in search['goals'] if r['goal']==goal]
    times={row['goal']:p['start_s'] for row in (search or {}).get('goals',[])
           if goal is None or row['goal'] in (goal, '*')
           for p in row['values'] if p['index']==row['selected'] and not p['omitted']}
    sources=rule_sources(plan)
    rules = []
    recorded = set()
    count = 0
    for kind in ('gds_suitability', 'gds_visibility'):
        for row in (plan.diagnostics.get(kind) or {}).get('series', ()):
            if row.get('source') == 'slot_weight':
                continue
            name, unit = rule_label(row, sources, visibility=row['source'] == 'elevation_margin_deg')
            key = row['goal']
            recorded.add((name, key))
            count += 1
            if goal is not None and key not in (goal, '*'):
                continue
            t = times.get(key)
            matched = next((v for at, v in row['points'] if at == t), None)
            entry = sources.get(row['constraint'], {})
            rules.append({'name': name, 'goal': key, 'source': row['source'], 'unit': unit,
                          'value': matched, 'limit': 0 if unit == '°' else None,
                          'expression': entry.get('expression', {}).get('source')})
    for ref,entry in sources.items():
        if ref!=entry.get('name'):
            continue
        expression = entry.get('expression')
        if not isinstance(expression, dict):
            expression = {}
        targets = expression.get('goal_ids')
        if targets is None and expression.get('kind') == 'precedence':
            targets=[expression.get('before'),expression.get('after')]
        for key in (targets if isinstance(targets,list) else ['*']):
            if key and (ref,key) not in recorded and count < 8192:
                count += 1
                if goal is not None and key not in (goal, '*'):
                    continue
                rules.append({'name':ref,'goal':key,'source':'configuration','unit':None,'value':None,'limit':None,
                              'expression':expression.get('source') or expression.get('kind')})
    return {'origin':origin,'search':search,'rules':rules,'input_goals':input_goals,
            'violations':[v.to_dict() for v in plan.violations[:100]]}
