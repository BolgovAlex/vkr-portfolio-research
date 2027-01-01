# Интерфейс R185

[Задачи чатов](HQ_REVIEW_R185.md)

[Вопрос и формулы](PLAN.md)

[Доступ к подготовленным этапам](feed.py)

## Одни входы для всех

CPython 3.13 со стандартной библиотекой. В run.py и тестах добавить каталог Path(__file__).resolve().parents[3] в начало sys.path. В api.py использовать from r185 import feed. Повторять обучение, строить заявки и запускать prepare.py или старые опыты не требуется. Штаб один раз вынес в shared записи, соответствующие этапам программы R184. Публичные функции вашей роли принимают данные в памяти и не должны сами читать файлы

- m принимает H, B или M, mode - full, half или none по объему продаж. feed.plan(m), feed.sold(m, mode), feed.traded(m, mode) и feed.closed(m, mode) дают состояние s после плана, продаж, покупок и закрытия. feed.stage(s) возвращает строку plan, sales, buys или close. В прикладной программе s также может содержать decision_id. Даты и числа в функциях не фиксировать по примеру. Не менять аргументы
- s["book"] - вход по [контракту R184](../r184/CONTRACT.md), feed.snapshot(s["book"]) возвращает step, cash, old, claims, marks, nav. Каждое целое денежное значение дано в миллионных USD. Цены marks, limit и price - в центах, количество в целых акциях. Один цент равен feed.CENT, один доллар - feed.USD. Не принимать bool за число
- s["model"] - текущий метод. s["scores"] содержит H и B с ranked и score_bp, оценки заданы точными дробями в строках. s["choices"][m] содержит ranking, selected, target и ticket. feed.choice(s) дает вариант выбранного метода. target задает целевое количество по восьми ключам, у прочих оно равно нулю. ticket["sells"] и ticket["buys"] по ключам содержат [подписанное количество, лимит]. Это уже срез после кассового ограничения
- С этапа sales в s["sales"]["sales"] проведены продажи. По каждой строке заданы qty, price, fee и net. В s["sales"]["guard"] статус status после продаж, покупки buys после проверки 10% и 80% в формате ticket["buys"], полная сумма их резерва reserve. Поступление по продажам положительно, списание за покупки отрицательно. Нулевой ответ содержит qty=0, price=None, fee=net=0
- С этапа buys в s["buys"]["buys"] есть проведенные покупки. Каждый поданный ключ требует ответа. При отсутствии самой заявки проведение по ней не требуется
- Только в s["close"] есть payments, result и reply. В payments поля claims, credited, earned, sales_net. В result есть book нового шага, nav, fees, slippage, repricing, residual, breach80 и breach10. Отметки закрытия - у новой книги через snapshot. В reply["data"] факты погашения credits по старым требованиям и ставки dividends по старым позициям. Ответы ранних стадий не содержат полей поздних
- Все денежные поля результатов ниже - целые миллионные USD, веса, проценты и б.п. - строки с точным числом либо десятичным округлением до шести знаков. Нулевая база отношения дает None. При противоречии ValueError со STOP, недостатке входов ValueError с UNKNOWN. Соблюдать точный формат book. Описательные отчеты можно расширить, сохранив обязательные поля

## Функции отчета

1. Astra. selection(s) работает уже на плане и не обращается к более поздним данным. Возвращает methods по H, B и M. У каждого значения selected, negative_names, negative_value, equity, turnover и rows. Последнее - словарь по всем активным и старым именам. Для каждого поля rank и score_bp либо None вне списка, target и reason на русском. Также вернуть на верхнем уровне pairs по B-H, H-M, B-M с equity_delta, turnover_delta и composition_pct. Доля перестановки состава равна половине суммы модулей разностей нормированных по акциям стоимостей в процентах. Оборот целей по абсолютным изменениям в сигнальных ценах
2. Sol 1. limits(s) возвращает словарь с ключами signal, sales, buys, close. Доступные значения - словари с nav, equity, largest (список всех ключей с максимумом или пустой), margin10_x10, margin80_x10, breach10 (список нарушивших ключей), breach80 (bool), cash_to_limits. Отсутствующие этапы - None. Оба запаса заданы в десятых долях миллионной USD, как в R184. cash_to_limits - минимальная неотрицательная прибавка к денежной части в миллионных USD, достаточная для обоих ограничений при сохранении акций, округленная вверх до целого цента. Диагностическая величина, деньги в счет не вносить
3. Sol 2. make_book(history, cash_usd, positions, claims_usd) возвращает обычный book TEST-184 для последнего шага переданной истории. На входе history - список из 73 срезов в формате R184. cash_usd и суммы словаря claims_usd - неотрицательные суммы в USD строкой, с целой частью и необязательной дробной от одной до шести цифр через точку. Без знаков, пробелов, экспоненты или плавающей арифметики. positions - словарь положительных целых остатков, требования положительные. Проверить через feed.snapshot. Функция account(s) дает step, cash, nav, equity, claims_total, holdings (словарь количеств), marks (цены имеющихся позиций), next_step (номер нового сигнала только после закрытия, иначе None). Все суммы текущего этапа. До закрытия использовать отметки сигнала и учитывать полученные подтверждения. Ранее не полученные деньги остаются требованиями
4. Sol 3. wallet(s) дает available, reserved, free, old_pending, sale_pending, dividend_pending, credited и rows. Касса available до покупок остается исходной, затем за вычетом списаний, с зачислением только на закрытии. reserved на стадиях plan и sales соответственно предварительный и допущенный резерв, далее ноль. free = available минус reserved. Новые права до закрытия и неподтвержденные еще продажи показывать как None. Поле rows по каждому известному требованию с amount, kind (D или S) и status (PENDING или PAID), включая погашенные в данном шаге
5. Sol 4. cost(s) возвращает после закрытия benchmark_nav, actual_nav, gap, fees, slippage, cash_effect, gate_effect, fill_effect, gap_bp, slippage_bp, residual и rows. Формулы из PLAN.md. В rows по объединению старых и целевых позиций нужны old, target, proposed, sent, filled, held, mark, closing, fees, slippage, cash_effect, gate_effect, fill_effect, gap. Числа signed для изменения, old и held неотрицательны. На неполном шаге вернуть None без открытия закрытия

## Сдача
run.py принимает корень копии и новый внешний каталог результата, создает там summary.json с {"result": result}. Его копию коммитить в output/summary.json своей папки. При проблеме команды остановиться с коротким STOP или UNKNOWN, без вывода содержимого входов и личных путей. Только выданные входы TEST, сеть только для GitHub

PY - абсолютный путь к интерпретатору. REV - выданный SHA. У каждой роли ROLE своя новая копия new и новый каталог out за ее пределами. При повторе опубликованной работы использовать ревизию роли и отсоединенный HEAD. Общая чистая сборка только у штаба

~~~sh
git clone --filter=blob:none --no-checkout --no-tags --single-branch https://github.com/BolgovAlex/vkr-portfolio-research.git "$new"
cd "$new"
p=research/hq_reviews/r185
git show "$REV:$p/$ROLE-paths.txt" >.git/input-paths
git sparse-checkout set --no-cone --stdin <.git/input-paths
git switch -c "research/r185-$ROLE" "$REV"
shasum -a 256 -c "$p/$ROLE.sha256"
r="$p/results/$ROLE"
"$PY" -I -S -B -m unittest discover -s "$r"
"$PY" -I -S -B "$r/run.py" "$PWD" "$out"
~~~
