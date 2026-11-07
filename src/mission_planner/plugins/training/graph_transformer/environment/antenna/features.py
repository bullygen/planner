"""Training features только antennaarray; азимут/высота остаются в station nodes."""


def state_features(configuration):
    """Состояние сети не содержит АКБ, топлива, температуры или quaternion КА."""
    return {"elapsed_s": configuration.get('antenna_execution', {}).get('resume_s', 0.),
            "available_resource_fraction": sum(s.get("available", True) for s in configuration["stations"]) /
            max(1, len(configuration["stations"]))}


def telemetry_features(row):
    """Только явно выданные наземным twin скалярные признаки сети."""
    return {key: row[key] for key in ('available_resource_fraction', 'elevation_margin_deg')
            if key in row and row[key] is not None}
