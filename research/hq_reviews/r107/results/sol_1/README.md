# R107, Sol 1. Продолжение очереди после сокращенной покупки

`allocate(problem, mode)` оставляет на каждом ключе наибольшее допустимое число целых акций и проверяет следующую покупку даже при нулевом количестве на предыдущем ключе. Проверяются потолки 80% по всем акциям и 10% на одну бумагу. Режим I допускает частичные исполнения обеих сторон. В режиме II все продажи исполнены и покупки могут исполняться частично. Выручка входит в оценку счета, текущие покупки финансируются из доступной кассы. [Контракт](../../CONTRACT.md)

Минимальный вызов из корня репозитория

~~~python
from importlib.util import module_from_spec, spec_from_file_location

path = "research/hq_reviews/r107/results/sol_1/allocate.py"
spec = spec_from_file_location("r107_allocate", path)
module = module_from_spec(spec)
spec.loader.exec_module(module)

packet = {
    "nav": 100_000_000,
    "opening": 100_000_000,
    "rows": {
        "A": {"old": 0, "mark": 100, "sent": 15, "limit": 100},
        "B": {"old": 0, "mark": 100, "sent": 5, "limit": 100},
    },
}
print(module.allocate(packet, "I"))
~~~

Получится CUT с 14 акциями, 9 по A и 5 по B. Увеличение сохраненной покупки A до 10 акций нарушает индивидуальный потолок, а B можно оставить при прежнем результате по A

- [allocation.csv](output/allocation.csv) - 3 600 строк по контракту. При STOP количество и высвобождаемый резерв пусты
- [buys.csv](output/buys.csv) - каждое положительное сохраненное количество, подача и удержанный резерв
- [comparison.csv](output/comparison.csv) - сопоставление с длиной префикса R106 на тех же пакетах после фиксации первых двух файлов
- [examples.csv](output/examples.csv) - первый случай в порядке таблицы и случай с самым ранним шагом, заявки по бумагам
- [counterexample.csv](output/counterexample.csv) - пример расхождения лексикографического решения и максимума суммы акций
- [Раздел ВКР](output/section.md) и [свод с хешами, запасами и статусами](output/summary.json)

Команда с `--freeze-only` формирует только `allocation.csv` и `buys.csv` из начальных пакетов. Эти файлы зафиксированы до использования таблицы префиксов R106 в коммите `c86d0e78080ff482f5746ad1690bca7b89b7d718`. Обычная команда сначала воспроизводит оба файла, затем читает таблицу R106 для сравнения

~~~sh
r=research/hq_reviews/r107/results/sol_1
out=$(mktemp -d)/result
shasum -a 256 -c research/hq_reviews/r107/sol_1.sha256
python3.13 -I -B -m unittest discover -s "$r"
python3.13 -I -B "$r/run.py" "$PWD" "$out"
diff -qr "$r/output" "$out"
~~~

Входы TEST искусственные, состояния между пакетами не переносятся. Результат ограничен заданной очередью, исходами в пределах лимитов и сигнальными отметками. Фактическое исполнение UNKNOWN, рыночный прогон STOP
