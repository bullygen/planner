"""Historical synthetic inputs used only for numerical regression."""

from planner.domain import ScenarioGeneratorConfig

def demo_intent(*, seed=42):
    """Каждый split имеет отдельное семейство; стандартный путь использует критерии расписания."""
    from tests.planner.fixtures.antenna import demo_intent as antenna_input
    families = [{"family_id": split + "-antenna", "split": split, "instances": 1,
                 "seed": seed + index, "intent": antenna_input(seed=seed + index, scan_count=2 + index).to_dict(),
                 "objective_names": ["scheduled_time"]}
                for index, split in enumerate(("train", "validation", "test", "ood_test"))]
    configuration = {"generation": {"max_instances": 4, "families": families},
                     "teacher": {"restarts": 3}, "perturbations": {"per_plan": 2, "seed": seed, "move_slots": 2},
                     "selection": {"max_rollouts": 12, "per_instance": 1},
                     "simulation": {"workers": 2, "diagnostic_every": 0},
                     "science": {"enabled": False, "workers": 2},
                     "dataset": {"max_pairs_per_instance": 16}}
    return ScenarioGeneratorConfig(name="training-demo", config=configuration,
                                   provenance={"purpose": "software_pipeline_smoke", "production_training": False})

def smoke_training_configuration(*, seed=42):
    """Небольшая исследовательская сеть; стандартная рабочая архитектура остаётся 53M."""
    return {"seed": seed, "stages": [{"name": "gds_imitation_pretrain", "epochs": 2},
                                      {"name": "simulator_value_training", "epochs": 2}],
            "architecture": {"hidden_size": 128, "layers": 4, "attention_heads": 8, "feedforward_size": 512, "dropout": .1},
            "device": "cpu", "cpu_threads": 2, "max_parameters": 2000000,
            "max_training_steps": 64, "max_validation_steps": 64, "shuffle_buffer": 32,
            "learning_rate": .001, "weight_decay": .01, "gradient_clip_norm": 1., "deterministic": True,
            "batch_size": 1, "optimizer": {"name": "adamw", "betas": [.9, .999], "eps": 1e-8,
                "amsgrad": False, "foreach": False},
            "loss_weights": {"policy": 1., "outcome": {}, "ranking": {}}}
