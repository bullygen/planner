# Урок 019. Снимок ALMA

В `build/checks/aps-20261214-run/tutorials/result-019.json` запрос J1924-2914 на 1 июня 2023 года, 230 ГГц, завершился через 41,33 с. В `logs/tutorials/019.log` записана 0044_ALMA_UNAVAILABLE. Конкретную сетевую причину по этому журналу определить нельзя.

[Урок](../../../../tutorials/astrometry/01_alma_flux_snapshot.py) вызывает `refresh_calibration_flux` через MissionPlanner. [RefreshCalibrationFlux](../../../../src/planner/plugins/science/astrometry/flux/calibration_tasks.py) сохраняет привязку к исходному каталогу. [refresh_flux](../../../../src/planner/plugins/science/astrometry/flux/alma_flux.py) запрашивает два официальных адреса по очереди. При отказе обоих операция прекращается. Разрешение fallback меняет алгоритм ALMA и не устраняет сетевой сбой.

По сообщению ведущего повтор исходного запроса к [ALMA](https://almascience.org/sc/flux?NAME=J1924-2914&DATE=01-Jun-2023&FREQUENCY=230000000000&MODEL=0&WEIGHTED=true&VERBOSE=0&TEST=false&FALLBACK=false) прошёл. SHA256 полученного XML совпал со снимком `build/checks/project-physics-tutorials-rc3/out/alma.json` от 8 декабря 2026 года, 22:19 UTC. В снимке основной алгоритм, статус 0, оценка 3,96407494 Ян, ошибка 0,03130023 Ян. Оснований менять научный запрос или заменять ответ тестовым нет. Тестовый XML в `tests/planner/astrometry/fixtures/alma` относится к другому источнику и частоте.
