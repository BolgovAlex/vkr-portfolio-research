# Интерфейс R181

[Постановка до расчета](PLAN.md)

[Общее чтение календаря](feed.py)

[Роли](HQ_REVIEW_R181.md)

CPython 3.13 со стандартной библиотекой. В run.py и тестах добавить каталог Path(__file__).resolve().parents[3] в начало sys.path. В api.py использовать from r181 import feed. Не импортировать работы других чатов R181. Данные брать только из feed, без вызова старых программ

## Что передается

- feed.BOOKS = "HBME", feed.GROUPS = ("HBM","HBME"). Три основные политики и чувствительность с четвертым контролем равными долями
- feed.signals() возвращает список из 300 словарей s со строкой day, признаком ready, кодом reason, числами size, eligible, common, good и признаками empty, small, short, training. В s["books"][b] доступны prior, positive и method. positive здесь - число положительных целей. Функции на момент решения получают только s
- feed.cases() возвращает список rows из 300 словарей r. В каждом есть day, end, signal (тот же s), nominal и after. Конец перехода end - дата оценки, первый день входа берется из entry_session. По r["after"][b] доступны phase, substitution, continuous_shares, lots, rights. Словари lots и rights отсутствуют (None) вне 137 дат. Фаза prior относится к начальному капиталу, phase - к результату. Текущая substitution не равна накопленной зависимости
- В lots числовые поля из dates.csv - targets, positive, missing, zero, transferred, censored, transfer_unknown. Здесь positive - число ненулевых покупок. Признаки any_purchase, priced_all, all_whole, transfer_all, price_and_transfer, all_three имеют тип bool. В rights счетчики и метки из calendar.csv имеют тип int, UNKNOWN заменен на None. Дата общей сессии common_session для lots и shared_session для rights на правой границе равна None. У срезов собственный статус, который нельзя переносить на все результаты этой даты
- feed.profile(rows, days) для подмножества сигналов days выдает count, first и last по сигналу, longest в месяцах с ранней ничьей, start по сигналу, finish по закрытию, years - список полных календарных лет. Не удалять из rows промежуточные месяцы до вызова. Передавать пустой список допустимо

## Общая сборка

В api.py подготовить study() без параметров со сводкой своей роли и названные ниже функции. Результаты - обычные словари для JSON, ключи строки, даты ISO, недоступная величина None с пояснением в статусе или описании. Функции не меняют аргументы. Для группы g передается строка из feed.GROUPS. Одна строка s или r за вызов, без записи файлов

- Astra - admission(s) возвращает ready, basket_ok, training_ok как bool и reason из справочника READY, BOTH, J16_ONLY, B_ONLY
- Sol 1 - allocation(s,g) возвращает all_active (у всех есть положительная цель), all_strict (у всех prior равен STRICT), minimum и maximum числа положительных целей, total как число ключей с учетом книги
- Sol 2 - transition(r,g) возвращает strict_in, strict_out, first_dependent и substitution как bool для группы. Первая зависимость означает STRICT у всех на входе и потерю условия на выходе. substitution истинен при подстановке хотя бы в одной книге на этом переходе
- Sol 3 - rights(r,g) возвращает covered, observed, clear, amount_or_term, path_gap, pending как bool. observed означает наличие общей сессии у всех, clear - observed и отсутствие двух указанных пробелов во всех книгах, pending - хотя бы одно ожидающее право на конец месяца. При отсутствии среза covered=False и остальные поля None
- Sol 4 - entry(r,g) возвращает covered, priced, no_zero, whole, transfer и passed как bool. priced - полные цены, no_zero - нет известного нуля, whole - все цели дали целую покупку, transfer - все положительные покупки перенесены, passed - все три условия R133 у всех книг. При отсутствии среза covered=False и остальные поля None

Поля сверх обязательных допустимы только по задаче. Сводка сохраняет границу времени, сведения об отдельной книге и сравнимые даты. Заголовки README.md и все таблицы должны явно разделять число срезов и число сигналов

## Сдача
run.py принимает корень копии и новый внешний каталог результата, создает там summary.json с {"result": result}. Его копию коммитить в output/summary.json своей папки. При проблеме команды остановиться с коротким STOP или UNKNOWN, без вывода содержимого входов и личных путей. Только выданные публичные таблицы, сеть только для GitHub

PY - абсолютный путь к интерпретатору. REV - выданный SHA. У каждой роли ROLE своя новая копия new и новый каталог out за ее пределами. При повторе опубликованной работы использовать ревизию роли и отсоединенный HEAD. Общая чистая сборка только у штаба

~~~sh
git clone --filter=blob:none --no-checkout --no-tags --single-branch https://github.com/BolgovAlex/vkr-portfolio-research.git "$new"
cd "$new"
p=research/hq_reviews/r181
git show "$REV:$p/$ROLE-paths.txt" >.git/input-paths
git sparse-checkout set --no-cone --stdin <.git/input-paths
git switch -c "research/r181-$ROLE" "$REV"
shasum -a 256 -c "$p/$ROLE.sha256"
r="$p/results/$ROLE"
"$PY" -I -S -B -m unittest discover -s "$r"
"$PY" -I -S -B "$r/run.py" "$PWD" "$out"
~~~
