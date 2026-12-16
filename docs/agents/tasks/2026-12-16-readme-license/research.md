# Исследование лицензии

Ревизия 0b8aae1. Корневого LICENSE нет. В обоих pyproject.toml отсутствует лицензия. У редактора в [package.json](../../../../src/app/ide_extension/package.json) и корневой записи package-lock.json указано UNLICENSED, а LICENSE.txt прямо исключает предоставление прав.

- Для planner достаточно корневого LICENSE с текстом MIT и полей `license = "MIT"`, `license-files = ["LICENSE"]` в разделе project. Пакет собирается из корня.
- Для aps-app нужны те же поля в src/app/pyproject.toml. [Сборщик](../../../../scripts/app/build_consumer.py) копирует во временный каталог только pyproject.toml, setup.py и backend. Добавить копирование корневого LICENSE в staging. Для прямой сборки из src/app подойдёт своя идентичная копия LICENSE и включение в список копирования. Отразить выбранный путь в тестовом checkout [test_container_deployment.py](../../../../tests/app/deployment/test_container_deployment.py) около строки 281.
- В редакторе заменить обе записи UNLICENSED на MIT и LICENSE.txt на полный текст. Флаг private ограничивает публикацию npm. Оставить его. [Сборка VSIX](../../../../scripts/app/build_ide.py) уже проверяет совпадение файла.
- Проверить License-Expression и содержимое .dist-info/licenses в обоих wheel. Для локальной ссылки из README учесть список source_files в scripts/app/build_reference.py, иначе встроенная справка покажет недоступную ссылку. Не менять сторонние уведомления, условия библиотек и происхождение научных таблиц. Сборки в рамках исследования не запускались.
