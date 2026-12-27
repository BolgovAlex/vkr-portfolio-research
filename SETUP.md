# Работа с проектом с другого устройства

[Ближайший цикл](ROADMAP.md#ближайший-цикл) определяет задачу и границы доступа. Для повтора открой [указатель приемок США](research/hq_reviews/README.md#задания-и-приемка) и выбери строку по номеру задания. В правом столбце найди итоговый отчет с командами и версиями входов

## Получить рабочую копию

Для клонирования нужен Git, для проверок - Python. После клонирования выполняй команды из корня проекта

```sh
git clone -c core.longpaths=true https://github.com/BolgovAlex/vkr-portfolio-research.git
cd vkr-portfolio-research
```

Параметр `core.longpaths` нужен для длинных имен на Windows. Для чтения достаточно ZIP. Абсолютные пути из старых отчетов относятся к исходным устройствам

## Как выбрать версию

Сверь SHA и дату из отчета с нужной редакцией. Например, для [результата R78](research/hq_reviews/r79/README.md#воспроизведение) нужны [зафиксированные входы](research/hq_reviews/r79/inputs.json) и проверка из папки r79. Номер папки сам по себе не определяет номер принятого расчета

[Карта расчетов](research/mop_dynamic_policy/ARTIFACT_MAP.md) связывает главы [рукописи](research/submission/M09_MOP_MANUSCRIPT.md) с исходными работами. [Критерии приемки](research/acceptance_criteria.md) и [журнал](research/journal.jsonl) описывают границы проверки

## Продолжать с нескольких устройств

Если у своей ветки настроено отслеживание удаленной, выполни `git pull --ff-only` перед началом работы. Перед сменой устройства сохрани законченные изменения отдельным коммитом и отправь их в свою ветку через `git push`. Для общей сборки действует [порядок работы чатов и штаба](AGENTS.md#исследовательский-процесс)

## Архивные проверки

Ниже приведены команды для конкретных выпусков. У каждого своя среда и свои входы. Исчерпанные попытки не возобновляем. Резерв закрыт, [работа по Московской бирже](ROADMAP.md#moex) на паузе

- [Панель и базовые прогнозы](#первый-повтор-цикла-моп)
- [Комплект от 10 декабря и расхождения WSL](#повтор-работ-10-декабря)
- [S02-S09, широкая история и Fortive](#архивные-расчеты-s02-s09)
- [Исходный снимок](#проверить-перенос-без-установки-библиотек), [пилоты A и B](#повторить-имеющиеся-проверки-a-и-b), [архивы CVM](#получить-большие-архивы)

### Первый повтор цикла МОП

Входы [проверки панели](research/mop_dynamic_policy/panel_preflight/README.md) есть в Git. Проверенная версия DuckDB - 2.0.1

```sh
python -B research/mop_dynamic_policy/panel_preflight/verify.py --check
```

Для [двух базовых прогнозов](research/mop_dynamic_policy/forecast_benchmark/README.md) дополнительно нужен NumPy 2.5.5

```sh
python -B research/mop_dynamic_policy/forecast_benchmark/verify.py --check
```

[Постановка](research/mop_dynamic_policy/README.md) и [протокол прогноза](research/mop_dynamic_policy/forecast_benchmark/PROTOCOL.md) описывают задачу и правила проверки

### Повтор работ 10 декабря

В Python 3.13.16 воспроизвели 21 расчет ревизии e887eba. Для этой редакции нужен raw v1 с 11 оригиналами выплат. Архив 52 отчетов Nasdaq уже в Git. Для полного переобучения использовали Python 3.12.16

[Инструкция, архив и квитанция](research/mop_dynamic_policy/reproduce_main_20261210/README.md)

#### Локальный запуск на Windows через WSL

На исходном устройстве в Ubuntu использовали окружения `cash` (Python 3.13.16) и `ml` (Python 3.12.16) в `~/.local/share/vkr-portfolio-research`. Команды PowerShell предполагают те же пути. Код и данные остаются в рабочей папке Windows, WSL сохраняет разделители путей в контрольных квитанциях

```powershell
wsl -d Ubuntu --cd ((Get-Location).Path) -- bash -lc 'OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 ~/.local/share/vkr-portfolio-research/ml/bin/python -B -m research.mop_dynamic_policy.panel_preflight.verify --check'
wsl -d Ubuntu --cd ((Get-Location).Path) -- bash -lc 'OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 PYTHONHASHSEED=41 ~/.local/share/vkr-portfolio-research/cash/bin/python -B -m research.mop_dynamic_policy.reproduce_main_20261210.run --dividends data/external_archives/data_release_v1_raw_20261117.zip'
```

**Результат WSL на ревизии a2aaa63** - в декабрьском наборе совпали 10 результатов из 21. Полное переобучение `quantile_ml --check` и годовые денежные книги разошлись с архивом. В трех диагностических прогонах 2021 прошли причинные префиксы и независимая сверка NAV, но конечные NAV и следы сделок отличались. Первый денежный разрыв у исторического прогноза возник 03.05.2021. Для проверки чувствительности этих книг к цене требовалась исходная двоичная среда либо новая принятая контрольная версия

На этой же ревизии проверены два архива переноса, широкий снимок 1990-2026 и 11 страниц дивидендов. Прошли широкий счет на 9 286 сессиях, 15 тестов учета и весов, проверка S03, базовые прогнозы, поддержка меток, одношаговый расчет Келли и прогнозы по меткам держателя на 12 сигналах

Журналы исходного устройства и `windows-wsl-2021-baseline-diagnostic.json` хранились в `%LOCALAPPDATA%/Codex/vkr-portfolio-research`. Денежный повтор читает выпущенные прогнозы и ранги. Для переобучения и пересборки рангов нужны [среда и входы](research/mop_dynamic_policy/REPRODUCE.md)

Исходный ZIP S09 от 02.12.2026 из выпуска R26 на исходном устройстве отсутствовал. В `archive-recovery/S09_2020_REPLAY_INPUTS_MEMBER_VERIFIED.zip` рядом с журналами находился восстановленный комплект. Его SHA-256 `3deffcfce835ce0d44f71f127183e45560b15dd88a89226130a6e108082aa079`. Ранги 2020 прошли штатный `--check`. В рангах 2019, 2021 и фильтре допуска 2021 совпали результаты и SHA-256 отдельных входов. Их строгие квитанции дополнительно требуют SHA-256 исходного контейнера R26. [Манифест исходного комплекта](research/submission/r26/verification.json)

<a id="текущие-расчеты-s02-s09"></a>

### Архивные расчеты S02-S09

Для проверок этой редакции использовали Windows и Python 3.13.2

```powershell
py -3.13 -m venv .venv
$python = ".venv/Scripts/python.exe"
& $python -m pip install -r requirements-research.txt
& $python -m tools.data_foundation.verify_joint_coverage --check
& $python -m tools.s09.joint_stress --check
& $python -m tools.s09.dynamic_cushion_stocks --check
```

На Linux/macOS используй `python3.13 -m venv .venv` и `.venv/bin/python` вместо вызовов PowerShell

Для денежных пилотов и широкого S09 сохрани нужные архивы в `data/external_archives/`

| Где взять | Что скачать | Что восстанавливается |
| --- | --- | --- |
| [GitHub Release](https://github.com/BolgovAlex/vkr-portfolio-research/releases/tag/repro-data-2026-11-22) | `VKR_S02_admission_20261122.zip` и `VKR_US_public_input_snapshots_20261122.zip` | Датированный допуск S02 и исходные снимки iShares, State Street, FRED, FINRA и NYSE |
| [Личный Google Диск](https://drive.google.com/drive/folders/1TE7JBQWZHRkbJdD5qbUD6uqM27wVoEH0) | Три файла `VKR_personal_wide_1990_2026.zip.part01` … `.part03` по отдельности | Точная версия 235 889 476 байт цен Johnbrick и три сопровождающих файла. Доступ через личный аккаунт владельца |

Восстановление сверяет [хеши архивов и частей](research/portable_inputs.json), собирает части по порядку и сохраняет локальные файлы с отличающимися байтами без перезаписи

```powershell
& $python tools/portable_inputs.py --restore
& $python tools/portable_inputs.py --long-history --restore
& $python -m tools.long_history.wide_backtest --check
```

Дополнительная сверка Fortive читает две оригинальные страницы из прежнего архива. Скачай [data_release_v1_raw_20261117.zip](https://github.com/BolgovAlex/vkr-portfolio-research/releases/download/data-release-v1-2026-11-17/data_release_v1_raw_20261117.zip) в `data/external_archives/`

```powershell
& $python -S tools/data_release/restore_raw_sources.py data/external_archives/data_release_v1_raw_20261117.zip
& $python -m tools.s09.dynamic_cushion_stocks_fortive --check
```

Для сравнения на SPY достаточно входов в Git. `python -m tools.s09.dynamic_cushion` пересчитывает CSV, повтор с `--check` проверяет хеши входов и результатов

[Номинальный допуск FINRA из сохраненных ответов](research/s09_intramonth_guard_finra/README.md)

[Длинная панель](research/data_foundation/README.md), [выпуск v1](research/data_release_v1/REPRODUCE.md) и [первые исследования](research/first_research/REPRODUCE.md)

Для пересборки фундаментальной панели и [сверки ранних свечей](research/s02_extension_1990/daily_price_sources.md) нужны отдельные исходники. При работе с выпущенной панелью кэш SEC не требуется. Публичный `prices.parquet` Johnbrick меняется. Для точного повтора широкого счета нужен сохраненный снимок из личного архива

### Проверить перенос без установки библиотек

```sh
python tools/verify_workspace.py
```

Проверяются контрольные суммы пилота и полученного пакета исследования. Отсутствующие большие архивы показаны отдельно. Команда с `--snapshot` предназначена только для неизмененной первоначальной копии

```sh
python tools/verify_workspace.py --snapshot
```

На более поздних ревизиях отличия от начального снимка ожидаемы. Первые отчеты сверяются с исходными хешами также в [архиве](research/archive/README.md)

### Повторить имеющиеся проверки A и B

Для синтетических проверок учета и риска использовали Python 3.13

```sh
python -m venv .venv
```

Активация в Windows PowerShell - `.venv\Scripts\Activate.ps1`, в Linux/macOS - `source .venv/bin/activate`

```sh
python -m pip install -r requirements.txt
python tools/verify_workspace.py --components
```

Можно вызывать Python напрямую из окружения. Проверки проходят во временных копиях и сохраняют прежние отчеты

Проверки A и B охватывают отдельные компоненты. Исторический результат портфеля по ним установить нельзя

`requirements.txt` относится к этим проверкам. Старые сборщики и загрузчики используют другие зависимости и местами привязаны к прежней среде Windows

### Получить большие архивы

Для проверки архивов CVM сохрани два ZIP из [выпуска 17 ноября 2026 года](https://github.com/BolgovAlex/vkr-portfolio-research/releases/tag/data-handoff-2026-11-17) в `data/external_archives/` без переименования

- `VKR_CVM_DFP_2010_2026.zip`, 176 676 548 байт
- `VKR_CVM_ITR_2011_2026.zip`, 429 233 788 байт

Оба архива хранятся вне Git. [Реестр и SHA-256](research/external_assets.json)

```sh
python tools/verify_workspace.py --external-required
```

Хеши подтверждают целостность переноса. Пригодность истории для бэктеста проверяется отдельно. Полная распаковка потребует около 15,57 ГБ и для проверки хешей не нужна
