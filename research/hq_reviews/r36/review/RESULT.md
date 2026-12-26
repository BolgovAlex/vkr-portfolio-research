# Приемка R35, США

[Исходный вопрос и пять заданий](../../r35/HQ_REVIEW_R35.md)

[План совместной проверки](../PLAN.md)

[Зафиксированные версии](../inputs.json)

[Выводы и границы расчета](../README.md)

Исходная ревизия 53c98518. Пять веток собраны в a17657d0. На [8b45f2f9](https://github.com/BolgovAlex/vkr-portfolio-research/commit/8b45f2f973f599a1a02de3526f0db12e1d3b0fb5) из чистой копии GitHub без подгрузки Git-объектов совпал 21 файл. В той же копии на [67eeaa6f](https://github.com/BolgovAlex/vkr-portfolio-research/commit/67eeaa6fc7b77a42bda65afad2b3d51f65b19993) проверены 790 хешей и шесть файлов совместной проверки. Код и выходы пяти ролей между этими ревизиями совпадают

- [Внутреннее ревью Terra A](../../r35/results/terra_a/REVIEW.md) прошло на 8e98f267. После него уточнены журнал, описание и метаданные опыта. Нарушение порядка просмотра в R34 сохранено
- [Внутреннее ревью Terra B](../../r35/results/terra_b/REVIEW.md) прошло после исправления загрузки проверенных байтов на d541c024. Затем изменено только заключение
- В совместном отказе по пропуску извещения причина notice_missing приходит от Terra B, в изолированном тесте Sol 2 она называлась missing_notice. В обоих случаях UNKNOWN без движения денег
- Принятые архивные примеры не заменяют подтверждения для 28.02. На этой дате доказательства не выданы. Прежняя причина остановки FE сохранена

[Журнал чистой сборки](replay.log)

Для повтора из корня клона с нужными [путями](../sparse.txt) использовать CPython 3.13.2 и PyArrow 21.0.0

~~~sh
sh research/hq_reviews/r36/verify.sh python3.13
~~~

Отдельно сверен [снимок численной среды](../../r35/review/runtime.json) R25 на macOS arm64, CPython 3.13.2, NumPy 2.3.5 и SciPy 1.17.0. Эта проверка не выполняет поиск

~~~sh
p=research/hq_reviews/r35
env OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1 BLIS_NUM_THREADS=1 python3.13 -I -B "$p/runtime.py" | cmp - "$p/review/runtime.json"
~~~
