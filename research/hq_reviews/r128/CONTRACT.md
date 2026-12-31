# Стыки пяти работ R128

[Задание](HQ_REVIEW_R128.md)

[Допуск](ADMISSION.md)

Рабочее место роли - только research/hq_reviews/r128/results/ROLE, ветка research/r128-ROLE. Внутри api.py, run.py, test_*.py, краткий README.md и output/ с воспроизводимыми summary.json, таблицами и section.md с численным выводом для ВКР. CPython 3.13.2 и стандартная библиотека. Не менять общие файлы, main, чужие работы. Авторские тесты, публикация в GitHub обязательна, включая частичный результат и остановку

## Получение входов

Штаб передает R128_DATA отдельно на Mac. Это третий аргумент run.py. Использовать только feed.frames с набором include из таблицы. Функция по запросу читает выбранные потоки своего предшественника из соседней проекции. Иные каталоги вне Git, Parquet, первичные данные, старые производные и исходные архивы напрямую не читать. Не запускать подготовку или прежние раунды. Сеть только для GitHub. Никаких торговых, оптимизационных и обучающих запусков

~~~python
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r128 import feed
~~~

Путь указан для results/ROLE/run.py. Даты ISO YYYY-MM-DD. feed.dates(asof) дает месячные закрытия от января 1990 по asof, feed.sessions(asof) - календарь XNYS с января 1989. По умолчанию конец 31.12.2021. Месячное решение от feed.FIRST до feed.LAST включительно. feed.END - последнее закрытие 2021. Проход потоковый, старые дневные массивы в памяти не нужны

| Роль | include | Допустимые готовые функции из описи |
| --- | --- | --- |
| astra | ("history","funds","early") | R127 examples и его зависимости, R126 window |
| sol_1 | ("nominal","funds") | R126 identify и R127 link |
| sol_2 | ("nominal","actions") | R127 daily и units |
| sol_3 | ("nominal","actions") | R127 units |
| sol_4 | ("history","funds","panel") | R126 identify и window |

Все роли получают таблицы pairs, priority, decisions и paths из приемки R127 как контроль итогов. Не передавать эти таблицы в функцию принятия решения. Использовать текущие и прошлые поля, не отбирать кандидатов по будущему покрытию. Время подготовки поставки неизвестно, результаты на архиве условны


Чтение через feed.frames(asof, Path(R128_DATA), include=..., first="1990-01-31"). Один frame на закрытие месяца с first по asof. Ключи day, start (предыдущее закрытие либо None), span (сессии [start,day] с двумя краями), base, extra, events и выбранные списки. Первая дата без span. Данные выдаются по месячному закрытию. Даты внутри блока дают посессионную диагностику, доступность на более раннюю дату не доказана. Не передавать более поздние строки в расчет исторического состояния

- base - исходный состав текущей даты из R124, поля day, ticker, observed и values. extra - дополнения признаков на эту же дату, поля day, ticker, source, id, ok64, ok253 и values. events - датированные фазы за завершенный интервал с собственными day, ticker и event_id. Регистр неполон
- funds - записи R126 на day с security_id, ticker, provider_ticker, first_session и count. early - ticker, permno, source, symbol, first_session, agrees, count. CUSIP не связывать с PERMNO. Входы R126 для identify и assess подаются без изменения. Вызов assess(frame,sessions) получает только календарь по day. Восемь полей закрытия - первые восемь полей feed.tape.FIELDS. Набор из 11 задан там же
- history - все исходные строки одного завершенного интервала [start,end] по меткам **предыдущего** закрытия. Единственная область определения - 359 окончаний 31.12.1991-29.10.2021. Вне нее пустой список и нули счетчиков в общей сводке означают отсутствие расчета. В строке ticker, start, end, crossing, end_status, start_seen, provider_left, provider_right и estimates. Последние два поставщика относятся только к snapshot. В estimates для каждого ключа из feed.NAMES есть value в долях и reason. Неизвестное значение None. snapshot и s03 из R125, yahoo_long и fnspid только для первых 38 интервалов, kibot и yahoo по правилу R126 для доступных окон. Все шесть ответов независимы в хранении, источники могут пересекаться. На сигнале t использовать только end < t
- nominal - наблюдения S04 за месяц, где start < date <= day. Одно поле anchor означает более ранний сигнал, security_id его выпуск. kind=entry - назначение первой сессии с полями price (USD за акцию в базе якоря), quote и event. kind=path - строка дневного пути с price, quote, factor (коэффициент числа акций от якоря), basis_failure и cash_failure. Неприменимые поля None. Относить запись строго к тройке (anchor,security_id,date) и виду. Назначение и дневной путь начала не суммировать. Отдельные якоря на одну сессию возможны. Последняя запись календаря 31.12.2021, состояние после нее UNKNOWN. Условная оценка требует quote=conditional_nominal_vendor_close и положительной конечной цены. Неизвестное основание, время статуса или события нельзя восстановить из численного совпадения. Торговый статус UNKNOWN даже при наличии цены

