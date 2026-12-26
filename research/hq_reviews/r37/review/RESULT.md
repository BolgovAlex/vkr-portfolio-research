# Приемка R36, США

[Исходный вопрос и пять заданий](../../r36/HQ_REVIEW_R36.md)

[План совместной проверки](../PLAN.md)

[Версии и деревья ролей](../inputs.json)

[Выводы и ограничения](../README.md)

От исходной ревизии 73c5a223 пять веток собраны в 668a5f1b. [Terra A](../../r36/results/terra_a/REVIEW.md) исправила проверку символических ссылок до чтения файлов и прошла повторное независимое ревью на a9ae8a00. Затем изменились только история, заключение и метаданные опыта. [Terra B](../../r36/results/terra_b/REVIEW.md) прошла ревью на 69c6f1df, затем добавлено только заключение

- На [de0a4244](https://github.com/BolgovAlex/vkr-portfolio-research/commit/de0a4244bb50bffc9d8b9b64371fb3ead8a5f240) из чистой копии GitHub без подгрузки Git-объектов совпали 27 файлов пяти ролей
- В той же копии на [c0a26d4a](https://github.com/BolgovAlex/vkr-portfolio-research/commit/c0a26d4a5a42831b02d00d458c197207388aa665) проверены 860 хешей, четыре файла совместной проверки и отдельно локальная численная среда. Код и выходы пяти ролей не изменялись
- На [d099f902](https://github.com/BolgovAlex/vkr-portfolio-research/commit/d099f902a10e8280360ddc41c51e913bf5bafbe5) проверен добавленный пятый файл. В нем три январских входа R37 без готовых таблиц целей

[Журнал чистой сборки](replay.log)

Для повтора из корня клона с нужными [путями](../sparse.txt) использовать CPython 3.13.2 и PyArrow 21.0.0

~~~sh
sh research/hq_reviews/r37/verify.sh python3.13
~~~

Отдельно сверен [снимок численной среды](../../r35/review/runtime.json) R25 на macOS 26.5.1 arm64, CPython 3.13.2, NumPy 2.3.5 и SciPy 1.17.0. Совпадение относится к данному компьютеру. Проверка не выполняет поиск и не дает допуска

~~~sh
p=research/hq_reviews/r35
env OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1 BLIS_NUM_THREADS=1 python3.13 -I -B "$p/runtime.py" | cmp - "$p/review/runtime.json"
~~~
