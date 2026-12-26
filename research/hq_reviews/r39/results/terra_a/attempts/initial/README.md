# R39 Terra A - предварительная сборка

В этой сборке точные границы были найдены, но в пяти группах проверка неоднозначности вернула UNKNOWN. Общий status.json ошибочно показывал OK без учета этого UNKNOWN. Этот промежуточный статус не является итогом

Исходный алгоритм искал пару векторов на концах диапазона или полным перебором до миллиона пар. В итоговой версии дополнительно проверяется достижимая сетка стоимости и учитывается пересечение границ. Итог и его ресурсы приведены в основной папке

Исходный загрузчик предварительно проверял структурную полноту всех записей исходной таблицы до отбора BEFORE. Числа и цены остальных случаев в расчет не попадали, но проверка их структуры выходила за границу использования только BEFORE. Итоговый загрузчик сначала отбирает BEFORE

Исходные версии шести файлов лежат в `code`, их SHA совпадают с `code_hashes.csv`. Пути в исходной таблице хешей указывают на первоначальные имена в корне роли, соответствующие снимки теперь находятся в `code`. Повтор ниже применяет `safe_replay.py`, который подменяет только порядок фильтрации BEFORE и не воспроизводит прежнюю проверку структуры прочих случаев. Поэтому путь чтения исправлен, а сохраненные численные результаты и статусы совпадают

```sh
work=$(mktemp -d)
python3.13 -I -B research/hq_reviews/r39/results/terra_a/attempts/initial/safe_replay.py "$PWD" "$work/out"
diff -u research/hq_reviews/r39/results/terra_a/attempts/initial/summary.csv "$work/out/summary.csv"
diff -u research/hq_reviews/r39/results/terra_a/attempts/initial/status.json "$work/out/status.json"
diff -u research/hq_reviews/r39/results/terra_a/attempts/initial/input_hashes.csv "$work/out/input_hashes.csv"
diff -u research/hq_reviews/r39/results/terra_a/attempts/initial/code_hashes.csv "$work/out/code_hashes.csv"
```
