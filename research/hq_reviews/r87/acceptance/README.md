# R87. Закрытия и дивиденд в оценке одной позиции

[Раздел главы с примером NEE](CHAPTER.md)

[Все спорные закрытия, суммы и знак изменения](output/joint.csv)

[Охват сверки CTA](output/coverage.csv)

[Ошибки косвенных оценок](output/estimates.csv)

[План совместного расчета](PLAN.md)

[Входные ревизии](inputs.json)

[Приемка](review/RESULT.md)

## Повтор без первичных носителей

Нужны Git и CPython 3.13 со стандартной библиотекой. Из новой копии скачать только закрепленные пути. Расчет после выгрузки обходится без сети. Носители и программа одноразового извлечения не входят в повтор

~~~sh
git clone --filter=blob:none --single-branch --no-checkout --no-tags https://github.com/BolgovAlex/vkr-portfolio-research.git r87-check
cd r87-check
sha=30d0ac9ed850852d1082d7cd02ebb436f17852c6
a=research/hq_reviews/r87/acceptance
git show "$sha:$a/sparse-replay.txt" >.git/scope
git sparse-checkout set --no-cone --stdin <.git/scope
git checkout --detach "$sha"
sh "$a/verify.sh" python3.13
git status --porcelain
~~~
