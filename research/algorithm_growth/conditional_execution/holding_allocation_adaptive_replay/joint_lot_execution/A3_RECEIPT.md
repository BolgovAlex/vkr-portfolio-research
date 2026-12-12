# A3 - остановка на втором сигнале 30.07.2021

Исходный и фактический HEAD расчета `5b81cbbc4220a63685f2fdf659204b7782dbafa3`. Протокол J1 `9bda7d55504f181a97d6d96eae8bc4f0271d530f`, SHA-256 `943b67a85fb0bd6b9dc0b6d33a59ba9362f1eafb25ca05c4cfb6a1bb4aef5d74`. Запуск выполнен один раз в чистой отдельной копии на основании [решения R2](https://github.com/BolgovAlex/vkr-portfolio-research/blob/214124821c330c19259afa0571e48eea1d2aeeb9/research/algorithm_growth/conditional_execution/holding_allocation_adaptive_replay/joint_lot_execution/HQ_REVIEW_R2.md#a3)

## Входы и повтор

- Движок `a9fb83d17089554d701ec3c3ab2f560dc4c4a904`, P19 режим 1 base, CPython 3.13.2 на macOS arm64, NumPy 2.3.5 и SciPy 1.17.0 с Accelerate, pandas 2.2.3
- До запуска сверены 162 входа и 8 путей импорта. SHA-256 [манифеста A2](manifest.json) `98264fb57a71657d000af4a720d9b8dd8751ad44d496afe312f72cbb6bb5407f`, календаря `fedae96ed7ad0e65e964cc0e29630865a55d000732085b11d0a7f694a056a1cd`, внешнего Round10 `42168fed5f17d6be8e9ebe7a3e408c478ce13e09d4bd09ad8b53f7d4686ee9ab`
- P23 и независимый денежный повтор совпали побайтно. SHA-256 прежних результатов `707b57ed1d5b1751f0d0e6e4e15dad84888707840b4883626dd33f5ebc13595e` и `d6d657848243c8de599699f030be8226e63acbff33588ab9d23bff179b3c26d3`

Команда зарегистрированной первой фазы из восстановленного [окружения A2](README.md#повтор-p23). Для нового штатного запуска используется новый каталог попытки по решению штаба

```sh
cd "$ENGINE"
export OVERLAY
export PYTHONPATH="$OVERLAY:$PWD:$REPO/research/algorithm_growth/annual_joint_caps:$REPO"
stage=research.algorithm_growth.conditional_execution.holding_allocation_adaptive_replay.joint_lot_execution
test "$(git -C "$REPO" rev-parse HEAD)" = 5b81cbbc4220a63685f2fdf659204b7782dbafa3 || exit 1
"$PYTHON" -B -m "$stage.reproduce"
attempt=$(mktemp -d "$P37_STORE/A3.XXXXXXXX") || exit 1
"$PYTHON" -B -m "$stage.run" --run-archive --out "$attempt/frozen"
```

## Результат и первый блокер

Общий счет стартовал с 100 000 USD без начальных позиций и прав. Первая заявка group_first на 30.06 отличалась от штатной. В условном исполнении 01.07 прошло 40 строк на 1 494,81 USD, комиссия 0,448443 USD. Локальный риск прошел проектную и независимую проверку перед заявкой, достигнутые позиции прошли проверку после исполнения

| Компонент общего счета на 30.07 | USD |
| --- | ---: |
| Расчетная касса | 98 504,741557 |
| Выручка в расчетах | 0 |
| Дивидендные права | 2,54750 |
| Оценка 40 удерживаемых позиций | 1 376,140 |
| NAV по 22-й дневной оценке | 99 883,429057 |

На втором сигнале сформирован штатный S из 22 строк покупок с номиналом 751,35 USD и резервом 789,056646 USD. S прошел проектную и независимую проверки штатной обработки. Сценарии обоих сигналов дали 768 и 4 096 путей с нулевым пересечением, пары зерен 81179/21769 и 81180/21869

**Первый блокер 30.07.2021 - общий перебор P27, `node_limit`**. Достигнут лимит 2 000 000 узлов, перечислено 18 219 частичных векторов при допуске по номиналу 1 502 цента. До ранжирования и допуска пакетов J1 перебор не дошел. В сохраненном решении четыре роли содержат одну запасную заявку S, поэтому совпадение их хешей относится к возврату при усечении. Наличие альтернатив и различия победителей остаются неизвестными. Статус `blocked_selection`, код выхода 2

## Локальный пакет

ID попытки `7fbcc770201440928cfe00177004f913`. Локальный каталог `/Users/asbolgov/Documents/ChatGPT/вкр/output/P37_STORE/A3.Y258mqWM`, исходные квитанции в `frozen`

| Файл | SHA-256 |
| --- | --- |
| preflight.json | `9e4dd0d8d42e0631df0d31522ccf7972078dfb7c412c1b443c8bf02ca0f90f43` |
| p23.log | `c28aa7feb908df7c0cb7cfb05136a661dcd1195e1b404a8b217926025622fb1a` |
| a3.log | `ae6311903eaaf8c846afd9d45727c616e2cb7aa535b0820bd07d5c2a9faca849` |
| a3.exit | `53c234e5e8472b6ac51c1ae1cab3fe06fad053beb8ebfd8977b010655bfdd3c3` |
| frozen/attempt.json | `b6354878aeaf59ca31bec825d2a25f5bd9362aebd1de59c191530c6edc7a3564` |
| frozen/first-decision.json | `8fe94183c53b4d78fb03373c6b9655e6b6f3226ac426d586e15020bcfd0cbf44` |
| frozen/common-book.json | `070e5a15fee7ddbb4f5c8511d0c91a6ee2e799e6bf079c89b5b4e4bcfcd9a631` |
| frozen/second-decision.json | `158cb9b142292835204b2d9105b8e8c3909f178d2b91a59875b648a4c0367b07` |
| frozen/result.json | `f249f3a00d8612706447cd10ca287dbe1388372ab27b2ce2277a1539766edc90` |

SHA-256 заявок J, M, S и F в частичной квитанции один и тот же `26f89c8c4bc6c17932248055e8afc4c2890180b5e175097c20b93e6efb06f1bf`

Штатный запуск остановился до создания second-admission.json, second-inputs.json и second-window.npy. Для второй фазы нет полного пакета заморозки и штатной разрешающей квитанции. Выдача ленты завершилась 30.07, запросов на август было 0

## Независимое ревью

Из разрешенных срезов повторены все 22 закрытия, позиции, денежные права, цены, сценарии и М05 первой заявки и S. Независимый обход P27 повторил предел и счетчики. Остановка произошла внутри отмеченного номинала 73 668 центов. Штатный review завершился на отсутствующем second-admission.json без квитанции PASS

Подмены искусственного продолжения подтвердили обе реальные отсечки. Сохранены [квитанция и команды](A3_INDEPENDENT_RECEIPT.md) и [код независимой сверки](audit_a3.py). SHA-256 локального a3-independent.log `65e3fca94f9f1439c65f024f7aa2288b44df150f2efb0c9c7ed315cd77ee52fc`