- panel - список отдельных оценок S02 в кадре окончания e. Поля signal_date, label_end_date, security_id, provider_ticker, status, provider_adjusted_return_proxy (месячное изменение в долях), available_at_utc и quarantine (список из admission и/или label либо пустой). Статусы наблюдения observed_saved_snapshot_proxy и observed_archive_proxy. Ключ проверять по [плану](PLAN.md) и [допуску](ADMISSION.md). При include с panel кадр также содержит decision_at - предполагаемое время решения в UTC либо None. Функция feed.usable_at(row, signal, decision_at) проверяет только условное время завершенного наблюдения с полями label_end_date и available_at_utc. Для остальных проверок предусмотреть отдельные причины. Ни время реального получения, ни момент, когда стал известен карантин, не установлены
- actions - события за start < day события <= day кадра. Общие поля source и day. Исходные версии не объединены. При запросе состояния внутри месяца отсечь будущие события. У base и correction поля signal_date (якорь), security_id, date, source_symbol, event_type, event_status, cash_usd, split_ratio, payable_on, basis_failure, cash_failure. У overlay поля date, security_id, symbol, pay_date, amount_usd. У split поля source_symbol, event_date, event_type, amount_or_ratio. У distribution поля security_id, ticker, signal_date, label_end_date, effective_date, first_regular_way_date, successor_distribution_ratio, new_security, treatment. Из CSV числа приходят строками, из Parquet числами. У отсутствующих полей значение None. Суффикс _outside у срока и вторичных дат выделения означает выход за предел 2021, дата тогда скрыта. Срок выплаты может быть позже текущего кадра, это лишь условие, зачисления он не подтверждает

## Функции api.py

Реализовать только свою строку. Чистые функции над словарями и списками, без чтения файлов при импорте и вызове. Доступ к данным остается в run.py. Все перечисленные поля обязательны, дополнительные ключи документировать. Если неизвестно значение, вернуть None и конкретную reason, в таблицах UNKNOWN. Неизвестный статус записать строкой UNKNOWN. Недопустимая дата, повтор первичного ключа или нарушение контракта - ValueError с указанием места. Конфликт свидетельств о событии или связи - отказ только зависимой строки. Не менять аргументы

