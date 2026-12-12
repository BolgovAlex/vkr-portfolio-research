# Приемка 12.12.2026 · P37 и октябрь S01

Решение штаба до просмотра нового префикса. [Исследование](https://github.com/BolgovAlex/vkr-portfolio-research/commit/f434111fe22c259a61ba0f2f3e01042a452af96c) `f434111fe22c259a61ba0f2f3e01042a452af96c`. [Протокол P37-J1](https://github.com/BolgovAlex/vkr-portfolio-research/blob/9bda7d55504f181a97d6d96eae8bc4f0271d530f/research/algorithm_growth/conditional_execution/holding_allocation_adaptive_replay/joint_lot_execution/PROTOCOL.md) `9bda7d55504f181a97d6d96eae8bc4f0271d530f`. [Реализация](https://github.com/BolgovAlex/vkr-portfolio-research/blob/722aeea32e6f3ce31ac0fb6614e7c26869eb177e/research/algorithm_growth/conditional_execution/holding_allocation_adaptive_replay/joint_lot_execution/README.md) `722aeea32e6f3ce31ac0fb6614e7c26869eb177e`. Основное сравнение J−F, контроли M и S и критерии перехода J1 остаются прежними. Изменения в main не разрешены.

Все исполнители читают AGENTS.md и ROADMAP.md, работают в разных черновиках. По каждой задаче нужна одна карточка штабу ВКР. Указать исходную и полученную ревизии, версии и SHA-256 входов, доступную ссылку, команду повтора, фактический результат, заключение независимого ревьюера с командой его проверки и конкретный блокер либо «нет». Не переносить в репозиторий стороннее сырье с ограничениями распространения. Числа стратегий S01 и исходы нового окна P37 не открывать.

## A2

**Sol xhigh с субагентами.** Можно ли остановить расчет после допуска второй заявки, независимо воспроизвести это решение и только затем выдать ленту исполнения?

Исходная ревизия `722aeea32e6f3ce31ac0fb6614e7c26869eb177e`. [Запуск](https://github.com/BolgovAlex/vkr-portfolio-research/blob/722aeea32e6f3ce31ac0fb6614e7c26869eb177e/research/algorithm_growth/conditional_execution/holding_allocation_adaptive_replay/joint_lot_execution/run.py), [синтетика](https://github.com/BolgovAlex/vkr-portfolio-research/blob/722aeea32e6f3ce31ac0fb6614e7c26869eb177e/research/algorithm_growth/conditional_execution/holding_allocation_adaptive_replay/joint_lot_execution/test_joint.py), [манифест](https://github.com/BolgovAlex/vkr-portfolio-research/blob/722aeea32e6f3ce31ac0fb6614e7c26869eb177e/research/algorithm_growth/conditional_execution/holding_allocation_adaptive_replay/joint_lot_execution/manifest.json), [повтор P23](https://github.com/BolgovAlex/vkr-portfolio-research/blob/722aeea32e6f3ce31ac0fb6614e7c26869eb177e/research/algorithm_growth/conditional_execution/holding_allocation_adaptive_replay/joint_lot_execution/P23_RECEIPT.md). Работать в ветке исполнителя. Не менять формулы J1, ограничения или существующие квитанции.

1. В [строке 658](https://github.com/BolgovAlex/vkr-portfolio-research/blob/722aeea32e6f3ce31ac0fb6614e7c26869eb177e/research/algorithm_growth/conditional_execution/holding_allocation_adaptive_replay/joint_lot_execution/run.py#L658) вызывается импортированный checksum. [Присвоение в конце main](https://github.com/BolgovAlex/vkr-portfolio-research/blob/722aeea32e6f3ce31ac0fb6614e7c26869eb177e/research/algorithm_growth/conditional_execution/holding_allocation_adaptive_replay/joint_lot_execution/run.py#L693) превращает его в локальное имя всей функции. Штаб и независимые проверяющие воспроизвели UnboundLocalError до первой квитанции на CPython 3.13.2. Переименовать локальный результат, например в result_sha256, и обновить вывод. Добавить тест через main с искусственным поставщиком данных и проверкой файлов attempt и result. Прямой вызов run_stages не охватывает эту ошибку.
2. [После допуска](https://github.com/BolgovAlex/vkr-portfolio-research/blob/722aeea32e6f3ce31ac0fb6614e7c26869eb177e/research/algorithm_growth/conditional_execution/holding_allocation_adaptive_replay/joint_lot_execution/run.py#L570-L578) сейчас проверяются собственные хеши, затем выдается TERMINAL. Разделить фазы. Первая заканчивается сохранением first-decision, common-book, second-decision, second-admission и достаточных входов для независимого восстановления выбора на 30.07. Обычный запуск не должен запрашивать ленту после 30.07. На второй фазе до передачи данных с 02.08 проверить внешнюю квитанцию независимого пересчета, связанную с этим кодом, входами, четырьмя файлами и всеми пакетами. Не принимать пустую, чужую или устаревшую квитанцию. Изменение любого пакета или префикса должно блокировать продолжение. Проверить и успешный переход на искусственной ленте. Воспроизведение первой части допустимо только при идентичности замороженных решений.
3. Проверить фактическую сериализацию событий, статусов, окон и прав через multiprocessing.Pipe на уже открытом P23 с ненулевым корпоративным событием. В [тесте](https://github.com/BolgovAlex/vkr-portfolio-research/blob/722aeea32e6f3ce31ac0fb6614e7c26869eb177e/research/algorithm_growth/conditional_execution/holding_allocation_adaptive_replay/joint_lot_execution/test_joint.py#L316) использован SimpleNamespace. Динамические строки pandas.itertuples могут не пройти передачу между процессами. Это воспроизведено на искусственной строке pandas 2.2.3. Фактический тип после Round10 требует проверки. При необходимости перекодировать поля без потери точности, сверить до и после, отразить ошибку отправки в журнале.
4. Повторить тесты, сверить счетчики и восстановление P23. В [квитанции](https://github.com/BolgovAlex/vkr-portfolio-research/blob/722aeea32e6f3ce31ac0fb6614e7c26869eb177e/research/algorithm_growth/conditional_execution/holding_allocation_adaptive_replay/joint_lot_execution/P23_RECEIPT.md) указано 163 хеша. В inputs_sha256 имеется 162 ключа, из них штаб сверил 161. Проверить способ подсчета, отдельно указать источник и порядок восстановления внешнего round10/m05/year_end_2021/run.py с SHA-256 `42168fed5f17d6be8e9ebe7a3e408c478ce13e09d4bd09ad8b53f7d4686ee9ab`. Не смешивать 86 записанных импортов и 8 прямых проверок путей из verify_imports.
5. Независимый ревьюер получает вопрос, новую ревизию, ссылку на код, команду из [README](https://github.com/BolgovAlex/vkr-portfolio-research/blob/722aeea32e6f3ce31ac0fb6614e7c26869eb177e/research/algorithm_growth/conditional_execution/holding_allocation_adaptive_replay/joint_lot_execution/README.md) и критерий отказа до открытия TERMINAL. Проверить отсутствие вызова с поздней датой при каждой отрицательной проверке. Сохранить его тест и квитанцию.

**Сдача и остановка.** Отдельный коммит, исправленный запуск, тесты и инструкция для двух фаз, повтор на P23 и синтетике. Дождаться приемки реализации штабом до первой выдачи нового префикса. Не отбирать другой календарь.

### Что уже принято по A

[Две исходные квитанции P23](https://github.com/BolgovAlex/vkr-portfolio-research/blob/f434111fe22c259a61ba0f2f3e01042a452af96c/research/algorithm_growth/conditional_execution/holding_allocation_adaptive_replay/exact_transfer/README.md) совпали с хешами манифеста. В архиве три книги по 22 сессии, 45, 45 и 55 исполнений. Сверена сумма четырех компонент конечного NAV в независимых квитанциях. Хеши P19 и P19a совпали. Полный повтор в закрепленной среде macOS указан в карточке Sol. У штаба Windows и нет внешнего Round10, поэтому локально выполнена сверка архива и частей реализации.

При независимой проверке 500 искусственных задач по двум правилам дали 1000 совпадений, стресс общей отмены прошел 3125 проверок, прогноз сопоставлен на 169 парах блоков. Это дополнительная проверка, отдельно от заявленных Sol 600 переборов. Архивный запуск J1 не принят.

Минимальное воспроизведение ошибки main на ревизии Sol в Python 3.13 из корня проекта. Используется только тело функции, запуск останавливается не позднее записи первой квитанции. Архив не подключается.

```python
import ast, sys, tempfile, hashlib
from pathlib import Path
from argparse import ArgumentParser
HERE = Path("research/algorithm_growth/conditional_execution/holding_allocation_adaptive_replay/joint_lot_execution/")
src = (HERE / "run.py").read_text(encoding="utf-8")
tree = ast.parse(src)
tree.body = [n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=="main"]
check_output=lambda *a, **k:"722aeea"
REPO=Path.cwd()
checksum=lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
class FirstReceipt(Exception): pass
def write_receipt(out, name, data):
    assert name=="attempt" and len(data["sha256"])==7
    raise FirstReceipt("attempt")
exec(compile(tree, "run.py", "exec"))
with tempfile.TemporaryDirectory() as td:
    sys.argv=["run.py","--run-archive","--out",str(Path(td)/"out")]
    try: main()
    except FirstReceipt: print("attempt OK")
    except (NameError, UnboundLocalError) as e: print(type(e).__name__,e)
```

## B2

**Astra с субагентами, в исходном чате P37-B.** Можно ли воспроизвести контрпример и точно отделить учет ожидаемой суммы от отбора доходностей при исполнении?

Основа `f434111fe22c259a61ba0f2f3e01042a452af96c`, протокол `9bda7d55504f181a97d6d96eae8bc4f0271d530f`. Исходные артефакты P37_B.zip, P37_B_theory/P37_B.md и inputs.json из вашей карточки. [Формула лимитного исполнения](https://github.com/BolgovAlex/vkr-portfolio-research/blob/f434111fe22c259a61ba0f2f3e01042a452af96c/research/algorithm_growth/conditional_execution/holding_allocation_adaptive_replay/limit_conditioned_execution/protocol.json), [общая отмена](https://github.com/BolgovAlex/vkr-portfolio-research/blob/f434111fe22c259a61ba0f2f3e01042a452af96c/research/algorithm_growth/conditional_execution/holding_allocation_adaptive_replay/common_fill_robustness/protocol.json), [отбор J/F](https://github.com/BolgovAlex/vkr-portfolio-research/blob/722aeea32e6f3ce31ac0fb6614e7c26869eb177e/research/algorithm_growth/conditional_execution/holding_allocation_adaptive_replay/joint_lot_execution/selection.py).

1. Закрепить исходный пакет без правок отдельным коммитом в исследовательской ветке от базовой ревизии. Достаточно исходников, текста, входного манифеста и численных результатов. Дать ссылку с полным хешем, SHA-256 исходного архива и фактический повтор из чистой копии. Проверить лоты, обе таблицы денежных и логарифмических критериев, роль фильтра дисперсии и область доказательства. Отделить максимум худшего ожидаемого логарифма от максимума худшего ожидаемого преимущества по логарифму к контролю. Если исходный пакет использует один из критериев, явно его назвать.
2. Отдельным дополнением зафиксировать определение H в вашей работе. Сверить с предложением штаба ниже. Различия и условия совпадения указать явно. Показать тождество на фиксированных пакетах, затем проверить, что сохраняется при минимизации по маскам и переотборе победителей. Добавить тесты нулевой исполнимой суммы, полного исполнения и смены худшей маски. Ревьюер повторяет проверку независимо.
3. Предложить отдельную заранее заданную проверку H без новых эмпирических прогонов и без правок J1. Предусмотреть общий набор пакетов, издержки, независимую проверку и отчет об отсутствии различий.

**Сдача и остановка.** Два разделенных артефакта с кодом проверок, одним отчетом и одной карточкой. Для оригинала выполнить `python -B P37_B_theory/verify.py` и `python -B P37_B_theory/reviewer.py`. При недоступном архиве зафиксировать, какой именно вход отсутствует. Остановиться до реального префикса.

### Предложение для проверки H

Пусть X — цена первого закрытия, Y — конечная оценка, I — индикатор прохождения лимита. Все ожидания условны на информации сигнала. При X > 0 и существовании ожиданий определим по одной бумаге b = E[IX], a = E[X], r = Y/X − 1 − c, c = 0,0003. Тогда денежные вклады на одну акцию равны F = E[Xr], J = E[IXr]. Промежуточный вариант H = bF/a сохраняет ожидаемые вложенные деньги b и использует среднюю доходность на доллар полной покупки. При b = 0 получаем J = H = 0, доходность исполненного доллара не определена. При I = 1 почти наверное все три вклада совпадают.

Для b > 0 имеем J − H = b(J/b − F/a). Это разница доходностей на доллар с весами по цене покупки. Для фиксированного контраста лотов и одной маски вклады складываются линейно. После перехода к худшей маске или выбора разных пакетов разность результатов по цепочке по-прежнему телескопируется, но перенос поименной интерпретации требует отдельного обоснования. Этот расчет сам по себе не задает распределение терминального капитала для Келли. В J1 H не добавляется.

### Независимый контроль штаба по B

Синтетическое утверждение для упрощенного множества заявок без фильтра дисперсии P27. Из четырех бумаг выбираются две по одной акции. Каждая оценена в 100 USD, лимит 105 USD. Контроль AB, капитал 100 000 USD. В двух равновероятных состояниях все первые цены равны 100 и 110 соответственно. Исполнение есть только в первом состоянии. В первом мире AC стоят в конце 110 и 90 в этих двух состояниях, BD стоят 90 и 110. Во втором мире роли AC и BD меняются.

При отсутствии дополнительной отмены любой пакет в обоих мирах имеет номинал 200 USD, резерв 210,063 USD, ожидаемую исполненную сумму 100 USD и средний прирост при принудительном исполнении −10,063 USD. До реализации состояния можно отменить одно общее имя или не вводить отмену. В первом мире уникальный максимум худшего ожидаемого преимущества к AB дает AC, во втором BD. Для победителей минимальная прибавка +4,985 USD, средняя логарифмическая разность в худшей маске около +0,00004984255. Независимая сверка охватила шесть пар, пять масок и два состояния на мир. Это отдельное подтверждение недостаточности ожидаемой суммы в данном классе. Числа исходной конструкции Astra здесь не воспроизводились.

```python
from decimal import Decimal as D, localcontext
from itertools import combinations
with localcontext() as ctx:
    ctx.prec = 48
    names = "ABCD"
    Q = ["".join(z) for z in combinations(names,2)]
    def test(good):
        def gain(q,mask,s,forced=False):
            p = D(100+10*s)
            if p>105 and not forced:
                return D(0)
            return sum((D(110 if (i in good) != bool(s) else 90)-p*D("1.0003")
                        for i in q if i!=mask),D(0))
        def score(q, log=False):
            def value(t,m,s):
                g=gain(t,m,s)
                return (D(100000)+g).ln() if log else g
            return min(sum(value(q,m,s)-value("AB",m,s) for s in (0,1))/2
                       for m in ["",*names])
        assert all(sum(gain(q,"",s,True) for s in (0,1))/2 == D("-10.063") for q in Q)
        for log in (False,True):
            assert [q for q in Q if score(q,log)==max(score(w,log) for w in Q)]==[good]
        assert score(good)==D("4.985")
        print(good,score(good),score(good,True))
    test("AC")
    test("BD")
```

## S01

**Второй Sol xhigh с субагентами на Mac.** Каков строгий допуск интервала 02.10–01.11.2023 после объединения S01-A и S01-B R2 по неизменным правилам?

Ревизия `f434111fe22c259a61ba0f2f3e01042a452af96c`. [Заморозка](https://github.com/BolgovAlex/vkr-portfolio-research/blob/f434111fe22c259a61ba0f2f3e01042a452af96c/research/completion/m06_freeze/protocol.json), [аудит и реестр](https://github.com/BolgovAlex/vkr-portfolio-research/blob/f434111fe22c259a61ba0f2f3e01042a452af96c/research/completion/s01_48_source_admission/README.md), [октябрь](https://github.com/BolgovAlex/vkr-portfolio-research/blob/f434111fe22c259a61ba0f2f3e01042a452af96c/research/completion/s01_oct23/README.md), [границы исполнения](https://github.com/BolgovAlex/vkr-portfolio-research/blob/f434111fe22c259a61ba0f2f3e01042a452af96c/research/completion/s01_auction_fill_identification/README.md). Папка передачи на Mac — `~/Documents/ChatGPT/вкр`. В ней взять `S01_A_2026-12-12_draft/` и `output/S01_B_2026-12-12_R2/` либо соответствующий R2.zip. Перед вычислениями сверить версии, хеши входов, Python и команды по README. Не перезаписывать каталоги Terra.

1. Повторить `build.py --check` из A и `build_registry.py --check`, `replay_krs.py --check`, `universe_scan.py --check` из B в их средах. Для A сверить 626 уникальных ключей выпуск–граница и хеш issue_sessions.csv `7e4d20252ecd9847c513b2ba2a7de78e5128cc7752fa909d1a15ba6455290127`. Для B вернуть SHA-256 архива и сверку 54 + 51 + 3 с устранением возможного двойного счета. Для 106 совпадений KRS проверить применимость. Выделить два остатка по ключам. Записи чужого счета сами по себе не разрешают расходы.
2. Зафиксировать 313 предсигнальных выпусков на 29.09. Проверить вход, все 23 сессии, выход, входящие требования и права, сохраняющиеся после выхода. Отдельно учесть ожидаемую и фактически доступную кассу, запрет расходования неподтвержденной выручки и отсутствие права при покупке A или CAH в экс-день. Возможность переноса ATVI, K/KLG и MMP → OKE проверить по входящим позициям и переходам. Не создавать неподтвержденную позицию или выплату. Не фильтровать состав по будущему покрытию.
3. Выпустить раздельные статусы для дневной цены, рыночного принта и статуса, исполнения заявки, права, проводки и доступности. Показать пересечение и список причин отказа по каждому ключу, включая отсутствие подтверждения выхода. Опубликовать результат октября даже при нулевом допуске. Запуск старого `tools.s09.m06_reserved_release_review --check` служит сверкой прежних 0/48. Для новой приемки нужен пересчет из пакетов с отдельной квитанцией.
4. Независимый ревьюер получает тот же вопрос, исходную и новую ревизии, артефакты, команду повтора и критерий точного совпадения ключей и причин. Проверить отрицательные примеры с подменой принта объемом CrossStats, зачислением чужой выплаты и пропуском выходного статуса.

**Сдача и остановка.** Отдельная ветка с кодом, манифестом, обезличенными производными таблицами в допустимом объеме, командой, итогом и независимым повтором. Если отсутствует конкретный пакет, указать путь и хеш, закончить все проверки доступной части. После приемки октябрьского алгоритма штаб выпустит задание на 48 интервалов и 49 границ. Зарезервированные портфельные исходы и подбор кандидата не открывать.
