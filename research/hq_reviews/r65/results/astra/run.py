"""Воспроизводимый набор статических доказательств, без обращения к рыночным задачам"""

import csv
from decimal import Decimal, localcontext
from fractions import Fraction as Q
import hashlib
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
if __name__ == "__main__":
    sys.path.insert(0, str(HERE))

from adapter import evaluate, geo

BASE = "85557f0cc3d5abcc589ed5a80bad921c8706eb90"
INPUTS = "4efac889d0fb543f9e5de0b97773934d8158d9bac2ce10922dcd3fae7c34eab8"


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify(root):
    pin = HERE / "inputs.sha256"
    geo.require(sha(pin) == INPUTS, "INVENTORY")
    for line in pin.read_text().splitlines():
        digest, key = line.split("  ")
        geo.require((root / key).is_file(), "MISSING/" + key, "UNKNOWN")
        geo.require(sha(root / key) == digest, "DIGEST/" + key)


def transfer(item, result, space) -> dict:
    w, c, e = item["point"], item["c"], item["e"]
    step = Q(1, 100)
    column, = space.columns
    direction = tuple(v/column[8] for v in column)
    frozen = tuple(Q((i == 8) - (i == 9)) for i in range(17))
    rows = item["returns"]
    gross = [w[0] + geo.dot(row, w[1:]) for row in rows]
    q, g = geo.averages(rows, gross)

    def changes(d):
        new = tuple(a + step*b for a, b in zip(w, d))
        a = 1 - geo.F*(e + sum(abs(v - old) for v, old in zip(new[1:], c)))
        return dict(direction=d, point=new, derivative=geo.dot((q, *g), d),
                    budget_error=new[0] - a, cap_excess=max(new[1:]) - geo.U*a,
                    total_excess=sum(new[1:]) - geo.V*a, capital_delta=new[0] - w[0],
                    recomputed_capital=a)

    good, bad = changes(direction), changes(frozen)
    geo.primal(good["point"], c, e, item["face"])
    geo.require(direction[0] == -2*geo.F/(1 + Q(3, 5)*geo.F), "CAPITAL_SLOPE")
    geo.require(good["derivative"] == 0 and bad["derivative"] == 2*result["dual"].h, "SLOPE")
    geo.require(bad["budget_error"] == 2*geo.F*step, "FROZEN_ERROR")
    return dict(case="mixed_active", nav_usd=100000, step=step, point=w, frozen=bad, joint=good)


def witness(item, result, space):
    doc = dict(c=item["c"], e=item["e"], face=item["face"]._asdict(),
               point=item["point"], central_returns=item["returns"][-1],
               origin=space.origin, free=space.free, columns=space.columns,
               dependent=space.dependent, conflict=space.conflict)
    if "center" in result:
        local = geo.pullback(space, result["center"], item["returns"])
        doc.update(center=result["center"], gradient=local["gradient"], hessian=local["hessian"],
                   gross_min=min(local["gross"]))
    if "dual" in result:
        doc["dual"] = result["dual"]._asdict()
    return doc


def counterexample(name, item) -> dict:
    """Явный свидетель сбоя, без изменения исходного примера"""
    w, rows = item["point"], item["returns"]
    if name == "incompatible":
        return dict(case=name, budget_A=1 - geo.F*item["e"], cap_hold_A=1,
                    contradiction=geo.F*item["e"])
    step = Q(1, 100)
    if name == "flat_direction":
        other = (w[0], w[1]+step, w[2]-step, *w[3:])
        geo.primal(other, item["c"], item["e"], item["face"])
    elif name == "profitable_escape":
        other = (1-geo.F*step, step, *([Q(0)]*15))
    elif name == "negative_cap_dual":
        other = (Q(1), *([Q(0)]*16))
    else:
        raise geo.Refusal("UNEXPECTED_CASE/" + name)
    capital, *positions = other
    c, e = item["c"], item["e"]
    turnover = e + sum(abs(v - old) for v, old in zip(positions, c))
    geo.require(capital + geo.F*turnover == 1 and 0 <= min(positions)
                and max(positions) <= geo.U*capital and sum(positions) <= geo.V*capital,
                "COUNTEREXAMPLE_PRIMAL")
    delta = [capital - w[0] + geo.dot(row, positions) - geo.dot(row, w[1:]) for row in rows]
    same = name == "flat_direction"
    geo.require(other != w and (not any(delta) if same else min(delta) > 0),
                "COUNTEREXAMPLE_GROSS")
    return dict(case=name, other=other, min_delta_gross=min(delta), max_delta_gross=max(delta),
                conclusion="SAME_GROSS" if same else "STRICT_IMPROVEMENT")


