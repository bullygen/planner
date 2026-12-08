"""Bounded evidence from the public compiled problem used by this solver call."""

import math

import gds


def _finite(value):
    return value if math.isfinite(value) else None


def search_view(problem, compiled, goals, solved, methods, origin):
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

    return {'schema':'gds-search-view-1','provider':'asc-gds','version':gds.__version__,'api':gds.API_VERSION,
            'methods':list(methods),'origin_s':origin,'quantum_s':quantum,'domain_source':'CompiledProblem.placement',
            'total_goals':len(sizes),'total_values':sum(sizes),'goals':rows,
            'partial':len(rows)<len(sizes) or any(r['partial'] for r in rows),
            'resources':[{'index':i,'name':r.name,'capacity':_finite(r.capacity)} for i,r in enumerate(resources[:128])],
            'resource_count':len(resources)}
