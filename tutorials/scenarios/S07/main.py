"""Перенос Decision Transformer"""

from planner import experiment


@experiment('decision-transfer')
def run_experiment(planner, project):
    """Два бюджета по 32 обновления. Исходные train-веса проходят отдельный этап адаптации."""
    world = project.get_item('network-world')
    trajectories = project.get_item('training-trajectories')
    holdouts = project.get_item('transfer-holdouts')
    program = planner.prepare(world)
    pretrain = planner.train(
        program,
        module='vlbi-decision-transformer',
        training_data=trajectories,
        parameters={
            'family': 'sweep-east',
            'updates': 16,
            'learning_rate': 0.001,
            'desired_return': 0.35,
            'contrast_return': -1.0,
        },
    )
    scratch = planner.train(
        program,
        module='vlbi-decision-transformer',
        training_data=trajectories,
        parameters={
            'family': 'paired-arcs',
            'updates': 32,
            'learning_rate': 0.001,
            'desired_return': 0.35,
            'contrast_return': -1.0,
        },
    )
    adapt = planner.train(
        program,
        module='vlbi-decision-transformer',
        training_data=trajectories,
        initial_model=pretrain,
        parameters={
            'family': 'paired-arcs',
            'updates': 16,
            'learning_rate': 0.001,
            'desired_return': 0.35,
            'contrast_return': -1.0,
        },
    )
    proposal = planner.propose(program, model_entry=adapt, sandbox=True)
    repair = planner.repair(proposal)
    check = planner.check(repair)
    execute = planner.simulate(check, seed=42)
    measure = planner.synthesize(execute, seed=42)
    estimate = planner.infer(measure)
    comparison = planner.run_task(
        holdouts, task='compare_decision_policies', scratch=scratch, adapted=adapt
    )
    return check, execute, measure, estimate, comparison
