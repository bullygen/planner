"""Historical synthetic inputs used only for numerical regression."""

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

__test__ = False
