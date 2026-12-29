# R90. Выбор бумаг и результат на счете

[Раздел для главы](CHAPTER.md)

[Рисунок по двум выборкам](output/selection.svg)

[Средние по годам и способам отбора](output/summary.csv)

[Сверка счетов в USD](output/accounts.csv)

[Сверка трех пар](output/pairs.csv)

[Доступность оценки по отдельным исполнениям в случаях с неизвестным начислением](output/coverage.csv)

[Ревизии пяти работ](inputs.json)

[Приемка](review/RESULT.md)

ALL означает все полные интервалы R78. PAIR ограничивает их известным совокупным вкладом акций для конкретной пары. THREE требует установленного вклада у всех трех счетов, FULL_16 - результата всех 16 выпусков. Среднее показывается только при наличии всех его составляющих в указанной группе. В таблице пар сравнения даны в б.п. Простой прирост каждого счета делится на стоимость после входной партии. Комиссии следующего пакета вычитаются. Столбец unassigned_usd в сверке счета показывает изменение NAV с добавленной обратно комиссией за вычетом движения цен и установленной части прав. Его значение не подтверждает выплату

## Чистый повтор

Из корня новой рабочей копии. Нужны Git и CPython 3.13 со стандартной библиотекой. После получения перечисленных файлов сеть не требуется

~~~sh
git clone --filter=blob:none --single-branch --no-checkout --no-tags https://github.com/BolgovAlex/vkr-portfolio-research.git r90-check
cd r90-check
sha=0c8bf1a1aa2a31e5395b496bcf7af6fb5f49399a
a=research/hq_reviews/r90/acceptance
git show "$sha:$a/sparse-replay.txt" >.git/scope
git sparse-checkout set --no-cone --stdin <.git/scope
git checkout --detach "$sha"
sh "$a/verify.sh" python3.13
git status --porcelain
~~~
