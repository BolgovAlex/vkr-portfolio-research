# R39 Terra A - предварительная сборка

В этой сборке точные границы были найдены, но в пяти группах проверка неоднозначности вернула UNKNOWN. Общий status.json ошибочно показывал OK без учета этого UNKNOWN. Этот промежуточный статус не является итогом

Исходный алгоритм искал пару векторов на концах диапазона или полным перебором до миллиона пар. В итоговой версии дополнительно проверяется достижимая сетка стоимости и учитывается пересечение границ. Итог и его ресурсы приведены в основной папке

Для сохранения воспроизводимости исходные версии шести файлов лежат в `code`, их SHA совпадают с `code_hashes.csv`. Пути в исходной таблице хешей указывают на первоначальные имена в корне роли, соответствующие снимки теперь находятся в `code`

```sh
work=$(mktemp -d)
python3.13 -I -B research/hq_reviews/r39/results/terra_a/attempts/initial/code/run.py "$PWD" "$work/out"
diff -u research/hq_reviews/r39/results/terra_a/attempts/initial/summary.csv "$work/out/summary.csv"
diff -u research/hq_reviews/r39/results/terra_a/attempts/initial/status.json "$work/out/status.json"
diff -u research/hq_reviews/r39/results/terra_a/attempts/initial/input_hashes.csv "$work/out/input_hashes.csv"
diff -u research/hq_reviews/r39/results/terra_a/attempts/initial/code_hashes.csv "$work/out/code_hashes.csv"
```
