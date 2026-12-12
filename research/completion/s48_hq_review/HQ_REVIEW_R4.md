# Штаб ВКР. Решение R4 по S48 от 12.12.2026

**Принять отрицательный результат S48. Допуск 0/48, строгих путей и завершенных книг нет.** Положительный допуск по новым записям требует исправления S48-R1 и независимого повтора. Исходы стратегий остаются закрыты. Порог 200, цель 48/48 и условия [М06](https://github.com/BolgovAlex/vkr-portfolio-research/blob/c95b2dd25d82fb9d4f99f4da1950d3998df5391e/research/completion/m06_freeze/protocol.json) сохраняются. S10 требует фиксации кандидата и общего контроля Марковица до просмотра исходов. Для P37 действует [R3](https://github.com/BolgovAlex/vkr-portfolio-research/blob/dc4bc0093792c1fd99ee5bc4001c4eb69699687f/research/algorithm_growth/conditional_execution/holding_allocation_adaptive_replay/joint_lot_execution/HQ_REVIEW_R3.md).

[Правила](https://github.com/BolgovAlex/vkr-portfolio-research/blob/f434111fe22c259a61ba0f2f3e01042a452af96c/AGENTS.md) · [Очередь](https://github.com/BolgovAlex/vkr-portfolio-research/blob/f434111fe22c259a61ba0f2f3e01042a452af96c/ROADMAP.md) · [План](https://github.com/BolgovAlex/vkr-portfolio-research/blob/f434111fe22c259a61ba0f2f3e01042a452af96c/research/mop_dynamic_policy/EXPERIMENT_PLAN.md) · [Приемка](https://github.com/BolgovAlex/vkr-portfolio-research/blob/f434111fe22c259a61ba0f2f3e01042a452af96c/research/submission/ACCEPTANCE.md) · [Исходный вопрос S48](https://github.com/BolgovAlex/vkr-portfolio-research/blob/214124821c330c19259afa0571e48eea1d2aeeb9/research/algorithm_growth/conditional_execution/holding_allocation_adaptive_replay/joint_lot_execution/HQ_REVIEW_R2.md#s48)

## Основание

База S01 [52eccb6e5ba5ddfc6cc4f99d61e6c4b3b8130b2a](https://github.com/BolgovAlex/vkr-portfolio-research/blob/52eccb6e5ba5ddfc6cc4f99d61e6c4b3b8130b2a/research/completion/s01_oct23_integration/README.md). Выпуск S48 [c95b2dd25d82fb9d4f99f4da1950d3998df5391e](https://github.com/BolgovAlex/vkr-portfolio-research/blob/c95b2dd25d82fb9d4f99f4da1950d3998df5391e/research/completion/s48_admission/README.md). [Манифест](https://github.com/BolgovAlex/vkr-portfolio-research/blob/c95b2dd25d82fb9d4f99f4da1950d3998df5391e/research/completion/s48_admission/manifest.json) · [Ревью выпуска](https://github.com/BolgovAlex/vkr-portfolio-research/blob/c95b2dd25d82fb9d4f99f4da1950d3998df5391e/research/completion/s48_admission/REVIEW.md) · [48 решений](https://github.com/BolgovAlex/vkr-portfolio-research/blob/c95b2dd25d82fb9d4f99f4da1950d3998df5391e/research/completion/s48_admission/result/by_window.csv) · [Пробелы по ключам](https://github.com/BolgovAlex/vkr-portfolio-research/blob/c95b2dd25d82fb9d4f99f4da1950d3998df5391e/research/completion/s48_admission/result/gap_keys.csv.gz).

По опубликованным таблицам сверены 14 609 пар сигнал-выпуск и 319 880 посессионных ключей. На 34 окнах нет принта со статусом ни на одной границе, на 14 он есть на одной. Всего 375 разных рыночных наблюдений по выпуску и дате, 750 связей со смежными составами. На 02.02.2026 нет календарной продажи. Ранее отложенные поручения требуют отдельной сверки. Полный повтор с исходными архивами на Mac остается в квитанции Sol.

**Датированная идентификация ограничивает ширину даже при наличии цены.** Из 14 609 пар полный ряд первичных оценок есть у 5 480, подтвержденный выпуск на весь ряд у 60, оба условия выполняются у 31. По сигналам максимум 2. Среди 222 целей октября это U0138/I114 и U0349/I300. У остальных 220 на всех 23 сессиях стоит `ticker_mapped`. Чтобы получить 200 внутри этой группы, нужны датированные сведения еще минимум по 198 выпускам на 23 даты. Подходит подтвержденный интервал действия записи. Торговый статус и проводки проверяются отдельно.

**Восемь синтетических ложных допусков.** В [проверку счета](https://github.com/BolgovAlex/vkr-portfolio-research/blob/c95b2dd25d82fb9d4f99f4da1950d3998df5391e/research/completion/s48_admission/engine.py#L421) попадают активные позиции и успешно зарегистрированные поручения. Когда у 201-го выпуска отсутствует подтверждение регистрации, отказ по этому выпуску виден, но остальные 200 дают завершенную книгу и допуск. Еще семь случаев охватывают URL CrossStats с объемом вместо принта, две пустые ссылки из пробелов, чужое исполнение, преждевременные поставку и зачисление, связь события с чужим выпуском. Восемь случаев независимо повторены через синтетическую загрузку. Импорт `--confirmations` требует отдельного теста. Текущий отказ 0/48 сохраняется.

## Сдача

Для всех заданий исходная ревизия `1f96e8fc2d75e41551b08c5f1a841c4be0b603b5` содержит неизмененный S48 и [проверку списков](https://github.com/BolgovAlex/vkr-portfolio-research/blob/1f96e8fc2d75e41551b08c5f1a841c4be0b603b5/research/completion/s48_hq_review/queues.py). Работать в отдельных черновиках от этой ревизии. Sol 2 единолично ведет код допуска. Terra передают только свои пакеты. Не менять main, общие файлы, чужие ветки и старые квитанции. Использовать доступные архивы и бесплатные источники, без покупок и обращений от имени студента. Клиентские записи и ограниченное сырье хранить локально. Публиковать только разрешенные производные.

Передай независимому ревьюеру вопрос своего раздела, точный SHA кандидата, артефакт, команду повтора и критерий остановки. Ревьюер сверяет входы, повторяет ключевой расчет и проверяет отказ на подмене. Верни штабу одну карточку на чат с исходным и итоговым SHA, версиями и SHA-256 входов, ссылкой на артефакт и ревью, командой, фактическими числами и конкретным блокером либо его отсутствием. Штаб передает проверенные записи Terra в Sol 2. Итоговый пересчет выполняется отдельно от проверки исходного выпуска.

## Sol

**Sol 2 xhigh с субагентами, S48-R1.** Можно ли исключить ложное завершение счета при достаточной ширине, сохранив полный положительный контроль?

Входы на `1f96e8fc2d75e41551b08c5f1a841c4be0b603b5` по разделу «Сдача». [8 контрпримеров](https://github.com/BolgovAlex/vkr-portfolio-research/blob/1f96e8fc2d75e41551b08c5f1a841c4be0b603b5/research/completion/s48_hq_review/probe.py) · [Условия допуска](https://github.com/BolgovAlex/vkr-portfolio-research/blob/c95b2dd25d82fb9d4f99f4da1950d3998df5391e/research/completion/s48_admission/engine.py) · [Импорт](https://github.com/BolgovAlex/vkr-portfolio-research/blob/c95b2dd25d82fb9d4f99f4da1950d3998df5391e/research/completion/s48_admission/run.py#L224) · [Контроли](https://github.com/BolgovAlex/vkr-portfolio-research/blob/c95b2dd25d82fb9d4f99f4da1950d3998df5391e/research/completion/s48_admission/synthetic.py) · [Среда и команды Mac](https://github.com/BolgovAlex/vkr-portfolio-research/blob/c95b2dd25d82fb9d4f99f4da1950d3998df5391e/research/completion/s48_admission/README.md#повтор-на-mac).

1. Восстанови обязательства счета по позициям, планам, фактическим и перенесенным поручениям независимо от успешности регистрации. Не позволяй исключить проблемную заявку из проверки за счет 200 других выпусков. Различай отсутствие свидетельства, доказанный отказ и отсутствие поручения. Сверяй счет, ID, выпуск, сторону, количество и время. Один ID на общей границе учитывай один раз.
2. Проверь происхождение каждого поля, тип источника и связь с первичной записью. Исключи пустые ссылки, подмену принта объемом и сборку доказательства из несвязанных строк при импорте. Допусти раздельные CrossStats и действительную первичную сделку. Для прав проверяй переход выпуска, момент основания, поставку, проводку и доступность. Досрочная запись требует собственного документированного основания.
3. Проверь фактический путь `--confirmations` с отдельным `--out`, включая неполную запись, конфликт ключей и допустимое дополнение. Сохрани диагностический терминал без принудительной продажи. Повтори исходные данные отдельно от дополнений. Передай [CTA](#cta) субагенту в отдельный каталог. Не жди скачивания для сдачи R1.

Из корня исходной ревизии в среде S48 выполни

```sh
python -B -m research.completion.s48_hq_review.queues
python -B -m research.completion.s48_admission.synthetic
python -B -m research.completion.s48_hq_review.probe --baseline
```

В черновике исправления повтори синтетику и выполни

```sh
python -B -m research.completion.s48_hq_review.probe
```

**Штабу** передай код, тесты импорта, протокол до и после, сверку с исходным `run --check` и независимую квитанцию. Остановись при 8 обоснованных отказах из 8, принятой полной книге, сохранении 200 → 199 → 200 с единственной причиной потери статуса, сверке октября и 0/48 на старых записях. Ревьюер проверяет конкретную причину каждого отказа, включая исключения при загрузке. Если проверка расходится, передай минимальный пример и останови положительный допуск.

## CTA

**Субагент Sol 2, отдельный каталог.** Какие из 4 847 рядов на 23 сигналах, известных только из сводок, можно восстановить по ключам из подтвержденного сырья?

База `1f96e8fc2d75e41551b08c5f1a841c4be0b603b5`. [932 файла с размерами и SHA-256](https://github.com/BolgovAlex/vkr-portfolio-research/blob/1f96e8fc2d75e41551b08c5f1a841c4be0b603b5/research/completion/s48_hq_review/cta_batches.csv) · [Источники](https://github.com/BolgovAlex/vkr-portfolio-research/blob/c95b2dd25d82fb9d4f99f4da1950d3998df5391e/research/completion/s01_48_source_admission/README.md) · [Квитанции](https://github.com/BolgovAlex/vkr-portfolio-research/blob/c95b2dd25d82fb9d4f99f4da1950d3998df5391e/research/completion/s01_48_source_admission/evidence.json) · [Чтение CTA](https://github.com/BolgovAlex/vkr-portfolio-research/blob/c95b2dd25d82fb9d4f99f4da1950d3998df5391e/research/completion/s48_admission/market.py).

Проверь локальный кеш. Сначала группы 1 и 2, всего 22 граничные и 450 прочих сессий на нужных интервалах, 16 806 474 011 байт CSV. Затем группы 3 и 4 для полного повтора. Сверяй распакованные файлы до преобразований, сохраняй точку возобновления. Сводка сама по себе не восстанавливает ключи. Для нового сырья с другим хешем создай отдельную версию.

**Sol 2** передай реестр файлов, скрипт, сравнение по сигналам и точные пропуски. Остановись после сверки доступных файлов и фиксации причины по каждому остатку. При общем ограничении доступа зафиксируй охват без повтора одинаковых запросов. Покажи прирост по первичным ценам и отдельно по датированной идентификации. Квитанцию приложи к карточке Sol 2.

## Terra-A

**Terra A xhigh, S48-A1.** Для каких из 222 выпусков подтверждаются датированная идентичность на всем октябрьском интервале и первичная сделка закрытия 01.11.2023 со статусом и исправлениями?

База `1f96e8fc2d75e41551b08c5f1a841c4be0b603b5`. [222 пары кодов](https://github.com/BolgovAlex/vkr-portfolio-research/blob/1f96e8fc2d75e41551b08c5f1a841c4be0b603b5/research/completion/s48_hq_review/october_exit.csv) · [Пакеты октября](https://github.com/BolgovAlex/vkr-portfolio-research/blob/c95b2dd25d82fb9d4f99f4da1950d3998df5391e/research/completion/s01_oct23_integration/manifest.json) · [Сделки](https://github.com/BolgovAlex/vkr-portfolio-research/blob/c95b2dd25d82fb9d4f99f4da1950d3998df5391e/research/completion/s01_48_source_admission/trade_issue_rows.csv) · [Прошлые попытки](https://github.com/BolgovAlex/vkr-portfolio-research/blob/c95b2dd25d82fb9d4f99f4da1950d3998df5391e/research/completion/s01_48_source_admission/source_recheck_2026_12_02.md) · [Доступ](https://github.com/BolgovAlex/vkr-portfolio-research/blob/c95b2dd25d82fb9d4f99f4da1950d3998df5391e/research/completion/s01_48_source_admission/vendor_access.md) · [Предел вывода об исполнении](https://github.com/BolgovAlex/vkr-portfolio-research/blob/c95b2dd25d82fb9d4f99f4da1950d3998df5391e/research/completion/s01_auction_fill_identification/README.md).

Сверь локальный пакет A от 12.12.2026 и его журнал. Проверь новые источники и ранее не разобранные записи. Нужны Master с периодом действия и основной площадкой, Trades, Admin или эквивалент с ID сделки, временем, ценой, предшествующим статусом и цепочкой исправлений. Проверь также исправления на 02.10 и идентификацию FI. EODSUM за 01.11 уже есть. Отдельно укажи наличие регистрации и исхода собственных заявок по ID. Не выводи отказ из отсутствия записи.

**Штабу для Sol 2** передай 222 строки с обеими системами кодов, интервалами покрытия, источниками, SHA-256 и причинами каждого пробела, отдельно реестр поручений при наличии. Ревьюер повторяет пересечение и проверяет подмену принта объемом. Остановись после сверки 222 строк и документирования недоступных полей. При рабочем источнике проверь переносимость на следующую из 41 регулярной даты без принта со статусом и подготовь перечень оставшихся дат. Повторный поиск по закрытому маршруту без нового доступа не нужен.

## Terra-B

**Terra B xhigh, S48-B1.** Какие переходящие права и поступления можно подтвердить по одному исследуемому счету вплоть до поставки или доступности денег?

База `1f96e8fc2d75e41551b08c5f1a841c4be0b603b5`. [8 событий и 11 связей](https://github.com/BolgovAlex/vkr-portfolio-research/blob/1f96e8fc2d75e41551b08c5f1a841c4be0b603b5/research/completion/s48_hq_review/transitions.csv) · [2 818 дивидендных событий](https://github.com/BolgovAlex/vkr-portfolio-research/blob/1f96e8fc2d75e41551b08c5f1a841c4be0b603b5/research/completion/s48_hq_review/dividend_links.csv) · [Связи по окнам](https://github.com/BolgovAlex/vkr-portfolio-research/blob/c95b2dd25d82fb9d4f99f4da1950d3998df5391e/research/completion/s48_admission/result/event_links.csv.gz) · [Замены выпусков](https://github.com/BolgovAlex/vkr-portfolio-research/blob/c95b2dd25d82fb9d4f99f4da1950d3998df5391e/research/completion/s01_48_source_admission/retired_issue_evidence.json) · [Выделения](https://github.com/BolgovAlex/vkr-portfolio-research/blob/c95b2dd25d82fb9d4f99f4da1950d3998df5391e/research/completion/s01_48_source_admission/spin_off_flags.csv) · [Условные права](https://github.com/BolgovAlex/vkr-portfolio-research/blob/c95b2dd25d82fb9d4f99f4da1950d3998df5391e/research/completion/s01_identity_continuity/contingent_rights.md) · [Учет переходов](https://github.com/BolgovAlex/vkr-portfolio-research/blob/c95b2dd25d82fb9d4f99f4da1950d3998df5391e/research/completion/s01_reorg_ledger/README.md).

Сначала проверь наличие начальной и конечной книги одного счета на 48 окнах. Для BLK и LRCX сверь старый и новый CUSIP и флаги после замены. По LEN → MRP сохрани требование за выходом 03.02.2025 до проверки поставки 07.02. Для CMCSA → VSNT установи отсутствующий ID получаемой бумаги и разведи дату распределения и начало обычных торгов. Проверь дроби. Отдели ABMD CVR и WBA DAP от фиксированной части расчета.

По доступным реестрам сопоставь 2 669 входящих и 2 464 будущих дивидендных связи. В них 2 554 и 2 403 разных события, общих 2 139. Не удваивай выплаты. Проверяй владение, требование, ID проводки, суммы и удержания, время расчета, зачисления и доступности. Запись другого счета и календарная дата не подтверждают расходуемую кассу.

**Штабу для Sol 2** передай отдельные таблицы условий события и доказательств счета, журнал источников и пробелы по ключам. Остановись после разбора 11 связей и сверки всех доступных записей по 2 818 событиям. При отсутствии книги покажи точный охват неизвестности и минимальный состав недостающей выгрузки. Ревьюер проверяет перенос за границу, отсутствие дублей и исключение чужой выплаты.

## Повтор идентификации

Из корня исходной ревизии после `queues`. Независимая сверка по [причинам по выпускам](https://github.com/BolgovAlex/vkr-portfolio-research/blob/c95b2dd25d82fb9d4f99f4da1950d3998df5391e/research/completion/s48_admission/result/issues.csv.gz) и ключам пробелов дала те же результаты. Ожидается 31, 2 и 5 060.

```sh
python -B - <<'PY'
import csv, gzip
from collections import Counter
from pathlib import Path
from research.completion.s48_admission.engine import PRIMARY
root = Path("research/completion")
with (root/"s48_hq_review/october_exit.csv").open(encoding="utf-8-sig") as f:
    target = {(r["signal"], r["s48_issue"]) for r in csv.DictReader(f)}
total, bad, gaps = set(), set(), Counter()
with gzip.open(root/"s48_admission/result/sessions.csv.gz", "rt", encoding="utf-8-sig") as f:
    for r in csv.DictReader(f):
        k = r["signal"], r["issue"]
        total.add(k)
        if r["daily_price"] not in PRIMARY or r["identity"] != "dated":
            bad.add(k)
        if k in target and r["identity"] != "dated":
            gaps[k] += 1
print(len(total-bad), len(target-bad), sum(gaps.values()))
PY
```
