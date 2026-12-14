# Каталоги данных и встроенная IDE

Исходный коммит `66b6cd8f63bd230b1431b18e00675ec38f0bcf15`. При передаче задачи изменены SESSION.md и файлы задачи. Применён общий последовательный `$C` из [плана](plan.md). Сайт владельца и Docker не запускались.

## Создание data

В чистом каталоге запустил `SoapAdapter().status()` и `history()` без MISSION_PLANNER_DATA. Даже при отсутствии установленного симулятора конструктор SoapSimulator создавал `data/system/simulators/soap/history` относительно текущего каталога. Это воспроизвелось и при рабочем каталоге `src/planner`. Такой конструктор вызывали урок проверки установки и тест с Capture. Подключение контейнерного тома для локальных вызовов Python не действует.

- Red. `"$C" -- "$P" -I scripts/planner/check_tests.py --mode source -- -q tests/planner/deployment/test_data_root.py` дал 5 ошибок, 3 пройденных проверки за 0,24 с. Запрос статуса создавал каталоги, автономная валидация писала в data, CLI и библиотека по-разному распознавали БД.
- Адаптер создаёт историю при первой записи. В новом локальном окружении он использует build/aps. Явные параметры и MISSION_PLANNER_DATA имеют приоритет. Сохранены прежние таблицы, история, ветвь с проектами, system/jobs.sqlite и aps.sqlite. CLI зависимостей берёт корень из адаптера.
- Обновлены требования и пакет SOAP до 0.2.6. Собраны `"$C" -- "$P" -I scripts/planner/dependencies.py soap-adapter-wheel` и `"$C" -- "$P" -I scripts/planner/build_consumer.py wheel --output build/checks/single-ide-planner`. Оба wheel поставлены в $P через `-I -m pip install --no-deps --no-index --no-compile --force-reinstall`. Green той же командой теста дал 8 из 8 за 0,22 с.
- `"$C" -- "$P" -I scripts/planner/check_tests.py -- -q tests/planner/deployment/test_data_root.py tests/planner/spacecraft/soap/test_{simulator_history,soap_execution_contract,soap_dependency_install,soap_layout,external_soap_api}.py` дал 60 из 60 за 2,88 с. Проверка `scripts/planner/check_runtime.py --models` в общей среде обнаружила установленное приложение. В отдельной временной среде planner без app через scripts.checks.build.environment проверены 567 файлов, GDS 0.3.0 и SOAP 0.2.6. Среда удалена.
- Проверены и удалены через rmdir только пустые каталоги под data и сам data. Повторный запуск `"$C" -- "$P" -I tutorials/spacecraft/soap/01_status_and_install.py` вернул READY. Вызов status и history из обоих рабочих каталогов не создал data. Прежнюю .venv с другими версиями planner и SOAP не менял. Для исполняемого приложения нужен новый wheel.
- После проверки владельца, состава, ссылок, открытых дескрипторов и рабочих каталогов процессов удалены шесть брошенных TemporaryDirectory от SoapTwin без проекта. В /tmp/aps-soap-… с 12–13 декабря оставались копии Files и history на 2 544 386 048 байт по st_blocks. Системные файлы блокировок и кэш шрифтов оставлены.

## Дополнение по IDE

- В scenario-ide.mjs и edit-sketch.mjs заменены обращения к старому фрейму и запуску отдельной среды. Проверяются команды CodeMirror, прямой ввод, предпросмотр, сохранение в Git и применение вычислений. Контроль исходников Node до замены выявил обращения к прежнему редактору. После замены оба файла проходят `"$C" -- "$N" --check` и контроль отсутствия старых команд.
- Обновлены guide/code, WORKSPACES, SOURCE, MCP, PROGRESS и описание S08. С помощью `"$C" -- "$P" -I -c` проверены 9 блоков функциями scripts.checks.examples.blocks и verify из руководства, README расширения, SOURCE и S08. `git diff --check` чист.
- Интеграционную проверку браузера со сборкой выполняет ведущий. Wheel planner в build/checks/single-ide-planner остаётся до конца его проверки.
- Через `"$C" -- "$N" --input-type=module -e` проверил функцию goToPython на настоящей CodeMirror из src/app/web в Chromium 1366×768 без сервера. Переход на строку 401 и ввод world.settings перед return world сработали за 1,05 с вместе со сборкой теста Vite. После добавления инструкций к кнопкам истории и передачи выделения повторно пройдены все 9 примеров и проверка git diff. При итоговом осмотре data, src/planner/data и временные копии /tmp/aps-soap-* отсутствуют.
