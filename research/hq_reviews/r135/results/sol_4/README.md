# R135 - Sol 4, контроль вероятности потери связи

Фиксированная постановка 83f1a38d6a2699c9b5ccf9ce848569110f6f32f2. Протокол приложения и первые синтетические проверки опубликованы до расчета. [Метод](method.md)

Чистая функция `r135.results.sol_4.api.predict(s)` возвращает вероятности `vol_only` и `age_vol` при `link_ok`. Порог доступа, признаки, веса и решатель согласованы с R134. Для оценки исходные `logit` и `tenure` меняют знак оценок ленты. Прогнозы двух новых контролей остаются внутри роли, `collect` возвращает пустой словарь в общий вызов

## Повтор

Из корня частичной копии по [контракту](../../CONTRACT.md). PY и R135_DATA заданы в среде. Каталог out должен отсутствовать. CPython 3.13.2, NumPy 2.3.5, SciPy 1.17.0, threadpoolctl 3.6.0

```sh
r=research/hq_reviews/r135/results/sol_4
out=.git/r135-sol4-repro
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1
"$PY" -W error -I -B -m unittest discover -s "$r"
"$PY" -W error -I -B "$r/run.py" "$PWD" "$out" "$R135_DATA"
diff -qr "$r/output" "$out"
```

[Брайер](output/brier.csv), [интервалы](output/brier_intervals.csv), [различение](output/auc.csv), [калибровка](output/calibration.csv), [разложение ошибки](output/brier_decomposition.csv), [раздел ВКР](output/section.md), [сводка](output/summary.json), [журнал и время](experiment.json)

Вес покупки H относится к прежнему состоянию счета в месяце сигнала. Оцениваются вероятности на данных разработки. Независимое окно и фактическое исполнение UNKNOWN. Новые заявки и портфельный прогон STOP

Локальный прогон с проверкой префикса и бутстрэпом занял 3,27 с при максимальном RSS 374 МиБ. Два локальных контроля на 300 сигналах заняли 0,329 с, по 210 обучений каждого. Префиксный повтор выполнил еще по 181 такому же обучению для проверки совпадения [Журнал измерения](experiment.json)
