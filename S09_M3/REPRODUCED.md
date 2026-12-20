# Квитанция повтора S09-M3 из GitHub

Проверен опубликованный [коммит a1c41e8eb4d45cb67e758678d75761c45632a75c](https://github.com/BolgovAlex/vkr-portfolio-research/commit/a1c41e8eb4d45cb67e758678d75761c45632a75c). В нем уже учтено замечание ревьюера о сфере действия синтетической проверки. Относительно [исходного R16](https://github.com/BolgovAlex/vkr-portfolio-research/compare/0f0996079f8d9bc5ee94ebf046bf205b9603a185...a1c41e8eb4d45cb67e758678d75761c45632a75c) добавлены только 19 файлов в S09_M3. Этот отчет добавлен после проверки. [Итог](README.md) · [Независимое ревью](INDEPENDENT.md)

20.12.2026 UTC в новом каталоге инициализирован отдельный Git. Выполнены fetch с GitHub глубины 1 по ветке research/s09-m3-kelly-hold, проверка SHA и checkout в режиме detached HEAD. Выборочная выгрузка охватила каталог S09_M3 и 30 закрепленных входов. Локальные папки с результатами, рабочая копия разработки и архивы предыдущих сдач для проверки не использовались. До и после запуска вывод git status --porcelain пуст. Тесты вызваны последовательно на CPython 3.10.11 и 3.13.16 в Windows x86-64 с ключами из [инструкции](README.md#версии-и-воспроизведение).

## Журнал

```text
From https://github.com/BolgovAlex/vkr-portfolio-research
 * branch            research/s09-m3-kelly-hold -> FETCH_HEAD
 * [new branch]      research/s09-m3-kelly-hold -> origin/research/s09-m3-kelly-hold
a1c41e8eb4d45cb67e758678d75761c45632a75c
https://github.com/BolgovAlex/vkr-portfolio-research.git
081e78644f735122ad3e4a03dfdee7c2408dce83
49
Python 3.10.11
PASS {'stage': 'stop', 'states': 2, 'cases': 8, 'trading_calls': 0, 'optimizer_calls': 0, 'holds': 8} SHA256 ac4db4f7c462a917255d49c50b040f4197ee02f5ecc385d64aa65fa9f4a59666
PASS 8 checks, 18 mutations, zero solver/engine calls, SHA256 c527f64318fcc47b3892e91352cdabb0571f6fb7ab0aa41f776bbb4630f85ff5
Python 3.13.16
PASS {'stage': 'stop', 'states': 2, 'cases': 8, 'trading_calls': 0, 'optimizer_calls': 0, 'holds': 8} SHA256 ac4db4f7c462a917255d49c50b040f4197ee02f5ecc385d64aa65fa9f4a59666
PASS 8 checks, 18 mutations, zero solver/engine calls, SHA256 c527f64318fcc47b3892e91352cdabb0571f6fb7ab0aa41f776bbb4630f85ff5
CLEAN after tests
2026-12-20T11:37:54.9726258Z
```

Поле stage=stop означает окончание запланированного объема проверок. По всем восьми сочетаниям получен HOLD. При каждом повторе побайтно совпали авторские результаты, четыре матрицы, проверки на синтетике, журнал, хеши и независимое заключение. Вызовов оптимизатора и торгового движка не было.

## Повтор из пустой папки

Вариант для Git и Python 3.10+ без копирования источников из других проектов. Запускать в новой пустой папке. В коде указан проверенный коммит. Из Git запрашиваются только необходимые файлы. Ключи --depth и --filter уменьшают объем передачи.

```bash
git init -q
git config core.autocrlf false
git config core.longpaths true
git remote add origin https://github.com/BolgovAlex/vkr-portfolio-research.git
git fetch --depth=1 --no-tags --filter=blob:none origin a1c41e8eb4d45cb67e758678d75761c45632a75c
git config core.sparseCheckout true
git config core.sparseCheckoutCone false
python -I -S -B -c "import json,pathlib,subprocess; m=json.loads(subprocess.check_output(['git','show','FETCH_HEAD:S09_M3/inputs.json'])); pathlib.Path('.git/info/sparse-checkout').write_bytes(('/S09_M3/\n'+''.join('/'+p+'\n' for p in m['files'])).encode())"
git checkout -q --detach FETCH_HEAD
git rev-parse HEAD
python -I -S -B S09_M3/run.py
python -I -S -B S09_M3/review.py
git status --porcelain
```
