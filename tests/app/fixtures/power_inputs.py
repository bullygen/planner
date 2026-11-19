"""Historical electrical inputs for numerical regression only; not a runtime preset."""
def reference_solar_array(*, bus_efficiency, solar_irradiance_w_m2=1361.):
    """Проектный reference из vision_spacecraft §12, с потерей 30% начального КПД.

    По принятому допущению панели постоянно направлены на Солнце и не затенены.
    Поток по умолчанию — reference SORCE на 1 AU, а не расчёт эфемерид.
    КПД доставки на шину задаёт вызывающий код отдельно от ориентации панелей.
    """
    return {"area_m2": 8.17, "efficiency_bol": .268, "degradation_fraction": .30,
            "bus_efficiency": bus_efficiency,
            "solar_irradiance_w_m2": solar_irradiance_w_m2,
            "illumination_model": "sun_tracking_unshadowed",
            "source": "navigator_heritage", "flight_value_confirmed": False}

__test__ = False
