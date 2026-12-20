"""Графовый Transformer"""

from planner import experiment


@experiment('learned-vlbi-schedule')
def run_experiment(planner, project):
    """Разметить планы двойником, обучить сеть, сравнить её с GDS и исполнить контрольный сеанс."""
    world = project.get_item('network-world')
    families = project.get_item('session-families')
    program = planner.prepare(world)
    instances = planner.generate_training_instances(families)
    teacher = planner.solve_teacher(instances, restarts=2, physical_checks=True)
    alternate = planner.perturb_plans(teacher, per_plan=1, seed=42, move_slots=2)
    selection = planner.select_simulation_batch(alternate, max_rollouts=24, per_instance=3)
    rollouts = planner.simulate_training(selection, workers=1, diagnostic_every=0)
    labels = planner.run_science_generator(rollouts, enabled=True, workers=1)
    dataset = planner.build_dataset(labels, max_pairs_per_instance=12)
    train = planner.train(
        dataset,
        configuration={
            'profile': 'small-cpu',
            'seed': 42,
            'max_training_steps': 48,
            'max_validation_steps': 32,
        },
    )
    compare = planner.benchmark(
        train,
        dataset=dataset,
        configuration={
            'role': 'l2',
            'confidence': 0.95,
            'minimum_test_families': 2,
            'max_instances': 4,
            'split_limits': {'test': 2, 'ood_test': 2},
            'minimum_structural_feasible_fraction': 1.0,
            'maximum_failure_increase': 0.05,
            'minimum_cost_reduction': 0.05,
            'minimum_ranking_gain': 0.05,
            'objective_absolute_tolerance': {'ut1_uncertainty': 0.0},
            'max_ranking_pairs': 12,
            'ranking_preference': {'objective:ut1_uncertainty': 1.0},
            'inference': {
                'mode': 'neural_proposal_gds_repair',
                'beam_width': 1,
                'top_k': 1,
                'max_steps': 16,
                'max_expansions': 32,
                'max_repairs': 1,
                'ood_range_tolerance': 0.0,
            },
        },
    )
    proposal = planner.propose(
        program,
        training_run=train,
        configuration={
            'mode': 'neural_proposal_gds_repair',
            'beam_width': 1,
            'top_k': 1,
            'max_steps': 16,
            'max_expansions': 32,
            'max_repairs': 1,
            'ood_range_tolerance': 0.0,
        },
    )
    check = planner.check(proposal)
    execute = planner.simulate(check, seed=42)
    measure = planner.synthesize(execute, seed=42)
    estimate = planner.infer(measure)
    return check, execute, measure, estimate
