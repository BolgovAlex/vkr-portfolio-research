# R105, Sol 1. Марковиц и выход из состава

`markowitz.py` реализует `weights(nav, old, marks, selected)` и `target(nav, old, marks, selected)` для восьми учебных сценарных рядов. Первый вызов возвращает точные доли от исходного NAV, второй округляет их вниз до целых акций. Ключи вне восьмерки имеют нулевую цель, их старые остатки входят в проверку комиссии. Неполные необходимые входы дают UNKNOWN, противоречия и неверные типы дают STOP. [Общий контракт](../../CONTRACT.md)

Минимальный вызов из Python в корне репозитория

~~~python
from importlib.util import module_from_spec, spec_from_file_location

path = "research/hq_reviews/r105/results/sol_1/markowitz.py"
spec = spec_from_file_location("r105_markowitz", path)
module = module_from_spec(spec)
spec.loader.exec_module(module)

selected = tuple(f"T{i:03}" for i in range(8))
marks = {key: 1000 for key in selected}
marks["T599"] = 1000
nav = 100_000_000_000
old = {"T000": 875, "T599": 900}
print(module.weights(nav, old, marks, selected))
print(module.target(nav, old, marks, selected))
~~~

T000 остается 875, для семи бумаг без позиции цель 850, T599 дает нулевую цель по контракту. Денежные суммы в миллионных USD, цены в центах

- [Срезы и суммы](output/packages.csv), [цели и изменения](output/targets.csv.gz), [пробы соседних лотов](output/lot_bounds.csv.gz), [два состояния шага 0](output/examples.csv)
- [Месяцы](output/funnel_months.csv), [годы](output/funnel_years.csv), [окна](output/funnel_windows.csv), [области mask](output/funnel_mask.csv)
- [Раздел ВКР](output/section.md), [свод, версии и статусы](output/summary.json)

Целое количество для каждой бумаги определяется на момент сигнала. Номинал заявки и комиссия в таблицах относятся к сигнальным отметкам. Кассовый резерв на подачу, исходы, выплаты и переход состояния относятся к общей сборке штаба. Архивные доли рассчитаны на известных месяцах. Потеря P также показана по всему ряду, доли с неизвестным знаменателем оставлены пустыми. Большие таблицы упакованы без имени и времени в заголовке gzip

Повтор из корня частичной копии, CPython 3.13

~~~sh
r=research/hq_reviews/r105/results/sol_1
out=$(mktemp -d)/result
shasum -a 256 -c research/hq_reviews/r105/sol_1.sha256
python3.13 -I -B -m unittest discover -s "$r"
python3.13 -I -B "$r/run.py" "$PWD" "$out"
diff -qr "$r/output" "$out"
~~~

Работа использует вымышленную ленту TEST и отдельную штабную сводку без цен. Рынок STOP, фактическое исполнение и годовой рыночный результат UNKNOWN
