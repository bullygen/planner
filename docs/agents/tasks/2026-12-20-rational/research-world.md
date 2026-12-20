# Мир и встроенные обучающие данные

## База и путь

Ветка codex/rational-api, e01fe3b64a4d004acc80ed65e992d0f253e5a9d4. На момент исследования в работе docs/agents/SESSION.md и каталог задачи. Прочитаны AGENTS.md, CURRENT.md, SESSION.md, WORKING_RULES.md и указания роли aps_research. Измерения исходных файлов по AST и поиск символов под общим локальным ограничителем.

- Исходные данные находятся непосредственно в tutorials/scenarios/S06/world.py и S07/world.py. Каждый make_world собирает отдельный контрольный сеанс и словарь world.additional. Изменения сети контрольного сеанса не должны сами менять обучающую сеть. Эталон для сравнения — содержимое файлов на e01fe3b и собранный проект. Текущий архив S06 не годится для восстановления прежних меток, хешей и начальных значений S07. Для нового архива есть S07/variants.py, make_variant и TrainingArchive.
- src/planner/world_source.py, load_world_project вызывает доверенный make_world, берёт нативные модели и строит остальные элементы через MissionProject.from_dict. В статическом пути _additional и _literal разбирают конечные присваивания. read_world_source читает физику и входы без вызова произвольного кода. src/app/backend/projects/code/physical_sources.py, _decode_world получает те же входы через include_inputs. bind_additional вызывает with_world_inputs. Полная перегенерация и точечная правка должны остаться согласованными.
- S06/main.py использует session-families для generate_training_instances, S07/main.py — training-trajectories для train и transfer-holdouts для compare_decision_policies. Путь до обучения и новая сеть проверяются tests/planner/experiment/test_learning_projects.py. В test_world_inputs.py покрыта независимость списков сканов и контроль статической и нативной сборки.

## Объём повторений

Сравнение полей с учётом Python-типов по repr на исходной ревизии. У S06 2200 физических строк. Восемь ExperimentIntent отличаются только goals и scenario. У восьми ScenarioSnapshot совпадают 14 полей из 16, у конфигураций 15 из 16, меняются станции. У 24 станций совпадают девять полей из 15. У 42 ObservationGoal совпадают 11 из 13, различны только имя и цель. У S07 1734 строки, восемь тренировочных траекторий и четыре контрольных случая. У 20 ObservationGoal совпадают 11 из 13, у 24 Action десять из 14. Метки, значения состояний, ссылки на реальные входы и идентификаторы оставляем явно.

Для воспроизведения SHA-256 дополнительных входов используется UTF-8 сериализация json.dumps(sketch.additional, sort_keys=True, ensure_ascii=False, separators=(',', ':')). Эталоны S06 fc7d80609f6f66f33720a7e27f84f9938fcc8f050b6e67925fd1e1a5a66dd416 и S07 de98a43e7b90bb3d4728590fe6cfea503bc3e51fbb6bfde4ec6dd4cd55b4e067.

Штатный _additional_source уже выносит длинные идентичные записи, но распечатывает всю структуру даже при отличии одного поля. Можно выделять общие поля записей с одинаковыми ключами и типом. Нужны редактируемые Python-словари с независимыми копиями и точечными изменениями. Технические параметры isactive, payload_refs, provenance у типизированных входов определены MSB и planner.domain.models.Entity. Проверить восстановление через штатные записи, сохранив явно заданные отличия. Основной контур _expression для управляющего мира уже распознаёт некоторые общие поля, однако скрывает технические поля через world.saved, непригодный для самостоятельных данных обучения.

## Размещение

src/planner/authoring.py, WorldSketch.__init__ создаёт World с model=None и подменяет его _layout своим definition. Затем place обращается к _design._placed, а получатель в _component привязывается к вспомогательному миру. Скрытый World не знает о наблюдениях черновика. Для обоих интерфейсов достаточно одного владельца размещения, общей проверки ролей и общей записи components, mounts и model_bindings. Разные формы mount и observe сохраняются. _placements в world_source.py проверяет полное совпадение исходных массивов и использует _carrier_id, при неполном мире остаётся путь явных полей. Дополнительных прямых вызовов _design, _layout или _placed в исходниках и тестах planner не найдено.
