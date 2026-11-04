# Troubleshooting

Ошибки request-контракта возникают в APS до native запуска:

| Код | Что исправить |
| --- | --- |
| `SIMULATOR_CONTRACT_UNSUPPORTED` | Указать `contract_version="1.0"` |
| `SIMULATOR_REQUEST_INVALID` | Передать все шесть полей envelope; payload/options должны содержать конечные JSON данные |
| `SIMULATOR_ID_MISMATCH` | Адресовать SOAP-адаптеру `simulator="soap"` |
| `SIMULATOR_OPERATION_UNSUPPORTED` | Использовать объявленные capabilities: `validate` или `propagate` |
| `SIMULATOR_OPTIONS_INVALID` | Проверить options выбранной операции, timeout и команды actions |
| `SIMULATOR_RESULT_INVALID` | Исправить backend/тестовый double: он должен вернуть нормализованный `SimulationResult` |

Формат и различие `request_id`/`run_id` описаны в [API](README.md#запросы).

`INSTALL_FAILED` означает, что сертифицированного active ещё нет. Проверьте
доступ к GitHub, затем установите зависимости через `setup_ubuntu.sh` и снова
запустите `01_status_and_install.py`. Подробная ошибка находится в
`status.json.last_update.error`.

`READY_WITH_UPDATE_ERROR` безопасен для offline-запуска: обновление не прошло,
но active не менялся. `RELEASE_TAG_CHANGED` требует ручной проверки upstream;
не удаляйте status и не обходите проверку commit.

При `INPUT_INVALID` сначала смотрите `issues`, затем точный
`history/<run-id>/input.json`. SOAP исторически возвращает exit code 0 даже для
части входных ошибок, поэтому exit code не является признаком успеха.

`1461_reaction_wheels.parameters` может указывать на отсутствующий или неверный
`dump_speed`/`acc_speed`. Задайте оба поля положительными конечными числами из
конфигурации выбранного привода. Не копируйте параметры синтетического примера
как характеристики аппарата; нуль `acc_speed` и неявное равенство двух величин
не поддерживаются. Полное имя проблемного поля находится в `issue.message`.

При `INFEASIBLE` измените конфигурацию маховиков или action. Коннектор уже
завершил зависшую process group; увеличивать timeout для маркера трёх маховиков
бесполезно. При `TIMEOUT` проверьте stdout/stderr и наличие частичных файлов:
они сохранены, но не объявлены успешным результатом.

`SOAP_ACTION_NOT_OBSERVED` означает явный `FLAG=0` в native таблице действий.
Номера строк указаны в issue, подробные поля — в `action_outcomes.json`.
Проверьте исходную и требуемую длительности (`duration_s`, `sd_time_s`),
параметры управления и diagnostics. `FLAG=1` не отменяет отдельный отказ
составного L3 по ресурсам, наведению или доступности приборов.

Успешный процесс обязан создать корректные `ephemeris.txt`, `telemetry.txt` и
`output_info.txt`. Поддерживаются оба upstream terminator:
`#End of header` и `#End of YAML header`. Если процесс завис после полной
записи, коннектор может завершить его досрочно только после физической проверки
всех файлов и временного покрытия.

При `PROVENANCE_INPUT_CHANGED` сравните `before` и `after` в
`history/<run-id>/run-provenance.json`: менялся input, исполняемый файл,
установка или внешний asset. Закрепите версии и прекратите изменение этих
файлов во время задания. Учебный pipeline не кэширует такой результат и не
использует его как отрицательный физический label. Повтор выполняется на сервере.
