# R22 Terra A - условные исполнения и комиссии по пакетам

Модуль принимает независимую опись, заявки, календарь, остатки и цены. Он проверяет ожидаемое расписание H/B/M, полные строки заявок через `packets.verify`, остаток и отметку на сигнале, центовые лимиты и условную цену следующего закрытия. Результат - согласованная пара `fills.csv` и `expected_cost.csv` с точной комиссией 3/10000 от исполненной стоимости

В prefix прошли 3 пакета и 30 заявок, в full - 6 пакетов и 67 заявок. Все 30 общих исходов и комиссий совпали. После фиксации выходов отдельная сверка с архивом R20 подтвердила 30/30 и 67/67 точных значений

При цене за лимитом выдается явный отказ: количество 0, пустая цена сделки и комиссия 0. Пропущенная цена или неизвестный ее статус дают UNKNOWN, конфликт - STOP. Неполный пакет не попадает в готовую пару, независимые полные пакеты сохраняются в `partial/` с диагностикой и ненулевым кодом

## Граница доверия

`packets.verify` проверяет согласованность переданной описи и заявок, но сама по себе не обнаруживает их совместную замену. Перед расчетом вызывается `verify_manifest.py` с независимо закрепленным `kit.csv`, а для искусственного примера - с собственной описью, зафиксированной до подмен. `run.py` не зашивает состав, число 30/67 или SHA конкретных пакетов и не проверяет подлинность описи самостоятельно

Prefix выполняется в macOS `sandbox-exec` после проверки всех шести SHA доверенного kit. В указанных каталогах чтение полного входа и исходного репозитория запрещено, доступны минимальная копия кода, prefix и отдельная пустая папка выхода. Без `sandbox-exec` изолированный повтор возвращает UNKNOWN. Политика не является универсальной изоляцией всех возможных путей машины

Цена поставщика и условный fill не доказывают биржевую сделку или доступный объем аукциона. Исторический объем и фактическое исполнение остаются UNKNOWN. Новые сделки, расчет после измененной покупки FE, годовой расчет и исследование стакана в R22 не запускались

## Повтор из корня репозитория

Нужен CPython 3.9 и macOS с `sandbox-exec`. Входы и выходы создаются во временной папке вне репозитория

```sh
set -eu
r22_dir=research/hq_reviews/r22/results/terra_a
r22_work=$(mktemp -d)
r22_kit_sha=14195d2ea72068f95c6942d8dad698f661245ab6122a25d85f680c51e72324e1
r22_ref_manifest_sha=22cad3770c96987b476e1e29654294116ebdce3b6db244bd3fc7965c3078f81e
r22_frozen_manifest_sha=2e1cbd3c6aeb05fc912895b9c9e924698a64b7a1a0044bede19b42ae574fe68d
python3 -I -B research/hq_reviews/r22/prepare.py terra_a "$r22_work/stage"
mkdir "$r22_work/prefix_case" "$r22_work/prefix_out" "$r22_work/full_case"
mv "$r22_work/stage/prefix" "$r22_work/prefix_case/input"
mv "$r22_work/stage/full" "$r22_work/full_case/full"
rmdir "$r22_work/stage"
python3 -I -B "$r22_dir/verify_manifest.py" "$r22_work/prefix_case/input/packets.csv" research/hq_reviews/r22/kit.csv terra_a prefix/packets.csv
python3 -I -B "$r22_dir/isolate_prefix.py" "$r22_work/prefix_case/input" "$r22_work/prefix_out/out" "$r22_work/full_case" . "$r22_kit_sha"
python3 -I -B "$r22_dir/isolate_math.py" "$r22_work/prefix_case/input" "$r22_work/full_case" . "$r22_kit_sha"
python3 -I -B "$r22_dir/verify_manifest.py" "$r22_work/full_case/full/packets.csv" research/hq_reviews/r22/kit.csv terra_a full/packets.csv
python3 -I -B "$r22_dir/run.py" "$r22_work/full_case/full" "$r22_work/full_case/out"
python3 -I -B "$r22_dir/verify_outputs.py" "$r22_work/full_case/full" "$r22_work/full_case/out"
python3 -I -B "$r22_dir/independent_money.py" check full "$r22_work/full_case/full" "$r22_work/full_case/out"
python3 -I -B "$r22_dir/independent_packets.py" single full "$r22_work/full_case/full" research/hq_reviews/r22/kit.csv "$r22_dir/packets.py"
python3 -I -B "$r22_dir/overlap.py" "$r22_work/prefix_out/out" "$r22_work/full_case/out"
python3 -I -B "$r22_dir/independent_packets.py" compare "$r22_work/prefix_case/input" "$r22_work/full_case/full"
python3 -I -B "$r22_dir/synthetic_tests.py"
python3 -I -B "$r22_dir/isolation_test.py" "$r22_dir/isolate_prefix.py" .
shasum -a 256 -c "$r22_dir/frozen_sha256.txt"
```

