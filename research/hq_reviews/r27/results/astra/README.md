# R27 / Astra - вход Келли для H и B

**PASS до границы поиска, 22.12.2026**. На 12 сигналах США от 31.12.2019 до 30.11.2020 приняты 24 отдельных пакета. Для четырех сохраненных пакетов подтверждены 16 сертификатов R25 и все 70 целевых количеств, включая 66 CELL и 4 HOLD. У H на 31.01.2020 подтверждены остаток 148 FE и цель 202

На остальных 20 примерах проверены только подготовка задачи и отказ без доказательства. Каждый счет начинается со 100 000 USD и полной пустой описью позиций и очередей. Результат проверки без доказательства - **UNKNOWN**. Цели для этих счетов не выдаются. Сходимость нового поиска неизвестна. Поиск, торговля и годовой прогон не запускались

[Готовность 24 пакетов](output/readiness.csv)

[Команды, зависимости и SHA-256 по каждому пакету](output/commands.json)

[Проверенные сертификаты](output/certificates.csv)

[Сверенные количества](output/targets.csv)

[20 ожидаемых отказов без доказательства](output/issues.csv)

## Вызов из сборки

[kelly.py](kelly.py) принимает связанный Packet из [Catalog R26](../../../r26/results/astra/intake.py). [Sources](sources.py) выдает такой пакет для закрепленных состояний. Пример из корня клона проверяет уже сохраненные доказательства

~~~python
from pathlib import Path
from tempfile import TemporaryDirectory
from research.hq_reviews.r27.results.astra import kelly

root = Path.cwd()
packet = kelly.Sources(root).packet("H", "2020-01-31")
evidence = root / "research/hq_reviews/r25/pilot/nominal/decisions/H_2020-01-31"
with TemporaryDirectory() as work:
    job = kelly.prepare(root, packet, Path(work) / "job")
    result = kelly.verify(root, packet, evidence, Path(work) / "checked")
    print(job["argv"], result["certificates"], result["positions"])
~~~

**prepare(root, packet, work)** требует новый каталог work. Возвращает cwd, argv, версию Python, пакеты, хеши кода и файлов, матрицы и порядок представлений. В input лежат только forecast.json, marks.csv, state.csv и holdings.csv одной книги и даты. В code лежат проверенные модули R22 и локальная привязка календаря. Команда из argv предназначена для отдельного допуска штаба, ее исполнитель в R27 не вызывается

**verify(root, packet, evidence, out)** заново проверяет исходный пакет в отдельном процессе без run.py и search.py Келли. В evidence ожидаются пять файлов формата R22 - source.json, candidate.json, proof.json, status.json и контрольный targets.csv. [Штатная проверка](../../../r22/results/astra/verify.py) пересчитывает свидетельства. Из проверенных дробных границ и запаса HOLD повторно получаем количества. Только после точного совпадения новый каталог out получает targets.csv с полями model, signal, security_id, rule_status, target_shares. При отказе исключение Refusal содержит key, action, status и reason

## Границы и источники

- [Опись](inputs.json) закреплена на [старте R27](https://github.com/BolgovAlex/vkr-portfolio-research/commit/b12496b98e1b77ac84e141ae7253bd4adc5ce3cb). Для первых двух дат проверяем собственные остатки [префикса nominal](../../../r25/pilot/nominal/prefix) по журналу входов и [описи R26](../../../r26/results/astra/output/states.csv). Для остальных сигналов источник - [20 независимых состояний](synthetic.csv) и [подготовка Sol 1](../../../r26/results/sol_1/decision.py). До приема восстанавливаем эталон отдельно от предъявленных файлов и описи. Для переноса реального модельного состояния на следующих датах штабу потребуется отдельно закрепленный снимок учета вместо искусственного примера. Самостоятельная замена хешей в Packet не дает допуска
- Для H берется history, для B - boosted_market. Проверены хеши двух матриц 60 × 16, порядок выпусков и вес 1/60. Первая следующая сессия берется из датированного окна. Контроль начальной кассы действует только на первом сигнале. [Проверка входа](boundary.py) формирует аргументы для separate и once, внутри каждого exact и binary64
- Код поиска R22 копируется без изменения. На будущую задачу предусмотрено по одному вызову на представление, по 20 уровней барьера, максимум 80 проверок Ньютона на уровень, 64 пробы шага и 12 проверок уточнения. [Остальные ограничения R22](../../../r22/results/astra/PROTOCOL.md) сохранены. Изоляция обеспечена выбором файлов и отдельным процессом, без системной песочницы. Условия по ценам, правам и доступности кассы из [приемки штаба](../../README.md) сохраняются

## Авторские проверки и исправление

[Первый STOP](https://github.com/BolgovAlex/vkr-portfolio-research/commit/8b499eda182e3dae0538fa4689404bcbbbc5a0ba) возник при повторном выводе количеств после штатной проверки. Дроби из JSON остались строками. [Исправление](https://github.com/BolgovAlex/vkr-portfolio-research/commit/d5df8fe756b523eeee2da22043d9323efb55ea58) восстанавливает Fraction у границ и запаса HOLD, сохраняя пустой запас. В [исправленном выходе](https://github.com/BolgovAlex/vkr-portfolio-research/commit/fe73e6c6d11715ef46ed636c2e4fc5caf1e14fdf) совпали исходные пакеты, матрицы и все синтетические отказы. Пройдены [17 тестов](output/tests.csv), включая положительную проверку CELL и HOLD, подмену даты, прогноза, архивных 149 FE, согласованную замену состояния с описью, искажение сертификата и цели

## Повтор для штаба

CPython 3.13.5 на macOS arm64, стандартная библиотека. Из корня клона с [путями штаба](../../sparse.txt)

~~~sh
set -eu
a=research/hq_reviews/r27/results/astra
work=$(mktemp -d)
python3.13 -I -B "$a/run.py" "$PWD" "$work/out"
diff -r "$a/output" "$work/out"
~~~

В команду включены [тесты](test_kelly.py). Код 0 означает готовность интерфейса с ожидаемыми UNKNOWN, 2 - STOP, 3 - неожиданный UNKNOWN. В [сводке](output/result.json) статус интерфейса отделен от сходимости

[Протокол](PROTOCOL.md)

[Журнал опыта](experiment.json)
