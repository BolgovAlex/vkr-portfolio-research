# Комплект ВКР R30

Рукопись, аннотации, слайды и ответы комиссии включают принятые проверки после R29. Для М05 измерено влияние погрешности конечных цен и показано, что дает наблюдение одного независимого года для проверки частоты превышений. Для S09 добавлены точные границы ожидаемого результата парной замены прогноза при общих сценарных законах

Текст и материалы защиты образуют исследовательский комплект для проверки. Строгий допуск S02, S04, широкого счета S09 и итогового сравнения S10, завершение отдельного рыночного года М05 и формальные этапы указаны в журнале приемки

## Повтор после распаковки

Из корня архива на Python 3.12 с pypdf. Опция `--research` повторяет расчеты R29 и три новых проверки без сети

```sh
python3.12 -B checks/r30_build/package.py verify --research
```

Для отдельного повтора разбора исходных сводок SPY передайте ZIP VKR_S08_ANNUAL_CTA_2026-12-02.zip через `--cta-archive`. Хеш этого входа сохранен в квитанции SPY

## Пересборка

Для печати используйте исходную рукопись из `checks/r30_build/original/research/submission/M09_MANUSCRIPT.md` и скрипт `checks/post_r30/research/submission/r25/render.cjs`. Укажите `VKR_EDITION=R30`, `VKR_RELEASE_DATE='3 декабря 2026 года'`, `VKR_SOURCE_REVISION` из манифеста и `VKR_LINK_TARGETS=checks/r30_build/link_targets.json`. Для печати из распаковки расположите рисунок `kelly_information.png` из `checks/annual_joint_caps/information_series` по исходному относительному пути рукописи

Из корня распаковки с принятым PDF и сохраненным архивом R29

```sh
snapshot=$(mktemp -d)
cp -R checks/post_r30/. "$snapshot/"
cp -R checks/r30_build/original/. "$snapshot/"
python3.12 -B checks/r30_build/package.py build \
  --base-zip /path/to/VKR_REVIEW_2026-12-02_R29.zip \
  --repo-root "$snapshot" --pdf VKR.pdf \
  --output /path/to/VKR_REVIEW_2026-12-03_R30.zip
```
