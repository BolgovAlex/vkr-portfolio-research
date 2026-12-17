# М05-T2 | Повтор по решению R12

**Целевой потолок доли акций 20% проходит у обоих методов во всех 90 фиксированных сценариях разработки.** Движок выполнил 87 целевых повторов, каждый SHA трассы совпал с архивом. С тремя принятыми книгами T1 итог 90 PASS, 0 FAIL, 0 UNKNOWN. Все пять повторных привязок сохранены. [Таблица книг](evidence/t2_status.csv), [счетчики](evidence/summary.json)

Наибольшая потеря после списания 9 409,340021 USD у Келли pair_24 в календаре B, запас до порога 590,659979 USD. Остатки прав положительны в 28 книгах, из них 18 в A и 10 в C. Максимальный R равен 15,01 USD у Келли base в режиме 1 календаря C. Во всех 12 законах вероятность строгого превышения равна 0 при любом $q\in[0,1]$. [Границы по q](evidence/law_bounds.json)

На каждую строку рассчитывается $L^*=100000-NAV+0{,}208E+R$. Коэффициент чистой оценки акций равен $0{,}8\times0{,}99=0{,}792$. $E$ включает модельную оценку заблокированных позиций, $R$ содержит денежные требования. Строка проходит при $L^*\le10000$ USD. Из статусов строится вероятность строгого превышения по каждому календарю, методу и семейству как функция q. При $q=1/2$ масса любого ключа в соответствующем законе от $1/36$ и выше. Результат ограничен зафиксированными сценариями разработки и терминалом после последнего решения. [Решение R12](https://github.com/BolgovAlex/vkr-portfolio-research/blob/bbfc72b8c42bb729b551f2a402bab7d10bea7a42/research/hq_reviews/r12/HQ_REVIEW_R12.md#m05-t2)

## Приложение R11b

По всем 30 книгам B подтверждено отсутствие права в 1 080 проверках Terra и 30 проверках обычной NVT. Входящая позиция PNR на дату выделения равна нулю во всех книгах. Все 627 требований на 5 542,2475 USD погашены, последняя проводка 05.04.2019. Стык 01.04-02.04 сошелся по позициям, расчетной кассе, продажам в расчетах и правам. В 24 книгах с выручкой в расчетах 01.04 первое открытие с доступной выручкой 04.04. При фиксированных сделках четыре дельты NAV, кассы, R и потери равны 0 USD. [Сводка](evidence/appendix_summary.json), [независимая сверка](evidence/independent-terra.txt)

## Повтор автора

- `BASE` - отдельная копия каталога `research/algorithm_growth/annual_joint_caps` из базы `f434111fe22c259a61ba0f2f3e01042a452af96c` с сохраненной иерархией. `HQ` - копия штабного кода `d15aa13789de712b615b144ec151d8fc67401ec6` с каталогами R11 и R12. `SOL` - копия принятого `f62921fa04165ba132eb959e0d14078082d054b9` с T1 `71870ae072f8fef4ba9203a6400d6c0b6693902b`
- `ENGINE` - снимок Mac `a9fb83d17089554d701ec3c3ab2f560dc4c4a904` с закрепленными данными. `EARLY` содержит `replay.py` и `protocol.json` раннего Round10 из сохраненного `round10_m05` под `research/algorithm_growth/round10/m05`. `OVERLAY` содержит Round8 и Round9 из `0c7c2c52aa9abc3d62fdd56d566e9d5654e2126d` и сохраненный `year_end_2021` под `research/algorithm_growth/round10/m05`. Для C версия `run.py` имеет закрепленный SHA-256 `42168fed5f17d6be8e9ebe7a3e408c478ce13e09d4bd09ad8b53f7d4686ee9ab`
- `PYTHON` - CPython 3.13.2 на macOS arm64, NumPy 2.3.5 и SciPy 1.17.0 на Accelerate, pandas 2.2.3, exchange-calendars 4.13.3, lxml 6.0.2, pyarrow 21.0.0, threadpoolctl 3.6.0
- `CODE` - каталог этой квитанции, `CONTROL` - новый приватный каталог, `T1_BOOKS` - принятые выписки T1, `TERRA` - закрепленная копия Terra B, `B_KEYS` - 30 ключей R11b. `ADAPTER` - коммит адаптера до первого вызова `ea2dfac08978552fa13d110268f1ad88142497f9`

Для независимого приложения поместить файлы `research/hq_reviews/r11/t2_queue.csv` и `research/hq_reviews/r11b/b_keys.csv` под `$CONTROL/hq-pinned`. Сохранить исходные байты обоих файлов. Для полного повтора подходят `HQ="$CONTROL/hq-pinned"` и `B_KEYS="$HQ/research/hq_reviews/r11b/b_keys.csv"`. [Версии, пакеты и SHA-256](evidence/inputs.json)

Для A и B используются `transfer_path` и `origin_override`, для C используется штатный вызов без дополнительных аргументов. До каждого входа в расчет проверяются исходный digest протокола, единственная комбинация conservative/20 и точное множество запрещенных ключей. Ранний слой использует LockedDividendTape, 2021 использует RightsTape. В выписке сохраняются 253 оценки, 252 перехода, даты 13 или 12 решений, дневные марки и расчетные даты

Среда T1 и overlay пересобраны по закрепленным версиям. Первый предзапуск выявил `TypeError` при передаче `origin_override` в выбор протокола. До фиксации адаптера вызов выбора переведен на позиционные параметры. Повтор предзапуска подтвердил оба маршрута, все три календаря и ноль вызовов движка

```bash
set -eu
umask 077
export PYTHONPATH="$EARLY:$OVERLAY:$ENGINE:$BASE/research/algorithm_growth/annual_joint_caps:$SOL"
"$PYTHON" -B "$HQ/research/hq_reviews/r12/t2_route.py" "$BASE" "$HQ" "$SOL"
(cd "$CODE" && "$PYTHON" -B -m unittest -v test_replay_selected test_witness test_terra_appendix)
cd "$ENGINE"
t2_replay() {
  "$PYTHON" -B "$CODE/replay_selected.py" --base "$BASE" --hq "$HQ" --sol "$SOL" \
    --engine "$ENGINE" --early "$EARLY" --overlay "$OVERLAY" --out "$CONTROL/run" \
    --adapter-commit "$ADAPTER" "$@"
}
t2_replay --preflight
t2_replay --through 2
```

После независимой сверки двух P продолжить в том же каталоге. При возобновлении завершенная попытка проверяется по ключу, хешам и пересчитанным метрикам. Оборванная попытка остается в журнале, следующая получает новый номер

```bash
t2_replay --through 87
"$PYTHON" -B "$CODE/summarize.py" --base "$BASE" --hq "$HQ" --sol "$SOL" \
  --t1-books "$T1_BOOKS" --run "$CONTROL/run" --out "$CONTROL/summary"
"$PYTHON" -B "$CODE/terra_appendix.py" --b-keys "$B_KEYS" \
  --queue "$HQ/research/hq_reviews/r11/t2_queue.csv" --t1 "$SOL" --t1-books "$T1_BOOKS" \
  --terra "$TERRA" --t2-root "$CONTROL/run" --adapter-commit "$ADAPTER" \
  --out "$CONTROL/terra-appendix"
```

## Независимый повтор

Для допуска P команда использует `--only 2018-04-30/0/kelly/base --only 2020-12-31/0/kelly/pair_24` вместо `--complete --table ... --laws ...`. После сверки хешей ревьюер восстанавливает дневную кассу, продажи в расчетах, денежные права и оценку позиций. Проверка терминала, числа заявок и исполнений сверяется с принятым архивом. В проверке допуска P отражены перенос 0,01 USD при сохраненном NAV, удаление маски и подмена ключа с совпадающим SHA

| Ключ P | Заявки / исполнения | NAV, USD | Потеря после списания, USD |
|---|---:|---:|---:|
| 2018-04-30/0/kelly/base | 89 / 83 | 94 077,049316 | 7 696,042524 |
| 2020-12-31/0/kelly/pair_24 | 130 / 107 | 93 517,588255 | 7 361,860705 |

Обе трассы P совпали с архивом по SHA-256. После первой проверки возобновления добавлена сверка денежных метрик с хешированной трассой. В приложении Terra независимая проба согласованно меняла маску и SHA адаптера при исходном хеше трассы. После исправления эти поля проверяются по закрепленному коммиту и полному ключу. Отказы повторены на реальной выписке P1

Итоговый аудит сверил 90 ключей и 12 законов, 22 770 дневных строк, включая 22 011 строк T2 с самостоятельным восстановлением оценки позиций. Проверка S04 сверила 843 даты расчетов по продажам, 150 T+3 и 693 T+2. Все 19 направленных тестов прошли. [Допуск P](evidence/independent-p.json), [итоговая денежная сверка](evidence/independent-review.json), [сверка S04](evidence/independent-settlement.json)

```bash
"$PYTHON" -B "$CODE/review/review_r12.py" --base "$BASE" \
  --queue "$HQ/research/hq_reviews/r11/t2_queue.csv" --t1 "$SOL" --t1-books "$T1_BOOKS" \
  --run "$CONTROL/run" --candidate "$ADAPTER" --complete \
  --table "$CONTROL/summary/t2_status.csv" --laws "$CONTROL/summary/law_bounds.json"
"$PYTHON" -B "$CODE/review/verify_settlement.py" "$CONTROL/run" "$SOL" "$T1_BOOKS" 90
"$PYTHON" -B "$CODE/review/review_terra_r12.py" "$CONTROL" "$SOL" "$T1_BOOKS" \
  "$TERRA" "$CONTROL/terra-appendix"
```
