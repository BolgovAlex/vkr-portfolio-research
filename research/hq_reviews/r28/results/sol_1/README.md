# R28 Sol 1. Передача непустого счета в решение

**Проверка модуля PASS.** Связаны шесть сохраненных состояний и 30 независимых искусственных снимков с семью FE. Все 30 переданных хешей описи совпали с хешами штаба. Десять новых состояний M принял prepare R27. Статус свидетельства на искусственных снимках остается UNKNOWN, сходимость в этой проверке не оценивалась. [Привязки](output/bindings.csv)

Из 106 принятых целей R27 по правилам R26 восстановлены 64 ненулевые подачи и шесть пакетов. Байты заявок и описи совпали с nominal R25. Первый STOP возник при сериализации после совпадения значений. В orders.csv дата сигнала должна идти перед книгой, порядок описи R22 сохранился. Хеши для Terra A закреплены без чтения исходов. [Подачи](output/orders.csv), [опись](output/packets.csv), [хеши](output/commitments.sha256), [первый STOP](https://github.com/BolgovAlex/vkr-portfolio-research/blob/ba1e7e30066ca7fe8467469ed092c40c2456fa86/research/hq_reviews/r28/results/sol_1/output/issues.csv)

Пропуск положительного выхода, повтор ключа и подмена описи отклонены. Без внешнего хеша статус UNKNOWN. Исходная отметка PFE на 30.11.2020 остается UNKNOWN. [Подмены](output/probes.csv), [ограничение](output/issues.csv), [сводка](output/report.json)

## Интерфейс для сборки

bind_decision(root, decision, inventory, inventory_sha256) в [binding.py](binding.py) принимает next_decision результата Sol 2, исходные байты описи Catalog и ее доверенный SHA-256 от поставщика учета. Возвращается общий PinnedPacket R27 с прогнозом для этой книги и даты. Для нового состояния сохраняются переданные опись и хеш. Для шести сохраненных входов архивная сериализация применяется после точной сверки состава, дат и сумм с R25. [Правило допуска](PROTOCOL.md)

В Refusal доступны статус, ключ и причина. Срез получает только датированное состояние до подачи. Опись содержит model, signal, complete и hashes четырех входов по правилам Catalog.bind. [Поставщик состояния R27](../../../r27/results/sol_2/README.md), [потребитель M R27](../../../r27/results/sol_1/README.md)

## Повтор

Из корня репозитория на CPython 3.13.2 со стандартной библиотекой. [Закрепленные входы](manifest.json), [авторские тесты](tests.log), [журнал](run.log)

```sh
set -e
s=research/hq_reviews/r28/results/sol_1
work="$(mktemp -d)"
python3.13 -I -S -B "$s/test_binding.py" -v
python3.13 -I -B "$s/run.py" "$PWD" "$work/out"
diff -r "$s/output" "$work/out"
(cd "$work/out" && shasum -a 256 -c commitments.sha256)
```
