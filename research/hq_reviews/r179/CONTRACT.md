# Интерфейс R179

[Постановка и границы расчета](PLAN.md)

[Общее чтение R67](feed.py)

[Роли](HQ_REVIEW_R179.md)

CPython 3.13 со стандартной библиотекой. В run.py и тестах добавить каталог Path(__file__).resolve().parents[3] в начало sys.path. В api.py использовать from r179 import feed. Не импортировать работы других участников R179. Только объекты feed, без обращений к старым программам, сети и данным за пределами описи

## Одни входы

- feed.cases() выдает 36 объектов Period, в порядке feed.SIGNALS и внутри по feed.BOOKS. Для одного отрезка p = feed.period("B","2020-05-29"). Сигналы от 31.12.2019 до 30.11.2020. Объект p имеет book, signal, snap, trades, days, closing. Все даты - строки ISO. Последующие дни идут строго после сигнала и до следующего сигнала включительно, на последнем отрезке до 30.12.2020. feed.phase(day) для общей хронологии возвращает MODEL по 11.06.2020 включительно и PLAN_CLOSE_3 с 12.06.2020
- На экране принятого решения только s = feed.snapshot(book,signal). Поля book, signal, opening, positions. Такой же объект доступен в p.snap. Самостоятельная функция читает только строки своего сигнала из сигналов и остатков. s.positions - кортеж Decision с полями security, held, mark, rule, target, raw, sent, limit. У нулевой подачи limit равен None
- p.trades - кортеж Deal с полями security, execution, order, mark, limit, fill, price, fee. Подача order и исполнение fill подписаны, плюс у покупки. При отказе fill равен нулю, price равна None. В таблице закрытия архива могла быть цена даже при отказе. Комиссия fee неотрицательна. Идентификатор выпуска внутри одного сигнала уникален
- p.days - кортеж Day, у каждого есть date, closing, price, earned, commission, unexplained. Здесь price означает совокупный ценовой результат дня в USD, earned - начисления, commission - неотрицательный расход. unexplained - остаток. Это сохраненные дневные компоненты R67, без нового расчета
- s.opening, p.closing и day.closing имеют тип Balance. Поля date, cash, pending, rights, equity, nav соответствуют дате, расчетным деньгам, ожидаемой выручке от продаж, начисленным правам, акциям и капиталу. На последнем этапе R67 нет продажи всех позиций
- Все денежные значения и цены в USD имеют тип Fraction. Для точных расчетов сохранять Fraction, для логарифмов Decimal с точностью от 40 знаков. Возвращать JSON с конечными значениями, USD строкой с шестью знаками, б.п. с восемью, количества целыми, даты ISO. Для печати есть feed.fmt(q,digits=6), допускает None для неопределенного. Сравнения вести до округления, при равенстве брать раннюю дату и затем первый security по возрастанию

## Функции в api.py

Каждая функция возвращает словарь с указанными полями. Добавляйте необходимые подробности и поясняйте в README.md. Отдельно study() собирает обязательные cases, а также annual со сводками и дополнительными ответами роли

- Astra - attribution(left,right), где left и right это tuple из одного или нескольких смежных Period по разным счетам на одинаковых датах. Вернуть start, end, pair, change_usd, log_bp, usd, bp. В usd и bp ключи price, earned, fee, unexplained, расходы со знаком минус. Для вклада дня с приростом g и капиталом v в начале дня множитель для компонента равен ln(1+g/v)/g, при g=0 равен 1/v. Логарифмические величины умножаются на 10 000. За период суммируются вклады дней каждой книги, затем вычитается второй счет. change_usd - разность абсолютных изменений, log_bp - разность логарифмов роста
- Sol 1 - plan(snap), принимает только Snapshot. Вернуть cash_usd, reserve_usd, slack_usd, submitted, rows. Резерв по положительным sent × limit × (1+feed.FEE). submitted - число ненулевых подач. В rows одна строка на каждый security в порядке positions, обязательны security, held, target, raw, sent, mark_usd, limit_usd, reserve_usd
- Sol 2 - statement(p) возвращает opening, closing, transitions, drawdown_bp, peak, trough, min_cash_usd, rows. Формат оценки - date, cash_usd, pending_usd, rights_usd, equity_usd, nav_usd. В rows после opening все последующие закрытия по порядку, без повтора opening. Просадка неотрицательна, пик учитывает opening. Дополнительно asof(p,day) возвращает одну такую оценку на имеющуюся дату, включая сигнал
- Sol 3 - cashflows(p) возвращает paid_net_usd, settled_sales_net_usd, cash_change_usd, cash_residual_usd, peak_wait_usd, peak_date, rows. В rows по одному движению на каждую дату из days, обязательно date. Пиковое ожидание - максимум pending + rights на закрытиях days. В уравнении cash покупки с комиссиями, в ожидаемой выручке продажи за вычетом их комиссий. Первый остаток берется из snap.opening
- Sol 4 - execution(p) возвращает all, buys, sells, rows. Для каждого итога обязательны submitted, filled, rejected, mark_usd, gap_usd, gap_bp, fee_usd, fee_bp, unfilled_mark_usd. Первые три - числа подач, исполнений с ненулевым fill и полных отказов. mark_usd - оборот по отметкам на исполненную часть, gap_usd - подписанное отклонение из плана, fee_usd - положительный расход. В rows одна строка на каждую подачу в порядке trades, обязательны security, order, fill, price_usd, fee_usd, gap_usd. Никаких цен исполнения при отказе

## Сдача

В study() вернуть dict с cases и annual. Для четырех Sol поле cases - список элементов с book, signal и result в порядке feed.cases(), result получается вызовом функции роли. Для Astra cases по сигналам и внутри по feed.PAIRS, поля pair, signal, result. В annual по ключам книг или пар представить годовые результаты роли

run.py принимает корень копии и новый внешний каталог результата, создает там summary.json с {"result": result}. Его копию коммитить в output/summary.json своей папки. При проблеме команды остановиться с коротким STOP или UNKNOWN, без вывода содержимого входов и личных путей. Только выданные публичные таблицы, сеть только для GitHub

PY - абсолютный путь к интерпретатору. REV - выданный SHA. У каждой роли ROLE своя новая копия new и новый каталог out за ее пределами. При повторе опубликованной работы использовать ревизию роли и отсоединенный HEAD. Общая чистая сборка только у штаба

~~~sh
git clone --filter=blob:none --no-checkout --no-tags --single-branch https://github.com/BolgovAlex/vkr-portfolio-research.git "$new"
cd "$new"
p=research/hq_reviews/r179
git show "$REV:$p/$ROLE-paths.txt" >.git/input-paths
git sparse-checkout set --no-cone --stdin <.git/input-paths
git switch -c "research/r179-$ROLE" "$REV"
shasum -a 256 -c "$p/$ROLE.sha256"
r="$p/results/$ROLE"
"$PY" -I -S -B -m unittest discover -s "$r"
"$PY" -I -S -B "$r/run.py" "$PWD" "$out"
~~~
