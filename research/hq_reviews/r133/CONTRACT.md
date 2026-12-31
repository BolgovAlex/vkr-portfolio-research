# Интерфейсы и передача R133

[Задания](HQ_REVIEW_R133.md)

[Метод](PLAN.md)

[Допуск и бюджет](PLAN.md#допуск-и-публикация)

Твоя область только research/hq_reviews/r133/results/ROLE и ветка research/r133-ROLE. Внутри api.py, run.py, test_*.py, краткий README.md с командой и ограничениями и output/ с воспроизводимыми summary.json, таблицами и section.md с численным выводом для ВКР. Журнал попыток вне output, включая ошибки и STOP, версии и фиксированный метод по [шаблону](../../contracts/experiment_template.json). Никаких изменений общего кода. Запуск из корня с тремя аргументами repo, новый каталог выхода, Path(R133_DATA). Путь к пакетам добавить в начале run.py и тестов

~~~python
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r133 import feed
~~~

## Входы и пределы чтения

Используется один и тот же каталог для R133_DATA и R132_DATA, без новой копии. Главный пакет targets.gz закреплен в ../r132/local.sha256. Предыдущие годы и окна читаются как в [R132](../r132/CONTRACT.md#данные-и-функции). Сырые файлы не открывать. Результаты для сопоставления - [R131](../r131/acceptance/output) и [R132](../r132/acceptance/output). При проверке по манифесту учитывать точную версию общих файлов. Доступ только к потокам своей роли

- Astra, Sol 1 и Sol 2 используют feed.records(root,first=feed.FIRST,through=feed.LAST) с включительными границами дат. Получают тройку job, orders, nodes. На сигнале day только текущие входы. Прежние состояния в долях из сохраненного счета. Никакой подмены маленькой положительной доли нулем
- Только Sol 1 и Sol 2 для состояния на сигнале разрешен переход от прежних закрытий через r131.results.sol_2.api.align, advance и последовательный feed.outcomes(root,through=дата_окончания), feed.actual(job,outcome). Не читать следующее закрытие до фиксации текущего сигнала. В первом состоянии капитал 100000 и пустой словарь позиций. При расчете суммы сделки доля x измеряется от входящего капитала. В проверке допуска R131 ошибка 1e-10 по долям и 1e-9 относительно капитала
- Только Sol 3 и Sol 4 для последующей оценки используют feed.cuts(root,first=feed.LATE,through=feed.LAST), границы по дате сигнала. Каждая строка дает job, orders, signal, frame, following, sizes. sizes[book] - точный результат R132 size_at при bp=0. В нем quantities по всем меткам, unpriced, whole, rounding, cash, buy_fee, reserve. following ограничен записями общей сессии, в конце None. Разрешены календарь feed.sessions(feed.END), r131.results.sol_3.api.evaluate и claims, r129.results.sol_3.api.SessionCalendar, r131.results.sol_4.api.target_weights, r130.results.sol_2.api.prepare_prices и для переноса r130.results.sol_2.study.calendar, holding_input и r131.results.sol_4.hold.assess_holding по [примеру сборки](../r131/acceptance/joint.py). Цены нужны только после решения

## Общая команда

Штаб импортирует r133.results.ROLE.api. При импорте не читать данные, не считать и не предполагать присутствия других ролей R133. Общие пути не менять. Сохранить точные имена и порядок аргументов. Тестировать вызовы до записи сводок. Весь ответ прикладных функций, кроме промежуточного walk, должен сериализоваться стандартным json.dumps с allow_nan=False. Число неизвестно - None с причиной, точную дробь для отображения можно передавать строкой. Открытая часть public содержит только обезличенные счетчики, статусы и причины без ключей выпусков. Раздел private для показа на компьютере, не включать в Git, журналы и карточку сдачи

- **astra.describe(job, order, nodes, book)** возвращает dict с public и private. Ключи public - ready (bool), size, good, common, eligible (len(keys)), positive (число x > 0), method и reason. В private дать читаемое по каждой выбранной метке объяснение входов, прогнозов и цели. Поддержать H, B, M и E. При ready=False не обращаться к матрицам. Для матриц только feed.historical и feed.scenarios. Без последующих ответов
- **sol_1.plan(job, order, positions)** принимает дрейфовавшие доли прошлого закрытия в словаре по прежним меткам, текущие связи только из job. Возвращает dict с public и private. Ключи public - buys, sells (число положительных покупок и продаж, включая выходы), exits (число полных выходов без связи), status. В private дать прежние доли и инструкции в долях и USD с отдельными выходами и расходами. **sol_1.demo()** возвращает полностью открытый JSON на искусственных данных без этой обертки. Никакого ввода-вывода
- **sol_2.walk(root, through, after)** - генератор с первого сигнала по through включительно. Для каждой даты выдать (job, orders, nodes, before, closed). В before ключи feed.BOOKS со словарями nav (float), positions (dict прежних долей), prior (STRICT или FLAT). closed имеет те же книги с результатом advance и добавленным полем status (STRICT или FLAT). В последней строке при after=False closed=None и ее последующий ответ не открывать, включая подготовительное чтение. Остальные переходы сделать до выдачи строки, использовать новые словари, исключить мутации ранее выданных строк. Вывод для строгого счета обрывается при первом пропуске, дальнейший ход помечается FLAT. **sol_2.history(root)** возвращает открытый JSON сводки с первым пропуском, результатами двух горизонтов и сводкой по календарным годам. Для покрытия всех 300 сигналов использовать walk(root,feed.LAST,True)
- **sol_3.claims(job, signal, size, frame, following)** на одну книгу, size = sizes[book]. Возвращает dict с public и private. В public счетчики positive, missing, elapsed, pending, unknown, shared, unresolved из R131. На правой границе shared=None. В private нужен раздельный календарь требований с условными суммами и статусом, фактическое зачисление неизвестно
- **sol_4.purchase(job, order, signal, size, frame, following)** на одну книгу. Возвращает dict с public и private. В public счетчики targets, positive, missing, zero, transferred, censored, transfer_unknown, как в R131. В private - назначение и целое количество на каждую положительную цель, причины пропусков, первая сессия, комиссия и денежное разложение, результат переноса старой единицы. Входящая сумма берется из order["nav"], к месячному счету в долях результат не прибавлять

## Сверка на выходе

Astra, Sol 1 и Sol 2 сохраняют output/signals.csv с полями day,book,ready,eligible,positive,prior. В каждой из 300 дат порядок H,B,M,E. ready - 0 или 1, eligible - len(job["keys"]), positive - число строго положительных компонентов x, prior - входящее состояние STRICT или FLAT. Sol 3 и Sol 4 сохраняют output/positions.csv с полями day,book,positive,missing. Те же книги в пределах каждой из 137 дат, positive считает положительные целые количества, missing - неизвестные количества. UTF-8, запятая, заголовок, LF. Сохранять отдельные факты STOP с датой и причиной. В штабной сборке проверяются расчеты, совпадение календарей и вызов функций из двух команд


## Публикация и повтор

В GitHub только код, тесты, сводные показатели и ограничения. Исключить частные файлы и пути, ключи отдельных бумаг, веса, заявки, цены, исходы, квантильные узлы и матрицы по отдельным бумагам, в том числе восстанавливаемые разностями и малыми группами. Для отдельных дат оставлять счетчики и статусы. Денежные эффекты и метрики публиковать по широким группам. Вне Git сохранение только в своей частной рабочей области. Фиксировать команды, версии, ошибки и итоговый SHA. Сигнальные параметры и календарный порядок не менять по полученным доходностям

Выбрать новый каталог new, отдельный несуществующий каталог out, REV - точный коммит постановки, ROLE - код роли, PY и R133_DATA из сообщения штаба. Нужен отдельный каталог для повтора

~~~sh
git clone --filter=blob:none --no-checkout --single-branch --branch main --no-tags https://github.com/BolgovAlex/vkr-portfolio-research.git "$new"
cd "$new"
p=research/hq_reviews/r133
git show "$REV:$p/$ROLE-paths.txt" >.git/input-paths
git sparse-checkout set --no-cone --stdin <.git/input-paths
git switch -c "research/r133-$ROLE" "$REV"
shasum -a 256 -c "$p/$ROLE.sha256"
r="$p/results/$ROLE"
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1
"$PY" -I -B -m unittest discover -s "$r"
"$PY" -I -B "$r/run.py" "$PWD" "$out" "$R133_DATA"
diff -qr "$r/output" "$out"
~~~

Второй аргумент run.py - новый каталог, создать самостоятельно. Собственную ветку с итогом опубликовать через git push, включая частичный результат и блокер
