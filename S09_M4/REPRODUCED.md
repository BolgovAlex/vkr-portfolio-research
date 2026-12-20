# Чистая проверка R17 / S09-M4

Проверенная [ревизия с расчетами и обоими ревью](https://github.com/BolgovAlex/vkr-portfolio-research/commit/49c208c1a01ca206840a29d288fe40b5d9d81404) содержит 50 добавленных файлов. Все находятся в S09_M4. [Сравнение с родителем R17](https://github.com/BolgovAlex/vkr-portfolio-research/compare/a7544aed6d6a698286250bd105d0628d1f9bab8d...49c208c1a01ca206840a29d288fe40b5d9d81404). Эта квитанция добавляется после успешной проверки.

В новом пустом каталоге выполнено получение ветки research/s09-m4-kelly-all напрямую с GitHub с проверкой SHA. Локальные клоны, личные пути, архивы, внешние снимки и ранее собранные матрицы при повторе не требуются. Выборочная выгрузка содержит 58 зафиксированных входных файлов и 50 файлов S09_M4. Обе версии Python использовали изолированный запуск без внешних пакетов. В [общей команде](check.py) последовательно вызваны авторский расчет, независимая проверка полной системы и контроль заявок, после чего сопоставлены все строки двух расчетов количеств. Статус Git пуст до и после проверки. Отдельно сопоставлены байты всех 50 файлов с публиковавшейся копией.

## Повтор из пустой папки

Для повторения по тому же SHA используется следующая последовательность. Список путей считывается из опубликованной описи.

```bash
git init -q
git config core.autocrlf false
git config core.longpaths true
git remote add origin https://github.com/BolgovAlex/vkr-portfolio-research.git
git fetch --depth=1 --no-tags --filter=blob:none origin 49c208c1a01ca206840a29d288fe40b5d9d81404
git config core.sparseCheckout true
git config core.sparseCheckoutCone false
python -I -S -B -c "import json,pathlib,subprocess; m=json.loads(subprocess.check_output(['git','show','FETCH_HEAD:S09_M4/inputs.json'])); pathlib.Path('.git/info/sparse-checkout').write_bytes(('/S09_M4/\n'+''.join('/'+p+'\n' for p in m['files'])).encode())"
git checkout -q --detach FETCH_HEAD
git rev-parse HEAD
git status --porcelain
python -I -S -B S09_M4/check.py
git status --porcelain
```

Первая сборка в авторской копии после фиксации протокола и исходного кода состояла из proofs.py --write, run.py --write-tables и check.py --save-calendar после получения независимых файлов. Эти параметры при проверке не нужны. В [журнале](journal.jsonl) ключ stop обозначает исчерпание очереди проверок. Причин UNKNOWN на 24 состояниях не было.

## Контрольные суммы SHA-256

| Файл | SHA-256 |
| --- | --- |
| [inputs.json](inputs.json) | 8469ff54c2e5e97e45cc94d6314f87718b73717392e918b84e2622ae51d36f46 |
| [outputs.json](outputs.json) | a8841e172e7992d4eff90be4469628b7112e5ea9cd93c94c3c077e9400f849ab |
| [lots.csv](lots.csv) | d2a6da812f2a562e982ce7fa4cd409c5ad540e229778db4065458f3ec6ba91dd |
| [review.json](review.json) | 097da5928120bff219ba8341aef2040ad34a68aebe3e1628f2632f70ae0057e3 |
| [orders_review.json](orders_review.json) | 9b0e58981edfb13fa4a0e1bd28f26dcf927002a8027111ced769f597c7a53d7a |

## Вывод чистой проверки

```text
From https://github.com/BolgovAlex/vkr-portfolio-research
 * branch            research/s09-m4-kelly-all -> FETCH_HEAD
 * [new branch]      research/s09-m4-kelly-all -> origin/research/s09-m4-kelly-all
49c208c1a01ca206840a29d288fe40b5d9d81404
https://github.com/BolgovAlex/vkr-portfolio-research.git
3ab4ad97305331090471382139cddc0a0a9cc3f5
108
Python 3.10.11
1 H 2020-01-31 4 of 4 []
2 B 2020-04-30 4 of 4 []
3 H 2019-12-31 4 of 4 []
4 B 2019-12-31 4 of 4 []
5 B 2020-01-31 4 of 4 []
6 H 2020-02-28 4 of 4 []
7 B 2020-02-28 4 of 4 []
8 H 2020-03-31 4 of 4 []
9 B 2020-03-31 4 of 4 []
10 H 2020-04-30 4 of 4 []
11 H 2020-05-29 4 of 4 []
12 B 2020-05-29 4 of 4 []
13 H 2020-06-30 4 of 4 []
14 B 2020-06-30 4 of 4 []
15 H 2020-07-31 4 of 4 []
16 B 2020-07-31 4 of 4 []
17 H 2020-08-31 4 of 4 []
18 B 2020-08-31 4 of 4 []
19 H 2020-09-30 4 of 4 []
20 B 2020-09-30 4 of 4 []
21 H 2020-10-30 4 of 4 []
22 B 2020-10-30 4 of 4 []
23 H 2020-11-30 4 of 4 []
24 B 2020-11-30 4 of 4 []
MATCH a8841e172e7992d4eff90be4469628b7112e5ea9cd93c94c3c077e9400f849ab
H 48 systems {'CELL': 189, 'HOLD': 40} 12 packets 20 changed submissions
B 48 systems {'CELL': 207, 'HOLD': 4} 12 packets 4 changed submissions
PASS 96 checks, 440 keys, 19 rejected mutations, no solver/engine
review.json 097da5928120bff219ba8341aef2040ad34a68aebe3e1628f2632f70ae0057e3
review_lots.csv 8e994e3e08413d26d110ce80d473301bc0bb5e5c7e9b1fbc4fe6df1af965ad83
PASS 24 saved states and 440 keys, 27 negative controls. SHA256 9b0e58981edfb13fa4a0e1bd28f26dcf927002a8027111ced769f597c7a53d7a
MATCH 440 author/reviewer keys and 24 packets 874b73e0a75510ca8c39eb6eca191296761a1b0ac78df546bee58ac9f9c94323
Python 3.13.16
1 H 2020-01-31 4 of 4 []
2 B 2020-04-30 4 of 4 []
3 H 2019-12-31 4 of 4 []
4 B 2019-12-31 4 of 4 []
5 B 2020-01-31 4 of 4 []
6 H 2020-02-28 4 of 4 []
7 B 2020-02-28 4 of 4 []
8 H 2020-03-31 4 of 4 []
9 B 2020-03-31 4 of 4 []
10 H 2020-04-30 4 of 4 []
11 H 2020-05-29 4 of 4 []
12 B 2020-05-29 4 of 4 []
13 H 2020-06-30 4 of 4 []
14 B 2020-06-30 4 of 4 []
15 H 2020-07-31 4 of 4 []
16 B 2020-07-31 4 of 4 []
17 H 2020-08-31 4 of 4 []
18 B 2020-08-31 4 of 4 []
19 H 2020-09-30 4 of 4 []
20 B 2020-09-30 4 of 4 []
21 H 2020-10-30 4 of 4 []
22 B 2020-10-30 4 of 4 []
23 H 2020-11-30 4 of 4 []
24 B 2020-11-30 4 of 4 []
MATCH a8841e172e7992d4eff90be4469628b7112e5ea9cd93c94c3c077e9400f849ab
H 48 systems {'CELL': 189, 'HOLD': 40} 12 packets 20 changed submissions
B 48 systems {'CELL': 207, 'HOLD': 4} 12 packets 4 changed submissions
PASS 96 checks, 440 keys, 19 rejected mutations, no solver/engine
review.json 097da5928120bff219ba8341aef2040ad34a68aebe3e1628f2632f70ae0057e3
review_lots.csv 8e994e3e08413d26d110ce80d473301bc0bb5e5c7e9b1fbc4fe6df1af965ad83
PASS 24 saved states and 440 keys, 27 negative controls. SHA256 9b0e58981edfb13fa4a0e1bd28f26dcf927002a8027111ced769f597c7a53d7a
MATCH 440 author/reviewer keys and 24 packets 874b73e0a75510ca8c39eb6eca191296761a1b0ac78df546bee58ac9f9c94323
CLEAN after tests
2026-12-20T13:28:24.8202544Z
```
