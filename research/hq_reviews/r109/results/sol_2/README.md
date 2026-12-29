# R109 Sol 2. Просмотр и сверка сохраненного счета

Из корня sparse-копии на CPython 3.13 со стандартной библиотекой

~~~sh
r=research/hq_reviews/r109/results/sol_2
python3.13 -I -B "$r/show.py" --model H --budget 1 --step 32
python3.13 -I -B "$r/show.py" --model H --budget 1 --step 32 --json
~~~

Поля плана показывают входящий NAV и кассу, исходную цель, подачу, лимит, обязательные продажи и условный резерв. Результат показывает цену предложения при подаче, исполнения, отказы, остатки и требования. JSON сохраняет целые суммы в миллионных USD, цены в центах и количества в акциях. Текстовый экран показывает цены и суммы в USD

Просмотр использует текущий переход и один предшествующий остаток. На границе шага сканер разбирает только ключ следующей записи. Касса следующего сигнала выводится по правилу NEXT из текущей кассы и требований. После шага 599 требования остаются в конечной оценке и поле next равно null

- [accounts.csv](output/accounts.csv) - 12 сводок счета, деньги в миллионных USD, links считает сверенные переходы между строками
- [comparisons.csv](output/comparisons.csv) и [comparison_examples.csv](output/comparison_examples.csv) - попарные совпадения количеств, кассы на сигнале и закрытии и требований на одном шаге. Дельты конца пути вычислены как правый бюджет минус левый
- [examples.txt](output/examples.txt) и [h_1_32.json](output/h_1_32.json) - сохраненные демонстрации CLI. Включены H/1/32, защитный STOP, допущенный пакет с подтверждениями, допуск с нулевым резервом и конец пути
- [section.md](output/section.md) и [summary.json](output/summary.json) - вывод для ВКР и точные контрольные числа

Проверка использует готовые ledger.csv и orders.csv.gz. Реальный рынок и годовой риск остаются UNKNOWN, рыночный допуск STOP

## Повтор

Проверено на CPython 3.13.2. SHA-256 описи `sol_2.sha256` - `49e9327ee3a37ee26f88ee5eef5b0ecee96963f6010b06dec9d8c589f0f7ece5`

~~~sh
r=research/hq_reviews/r109/results/sol_2
out=$(mktemp -d)/result
shasum -a 256 -c research/hq_reviews/r109/sol_2.sha256
python3.13 -I -B -m unittest discover -s "$r"
python3.13 -I -B "$r/run.py" "$PWD" "$out"
diff -qr "$r/output" "$out"
~~~
