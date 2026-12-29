# R108, Sol 1. Покупки при ограниченном бюджете подтверждений

`allocate(problem, k)` лексикографически максимизирует целые покупки по ключам. Только после этого определяет минимальный набор обязательных продаж для выбранного вектора, с ничьими по общему запасу и ключам. `baseline(problem, k)` сначала фиксирует до k крупнейших продаж по отметке, затем решает ту же задачу о покупках. В обоих вызовах k сверху ограничен количеством продаж. [Контракт](../../CONTRACT.md)

Минимальный вызов из корня репозитория

~~~python
from importlib.util import module_from_spec, spec_from_file_location

path = "research/hq_reviews/r108/results/sol_1/allocate.py"
spec = spec_from_file_location("r108_allocate", path)
module = module_from_spec(spec)
spec.loader.exec_module(module)
problem = {
    "nav": 100_000_000,
    "opening": 80_000_000,
    "rows": {
        "A": {"old": 2, "mark": 1000, "sent": -2, "limit": 999},
        "B": {"old": 0, "mark": 100, "sent": 3, "limit": 100},
    },
}
print(module.allocate(problem, 1))
print(module.baseline(problem, 1))
~~~

Оба правила вернут FULL, 3 акции B, обязательную продажу A и нулевой высвобожденный резерв. При k=0 невозможен даже нуль покупок, поэтому оба вернут STOP и четыре поля None

- [allocation.csv](output/allocation.csv) и [baseline.csv](output/baseline.csv) - по 7 200 ответов по контракту. `required` и `buys` содержат JSON, при STOP они и оба числа пусты
- [comparison.csv](output/comparison.csv) и [groups.csv](output/groups.csv) - переходы статусов, различия в покупках, занятый резерв и число подтверждений
- [examples.csv](output/examples.csv) - исходные заявки двух пакетов, где предварительный выбор крупнейших продаж дает STOP. [Контрпример](output/counterexample.csv) показывает уменьшение суммы акций и резерва при лексикографическом улучшении
- [Раздел ВКР](output/section.md), [версия и свод](output/summary.json)

Команда с `--freeze-only` формирует первые два файла без чтения контрольных результатов R107. Они зафиксированы в коммите `6b433f7e6ba096e3ac3be9e76123d21a079eeb16` до сравнения. Обычная команда сперва воспроизводит оба ответа, затем проверяет края по R107 и пишет сравнение

~~~sh
r=research/hq_reviews/r108/results/sol_1
out=$(mktemp -d)/result
shasum -a 256 -c research/hq_reviews/r108/sol_1.sha256
python3.13 -I -B -m unittest discover -s "$r"
python3.13 -I -B "$r/run.py" "$PWD" "$out"
diff -qr "$r/output" "$out"
~~~

Входы TEST искусственные, между пакетами состояния не переносятся. Результат ограничен сигнальными отметками и исходами в пределах лимитов. Фактическое исполнение UNKNOWN, рыночный прогон STOP
