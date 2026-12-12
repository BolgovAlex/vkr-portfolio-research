# Работа с проектом с другого устройства

По результатам, состоянию и следующей задаче начни с [рукописи](research/submission/M09_MOP_MANUSCRIPT.md), [карты артефактов](research/mop_dynamic_policy/ARTIFACT_MAP.md) и [ближайшего цикла](ROADMAP.md#ближайший-цикл). Данные и код текущих расчетов распределены между публичным репозиторием, архивами в GitHub Release и личной копией зафиксированного широкого снимка.

## Получить рабочую копию

Клонируй репозиторий через свою среду разработки или GitHub Desktop. Для командной строки:

```sh
git clone -c core.longpaths=true https://github.com/BolgovAlex/vkr-portfolio-research.git
cd vkr-portfolio-research
```

Параметр `core.longpaths` нужен для длинных имен исходных пакетов на Windows. Обычная загрузка ZIP из GitHub годится для чтения, но для совместной разработки с разных устройств удобнее клон с историей Git.

Если работаешь в облачной среде, подключи к ней этот репозиторий. Нужны Git и Python; старые пути `C:\Users\bolgo\...` из исходных отчетов не являются обязательными рабочими путями на новом устройстве. Платные облачные сервисы для проекта не включались.

## Первый повтор цикла МОП

Из корня клона установи DuckDB версии, указанной в [инструкции префлайта](research/mop_dynamic_policy/panel_preflight/README.md), затем запусти проверку панели признаков и меток. Входы префлайта уже есть в Git

```sh
python -B research/mop_dynamic_policy/panel_preflight/verify.py --check
```

Для двух базовых прогнозов установи версии библиотек из [инструкции расчета](research/mop_dynamic_policy/forecast_benchmark/README.md) и запусти проверку на тех же входах

```sh
python -B research/mop_dynamic_policy/forecast_benchmark/verify.py --check
```

[Постановка](research/mop_dynamic_policy/README.md) и [протокол прогноза](research/mop_dynamic_policy/forecast_benchmark/PROTOCOL.md) описывают задачу и правила проверки

## Повтор работ 10 декабря

Из чистой рабочей копии в Python 3.13.16 повторены 21 исследовательский расчет. Публичный raw v1 содержит 11 дополнительных оригиналов выплат. Точный архив 52 отчетов Nasdaq уже в Git. Скачай только raw v1 и запусти общий повтор по [инструкции и квитанции](research/mop_dynamic_policy/reproduce_main_20261210/README.md). Для полного переобучения моделей используется отдельная среда Python 3.12.16

### Локальный запуск на Windows через WSL

Окружения `cash` (Python 3.13.16) и `ml` (Python 3.12.16) установлены в `~/.local/share/vkr-portfolio-research` в Ubuntu. Код и данные остаются в рабочей папке Windows. По сравнению с нативным Windows запуск через WSL сохраняет разделители путей в контрольных квитанциях. Из корня проекта в PowerShell:

```powershell
wsl -d Ubuntu --cd ((Get-Location).Path) -- bash -lc 'OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 ~/.local/share/vkr-portfolio-research/ml/bin/python -B -m research.mop_dynamic_policy.panel_preflight.verify --check'
wsl -d Ubuntu --cd ((Get-Location).Path) -- bash -lc 'OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 PYTHONHASHSEED=41 ~/.local/share/vkr-portfolio-research/cash/bin/python -B -m research.mop_dynamic_policy.reproduce_main_20261210.run --dividends data/external_archives/data_release_v1_raw_20261117.zip'
```

На ревизии `a2aaa63` проверены два архива переноса, широкий снимок 1990-2026 и 11 исходных страниц дивидендов. Прошли широкий счет на 9 286 сессиях, 15 тестов учета и весов, префлайт S03, базовые прогнозы, поддержка меток и одношаговый расчет Келли и прогнозы по меткам держателя на 12 сигналах. Полное переобучение `quantile_ml --check` разошлось с квитанцией. В декабрьском наборе строгий повтор WSL подтвердил 10 из 21 проверки. Годовые денежные книги расходятся с опубликованными. В трех диагностических прогонах 2021 прошли причинные префиксы и независимая сверка NAV, но конечные NAV и следы сделок отличаются от архива. В частности, первый денежный разрыв книги с историческим прогнозом возник 03.05.2021. Расхождение следует проверить на исходной двоичной среде либо принять новую контрольную версию до запуска ценовой чувствительности. Архивные квитанции сохраняются.

Локальные журналы и `windows-wsl-2021-baseline-diagnostic.json` хранятся в `%LOCALAPPDATA%/Codex/vkr-portfolio-research`. Денежный повтор читает выпущенные прогнозы и ранги. Для переобучения и пересборки рангов см. [среду и входы](research/mop_dynamic_policy/REPRODUCE.md). [Следующие задачи Astra](ROADMAP.md#задачи-для-gpt-63-astra)

Исходный ZIP S09 от 02.12.2026 из выпуска R26 на этом компьютере отсутствует. В `archive-recovery/S09_2020_REPLAY_INPUTS_MEMBER_VERIFIED.zip` рядом с журналами есть восстановленный комплект. Его SHA-256 `3deffcfce835ce0d44f71f127183e45560b15dd88a89226130a6e108082aa079`. Ранги 2020 прошли штатный `--check`. В рангах 2019, 2021 и фильтре допуска 2021 совпали результаты и SHA-256 отдельных входов. Их строгие квитанции дополнительно требуют SHA-256 исходного контейнера R26. [Манифест исходного комплекта](research/submission/r26/verification.json)

## Текущие расчеты S02-S09

Из корня клона на Windows с Python 3.13:

```powershell
py -3.13 -m venv .venv
$python = ".venv/Scripts/python.exe"
& $python -m pip install -r requirements-research.txt
& $python -m tools.data_foundation.verify_joint_coverage --check
& $python -m tools.s09.joint_stress --check
& $python -m tools.s09.dynamic_cushion_stocks --check
```

На Linux/macOS используй `python3.13 -m venv .venv` и `.venv/bin/python` вместо PowerShell-вызовов. Контрольная среда для этих результатов - Windows, Python 3.13.2.

Для прежних денежных пилотов, широкого S09 и доступа к исходным снимкам сохрани файлы в `data/external_archives/`:

| Где взять | Что скачать | Что восстанавливается |
| --- | --- | --- |
| [GitHub Release](https://github.com/BolgovAlex/vkr-portfolio-research/releases/tag/repro-data-2026-11-22) | `VKR_S02_admission_20261122.zip` и `VKR_US_public_input_snapshots_20261122.zip` | Датированный допуск S02 и исходные снимки iShares, State Street, FRED, FINRA и NYSE |
| [Личный Google Диск](https://drive.google.com/drive/folders/1TE7JBQWZHRkbJdD5qbUD6uqM27wVoEH0) | Три файла `VKR_personal_wide_1990_2026.zip.part01` … `.part03` по отдельности | Точная версия 235 889 476 байт цен Johnbrick и три сопровождающих файла. Доступ через личный аккаунт владельца |

Восстановление проверяет SHA-256 архивов и частей. Три части берутся в заданном порядке. Файлы с отличающимися байтами защищены от перезаписи. [Реестр загрузок и хешей](research/portable_inputs.json).

```powershell
& $python tools/portable_inputs.py --restore
& $python tools/portable_inputs.py --long-history --restore
& $python -m tools.long_history.wide_backtest --check
```

Дополнительная сверка Fortive читает две оригинальные страницы из прежнего архива. Скачай [data_release_v1_raw_20261117.zip](https://github.com/BolgovAlex/vkr-portfolio-research/releases/download/data-release-v1-2026-11-17/data_release_v1_raw_20261117.zip) в `data/external_archives/` и выполни:

```powershell
& $python -S tools/data_release/restore_raw_sources.py data/external_archives/data_release_v1_raw_20261117.zip
& $python -m tools.s09.dynamic_cushion_stocks_fortive --check
```

Для прежнего сравнения на SPY достаточно выпущенных входов в Git. `python -m tools.s09.dynamic_cushion` пересчитывает файлы CSV. Следующий запуск с `--check` проверяет хеши входов и результатов. Для повторной сборки номинального допуска FINRA из исходных ответов см. [режим offline](research/s09_intramonth_guard_finra/README.md). Проверку прежних снимков и полный аудит из оригинальных источников см. в [длинной панели](research/data_foundation/README.md), [инструкции v1](research/data_release_v1/REPRODUCE.md) и [первых исследованиях](research/first_research/REPRODUCE.md).

Большие оригиналы SEC для пересборки фундаментальной панели и сырье сверки ранних свечей имеют отдельные инструкции. Для использования выпущенной панели признаков, текущего теста на акциях и широкого денежного ретроспективного счета этот кэш не требуется. Публичный текущий файл `prices.parquet` Johnbrick обновляется. Точное воспроизведение длинного счета требует сохраненного снимка из личного архива. [Сверка ранних свечей](research/s02_extension_1990/daily_price_sources.md).

## Проверить перенос без установки библиотек

```sh
python tools/verify_workspace.py
```

Проверяются контрольные суммы пилота и полученного пакета исследования. Отсутствующие большие архивы отображаются отдельно и не мешают работе с кодом. Для проверки всего исходного снимка, пока файлы не менялись:

```sh
python tools/verify_workspace.py --snapshot
```

После изменений проверка первоначального снимка может обнаружить отличия. Отчеты первых обсуждений ищутся также в [архиве](research/archive/README.md) и сверяются с исходными хешами.

## Повторить имеющиеся проверки A и B

Проверенная локальная версия Python - 3.13. Сначала создай виртуальное окружение:

```sh
python -m venv .venv
```

Активируй его: на Windows PowerShell `.venv\Scripts\Activate.ps1`; на Linux/macOS `source .venv/bin/activate`. Затем выполни:

```sh
python -m pip install -r requirements.txt
python tools/verify_workspace.py --components
```

Можно вместо активации вызывать Python непосредственно из окружения.

Проверки компонентов запускаются во временных копиях, сохраняя прежние отчеты. Это синтетические проверки учета и риска, а не историческая оценка стратегии. Пакеты A/B еще не составляют готовую общую систему; ограничения описаны в roadmap.

`requirements.txt` содержит зависимости этих проверок. Старые сборщики отчетов и дополнительные загрузчики имеют другие зависимости и местами привязаны к прежнему Windows-окружению. Их переносимость не заявляется; готовые отчеты включены в репозиторий.

## Получить большие архивы

В закрытом репозитории открой [Releases / data-handoff-2026-11-17](https://github.com/BolgovAlex/vkr-portfolio-research/releases/tag/data-handoff-2026-11-17). Скачай два ZIP в `data/external_archives/` без переименования:

- `VKR_CVM_DFP_2010_2026.zip`, 176 676 548 байт.
- `VKR_CVM_ITR_2011_2026.zip`, 429 233 788 байт.

В Git эти файлы не добавляются. Реестр и SHA-256 находятся в `research/external_assets.json`. После загрузки:

```sh
python tools/verify_workspace.py --external-required
```

Не распаковывай все CSV без необходимости: исходный пакет оценивает полную распаковку примерно в 15,57 ГБ. Хеши подтверждают целостность переноса. Полнота финансовой истории и пригодность конкретных версий для бэктеста проверяются отдельно.

## Продолжать с нескольких устройств

Перед работой выполни `git pull --ff-only`. После работы сохрани изменения отдельным коммитом и отправь `git push`. Перед переключением устройства отправь завершенные изменения; не редактируй одну и ту же незавершенную работу одновременно в двух копиях.

Для новой задачи открой [ближайший цикл](ROADMAP.md#ближайший-цикл), [критерии приемки](research/acceptance_criteria.md) и [журнал](research/journal.jsonl). Параметры и команды конкретного опыта лежат в его отчете.
