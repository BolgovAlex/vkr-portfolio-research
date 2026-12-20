# R20 Terra A - сохраненные исполнения и комиссии

`run.py` проверяет уже записанные исполнения и выдает отдельную таблицу комиссий для общего портфельного учета. Он не создает новые исполнения и не использует аукционный объем Q

На закрепленном архивном примере проверены 67 из 67 строк по трем отдельным книгам и двум сигналам. Выход совпал с эталоном по полным ключам и точным значениям. Это регрессионная проверка разработки, а не подтверждение фактических биржевых исполнений

## Интерфейс

```sh
python3 -I -B research/hq_reviews/r20/results/terra_a/run.py INPUT_DIR OUTPUT_DIR
```

В `INPUT_DIR` нужны `archive_orders.csv` и `archive_fills.csv` из [описи штаба](../../prefix_files.csv). `OUTPUT_DIR` должен отсутствовать. На успехе создается `expected_cost.csv` с ключом `model,signal,execution,security_id` и точной `commission_usd`, представленной целым числом или дробью p/q. Ошибка дает STOP и ненулевой код без принятого CSV

Модуль сверяет полные ключи, направление и размер исполнения, акции на продажу, точный лимит и допустимость цены с включением границы. Явный нулевой fill дает нулевую комиссию и отличается от пропущенной строки. Для 105% отметки лимит покупки округляется вниз до цента, для 95% отметки лимит продажи - вверх. Комиссия равна `3/10000 * abs(fill) * price` без округления до цента

Полноту конкретного архивного примера проверяет отдельный `role.py check`: синхронное удаление ключа из обоих входных файлов невозможно обнаружить только по этим файлам. `held_at_signal` проверяется на строке, межсигнальный учет остатков относится к отдельному модулю ежедневного счета

## Повтор из корня репозитория

```sh
r20_work=$(mktemp -d)
python3 -I -S -B research/hq_reviews/r20/role.py prepare terra_a "$r20_work/input"
python3 -I -B research/hq_reviews/r20/results/terra_a/run.py "$r20_work/input" "$r20_work/out"
python3 -I -S -B research/hq_reviews/r20/role.py check terra_a "$r20_work/out"
python3 -I -B research/hq_reviews/r20/results/terra_a/synthetic_tests.py
python3 -I -B research/hq_reviews/r20/results/terra_a/independent_check.py "$r20_work/input" "$r20_work/out/expected_cost.csv"
shasum -a 256 -c research/hq_reviews/r20/results/terra_a/SHA256SUMS.txt
```

Подготовка отдельно проверяет SHA двух исходных входов, а `check` отдельно проверяет SHA эталона и точное равенство ключей и значений. Сам `run.py` эталон не читает

## Материалы

- [Протокол до реализации и входные SHA](PROTOCOL.md)
- [Выход для 67 строк](expected_cost.csv) и [журнал архивной сверки](archive.log)
- [44 синтетические проверки](synthetic_tests.py) и [журнал](synthetic_tests.log)
- [Независимый пересчет архива](independent_check.py) и [журнал](independent_check.log)
- [Сверка версий источников](sources.log)
- [Первая версия и замечания ревью](REVIEW_V0.md), [первый журнал ошибок](synthetic_pre_fix.log), [повтор старой версии](synthetic_v0_replay.log)
- [Итоговое независимое ревью](REVIEW.md) и [статус](RESULT.md)
- [Повтор из чистой копии GitHub](clean_reproduction.log)
