# R85. Какие данные могут понадобиться счету

[Раздел главы](CHAPTER.md)

[Независимое ревью](review/RESULT.md)

[План до сопоставления](PLAN.md)

[Пять деревьев и версии входов](inputs.json)

На 20 совпадающих ключах [сведены](output/overlap.csv) операционные зависимости и достаточный признак невыгодности доли. Проверка [прогноза](forecast.py) использует точные дроби. [Сборка](joint.py) различает дату сигнала, первое исполнение и последующие закрытия. Все сведения относятся к данным разработки США

## Повтор

Проверенная версия расчета 151b492540545f4d744e797954f786d92ddddf10. Использовать новый каталог, Git и CPython 3.13 со стандартной библиотекой. Перед повтором выгрузить ровно указанную опись

~~~sh
git clone --filter=blob:none --single-branch --no-checkout --no-tags https://github.com/BolgovAlex/vkr-portfolio-research.git r85-check
cd r85-check
sha=151b492540545f4d744e797954f786d92ddddf10
a=research/hq_reviews/r85/acceptance
git show "$sha:$a/sparse-replay.txt" >.git/scope
git sparse-checkout set --no-cone --stdin <.git/scope
git checkout --detach "$sha"
sh "$a/verify.sh" python3.13
git status --porcelain
~~~

Последняя строка расчета должна быть R85 18941 286 115 424 40 20 40. Статус Git пуст. Первичные носители и торговая программа не требуются
