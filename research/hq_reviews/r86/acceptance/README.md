# R86. Сравнение способов оценить пропущенное закрытие

[Раздел главы и рисунок](CHAPTER.md)

[Двадцать проблемных цен и связанные права](output/priority.csv)

[Выборки, ошибки и знаменатели](output/common.csv)

[Проверяемая постановка](PLAN.md)

[Ревизии пяти работ](inputs.json)

[Приемка](review/RESULT.md)

## Повтор без первичных носителей

Нужны Git и CPython 3.13 со стандартной библиотекой. Из новой копии скачать только закрепленные пути. Расчет после выгрузки обходится без сети. Носители и программа одноразового извлечения не входят в повтор

~~~sh
git clone --filter=blob:none --single-branch --no-checkout --no-tags https://github.com/BolgovAlex/vkr-portfolio-research.git r86-check
cd r86-check
sha=9c7eb4a2ce81a05ed68b7b01298e26fb33b06e49
a=research/hq_reviews/r86/acceptance
git show "$sha:$a/sparse-replay.txt" >.git/scope
git sparse-checkout set --no-cone --stdin <.git/scope
git checkout --detach "$sha"
sh "$a/verify.sh" python3.13
git status --porcelain
~~~

Проверяется вся сетка из 18 941 ключа, из них 18 085 дневных. Итоговый фокус состоит из 16 неизвестных и 4 условно восстановленных закрытий. Статус Git пуст
