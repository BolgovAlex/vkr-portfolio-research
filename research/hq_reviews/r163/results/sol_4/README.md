# R163 Sol 4 - асимметрия цен и гарантия оплаты

[Постановка](../../PLAN.md), [контракт](../../CONTRACT.md), [текст ВКР](output/section.md), [сводка](output/summary.json)

Исходный SHA 10d88313a32fb622c713c709fc4af6bffd4d89ce. Опись входов sol_4.sha256. Расчет читает одну панель feed.panel. api.asymmetry возвращает локальные счетчики higher и extra, не продолжая условную траекторию после отказа. Гарантия по календарю проверяется по каждому месяцу на обычном входящем масштабе V. При гарантии SYM одного локального дополнительного отказа достаточно, чтобы гарантия BOX исчезла

## Повтор из корня копии

CPython 3.13.2, NumPy 2.3.5, SciPy 1.17.0, threadpoolctl 3.6.0. PY и R163_DATA задаются в разрешенной среде, out - новый каталог вне репозитория

~~~sh
r=research/hq_reviews/r163/results/sol_4
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1
"$PY" -I -B -m unittest discover -s "$r"
"$PY" -I -B "$r/run.py" "$PWD" "$out" "$R163_DATA"
~~~

В открытой сводке публикуются счетчики и статусы сетки. Разложение поправок к дебету и выручке показано на вымышленной корзине. Недоступный вход дает UNKNOWN, нарушение входа - STOP
