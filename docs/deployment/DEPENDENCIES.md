# Внешние библиотеки и данные

Из корня репозитория можно проверить состояние и подготовить библиотеки:

```bash
python scripts/dependencies.py status
python scripts/dependencies.py sync
python scripts/dependencies.py wheel
python scripts/dependencies.py soap-adapter-wheel
```

Состав и версии берутся из файлов в `external/dependency_manifests`.
После сборки устанавливаются созданные Python-пакеты. Внешние исходники
размещены по предметным областям: GDS в `optimization`, SOAP и SoapAdapter
в `spacecraft`, модель задержек в `astrometry`.

Для научных задержек отдельно подготавливаются полная ARIADNA, её каталоги,
данные ориентации Земли и планетные эфемериды:

```bash
python scripts/dependencies.py sync --with-science
python scripts/dependencies.py ariadna-wheel
python -m pip install --no-index --find-links build/wheels asc-ariadna-runtime
```

Обычное планирование не включает научную модель задержек автоматически.
Установка SOAP получает раздельные каталоги кода и данных; её параметры
описаны в [Python API SoapAdapter](../external/SOAP.md).

[Навигация по руководству](../README.md) · [Примеры для блокнота](../TUTORIALS.md).
