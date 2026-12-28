# Как использовать и проверить выпуск данных v1

Все команды запускаются из корня репозитория. Это работа с данными, без обучения моделей. Канонический фундаментальный слой - `issuer_layer_v5`; предыдущие попытки сохранены для истории.

## На другом устройстве

1. Клонировать закрытый репозиторий или выполнить `git pull --ff-only`.
2. Проверить перенос без установки библиотек:

```sh
python -S tools/data_release/verify_release.py
```

3. Для чтения Parquet создать отдельное окружение. Проверенная версия Python - 3.13.2:

```sh
python -m venv .venv-data
.venv-data/Scripts/python.exe -m pip install -r requirements/data.txt
.venv-data/Scripts/python.exe tools/data_release/integration/load_data.py --smoke --verifycomponentfiles
```

На Linux/macOS путь к Python в окружении: `.venv-data/bin/python`. В `requirements/data.txt` нет библиотек обучения моделей. Проверка загрузчика читает данные и проверяет границы таблиц, ничего не обучает.

Основная точка входа - `data/release_v1/manifest.json`. Загрузчик возвращает признаки и будущие исходы раздельно. Отсутствующие будущие метки остаются отсутствующими, технические причины пропусков не добавляются к признакам автоматически. Пересборка таблиц при обычном чтении не требуется.

## Исходные ответы поставщиков

Новые сырые ответы Yahoo, Nasdaq, SEC и дивидендных справочников лежат в закрытом [выпуске data-release-v1-2026-11-17](https://github.com/BolgovAlex/vkr-portfolio-research/releases/tag/data-release-v1-2026-11-17). Скачать `data_release_v1_raw_20261117.zip` в `data/external_archives/`, затем:

```sh
python -S tools/data_release/restore_raw_sources.py data/external_archives/data_release_v1_raw_20261117.zip
python -S tools/data_release/verify_release.py --raw-required
```

Распаковщик проверяет SHA-256 архива и каждого файла, безопасные пути и уже существующие снимки. Отличающиеся файлы не перезаписываются. Реестр: `research/data_release_v1/external_assets.json`. Доступ к закрытому выпуску требует входа в GitHub; новые обращения к поставщикам не нужны.

Для полного повторного аудита дополнительно нужны два прежних исходных архива из `research/first_research/input_sources.json`: SEC CompanyFacts/Submissions и Yahoo 2007-2021. Они находятся в закрытом [выпуске first-research-2026-11-17](https://github.com/BolgovAlex/vkr-portfolio-research/releases/tag/first-research-2026-11-17). Проверить их SHA-256 по этому реестру. Архив SEC содержит верхнюю папку `raw_sec/`: распаковать в `data/first_research_us/fundamental_inputs/`. Архив Yahoo содержит `yahoo/`: распаковать в `archive/workspace/first_research/prices/cache/`. Большие полные архивы FNSPID и OpenAP для чтения выпущенных таблиц и повторения перечисленных проверок не требуются.

## Подробные проверки без обучения

После восстановления исходников:

Для повторного содержательного аудита использовать отдельную рабочую копию: перечисленные ниже скрипты сохраняют новые отчеты проверок и могут обновить их временные отметки. Замороженные отчеты исходного выпуска не заменять результатами повторного запуска. Быстрый `verify_release.py` выше ничего не перезаписывает.

```sh
python -S tools/data_release/verify_market_and_dividends.py
.venv-data/Scripts/python.exe tools/data_release/prices/validate_release.py
.venv-data/Scripts/python.exe tools/data_release/fundamentals/verify.py --build-id issuer_layer_v5
.venv-data/Scripts/python.exe tools/data_release/integration/verify.py
.venv-data/Scripts/python.exe tools/data_release/execution_bridge/verify.py
.venv-data/Scripts/python.exe tools/data_release/review/review_prices.py
```

Точные команды и допуски каждой части также описаны в соседних README: `identity`, `prices`, `fundamentals`, `integration`. Проверки пересчитывают контрольные суммы, арифметику и доступность данных; это не результаты портфельного эксперимента.

Пересборку выполнять в новом выпуске/новом `build-id`, сохраняя входные снимки и не меняя опубликованные таблицы. Повторное обращение к живому Yahoo/SEC может дать другую версию истории. Ее нельзя незаметно подставлять под контрольные суммы v1. Период 2022+ не входит в выпущенную панель исходов; сохраненные ответы с такими котировками используются только для извлечения поздних технических коэффициентов нормализации.

Манифест фиксирует состояние кода и документации на момент выпуска. Последующие осмысленные изменения README или roadmap могут дать ожидаемое отличие их хешей; исходные манифесты v1 ради этого не редактировать.
