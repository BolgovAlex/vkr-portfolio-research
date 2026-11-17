# Повторение первых исследований

Сохраненный результат: `research/first_research/runs/forecast_pilot_20261117_r2_01`. Полный отчет: `research/first_research_results/first_studies_2026-11-17.md`. Исходники и прогнозы находятся в закрытом репозитории. Платные данные и WIND не требуются.

**Посмотреть и проверить без повторного обучения.**

После клонирования достаточно Python 3.10 или новее:

```sh
python tools/verify_first_research.py
```

Команда проверяет размеры и SHA-256 сохраненных входов, кода, протоколов и результатов по `research/first_research/delivery_manifest.json`. Ничего не скачивает и не обучает. Это проверка целостности, не повторная проверка истинности финансовых данных.

Основные файлы результата:

- `summary.json` - метрики обеих веток, выбранные параметры, размеры обучающих срезов и ограничения.
- `evaluation_predictions.csv.gz` - все выданные прогнозы широкого трека, включая строки без известной следующей метки.
- `fundamental_predictions.csv.gz` - одинаковое покрытие фундаментальной пары.
- `selection_predictions.csv.gz` - ранний подбор параметров, отдельно от поздней оценки.
- `metrics_by_date.csv`, `fundamental_metrics_by_date.csv` - метрики с одинаковым весом каждой даты.
- `attempts.jsonl`, `run_manifest.json`, `environment.json`, `input_hashes.json`, `frozen_config.json` - происхождение и ход запуска. Хеши фундаментальной витрины и допуска дополнительно находятся в `summary.json`.
- `research/first_research/independent_price_agent_review_r2.json` - отдельный пересчет метрик и проверка времени/выборки.

Полный консольный журнал `log.txt` не был создан. Наблюденный выход процесса и это ограничение сохранены в `execution_receipt.json`; записи всех 35 обучений присутствуют в `attempts.jsonl`.

**Повторить вычисления на сохраненных входах.**

Проверенная среда - Python 3.13.2. Зависимости закреплены в `requirements-first-research.txt`. Создай отдельное окружение, затем установи зависимости:

```sh
python -m venv .research_work/first_research_env
```

Windows PowerShell:

```powershell
& .research_work/first_research_env/Scripts/python.exe -m pip install -r requirements-first-research.txt
```

Linux/macOS:

```sh
.research_work/first_research_env/bin/python -m pip install -r requirements-first-research.txt
```

Дальше `PYTHON` означает путь к интерпретатору этого окружения, а не буквальное имя команды. Программа и файлы одинаковы на обеих платформах. Сначала можно выполнить восемь синтетических причинных проверок; имя выходного файла нужно новое:

```sh
PYTHON .research_work/first_research/forecast/run_forecast_pilot.py --config research/first_research/forecast_pilot_protocol_r2.json --mode self-check --self-check-output research/first_research/self_checks_local_rerun.json
```

Повтор полного исследования:

```sh
PYTHON .research_work/first_research/forecast/run_forecast_pilot.py --config research/first_research/forecast_pilot_protocol_r2.json --mode run --with-fundamentals --expected-config-sha256 3a749e5b648f86874f4e3556fddd1adc6115d5cfb420dffb6c86afc6f6c06d13 --run-id forecast_pilot_local_rerun_01
```

Имя запуска должно быть новым: существующую папку программа не перезаписывает. Не меняй исходный конфиг ради удобства запуска. Для нового исследовательского решения нужна отдельная версия протокола с причиной и бюджетом. Повтор на том же периоде уже не является новым неизвестным тестом. Небольшие различия численных результатов между платформами допустимо проверять по метрикам; побайтовое совпадение заново записанного gzip/окружения не ожидается.

Для независимого пересчета сохраненного исходного запуска, без обучения:

```sh
PYTHON .research_work/first_research/prices/review_forecast_pilot.py
```

Проверяющий скрипт сейчас адресует первоначальный r2_01 и перезаписывает свои собственные отчеты проверки. Если требуется сохранить их исходные байты, выполни его в отдельной рабочей копии. `tools/verify_first_research.py` рассчитан на исходную поставку и после сознательных изменений закономерно может показать различия. Не меняй исходный manifest ради устранения такой ошибки.

**Получить исходные ответы поставщиков.**

Для повторного обучения они не нужны: используемые производные входы уже в Git. Для проверки преобразований есть [закрытый выпуск со снимками](https://github.com/BolgovAlex/vkr-portfolio-research/releases/tag/first-research-2026-11-17):

| Архив | Куда положить скачанный файл |
| --- | --- |
| `sec_raw_20261117.zip`, 193 470 988 байт | `data/first_research_us/fundamental_inputs/raw_sec/_bundle/` |
| `raw_yahoo_2007_2021_snapshot_20261117.zip`, 51 293 791 байт | `.research_work/first_research/prices/cache/` |

Для SEC проверь SHA-256, затем распакуй в `data/first_research_us/fundamental_inputs/`: внутри архива уже есть `raw_sec/companyfacts/`, `raw_sec/submissions/` и история ошибок. Инвентаризация 1 815 файлов находится в `data/first_research_us/fundamental_inputs/sec_raw_bundle_manifest.json`. Архив исключает сам каталог `_bundle`.

Два больших общедоступных источника не дублируются в Git: OpenAP `Predictors.parquet` (1,93 ГБ) и FNSPID `full_history.zip` (589,5 МБ). Точные ссылки на закрепленные версии, размеры, локальные пути и SHA-256 находятся в `input_sources.json`. Скачай именно эти версии по указанным путям. Новая выгрузка текущей Yahoo/SEC вместо сохраненного снимка не считается тем же входом.

После получения всех четырех больших файлов:

```sh
python tools/verify_first_research.py --raw
```

Исходные сборщики сохранены в `.research_work/first_research/prices/`, `sec/`, `openap/`; они используют сохраненные snapshots и registry. Пересборку выполняй в отдельной копии, чтобы сохранить оригинальные допуски и результаты. Для OpenAP выбранный срез, таблицы и рисунки уже включены в Git. Код исследования `coverage_study.py` читает закрепленный полный файл; `dependence_figures.py` строит описательные дополнения без целевых доходностей.

Границы воспроизведения: 2021 cohort ретроспективен, идентичности выпусков не полностью проверены, adjusted close не является ценой исполнения, полный исторический снимок локально доступен. Здесь не было портфельного бэктеста, комиссий или калибровки годового VaR. Эти ограничения нельзя снять успешным повтором вычислений.
