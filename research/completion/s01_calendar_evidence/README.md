# S01. Независимая сверка дневных цен на границах календаря

Аудит связывает каждую из 48 исходных строк S01 с закрытием после сигнала и следующим закрытием. Для последней строки добавлена предлагаемая терминальная отметка 02.02.2026. Она нужна для диагностики 48-го интервала и остается вне рабочего решения о допуске. Первое закрытие - 01.02.2022, последнее назначенное после сигнала - 02.01.2026. [Карта интервалов](calendar.csv) · [Заморозка М06](../m06_freeze/protocol.json) · [Исходный реестр](../m06_reserved_release_review/by_month.csv) · [Календарь NYSE](https://www.nyse.com/trade/hours-calendars)

**Прочитаны все 49 граничных выгрузок.** У каждого из 48 интервалов есть от 293 до 309 тикеров с дневной отметкой одной основной площадки на обеих границах. Вместе с дополнительными сессиями последнего интервала проверено 68 файлов CTA. [Числа и отпечатки](evidence.json)

Для каждого интервала проверяю точный однозначный тикер из датированного состава S02 на первом сигнале. На обеих границах нужна свежая дневная цена основной площадки из CTA. В поименное пересечение входят тикеры, для которых доступна цена на обеих датах и основная площадка совпадает. Буквальный тикер и площадка сами по себе не подтверждают непрерывную идентичность выпуска между датами. Пропуски файлов в календаре обозначаются пустыми ячейками. [Описание официальных файлов CTA](https://www.ctaplan.com/files) · [Код сверки](audit_calendar.py)

Для **302 тикеров из состава в 441 выпуск** есть все 21 дневная отметка с 02.01 по 02.02.2026. Из них 301 относится к NYSE, один - к BZX. Субботы, воскресенья и неторговый день 19 января в знаменатель не входят. Ряд относится к ценам CTA и датированным буквальным тикерам. [Квитанция по датам](evidence.json)

Торговый статус, фактические принты закрытия, выплаты и переходы прав требуют отдельных записей. Полный дневной ряд внутри каждого другого месяца этой сверкой не проверялся. Пороги и комиссия из М06 сохранены, строгий допуск остается 0 из 48. Кандидат отсутствует, результаты стратегий на резерве не открывались. [Сквозная сверка октября](../s01_oct23/README.md)

## Повтор

Из корня проекта скачиваем файлы в отдельную папку. Размеры и SHA-256 закреплены в квитанции, публичный источник - анонимный FTP NYSE. При наличии файлов штатная функция проверит отпечатки перед повторным скачиванием. [Квитанция](evidence.json) · [Каталог CTS](https://ftp.nyse.com/cts_summary_files/)

```bash
export s01_boundary_raw=/path/to/cta
PYTHONPATH="$PWD" python -B - <<'PY'
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
from research.completion.s01_oct23.prices_download import receive

target = Path(os.environ['s01_boundary_raw'])
target.mkdir(parents=True, exist_ok=True)
query = Path('research/completion/s01_calendar_evidence/evidence.json')
receipts = json.loads(query.read_text())['raw_cta_receipts'].values()
with ThreadPoolExecutor(max_workers=2) as pool:
    for filename in pool.map(lambda receipt: receive(target, receipt), receipts):
        print(filename, flush=True)
PY
PYTHONPATH="$PWD" python -B research/completion/s01_calendar_evidence/audit_calendar.py \
  --root "$PWD" --raw "$s01_boundary_raw" --check
python -B -m tools.s09.m06_reserved_release_review --check
```