| Роль | Вызов | Результат |
| --- | --- | --- |
| Astra | classify(examples, extra=None) | examples - выход R127 examples(previous,current,sessions), календарь по дате старта. extra - словарь по тем же меткам с ответом Sol 4 после отбора по сроку на t либо None. По каждой метке вернуть eight, full, identified и leaving из examples, sign (-1, 0, 1 либо None по согласию доступных версий), known (число версий с наблюдением), reason. Для пропуска extra текущие шесть версий сохраняются |
| Sol 1 | bridge(previous,current) | По каждой метке previous.base вернуть cusip и permno на старте по R126, next_ticker (либо None), state (SAME, RENAMED, OUTSIDE, CONFLICT или UNKNOWN), price (условный номинал назначения из link или None) и reason. OUTSIDE характеризует состав, не ликвидацию. Правило расхождения двух типов ключей описать |
| Sol 2 | carry(old,new,security_id,day,rows,actions) | Для одного выпуска и двух соседних сигналов old и new на общей сессии day вернуть quantity_ok (True при обоснованном переносе старого количества, иначе None), value_ok (True при доказанной совместимости, False при установленном различии в общей базе, иначе None), old_price, new_price (на сопоставимую единицу или None), reason. Указывать исходную базу. При одностороннем пути сохранить известную часть |
| Sol 3 | rights(old,new,security_id,day,rows,actions) | Для старого держателя, одна единица после закрытия входа. На интервале от входа по day вернуть events (список распознанных событий и спорных записей, у каждой day, kind, amount_usd, payable_on, reason), basis (OK или UNKNOWN), spendable (UNKNOWN) и reason. Событие на входе не дает новому покупателю права. Нет подтверждения права - не начислять сумму, при недостатке сведений вернуть None |
| Sol 4 | proxy(previous,current,*,quarantine=True) | Вернуть каждую метку previous.base. Поля value (отдельное изменение или None), label_end_date, available_at_utc и reason. Отсутствие известной связи или срока не дает число. Проверка срока на конкретном t - отдельный вызов feed.usable_at. Вариант quarantine=False меняет только исключение двух типов карантина |

previous и current - два последовательных кадра. В расчет признаков входит только предыдущий. Для Astra и Sol 4 работа с history только на 359 интервалах с заданной областью. Штаб добавит ответы Sol 4 к Astra отдельно, без изменения исходных шести версий и без двойного учета повторной оценки S02 из R127

Для Sol 2 и Sol 3 формат вызова единый. old и new - даты сигналов ISO, new - следующее месячное закрытие после old. day - первая сессия после new, при правом цензурировании последнего месяца day=new=31.12.2021. rows - все записи nominal для security_id с этими двумя якорями в (old,day]. actions - все записи actions за тот же интервал, включая другие выпуски для проверки однозначности символа. Для расчета использовать только релевантные события и якоря. Проверять пропуски сессий по календарю в run.py до применения. Пустая сторона не означает нулевую позицию. Цену считать сопоставимой только после приведения к одной базе с подтвержденным коэффициентом. При отсутствии общей оценки не обнулять подтвержденное право


## Выпуск

Новый каталог new. REV - точный коммит постановки, ROLE - код роли из таблицы

~~~sh
git clone --filter=blob:none --no-checkout --single-branch --branch main --no-tags https://github.com/BolgovAlex/vkr-portfolio-research.git "$new"
cd "$new"
p=research/hq_reviews/r128
git show "$REV:$p/$ROLE-paths.txt" >.git/input-paths
git sparse-checkout set --no-cone --stdin <.git/input-paths
git switch -c "research/r128-$ROLE" "$REV"
shasum -a 256 -c "$p/$ROLE.sha256"
r="$p/results/$ROLE"
"$PY" -I -B -m unittest discover -s "$r"
"$PY" -I -B "$r/run.py" "$PWD" "$out" "$R128_DATA"
diff -qr "$r/output" "$out"
~~~

Второй аргумент run.py - новый каталог, создать самостоятельно. Использовать одинаковые параметры при повторе. В Git передавать только агрегаты, статусы ранее публичных контрольных ключей, метод, код, искусственные пробы и команды. Без закрытых путей, новых списков тикеров, цен, индивидуальных коэффициентов, изменений и цитирования первичных файлов. Включить тест с потерей правого края или недостающей сессией, спорной связью и поздней записью. Если результат инвариантен к поздней строке, показать это на префиксе. Отдельное ревью своей роли не нужно
