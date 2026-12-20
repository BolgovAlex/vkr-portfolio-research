# Повтор кандидата из GitHub

Кандидат `c92eb652b618fc5aac5dedb553b3a9d06b0aca2e` получен новым `git clone` из `https://github.com/BolgovAlex/vkr-portfolio-research.git`, ветка `research/terra-b-r20`. Материализованы общие правила R20, три разрешенных входа, эталон для отдельного сравнения и каталог Terra B, личные файлы и другие выборки не использовались

`git rev-parse HEAD` вернул указанный SHA, Python 3.9.6, после проверки `git status --short` пустой

```text
python3 -I -S -B "$Z/role.py" prepare terra_b "$R20_WORK/input"
INPUT terra_b 3

python3 -I -B "$Z/results/terra_b/run.py" "$R20_WORK/input" "$R20_WORK/output"
PASS: entitlements=8, payments=5, pending_rights=3, account_credit=UNKNOWN

python3 -I -S -B "$Z/role.py" check terra_b "$R20_WORK/output"
PASS expected_events.csv 13

cmp "$R20_WORK/output/expected_events.csv" "$Z/results/terra_b/archive/expected_events.csv"
PASS: побайтовое совпадение с сохраненным выходом модуля

python3 -I -B "$Z/results/terra_b/test_run.py"
PASS: 31 синтетический случай, включая положительные пробы и ожидаемые отказы
```

[Команды создания чистой копии и повтора](README.md#повтор). Окончательный опубликованный SHA и проверка его чистой копии передаются в карточке сдачи