Сравнение с архивом разрешено только после фиксации и сверки собственных выходов. Для каждой из двух таблиц сравнить созданные файлы с `first_answer/prefix/` и `first_answer/full/`, затем выполнить

```sh
cmp "$r22_work/prefix_out/out/fills.csv" "$r22_dir/first_answer/prefix/fills.csv"
cmp "$r22_work/prefix_out/out/expected_cost.csv" "$r22_dir/first_answer/prefix/expected_cost.csv"
cmp "$r22_work/full_case/out/fills.csv" "$r22_dir/first_answer/full/fills.csv"
cmp "$r22_work/full_case/out/expected_cost.csv" "$r22_dir/first_answer/full/expected_cost.csv"
python3 -I -B "$r22_dir/verify_reference.py" research/hq_reviews/r20/prefix_files.csv research/hq_reviews/r20/prefix
python3 -I -B "$r22_dir/independent_archive.py" prepare-prefix research/hq_reviews/r20/prefix "$r22_work/prefix_ref"
python3 -I -B "$r22_dir/isolate_archive_prefix.py" "$r22_work/prefix_out/out" "$r22_work/prefix_ref" . "$r22_dir/prefix_reference_sha256.txt" "$r22_ref_manifest_sha" "$r22_frozen_manifest_sha" "$r22_work/full_case"
python3 -I -B "$r22_dir/compare_archive.py" "$r22_work/prefix_out/out" "$r22_work/full_case/out" "$r22_work/prefix_case/input/calendar.csv" research/hq_reviews/r20/prefix/archive_fills.csv research/hq_reviews/r20/prefix/expected_cost.csv "$r22_work/comparison"
python3 -I -B "$r22_dir/independent_archive.py" check full "$r22_work/full_case/out" research/hq_reviews/r20/prefix
python3 -I -B "$r22_dir/independent_archive.py" compare "$r22_work/prefix_out/out" "$r22_work/full_case/out"
python3 -I -B "$r22_dir/archive_calendar_test.py" "$r22_dir/compare_archive.py"
python3 -I -B "$r22_dir/archive_isolation_test.py" "$r22_dir/isolate_archive_prefix.py" . "$r22_ref_manifest_sha" "$r22_frozen_manifest_sha"
python3 -I -B "$r22_dir/archive_snapshot_tests.py" "$r22_dir/isolate_archive_prefix.py" . "$r22_work/prefix_ref"
shasum -a 256 -c "$r22_dir/SHA256SUMS.txt"
```

## Материалы

- [Протокол и входные версии](PROTOCOL.md), [код кандидата до опыта](CANDIDATE.md), [первые выходы до архивной сверки](FIRST_RESULT.md)
- [Prefix fills](first_answer/prefix/fills.csv) и [комиссии](first_answer/prefix/expected_cost.csv)
- [Full fills](first_answer/full/fills.csv) и [комиссии](first_answer/full/expected_cost.csv)
- [Сверка prefix с архивом](prefix_comparison.csv), [сверка full](full_comparison.csv), [общая часть](overlap.log)
- [Независимая математика пакетов](independent_packets.py), [денежная проверка](independent_money.py), [независимая архивная проверка](independent_archive.py)
- [Синтетические проверки](synthetic_tests.log), [изоляция prefix](ISOLATION_REVIEW.md), [история замечаний](REVIEW_V0.md), [итоговое ревью](REVIEW.md)
- [Изолированная архивная сверка prefix](independent_prefix_archive.log), [проверка ее границ](archive_isolation_test.log), [проверка снимка](archive_snapshot_tests.log)
- [Повтор из чистой копии GitHub](clean_reproduction.log)
