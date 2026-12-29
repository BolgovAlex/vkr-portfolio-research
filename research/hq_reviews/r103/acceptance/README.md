# R103. Программа учебного счета

[Результат и границы](CHAPTER.md)

[Ревизии пяти модулей](inputs.json)

[Учебные правила](../CONTRACT.md)

## Пример по сумме и позициям

Нужны CPython 3.13 и файлы выпуска. Команды из корня репозитория. Первая показывает март 1997 года на счете H, вторая - первое решение B с 1 000 USD и переданными акциями, третья - последнее решение M

~~~sh
a=research/hq_reviews/r103/acceptance
python3.13 -I -B "$a/demo.py" --model H --month 1997-03
python3.13 -I -B "$a/demo.py" --model B --month 1997-01 --cash-usd 1000 --positions 2 3
python3.13 -I -B "$a/demo.py" --model M --month 2021-12
~~~

Параметр --cash-usd задает свободную сумму на начало января 1997 в целых USD, --positions добавляет две начальные позиции. По умолчанию в кассе 100 000 USD, акций нет. Выбор месяца воспроизводит все переходы от начала до заданной даты. В примере B на старте оценка с позициями 1 080 USD, продаются две TEST_A и покупаются две TEST_B, на счете остаются пять TEST_B. Заявки остаются внутри программы. Реальных бумаг и подключения к брокеру нет

В файлах demo.csv и ledger.csv все денежные столбцы записаны в миллионных USD. Суммы в рублях и показатели рыночного риска не рассчитываются. gross и turnover - абсолютная сумма исполнений без комиссии. slippage - суммарное отклонение от отметки с учетом стороны, положительное значение уменьшает стоимость портфеля. Поданные и исполненные количества в ledger.csv указаны со знаком

## Чистый повтор

Одна чистая копия для всех пяти ролей и общей программы, без обращения к сети после checkout. В отдельной папке

~~~sh
git clone --filter=blob:none --single-branch --no-checkout --no-tags https://github.com/BolgovAlex/vkr-portfolio-research.git r103
cd r103
p=research/hq_reviews/r103/acceptance
sha=$(git log -1 --format=%H -- "$p/checks.sha256")
git show "$sha:$p/sparse-replay.txt" >.git/r103-paths
git sparse-checkout set --no-cone --stdin <.git/r103-paths
git checkout --detach "$sha"
sh "$p/verify.sh" python3.13
git status --porcelain
~~~
