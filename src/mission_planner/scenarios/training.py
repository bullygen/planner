"""Учебный training workflow на antennaarray; SOAP не нужен для этого сценария.

Размер рассчитан на проверку software pipeline на CPU. Это не training set для
production модели; scientific test families и их бюджеты задаются отдельно.
"""

from mission_planner.domain import ScenarioGeneratorConfig


def demo_intent(*, seed=42):
    """Каждый split имеет отдельное семейство; все science labels считаются L4."""
    families = [{"family_id": split + "-antenna", "split": split, "instances": 1,
                 "seed": seed + index, "scenario": "antennaarray", "options": {"scan_count": 2 + index},
                 "objective_names": ["sigma_ut1"]}
                for index, split in enumerate(("train", "validation", "test", "ood_test"))]
    configuration = {"generation": {"max_instances": 4, "families": families},
                     "teacher": {"restarts": 3}, "perturbations": {"per_plan": 2, "seed": seed, "move_slots": 2},
                     "selection": {"max_rollouts": 12, "per_instance": 1},
                     "simulation": {"workers": 2, "diagnostic_every": 0},
                     "science": {"enabled": True, "workers": 2},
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
