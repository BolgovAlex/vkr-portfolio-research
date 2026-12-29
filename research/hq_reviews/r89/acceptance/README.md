# R89. Выбор акции и точность вероятности

[Раздел для главы](CHAPTER.md)

[Сравнение за три года](output/comparison.csv)

[Оценки по датам](output/dates.csv)

[Значения, достигающие границ на каждой дате](output/imputations.csv)

[Влияние прав и издержек](output/sensitivity.csv)

[Общее ревью](review/RESULT.md)

В comparison и dates поля credit показывают долю правильных ответов с половиной за равенство. Поля score показывают ошибку Брайера. Чем она ниже, тем лучше. delta задает разность ошибок B минус H, vs_half сравнивает с ошибкой 0,25. Границы считаются на полном составе пар. В файле imputations для каждой отдельной границы приведен один допустимый набор значений, он не меняет исходные данные

## Повтор из корня новой копии

Git и CPython 3.13 со стандартной библиотекой. После выгрузки файлов расчет автономен
~~~sh
git clone --filter=blob:none --single-branch --no-checkout --no-tags https://github.com/BolgovAlex/vkr-portfolio-research.git r89-check
cd r89-check
sha=40277683b0072a7898ce26179288fff43c2a8db7
a=research/hq_reviews/r89/acceptance
git show "$sha:$a/sparse-replay.txt" >.git/scope
git sparse-checkout set --no-cone --stdin <.git/scope
git checkout --detach "$sha"
sh "$a/verify.sh" python3.13
git status --porcelain
~~~
