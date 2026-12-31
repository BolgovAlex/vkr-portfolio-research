# R134 - Sol 4, прогноз потери связи

Один классификационный опыт на сохраненных сигналах США. Общая частота и группы стажа - заранее заданные контроли. На вход прогноза идут только текущий и предыдущие сигналы. Обучение использует исходы переходов, завершившихся строго до текущей даты. [Метод до расчета](method.md)

## Повтор

Точная версия постановки 04689b93fe01160e8ccb3f9e99b1a50361aa6ea3. CPython 3.13.2, NumPy 2.3.5, SciPy 1.17.0, threadpoolctl 3.6.0. Запуск из корня частичной копии по [контракту](../../CONTRACT.md). PY и R134_DATA заданы в среде. Каталог out должен отсутствовать

```sh
r=research/hq_reviews/r134/results/sol_4
out=.git/r134-sol4-repro
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1
"$PY" -W error -I -B -m unittest discover -s "$r"
"$PY" -W error -I -B "$r/run.py" "$PWD" "$out" "$R134_DATA"
diff -qr "$r/output" "$out"
```

- [brier.csv](output/brier.csv) - сопоставимые ошибки на строгом и полном окнах, включая диагностику по следующему допуску
- [calibration.csv](output/calibration.csv) - пятерки интервалов вероятности по модели и периоду
- [outcomes.csv](output/outcomes.csv) - причины потери связи и знаменатели
- [purchases.csv](output/purchases.csv) - доля условных покупок H и B без связи в USD, с учетом и без общего отказа
- [summary.json](output/summary.json), [section.md](output/section.md), [experiment.json](experiment.json) - показатели, вывод и журнал

CSV и JSON содержат агрегаты, без строк по выпускам и исходных USD. Интервал в диагностическом Брайере отражает ограничение точности публикации редкой группы. Рыночное исполнение, выручка и независимая оценка UNKNOWN. Метод не меняет заявки, цены или портфельные цели. Новый расчет портфельных решений STOP
