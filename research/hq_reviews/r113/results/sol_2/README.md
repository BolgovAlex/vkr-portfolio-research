# R113 Sol 2. Приложение для индивидуального счета TEST

Исходный коммит 3459660cb51494863ab2e47e34324144c61f16c9. SHA-256 файла описи sol_2.sha256 - 4fe42cc90b942be3c1040327752b8b6fbd27ddb7a6836ebabdd17c9e41ee6150. Стандартная библиотека CPython 3.13, проверено на 3.13.2

decide(t, model, state, *, execute=False) принимает шаг 72..599, модель H, B или M и полный счет с полями step, cash, old, marks и claims. step входа равен t-1. Остатки положительные, отметки по ним в центах, касса и требования в миллионных USD. Суммы требований положительные, ключ NNN/D/T000 или NNN/S/T000 за предыдущий шаг. Начальная касса при ручном вводе в USD с точкой и максимум шестью знаками после нее. Торговые количества целые, продажи записаны со знаком минус

В плане initial хранит подписанное количество и лимит в центах, target относится к выделенным ключам, у прочих цель 0. allowed содержит условные покупки, sell содержит продажи. required пуст при допустимости без подтверждения, null при отсутствии гарантии. reserve - резерв покупок после защиты. explanation показывает оценки ранга в точных б.п., сигнальные отметки и фазу сокращения. План использует только префикс генератора до шага t. При execute=True после фиксации плана добавляются next_state, ledger и orders. Ошибка структуры дает ValueError, в CLI технический STOP или UNKNOWN с кодом 2. Защитный STOP остается полноценным планом, продажи сохраняются

## Команды из корня

~~~sh
r=research/hq_reviews/r113/results/sol_2
python3.13 -I -B "$r/app.py" --step 72 --model H --cash-usd 100000
work=$(mktemp -d)
python3.13 -I -B "$r/app.py" --step 72 --model H --cash-usd 100000 --execute --json > "$work/after.json"
python3.13 -I -B "$r/app.py" --step 73 --model H --state "$work/after.json" --execute
python3.13 -I -B "$r/app.py" --step 72 --model H --cash-usd 25000 --position T002=4
python3.13 -I -B "$r/app.py" --step 302 --model H --state "$r/output/alternative_state.json" --execute
~~~

--state принимает сам полный счет или ранее сохраненный машинный ответ с next_state. Для шага 302 задано 25 000 USD, 4 акции T002 вне действующего списка и требование 301/D/T002 на 12,50 USD. Его зачисление и новая выручка разделены на разных сроках

~~~sh
out=$(mktemp -d)/result
shasum -a 256 -c research/hq_reviews/r113/sol_2.sha256
python3.13 -I -B -m unittest discover -s "$r"
python3.13 -I -B "$r/run.py" "$PWD" "$out"
diff -qr "$r/output" "$out"
~~~

В режиме плана приложению доступны только код и префикс TEST. В run.py после расчета используются две опубликованные строки учета H и соответствующие строки заявок для сверки. Рыночный допуск STOP, рыночный результат UNKNOWN

[Раздел ВКР](output/section.md) | [Сводка](output/summary.json) | [Контракт штаба](../../CONTRACT.md)