def study():
    coverage, proofs, movement = [], {}, {}
    for name, item, result in evaluate():
        face = item["face"]
        space = geo.basis(item["c"], item["e"], face)
        internal = [s for i, s in enumerate(face.sign) if not face.cap[i] and not face.low[i]]
        coverage.append(dict(case=name, status=result["status"], reason=result["reason"],
                             rank=result["rank"], augmented=result["augmented"],
                             dimension=space.dimension if not space.conflict else "NA",
                             redundant=len(space.dependent), total=face.total,
                             interior_buy=internal.count(1), interior_sell=internal.count(-1),
                             caps=sum(face.cap), cap_hold=sum(t and not s for t, s in zip(face.cap, face.sign)),
                             stationary=result.get("stationary", "NA"),
                             projected_rank=result.get("projected_rank", "NA"),
                             scenario_rank=result.get("scenario_rank", "NOT_CHECKED"),
                             kkt=result["kkt"], unique=result["unique"], lots=result["lots"]))
        proofs[name] = witness(item, result, space)
        if result["status"] != "OK":
            proofs[name]["counterexample"] = counterexample(name, item)
        if name == "mixed_active":
            movement = transfer(item, result, space)
    return coverage, proofs, movement


def number(x, places=6):
    with localcontext() as ctx:
        ctx.prec = 40
        return f"{Decimal(x.numerator)/Decimal(x.denominator):.{places}f}".replace(".", ",")


