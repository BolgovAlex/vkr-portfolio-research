# R21 Terra A - условное исполнение по следующему закрытию

Для 67 заданных заявок трех отдельных книг проверены следующая сессия, состав на сигнале, доступные акции, точный центовый лимит и условная номинальная цена закрытия. Все 67 цен оказались внутри лимита, поэтому условное полное исполнение рассчитано по всем 67 ключам

Первый ответ опубликован в коммите `e61e825a1b5cf150ba303e2442a1b416d1f3cdb0` до открытия архивного файла исполнений. После исправления замечаний ревью таблицы остались побайтово прежними и были повторно зафиксированы в `acd2cdf08973b8c139304f0928f1bdecf9d6207b`. Только затем выполнена отдельная архивная сверка: 67 из 67 количеств и цен совпали

Сравнение относится к известному примеру разработки. Статус `conditional_nominal_vendor_close` - свойство опубликованного среза, а не доказательство биржевой сделки, объема аукциона или фактического исполнения заявки. Используется переданный остаток на сигнале, межсигнальный учет остатков здесь не восстанавливается

## Интерфейс

`prepare.py SOURCE_REPO NEW_INPUT_DIR` отдельно проверяет закрепленные SHA шести входов и готовит заявки, календарь и два среза marks/closes. Из закрытий в подготовленный вход попадают все выпуски только на следующую сессию каждого сигнала

`run.py INPUT_DIR NEW_OUTPUT_DIR` читает только подготовленный вход и выдает `fills.csv`, `diagnostics.csv`, `summary.json`. При цене за лимитом ставится явный отказ с количеством 0. Пропущенная цена или недоказанный статус дают UNKNOWN без заполненного fill, противоречие дает STOP. При обоих статусах код ненулевой, независимые ключи и диагностика сохраняются

Покупка неактивного выпуска запрещена, продажа прежней положительной позиции вне корзины допустима в пределах остатка. `active` - признак состава прогноза, не торговый статус. На обеих сторонах касание лимита допустимо

## Повтор из корня репозитория

```sh
r21_work=$(mktemp -d)
python3 -I -B research/hq_reviews/r21/results/terra_a/prepare.py . "$r21_work/input"
python3 -I -B research/hq_reviews/r21/results/terra_a/run.py "$r21_work/input" "$r21_work/out"
python3 -I -B research/hq_reviews/r21/results/terra_a/independent_check.py "$r21_work/input" "$r21_work/out"
python3 -I -B research/hq_reviews/r21/results/terra_a/synthetic_tests.py
python3 -I -B research/hq_reviews/r21/results/terra_a/compare.py research/hq_reviews/r21/results/terra_a/first_answer/fills.csv research/hq_reviews/r20/prefix/archive_fills.csv "$r21_work/comparison"
python3 -I -B research/hq_reviews/r21/results/terra_a/independent_comparison.py research/hq_reviews/r21/results/terra_a/first_answer/fills.csv research/hq_reviews/r20/prefix/archive_fills.csv "$r21_work/comparison"
python3 -I -B research/hq_reviews/r21/results/terra_a/compare_tests.py research/hq_reviews/r21/results/terra_a/first_answer/fills.csv research/hq_reviews/r20/prefix/archive_fills.csv
shasum -a 256 -c research/hq_reviews/r21/results/terra_a/SHA256SUMS.txt
```

Архив открывают только отдельные команды сверки. `compare.py` проверяет SHA первого ответа и архивного файла до чтения строк. Для измененных пользовательских входов проверка исходных SHA выполняется отдельно, в `run.py` эталоны не читаются

## Материалы

- [Протокол и входные SHA](PROTOCOL.md), [первый ответ](FIRST_RESULT.md), [фиксация перед сверкой](PRECOMPARISON.md)
- [Условные исполнения](fills.csv), [диагностика](diagnostics.csv), [сводка](summary.json)
- [Сверка 67 ключей с архивом](comparison.csv) и [сводка сверки](comparison.json)
- [Независимая сверка архива](independent_comparison.py) и [журнал](independent_comparison.log)
- [Независимый пересчет](independent_check.py) и [журнал](independent_check.log)
- [52 синтетические проверки](synthetic_tests.py) и [журнал](synthetic_tests.log)
- [19 проверок сверки](compare_tests.py) и [журнал](compare_tests.log)
- [Первоначальное ревью](REVIEW_V0.md), [повторное ревью](REVIEW_V1.md), [итоговое ревью](REVIEW.md)
- [Версии источников](sources.log), [контрольные суммы фиксации](frozen_sha256.txt), [статус](RESULT.md)
- [Повтор из чистой копии GitHub](clean_reproduction.log)
