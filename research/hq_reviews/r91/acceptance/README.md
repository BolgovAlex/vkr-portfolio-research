# R91. Три года в одном сравнении

[Открыть файл сравнения](output/portfolio.html)

Сохраните HTML и откройте его в браузере. При просмотре на GitHub скачайте исходный файл. Сеть нужна только при переходе к таблицам на GitHub. Никаких запросов к серверу при смене года, интервала, стратегии и пары. Кнопка CSV сохраняет дневной капитал трех счетов за выбранный период

[Глава ВКР и ограничения](CHAPTER.md)

[Девять годовых сравнений](output/annual.csv)

[План совместной проверки](PLAN.md)

[Заключение и результаты повтора](review/RESULT.md)

Сборка читает пять разделов по 135 строк, сопоставляет с таблицами всех трех стартов и пересчитывает годовые разности. В 2019 и 2021 годах у каждой стратегии по 253 оценки с начальной, в 2020 году 254. Стартовый капитал 100 000 USD для каждого нового счета

## Чистый повтор

Из корня новой рабочей копии. Нужны Git и CPython 3.13 со стандартной библиотекой. После получения перечисленных файлов сеть не требуется

~~~sh
git clone --filter=blob:none --single-branch --no-checkout --no-tags https://github.com/BolgovAlex/vkr-portfolio-research.git r91-check
cd r91-check
sha=a290da3506c8cd64a4f714ff8508dc7b70045d23
a=research/hq_reviews/r91/acceptance
git show "$sha:$a/sparse-replay.txt" >.git/scope
git sparse-checkout set --no-cone --stdin <.git/scope
git checkout --detach "$sha"
sh "$a/verify.sh" python3.13
git status --porcelain
~~~

Отдельная проверка отрисовки требует Playwright для Python и Chromium либо Chrome. В проверенной среде Playwright 1.66.1, путь к исполняемому файлу браузера передан первым аргументом. Без него используется установленный браузер Playwright

~~~sh
python3.13 -I -B "$a/check_browser.py" "$CHROME"
~~~