def section(coverage, movement):
    by_name = {r["case"]: r for r in coverage}
    descriptions = {
        "mixed_active": "Семь потолков, покупка и продажа внутри границ",
        "sell_only": "Десять внутренних продаж, покупок нет",
        "inactive_total": "Общий лимит со свободным остатком",
        "hold_at_cap": "Удержание совпало с потолком, общий лимит исчерпан",
        "eight_caps": "Восемь потолков, общая строка зависима",
        "flat_direction": "Два взаимозаменяемых выпуска",
        "profitable_escape": "Нулевой портфель с выгодным выходом из грани",
        "incompatible": "Противоречие бюджета и удержания на потолке",
    }
    table = []
    for key, title in descriptions.items():
        row = by_name[key]
        dim = row["dimension"] if row["dimension"] != "NA" else "нет решения"
        verdict = {"flat_direction": "Максимум не единственный",
                   "profitable_escape": "Есть улучшение",
                   "incompatible": "Грань пуста"}.get(key, "Единственный максимум")
        geo.require((row["status"] == "OK") == (verdict == "Единственный максимум"), key)
        table.append(f'| {title} | {row["rank"]} | {dim} | {verdict} |')
    body = "\n".join(table)
    nav = movement["nav_usd"]
    bad, good = movement["frozen"], movement["joint"]
    return f"""## Как комиссия меняет допустимое перераспределение акций

Если комиссия взимается с оборота, перенос одной и той же суммы между бумагами может уменьшить доступный капитал. Для критерия Келли это меняет и допустимые доли, и производную ожидаемого логарифма. Проверка на вымышленных точных данных отделяет эту математическую причину от качества прогноза и доходности торговой стратегии

Пусть капитал до пересмотра равен 100 000 USD, комиссия составляет 3 базисных пункта с каждой стороны. Семь выпусков достигли предела по 10% капитала после комиссии. Еще два выпуска занимают по 5%, один докупается, другой продается. Всего в акциях находится 80% капитала. Остальные семь выпусков имеют нулевой вес

**Альтернативное допущение** состоит в том, что активный лимит акций фиксирует и капитал. Если увеличить покупку на 1 000 USD и одновременно продать дополнительно на 1 000 USD, стоимость акций при прежних ценах сохранится. Но оборот вырастет на 2 000 USD. При прежнем капитале не хватает {number(nav * bad["budget_error"], 2)} USD на комиссию. После ее списания каждая из семи позиций превысит потолок на {number(nav * bad["cap_excess"], 2)} USD, а все акции вместе превысят общий лимит на {number(nav * bad["total_excess"], 2)} USD

| Изменение, USD | При неизменном капитале | С учетом комиссии и лимитов |
|---|---:|---:|
| Покупаемая бумага | +1 000 | +1 000 |
| Продаваемая бумага | -1 000 | {number(nav * movement["step"] * good["direction"][9])} |
| Каждая из семи позиций на потолке | 0 | {number(nav * movement["step"] * good["direction"][1])} |
| Капитал в уравнениях | 0 | {number(nav * good["capital_delta"])} |

Второй расчет одновременно уменьшает семь предельных позиций. Это сокращает планировавшиеся покупки и немного снижает дополнительную комиссию. При ошибочном переносе производная ожидаемого логарифмического роста по доле дополнительной покупки равна +{number(bad["derivative"], 9)}. Можно ошибочно заключить, что долю выгодно нарастить. В допустимом направлении производная в той же точке равна нулю, а вторая производная отрицательна. При перераспределении только между внутренними покупками или только между внутренними продажами на активной общей границе прежнее допущение о постоянном капитале сохраняет силу

### Достаточно ли проверить один набор равенств

Для 16 выпусков неизвестны 16 долей от исходной стоимости и оставшийся после комиссии капитал. На заданной грани число свободных направлений равно 17 минус ранг совместных равенств, если они совместны. В таблице приведены примеры с 60 равновероятными сценариями. Максимум относится к непрерывному вложению и подтверждается проверкой исходных ограничений, условий оптимальности и единственности

| Структура | Ранг | Свободных направлений | Вывод |
|---|---:|---:|---|
{body}

При восьми предельных позициях суммарное ограничение повторяет то, что уже следует из отдельных потолков и нулей. Такую строку можно исключить из вычисления базиса, сохранив ее в проверке исходных ограничений. Напротив, нулевая размерность сама по себе не доказывает оптимальность. Например, в точке без акций равенства удержания запрещают любое движение. Если доходность первой акции во всех сценариях не ниже 0,5% при комиссии 0,03%, небольшая покупка улучшит результат во всех сценариях

Единая система устраняет необходимость в отдельном правиле для каждой комбинации направлений. Открытым остается переход от точного непрерывного доказательства к надежной проверке численного свидетельства и единому целому количеству акций. Из этих примеров нельзя заключить, что следующий рыночный портфель найден или что годовое сравнение завершено
"""


def save(path, doc):
    path.write_text(json.dumps(doc, default=str, ensure_ascii=False, indent=2, sort_keys=True) + "\n")


def main(root, out):
    out.mkdir(parents=True, exist_ok=False)
    summary = dict(base=BASE, version="1.0", inputs_sha256=INPUTS, scope="US_EXACT_SYNTHETIC",
                   annual_path="STOP", market_proof="UNKNOWN", lots="UNKNOWN",
                   historical_commands={"13": "H_OK", "14": "B_UNKNOWN"},
                   searches=0, numerical_refinements=0, real_accounts=0)
    try:
        verify(root)
        coverage, proofs, movement = study()
        text = section(coverage, movement)
    except geo.Refusal as exc:
        save(out / "summary.json", dict(summary, status=exc.status, reason=exc.key))
        return 1
    counts = {s: sum(r["status"] == s for r in coverage) for s in ("OK", "UNKNOWN", "STOP")}
    with (out / "coverage.csv").open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(coverage[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(coverage)
    save(out / "summary.json", dict(summary, status="OK", cases=counts, evaluation="NOT_MARKET"))
    save(out / "witnesses.json", proofs)
    save(out / "transfer.json", movement)
    (out / "section.md").write_text(text)
    hashes = "".join(f"{sha(f)}  {f.name}\n" for f in sorted(out.iterdir()))
    (out / "sha256.txt").write_text(hashes)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(Path(sys.argv[1]), Path(sys.argv[2])))
