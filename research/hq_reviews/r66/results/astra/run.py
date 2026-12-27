"""Только аналитические примеры и перенос пакета, без исполнения будущей команды"""

import csv
from decimal import Decimal as D, localcontext
import hashlib
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
if __name__ == "__main__":
    sys.path.insert(0, str(HERE))

from examples import C, K, NAV, Q, moving_capital, refusals, staged, targets

BASE = "918ff1488794dd33da5899abb066a48a476706de"
INPUTS = "f3ddbe55150d7841eb7236f63a4fdb2411e5b3ee004e19194343ca3591f8cb02"


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify_inputs(root):
    path = HERE/"inputs.sha256"
    C.require(sha(path) == INPUTS, ("inputs.sha256",), "input list")
    for line in path.read_text().splitlines():
        digest, name = line.split("  ")
        C.require((root/name).is_file(), (name,), "missing", "UNKNOWN")
        C.require(sha(root/name) == digest, (name,), "input digest")


def reason(error):
    return "/".join(map(str, error["key"])) + " - " + error["reason"]


def case(name, status, rank, dimension, detail, continuous, rows=()):
    return dict(case=name, status=status, rank=rank, dimension=dimension,
                hold_count=sum(r["rule_status"] == "HOLD" for r in rows) if rows else "UNKNOWN",
                cell_count=sum(r["rule_status"] == "CELL" for r in rows) if rows else "UNKNOWN",
                reason=detail, continuous_status=continuous)


def study():
    cases, proofs, plans, counts, stats, changes = [], {}, {}, [], [], []
    for name in ("mixed", "sales", "eight", "inactive", "lot_boundary"):
        source, start = ("sales", Q(6398464)) if name == "lot_boundary" else (name, None)
        plan, refusal, task, records = staged(source, nav=start)
        nav = task.nav
        plans[name] = dict(stage=plan, verify=refusal)
        proofs[name] = [dict(analytical_claim=c, continuous=p) for c, p in records.values()]
        first = records[C.MODES[0]][1]
        for mode, (_, p) in records.items():
            C.require((p["rank"], p["dimension"]) == (first["rank"], first["dimension"]),
                      (name, *mode), "fixture geometry")
            margins = [m for m in p["hold_margin"] if m > 0]
            stats.append(dict(case=name, interp=mode[0], current=mode[1], rank=p["rank"],
                              dimension=p["dimension"], dependent=",".join(p["dependent"]) or "NONE",
                              A_lo=p["A"][0], A_hi=p["A"][1], turnover_center=p["T"],
                              radius=p["radius"], shift_upper=p["shift_upper"], lip_upper=p["lip_upper"],
                              inclusion_slack=p["inclusion_slack"], min_gross=p["gross_min"],
                              min_hold_margin=min(margins) if margins else "NA",
                              matrix_sha256=p["matrix_sha256"]))
        try:
            lots = targets(task, records)
        except C.Reject as exc:
            C.require(name == "lot_boundary" and exc.body["status"] == "UNKNOWN"
                      and exc.body["reason"] == "no common share cell", (name,), "unexpected refusal")
            cases.append(case(name, "UNKNOWN", first["rank"], first["dimension"],
                              reason(exc.body), "OK"))
            continue
        C.require(name != "lot_boundary", (name,), "missed boundary")
        cases.append(case(name, "OK", first["rank"], first["dimension"], "FOUR_MODES", "OK", lots))
        for i, lot in enumerate(lots):
            sid = lot["security_id"]
            n, price = task.positions[sid]
            limits = [p["x"][i] for _, p in records.values()] if i < len(task.ids) else [(0, 0)]
            counts.append(dict(case=name, security_id=sid, held=n, price_usd=price,
                               lo=min(v[0] for v in limits)*nav/price,
                               hi=max(v[1] for v in limits)*nav/price,
                               rule=lot["rule_status"], quantity=lot["target_shares"]))
        if name == "mixed":
            changes = refusals(task, records, lots)
    movement = moving_capital()
    p = movement["proof"]
    cases.append(case("moving_capital", "UNKNOWN", p["rank"], p["dimension"],
                      "one rational matrix only, no four modes", "OK"))
    # Ровно одна удержанная акция на потолке и принудительный выход несовместимы при c1=0,1
    old = [C.U] + [Q()]*15
    face = K.geometry.Face((0,)*16, (False,)+(True,)*15, (True,)+(False,)*15, False)
    space = K.geometry.basis(old, Q(1,100), face)
    C.require(space.conflict == "cap/1" and space.augmented == space.rank+1,
              ("incompatible",), "expected inconsistent cap")
    cases.append(case("incompatible", "STOP", space.rank, "NA", "cap/1 - inconsistent equalities", "STOP"))
    return cases, stats, counts, changes, proofs, plans, movement


def number(x, places):
    with localcontext() as ctx:
        ctx.prec = 42
        return f"{D(x.numerator)/D(x.denominator):.{places}f}".replace(".", ",")


def integer(x):
    return f"{int(x):,}".replace(",", " ")


