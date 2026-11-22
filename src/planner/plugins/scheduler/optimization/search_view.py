"""Bounded evidence from the public compiled problem used by this solver call."""

from itertools import combinations
import math

import gds


def _finite(value):
    return value if math.isfinite(value) else None


def search_view(problem, compiled, goals, solved, methods, origin, seed, weight_sample):
    """Never advance a network or reevaluate a physical callback for display."""
    sizes = compiled.domain_sizes
    quantum = problem.slot_seconds
    assignment = solved.assignment if solved is not None else ()
    resources = problem.resources
    actions = problem.actions
    remaining = 2048
    rows = []
    for action, goal in enumerate(goals[:64]):
        size = sizes[action]
        selected = assignment[action] if action < len(assignment) else -1
        # The accepted alternative remains inspectable even on a truncated row.
        count = min(size,128,remaining)
        indices = list(range(count))
        if 0 <= selected < size and selected not in indices:
            indices.append(selected)
        remaining -= count
        values = []
        for index in indices:
            placement = compiled.placement(action,index)
            values.append({'index':index,'omitted':placement.omitted,'mode':placement.mode,
                           'start_s':None if placement.omitted else origin+placement.start*quantum,
                           'end_s':None if placement.omitted else origin+placement.end*quantum,
                           'log_suitability':_finite(placement.log_suitability)})
        modes=[]
        for mode in actions[action].modes:
            demands=[{'resource':mode.resource,'amount':1.0}]
            demands.extend({'resource':d.resource,'amount':d.amount} for d in mode.demands)
            modes.append(demands)
        rows.append({'action':action,'goal':goal.name,'resources':list(goal.resources),'modes':modes,'size':size,
                     'selected':selected,'partial':len(indices)<size,'values':values})

    # make_network reads the static compiled domain, biases and compatibility rule.
    # Its initial state is not the trajectory of the solver. Never run this view.
    network = {'kind':'compiled_static','nodes':[],'edges':[]}
    if 'solve_gds' not in methods:
        network['unavailable']='method_without_network'
    elif sum(sizes)>256:
        network['unavailable']='static_network_display_limit'
    else:
        static = compiled.make_network(seed)
        for row in rows[:8]:
            alternatives = row['values'][:3]
            chosen = next((v for v in row['values'] if v['index']==row['selected']),None)
            if chosen and chosen not in alternatives:
                alternatives = alternatives+[chosen]
            for v in alternatives:
                i,j=row['action'],v['index']
                network['nodes'].append({'action':i,'value':j,'bias':_finite(static.get_unary_bias(i,j))})
        for a,b in combinations(network['nodes'],2):
            w = static.get_weight(a['action'],a['value'],b['action'],b['value'])
            if w:
                network['edges'].append({'a':[a['action'],a['value']],'b':[b['action'],b['value']],'weight':_finite(w)})
    network['partial']=len(network['nodes']) < sum(sizes)
    return {'schema':'gds-search-view-1','provider':'asc-gds','version':gds.__version__,'api':gds.API_VERSION,
            'methods':list(methods),'origin_s':origin,'quantum_s':quantum,'domain_source':'CompiledProblem.placement',
            'total_goals':len(sizes),'total_values':sum(sizes),'goals':rows,
            'partial':len(rows)<len(sizes) or any(r['partial'] for r in rows),
            'resources':[{'index':i,'name':r.name,'capacity':_finite(r.capacity)} for i,r in enumerate(resources[:128])],
            'resource_count':len(resources),'network':network,'weight_callback':weight_sample}


def capture_weights(record, compiled, state, weights):
    """Record only actual provider invocations; avoid copying unbounded native buffers."""
    record['calls'] = record.get('calls',0)+1
    if sum(compiled.domain_sizes)>128:
        record['unavailable']='callback_display_limit'
        return
    # pybind vector properties materialize Python lists. The native API can supply
    # a dense set of pairs; restrict capture to small verified inputs.
    if sum(compiled.domain_sizes)>32 or record['calls']>8:
        record['partial']=True
        return
    pairs=weights.pairs
    record.setdefault('frames',[]).append({'call':record['calls'],'state':[list(row) for row in state],
        'biases':[_finite(x) for x in weights.biases],
        'pairs':[{'a':[w.var_a,w.val_a],'b':[w.var_b,w.val_b],'weight':_finite(w.weight)} for w in pairs[:128]],
        'partial':len(pairs)>128})
