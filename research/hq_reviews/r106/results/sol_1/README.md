# R106, Sol 1. Префикс покупок при условии на продажи

`prefix(problem, mode)` сохраняет максимально длинную очередь целых покупок в порядке ключей. Режим I допускает любое частичное исполнение обеих сторон. В режиме II все продажи исполнены и покупки могут исполняться частично. В каждой проверке цены лежат в пределах лимитов. Модуль принимает только один пакет и не меняет его. [Контракт](../../CONTRACT.md)

Минимальный вызов из корня репозитория

~~~python
from importlib.util import module_from_spec, spec_from_file_location

path = "research/hq_reviews/r106/results/sol_1/prefix.py"
spec = spec_from_file_location("r106_prefix", path)
module = module_from_spec(spec)
spec.loader.exec_module(module)

packet = {
    "nav": 100_000_000,
    "opening": 100_000_000,
    "rows": {
        "A": {"old": 0, "mark": 100, "sent": 5, "limit": 100},
        "B": {"old": 0, "mark": 100, "sent": 15, "limit": 100},
    },
}
print(module.prefix(packet, "I"))
~~~

Получится CUT с 14 акциями, 5 по A и 9 по B. Увеличение поданной покупки B до 10 акций нарушает индивидуальный потолок, если все сохраненные покупки исполняются по лимитам

- [prefixes.csv](output/prefixes.csv) - 3 600 строк по контракту. У STOP поля количества и резерва пустые
- [frontiers.csv](output/frontiers.csv) - худшие запасы каждого предела на сохраненном префиксе или на нулевом при STOP, а для CUT также при добавлении следующей акции. Для s80 и s10 единица равна одной десятимиллионной USD запаса
- [mode_comparison.csv](output/mode_comparison.csv) - пары режимов на том же пакете. При STOP в I новая допустимость в II учитывается отдельно от прибавки на сопоставимых префиксах
- [examples.csv](output/examples.csv) - пакеты M 3 и M 8 по бумагам и условие подтверждения каждой продажи по отдельности. Отметки и лимиты даны в центах, денежные суммы в миллионных USD
- [Раздел ВКР](output/section.md) и [свод, версии и статусы](output/summary.json)

Повтор из корня частичной копии, CPython 3.13 со стандартной библиотекой

~~~sh
r=research/hq_reviews/r106/results/sol_1
out=$(mktemp -d)/result
shasum -a 256 -c research/hq_reviews/r106/sol_1.sha256
python3.13 -I -B -m unittest discover -s "$r"
python3.13 -I -B "$r/run.py" "$PWD" "$out"
diff -qr "$r/output" "$out"
~~~

Расчет использует начальные состояния TEST и условия исполнения. Выручка вне расходуемой кассы текущих покупок. Фактическое исполнение UNKNOWN, рыночный прогон STOP