def section(counts, stats, movement):
    mixed = [r for r in counts if r["case"] == "mixed"]
    sales = [r for r in counts if r["case"] == "sales"]
    group = [r for r in stats if r["case"] == "mixed"]
    t = group[0]["turnover_center"]*NAV
    a = group[0]["A_lo"]*NAV
    lines = []
    for i, name in [(0,"Удержание на потолке"), (1,"Сокращение до потолка"),
                    (2,"Пять покупок до потолка, каждая"), (7,"Внутренняя покупка"),
                    (8,"Внутренняя продажа"), (16,"Обязательный выход")]:
        r = mixed[i]
        diff = r["quantity"]-r["held"]
        amount = ("+" if diff > 0 else "") + integer(diff)
        lines.append(f'| {name} | {integer(r["held"])} | {integer(r["quantity"])} | {amount} |')
    table = "\n".join(lines)
    direction = movement["capital_per_buy"]
    center = (sales[6]["lo"] + sales[6]["hi"])/2
    return f"""## Как проверить переход от решения Келли к целым акциям

У максимума ожидаемого логарифмического роста есть два разных свойства. Во-первых, непрерывные доли должны удовлетворять бюджету и условиям оптимальности. Во-вторых, границы ошибки расчета должны позволять однозначно определить целые количества. На вымышленных примерах с 16 активными выпусками и 60 равновероятными сценариями эти свойства можно проверить по отдельности

### От оборота к количеству

Рассмотрим счет на 1 048 576 USD с ценой 1 USD за акцию. Допустимая доля одного выпуска равна 10% капитала после комиссии, совокупная доля акций ограничена 80%. Комиссия составляет 3 базисных пункта с каждой стороны. Один прежний выпуск покидает список. Семь активных выпусков с нулевым остатком остаются без покупки

| Действие | Было акций | Целевое количество | Изменение |
|---|---:|---:|---:|
{table}

Оборот равен сумме модулей изменений, включая все пять одинаковых покупок и обязательный выход. Получаем {integer(t)} USD оборота и {int(t*C.FEE)} USD комиссии. Остается {integer(a)} USD. Первая позиция уже содержит ровно десятую часть этой суммы. Удержание одновременно с потолком фиксирует капитал. Семь предельных позиций оставляют двум внутренним позициям вместе 104 854 USD. После вычета остальных операций на эти две сделки приходится 32 768 USD оборота. Их исходная общая сумма равна тем же 104 854 USD. Поэтому одна покупка и одна продажа составляют по 16 384 акции. Конечные количества равны по 52 427 акций

В этой точке все 17 неизвестных определены равенствами. Оптимальность проверена дополнительно. Во всех сценариях капитал положителен, у ограничений допустимы множители, а у удержания на потолке доказан строгий запас по субградиенту комиссии. Полный ранг сценариев исключает другой портфель с теми же множителями капитала. Сохранение первой позиции и единая целая ячейка для каждой другой позиции подтверждены во всех четырех сочетаниях интерполяции и представления исходных долей

### Когда непрерывного доказательства мало

Во втором примере позиции по шести выпускам сокращаются до потолка, еще две продаются частично, две удерживаются. Между двумя внутренними продажами можно перераспределять объем. Перестановка их доходностей в каждой паре сценариев оставляет множитель капитала прежним, а наклон меняет знак. В симметричной точке средняя производная равна нулю. Проверка сжатия подтверждает существование решения в заданном интервале. Для каждой из двух позиций непрерывная цель составляет {number(center, 6)} акции. Весь интервал лежит между 72 086 и 72 087, поэтому сохраняется цель 72 086 акций

При тех же долях и цене, но капитале 6 398 464 USD центр приходится ровно на 439 877 акций. Интервал положительного радиуса пересекает эту границу. Правило, которое просто берет целую часть центра, выдало бы 439 877. По принятому требованию единой ячейки количество остается неподтвержденным. Причина в точности данного свидетельства, хотя существование единственного непрерывного решения доказано

### Когда постоянный капитал искажает вывод

При двух внутренних продажах обмен равными суммами сохраняет оборот. При одновременных покупке и продаже тот же прием может нарушить бюджет. В отдельном примере с семью покупками на потолке и двумя внутренними сделками противоположного знака дополнительная покупка на 1 000 USD и такая же дополнительная продажа повышают комиссию на 0,60 USD. Чтобы остаться на всех границах, надо пересчитать и капитал, и семь предельных позиций. Точный наклон капитала по сумме дополнительной покупки равен {direction}, то есть капитал уменьшается на {number(-1000*direction, 6)} USD. Фиксация капитала дала бы недопустимое направление. Выделять последнюю свободную покупку в общей системе больше не требуется

Это проверка метода на аналитически заданных свидетельствах. Она не устанавливает, найдет ли численный алгоритм нужную грань на рынке. Из расчетов не следует вывод о доходности стратегии за год
"""


def save(path, data):
    path.write_bytes(C.encode(data))


def main(root, out):
    out.mkdir(parents=True, exist_ok=False)
    summary = dict(base=BASE, inputs_sha256=INPUTS, version="1.0", program_sha256=sha(HERE/"program.sha256"),
                   scope="US_SYNTHETIC_PROOFS", annual_path="STOP", market_proof="UNKNOWN",
                   command_readiness="UNKNOWN", execution="NOT_RUN", searches=0, refinements=0)
    try:
        verify_inputs(root)
        cases, stats, counts, changes, proofs, plans, direction = study()
        text = section(counts, stats, direction)
    except C.Reject as exc:
        save(out/"summary.json", dict(summary, status=exc.body["status"], issues=[exc.body]))
        return 1
    for name, rows in (("cases", cases), ("continuous", stats), ("lots", counts), ("mutations", changes)):
        with (out / (name+".csv")).open("w", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
    save(out/"plans.json", plans)
    save(out/"moving_capital.json", direction)
    save(out/"analytical.json", proofs)
    save(out/"summary.json", dict(summary, status="OK", issues=[],
                                  results={s: sum(r["status"] == s for r in cases)
                                           for s in ("OK", "UNKNOWN", "STOP")},
                                  continuous_modes=len(stats), targets=len(counts), mutations=len(changes)))
    (out/"section.md").write_text(text)
    hashes = "".join(f"{sha(f)}  {f.name}\n" for f in sorted(out.iterdir()))
    (out/"sha256.txt").write_text(hashes)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(Path(sys.argv[1]), Path(sys.argv[2])))
