# R88. Как влияет номинал дивиденда на оценку и доступность денег

[Раздел для главы](CHAPTER.md)

[Сравнение четырех оценок](output/correction.csv)

[Права, сроки и относительные пороги продажи](output/cases.csv)

[Число превышений долевого ограничения](output/limits.csv)

[План](PLAN.md)

[Ревизии пяти работ](inputs.json)

[Приемка](review/RESULT.md)

## Повтор без первичных носителей

Нужны Git и CPython 3.13 со стандартной библиотекой. Из новой копии скачать только закрепленные пути. Расчет после выгрузки обходится без сети. Носители и программа одноразового извлечения не входят в повтор

~~~sh
git clone --filter=blob:none --single-branch --no-checkout --no-tags https://github.com/BolgovAlex/vkr-portfolio-research.git r88-check
cd r88-check
sha=b199f4c169ae7e76b257a339da621e332d55b1f6
a=research/hq_reviews/r88/acceptance
git show "$sha:$a/sparse-replay.txt" >.git/scope
git sparse-checkout set --no-cone --stdin <.git/scope
git checkout --detach "$sha"
sh "$a/verify.sh" python3.13
git status --porcelain
~~~
