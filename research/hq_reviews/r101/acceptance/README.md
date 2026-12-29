# R101. Проверка календаря и переноса состояния

[Результат](CHAPTER.md)

[Пять ревизий](inputs.json)

[Общая проверка](joint.py)

Проверяется сверка с опубликованными производными входами, включая 264 даты справочника без резерва. Имена в months.csv обозначают месяцы решения, return_month - следующий календарный месяц. Пустое поле при отсутствии слоя означает отсутствие оценки. У признаков готовности единица означает достижение условия, ноль - подтвержденную нехватку, пустое поле - неизвестный статус. joint12-60 - количество бумаг с доступной общей историей, а в windows.csv те же названия показывают число дат с минимум 16 такими бумагами. market_pool и full_pool накладывают дополнительную маску текущих признаков на joint60. Показатели overlap_after_signal и overlap_after_event_check сверяют отбор с последующим наличием пути, второй исключает также конфликты событий. Они не используются при принятии решения. spans.csv относится к 300 месяцам, полные годы считаются по return_month

## Чистый повтор

Использованы CPython 3.13.2 и PyArrow 21.0.0. Из пустой папки получить только перечисленные файлы. Сам повтор проходит без сети. Ссылки на презентацию и документы открываются в полной версии проекта

~~~sh
git clone --filter=blob:none --single-branch --no-checkout --no-tags https://github.com/BolgovAlex/vkr-portfolio-research.git r101
cd r101
p=research/hq_reviews/r101/acceptance
sha=$(git log --diff-filter=A -1 --format=%H -- "$p/README.md")
git show "$sha:$p/sparse-replay.txt" >.git/r101-paths
git sparse-checkout set --no-cone --stdin <.git/r101-paths
git checkout --detach "$sha"
sh "$p/verify.sh" python3.13
git status --porcelain
~~~
