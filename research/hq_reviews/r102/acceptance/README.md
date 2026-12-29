# R102. Сборка входов и учебного счета

[Результат](CHAPTER.md)

[Пять ревизий](inputs.json)

[Общая проверка](joint.py)

Проверяются опубликованные маски на 300 сигналах, полные ключи, сетка примеров для обучения и отдельный учет вымышленных бумаг. В months.csv поля after доступны только для последующей диагностики. Ноль в h60 при неполной истории означает отсутствие подтвержденных кандидатов в этой проекции. Причины UNKNOWN и STOP раскрываются в таблицах каждой роли. Для сырья смотри [границы повтора](../README.md)

## Чистый повтор

Использованы CPython 3.13.2 и стандартная библиотека. Из пустой папки получить только перечисленные файлы. Сам повтор проходит без сети. Ссылки на презентацию и документы открываются в полной версии проекта

~~~sh
git clone --filter=blob:none --single-branch --no-checkout --no-tags https://github.com/BolgovAlex/vkr-portfolio-research.git r102
cd r102
p=research/hq_reviews/r102/acceptance
sha=$(git log -1 --format=%H -- "$p/checks.sha256")
git show "$sha:$p/sparse-replay.txt" >.git/r102-paths
git sparse-checkout set --no-cone --stdin <.git/r102-paths
git checkout --detach "$sha"
sh "$p/verify.sh" python3.13
git status --porcelain
~~~
