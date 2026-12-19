# Реестр и исполнение расширений через APS

Начало a06a435cee72731c6a0bd73c1cf381e642d0c4a8. Исследование относится к серверу и отдельному процессу исполнения. Перенос проекта и его разбор в редакторе проверяются отдельно.

## Установка и обнаружение

В пяти docs/planner/L*/external.md и docs/planner/architecture/EXTENSIONS.md подключение к APS предполагает установленную точку входа группы planner.plugins. Python проекта выбирает метод и его настройки. Пакет метода, зависимости и регистрация принадлежат окружению исполнения. После установки нужны перезапуск сервера и совпадение окружений с исполнителями.

- src/planner/runtime/extensions.py, installed_plugins читает встроенный пакет и точки входа из метаданных окружения. Проверяются дубли, версия ядра и контракт фабрики.
- runtime/engines/functional_modules.py, Module.use записывает идентификаторы модулей в профиль или конфигурацию сценария, а параметры в module_parameters. L1 выбирает outer, L2 scheduler, L3 twin, L4 observation и science, L5 training_module. plugin экспортирует фабрики. В отдельном Python notebook_plugins или явный список plugins действуют в пределах процесса.
- src/app/backend/adapters/web/api.py, create_app строит реестр один раз и передаёт его в планировщик, проекты и JobManager. GET /api/catalogue возвращает общий каталог. projects/catalogue/http.py регистрирует проектный GET /api/v1/projects/{project_id}/runtime-catalogue с проверкой доступа, схемами и возможностями текущего окружения. Каталог импортированного окружения содержит сведения об установке. Передача этого описания сама пакеты не устанавливает.

## Выполнение и границы

В projects/http.py маршрут configure выбирает конфигурацию ветки. POST jobs передаёт задание в jobs/job_manager.py, enqueue закрепляет контракты, отпечатки движков и окружение. В jobs/run_controller.py отдельный процесс заново находит установленные модули. Для автономного исполнителя jobs/offline_executor.py также вызывает installed_plugins. jobs/execution/invocation.py сверяет контракт и требования перед вызовом. Для исполнения через jobs/scenario_runner.py локально переданный список plugins служит для предварительной проверки. Передача объектов Python между процессами здесь не предусмотрена.

## Предварительная проверка

В установленном work/python/instrument обнаружены aps.builtin, aps_scripts и decision_transformer. Запуск scripts/app/check_tests.py --mode installed для tests/app/training/core/test_external_http.py и tests/app/application/test_operation_plugins.py дал 4 успешных теста за 9,14 с. Проверки подменяют точки входа или выполняют вызов в том же интерпретаторе. Они не показывают, что пять собранных из учебников пакетов пройдут от каталога до результата в отдельном исполнителе. Для этого нужны реальные установки и задания, в том числе в очереди обучения для PPO.
