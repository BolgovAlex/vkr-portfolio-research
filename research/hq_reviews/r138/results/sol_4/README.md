# R138 Sol 4 - целые заявки и касса

Исходный коммит 244ba3a83c19811927866882d5c24900c715de32. Вход роли только `feed.nominal`. Доли фиксируются до появления условной отметки первой следующей сессии. Для каждого среза используется условный счет 100 000 USD

`r138.results.sol_4.api.orders(u, variant)` возвращает `before`, `target`, `delta`, `funded` и `capped`. Количества целые и идут в порядке цен. Отсутствие нужной цены дает `None`. Обязательный выход e остается отдельной денежной величиной. Naive округляет готовую цель, safe применяет одноступенчатый расчет от целых начальных остатков. Баланс и сравнение с двумя потолками вычисляются в точных дробях без допуска

## Запуск

Из корня частичной копии по [контракту](../../CONTRACT.md). PY и R138_DATA заданы в среде. Каталог out должен отсутствовать. CPython 3.13.2, NumPy 2.3.5, SciPy 1.17.0, threadpoolctl 3.6.0

```sh
r=research/hq_reviews/r138/results/sol_4
out=.git/r138-sol4-output
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1
"$PY" -W error -I -B -m unittest discover -s "$r"
"$PY" -W error -I -B "$r/run.py" "$PWD" "$out" "$R138_DATA"
"$PY" -W error -I -B "$r/example.py"
```

[Покрытие](output/coverage.csv), [строгие парные разности](output/strict_differences.csv), [поздние счетчики и знаки](output/late_differences.csv), [пример для приложения](output/example.csv), [сводка](output/summary.json), [раздел ВКР](output/section.md)

Средние парные разности относятся к строгому участку с полным набором нужных цен. Публикация защищает малые отклонения от общих уровней и линейные комбинации результатов, раскрывающие малое дополнение. Суммы в USD относятся к вымышленному счету. Реальные цены исполнения и прошедшие проводки UNKNOWN. Новый торговый расчет STOP
