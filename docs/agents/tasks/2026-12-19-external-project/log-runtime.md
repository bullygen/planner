# Общая программа и внешний L5

Проверки на a06a435cee72731c6a0bd73c1cf381e642d0c4a8 с изменениями задачи. Команды запускались из корня под flock /tmp/aps-goal-dec19.lock и python3 scripts/local_check.py --. Подробности установки пяти внешних пакетов и проверка их совместного исполнения в одном проекте приведены в [исследовании](research-runtime.md).

## Подготовка программ S02 и S03

В tests/planner/experiment/test_system_program_contract.py добавлен тест test_prepare_retains_training_module_and_parameters. Непосредственно на проектах S02 и S03 вызов Module.use у совместимого по области тестового модуля записывает training_module и module_parameters. У обоих входов после подготовки проверяются имя модуля, шаги обучения и неизменность исходного объекта.

- Red. Команда `.venv/bin/python -I scripts/planner/check_tests.py --mode source -- -q tests/planner/experiment/test_system_program_contract.py -k training_module` завершилась двумя отказами 1424_SYSTEM_PROGRAM_CONFIGURATION_UNSUPPORTED. Время проверки 2,493 с. Пик 134,25 МиБ.
- Green. Допущено поле training_module в CONFIGURATION_FIELDS компиляторов антенны и КА. Идентификатор берётся из существующей конфигурации и сохраняется в копии. Тем же тестом успешно проверены оба проекта. Вместе с tests/planner/antenna/test_system_program.py и tests/planner/spacecraft/test_system_program.py прошли 23 теста, включая отказ для неизвестных полей. Общее время двух команд 11,307 с. Пик 139,12 МиБ.
- После правки через scripts/planner/build_consumer.py wheel и environment подготовлено отдельное окружение с пересобранной библиотекой. Установлены все пять собранных из руководств провайдеров командой pip install --no-deps --ignore-installed --no-index --no-compile. Время 7,479 с, пик 392,62 МиБ.

## Вызов PPO

В исправленной библиотеке у S03 выбран установленный external_ppo_example.training_module с steps=4. planner.prepare сохранил восемь сканов, example-external-ppo и четыре заданных шага. Сама функция из урока требует один скан. На дополнительном синтетическом мире из трёх станций с одним сканом подготовка также прошла. Попытка изменить длительность в цели уже подготовленного мира штатно отвергается с 1393_SYSTEM_GOALS_CHANGED. Согласовано с ведущим сохранить проверку неизменности целей и использовать для данного учебного алгоритма прямой вход.

На прямом входе external_ppo_example.example_intent(steps=4) выбран внешний L2 с началом интервала 60 с и длиной 30 с. Реальный PPO выполнил четыре шага обучения. Из контракта модели прочитаны награды 20/180, 20/180, 20/180 и 25/180. После store.save и store.open новый MissionPlanner с другим каталогом запуска прочитал те же веса через train(resume=True). Предложение через propose(sandbox=True) допустимо, фактическое время наблюдения 20 с, суммарное время станций 60 с, стоимость scipy.optimize.linear_sum_assignment 0 с. Время 7,590 с, пик 329,06 МиБ. Качество политики на других задачах не оценивалось.

В docs/planner/L5_training/external.md описано прямое подключение входа к train и propose и обе границы применения к программе из мира. Логика учебных модулей, L4 и проверка происхождения целей не менялись.

git diff --check по изменённым файлам прошёл. python3 scripts/planner/check_documentation.py проверил 81 документ, 74 урока и 1877 кодов ошибок за 2,205 с с пиком 27,00 МиБ. Проверка структуры руководства не заменяет исполнение его примеров.
