# Разбор закрытого шага TEST

[Вывод и график](CHAPTER.md)

[Пример вывода с бланком и без него](output/example.txt)

Команды для CPython 3.13 со стандартной библиотекой из корня проекта

~~~sh
python3 -ISB tools/vkr.py audit --example B/guard_half
python3 -ISB tools/vkr.py audit --example B/guard_half --without-ticket
python3 -ISB tools/vkr.py audit --example M/guard --json
~~~

В каталоге завершенного шага достаточно одной команды. Сохраненный ответ не удостоверяет отправленное количество. Разбор читает документы счета без записи, проверяет их связь и показывает возможное разделение двух эффектов. Для демонстрации с нуля сначала выполните первую строку с новым именем каталога

~~~sh
python3 -ISB tools/vkr.py demo my-demo --model B
python3 -ISB tools/vkr.py audit my-demo/first
~~~

[Установка программы для demo](../../r200/acceptance/README.md)

Для добавления audit к разреженной копии на той же ревизии используйте список [runtime.txt](runtime.txt). Отдельно для общей проверки нужен [sparse-replay.txt](sparse-replay.txt)

~~~sh
sh research/hq_reviews/r204/acceptance/verify.sh python3
~~~

[Все 18 вариантов](output/cases.csv)

[Основное сравнение](output/summary.csv)

В CSV и JSON суммы выражены в миллионных долях USD. Ставки total_bp и loss_bp - в б.п. от начальной стоимости счета, в виде точных дробей. Защитная очередь известна в примерах из условий опыта, в каталоге счета выводятся совместный эффект и интервалы без предположения о выбранном режиме. Отсутствие нужной оценки дает UNKNOWN для зависимого вклада. Для повтора контрольных сумм прежних версий программы используйте соответствующую ревизию

[Состав сборки](inputs.json)

[Паспорт проверки](experiment.json)
