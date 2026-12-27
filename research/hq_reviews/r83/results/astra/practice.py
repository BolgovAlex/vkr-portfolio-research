"""Изолированные пробы на первых двух вымышленных сигналах каждого старта"""

from copy import deepcopy
from fractions import Fraction as Q
from pathlib import Path
from tempfile import TemporaryDirectory

import adapter
import counterexample as example


def check(ok, label):
    if not ok:
        raise ValueError(label)


def fixture(data, model, number, kernel) -> dict:
    """На втором сигнале берем количества из предыдущей ручной цели, выплата еще в правах"""
    check(data["label"] == "SYNTHETIC" and number in (0, 1), "fixture")
    dates = sorted(data["signals"])
    signal = dates[number]
    window = data["signals"][signal]
    doc = adapter._r82.teaching_document(data["template"], window["active"], signal, model)
    held = {}
    if number:
        prev = data["signals"][dates[0]]["targets"]
        held = {code: entry["shares"] for code, entry in prev.items() if entry["shares"]}
        check(sorted(held.values()) == list(range(1, 17)), "first manual quantities")
    state = dict(model=model, signal=signal, nav_usd="100003.592000" if number else "100000.000000",
                 settled_usd="98639.592000" if number else "100000.000000",
                 unsettled_usd="0.000000", rights_usd="4.000000" if number else "0.000000")
    holdings, quotes = [], []
    for code in doc["ids"]+sorted(set(held)-set(doc["ids"])):
        check(window["marks_cents"][code] == 1000 and code.startswith("CUSIP.ZZ"), "synthetic mark")
        holdings.append(dict(model=model, signal=signal, security_id=code,
                             held_shares=str(held.get(code, 0)), mark_usd="10.00"))
        quotes.append(dict(signal=signal, security_id=code, active=str(int(code in doc["ids"])),
                           signal_at_utc=signal+"T23:00:00+00:00", next_session=window["next_session"],
                           mark_usd="10.00"))
    matrices = kernel.scenarios.matrices((model, signal), doc)
    return dict(year=data["year"], model=model, signal=signal, date=signal, synthetic=True, op="stage",
                state=state, holdings=holdings, quotes=quotes, forecast=doc,
                matrix_sha256={k: v["sha256"] for k, v in matrices.items()})


def no_exit(req):
    # Самостоятельный вариант входа с нулем выбывшей акции и той же стоимостью
    check(req["quotes"][-1]["active"] == "0" and req["holdings"][-1]["held_shares"] == "1", "outside")
    return dict(req, holdings=req["holdings"][:-1], quotes=req["quotes"][:-1],
                state=dict(req["state"], settled_usd="98649.592000"))


def probe(rows, req, response, case, condition, expected, plan="", affected="") -> dict:
    key = "/".join(req[k] for k in ("year", "signal", "model"))
    check(response["status"] == expected, (key, case, condition, response.get("issues")))
    if expected == "OK":
        issue = dict(key=key, reason="")
    else:
        check(set(response) == {"status", "issues"} and len(response["issues"]) == 1, key)
        issue = response["issues"][0]
        check(issue["key"] and issue["reason"], key)
    row = dict(case=case, year=req["year"], model=req["model"], signal=req["signal"],
               date=req["date"], op=req["op"], key=issue["key"], condition=condition,
               status=expected, reason=issue["reason"], last_confirmed=req.get("state", {}).get("signal", ""),
               affected=affected, plan_sha256=plan)
    rows.append(row)
    return row


def manual_file(path, req, targets, kernel):
    # Только ручные цели из учебной записи, без файлов свидетельства
    fields = kernel.common.TARGET
    records = [dict(zip(fields, (req["model"], req["signal"], k, v["rule"], str(v["shares"])), strict=True))
               for k, v in targets.items()]
    out = path/"out"
    out.mkdir()
    (out/"targets.csv").write_bytes(kernel.common.table(fields, records))


def plan(req, kernel, boundaries, targets=None, other=None):
    original = deepcopy(req)
    with TemporaryDirectory() as tmp:
        path = Path(tmp)/"stage"
        res = adapter.process(req, path)
        check(res["status"] == "OK" and req == original, "stage")
        pin = res["files"]["plan.json"]
        task = kernel.task.read_task(path, pin)
        check(task.ids == req["forecast"]["ids"] and task.key == (req["model"], req["signal"])
              and task.nav == Q(req["state"]["nav_usd"]), "source")
        for r in req["holdings"]:
            check(task.positions[r["security_id"]] == (int(r["held_shares"]), Q(r["mark_usd"])), "positions")
        if other is not None:
            wrong = dict(other, op="verify")
            failure = probe(boundaries, wrong, adapter.process(wrong, path), "evidence",
                            "other_date_same_matrix", "STOP", pin, req["signal"])
            check(failure["reason"] == "plan digest", "stage date")
        if targets is not None:
            probe(boundaries, req, res, "evidence", "own_stage", "OK", pin)
            v = dict(req, op="verify")
            absent = probe(boundaries, v, adapter.process(v, path), "evidence", "no_result", "STOP", pin)
            check(absent["reason"] == "NO_EXECUTION", "missing evidence")
            wrong = dict(no_exit(req), op="verify")
            failure = probe(boundaries, wrong, adapter.process(wrong, path), "evidence",
                            "other_position_same_nav", "STOP", pin, req["holdings"][-1]["security_id"])
            check(failure["reason"] == "plan digest", "stage identity")
            manual_file(path, req, targets, kernel)
            probe(boundaries, v, adapter.process(v, path), "evidence", "manual_target_only", "STOP", pin)
        return res, task


def reject(rows, req, case, condition, expected="STOP", affected=""):
    with TemporaryDirectory() as temp:
        path = Path(temp)/"stage"
        row = probe(rows, req, adapter.process(req, path), case, condition, expected, affected=affected)
        check(not list(path.parent.iterdir()), "partial output")
        return row


def plan_record(req, res, task, variant):
    quotes = req["quotes"]
    held = [q["security_id"] for q in quotes if q["active"] == "0"]
    return dict(year=req["year"], signal=req["signal"], model=req["model"], variant=variant,
                codes=len(task.ids), holdings=len(task.positions), first=task.ids[0],
                outside=held[0] if held else "", outside_shares=task.positions[held[0]][0] if held else 0,
                nav_usd=req["state"]["nav_usd"], settled_usd=req["state"]["settled_usd"],
                rights_usd=req["state"]["rights_usd"], last_train_exit=req["forecast"]["last_train_exit"],
                **req["matrix_sha256"], request_sha256=task.source["request_sha256"],
                plan_sha256=res["files"]["plan.json"])


def experiments(data, model, kernel, rows, plans, counts):
    first, req = (fixture(data, model, i, kernel) for i in (0, 1))
    outside = req["holdings"][-1]["security_id"]
    start, opening = plan(first, kernel, rows, other=req)
    targets = data["signals"][req["signal"]]["targets"]
    res, task = plan(req, kernel, rows, targets)
    pin = res["files"]["plan.json"]
    plans.extend([plan_record(first, start, opening, "opening"), plan_record(req, res, task, "held")])
    check(opening.ids != task.ids and first["matrix_sha256"] == req["matrix_sha256"]
          and start["files"]["plan.json"] != pin, "same numbers on different dates")

    def control(case, condition, affected=""):
        probe(rows, req, res, case, condition, "OK", pin, affected)

    control("date", "own_snapshot")
    reject(rows, dict(req, forecast=first["forecast"]), "date", "previous_snapshot_same_hash")
    control("cutoff", "last_exit_before_signal")
    bad = deepcopy(req)
    bad["forecast"]["last_train_exit"] = bad["signal"]
    bad["forecast"]["intervals"][-1][2] = bad["signal"]
    reject(rows, bad, "cutoff", "last_exit_on_signal")
    try:
        kernel.scenarios.matrices((model, bad["signal"]), bad["forecast"])
    except kernel.common.Reject as err:
        check(err.body["reason"] == "training cutoff", "training guard")
    else:
        raise ValueError("training cutoff")

    control("labels", "original_mapping")
    bad = deepcopy(req)
    ids = bad["forecast"]["ids"]
    ids[0], ids[1] = ids[1], ids[0]
    for field in ("holdings", "quotes"):
        records = bad[field]
        records[0], records[1] = records[1], records[0]
    # Числа и их хеши не чувствительны к перестановке подписей. В задаче проверяется также документ
    kernel.task.forecast((model, req["signal"]), bad["forecast"], req["matrix_sha256"])
    reject(rows, bad, "labels", "two_labels_swapped", affected="|".join(ids[:2]))

    control("forecast", "only_own_method")
    reject(rows, {k: v for k, v in req.items() if k != "forecast"}, "forecast", "own_absent", "UNKNOWN")
    control("state", "own_state")
    reject(rows, {k: v for k, v in req.items() if k != "state"}, "state", "state_absent", "UNKNOWN")
    zero = no_exit(req)
    clear, zero_task = plan(zero, kernel, rows)
    clear_pin = clear["files"]["plan.json"]
    plans.append(plan_record(zero, clear, zero_task, "zero"))
    check(zero_task.nav == task.nav and clear_pin != pin and outside not in zero_task.positions, "outside key")
    probe(rows, zero, clear, "outside_mark", "no_position_no_mark", "OK", clear_pin, outside)
    control("outside_mark", "one_share_with_mark", outside)
    reject(rows, dict(req, quotes=req["quotes"][:-1]), "outside_mark", "one_share_no_mark",
           affected=outside)
    reject(rows, dict(req, quotes=req["quotes"][:-1], holdings=req["holdings"][:-1]),
           "outside_mark", "position_and_mark_deleted_same_balance", affected=outside)

    # Вариант того же NAV, где деньги были доступны до сигнала, а не только на его закрытии
    earlier = dict(req, state=dict(req["state"], settled_usd="98643.592000", rights_usd="0.000000"))
    early, early_task = plan(earlier, kernel, rows)
    early_pin = early["files"]["plan.json"]
    check(early_task.nav == task.nav and early_pin != pin, "cash and rights")
    control("payment", "at_close_in_rights")
    probe(rows, earlier, early, "payment", "already_available", "OK", early_pin)
    plans.append(plan_record(earlier, early, early_task, "available"))
    both = dict(req, state=dict(req["state"], settled_usd="98643.592000"))
    reject(rows, both, "payment", "double_count")

    # Независимая книга проходит от собственного входа после отказа
    other = "B" if model == "H" else "H"
    neighbor = fixture(data, other, 1, kernel)
    reject(rows, {k: v for k, v in req.items() if k != "forecast"}, "independent", "own_missing",
           "UNKNOWN", model)
    other_response, _ = plan(neighbor, kernel, rows)
    probe(rows, neighbor, other_response, "independent", "own_forecast_after_other_failed",
          "OK", other_response["files"]["plan.json"], model)
    repeat, _ = plan(req, kernel, rows)
    check(res == repeat, "call order")
    for mode in ("separate", "once"):
        counts.append(example.compare(f"{data['year']}/{req['signal']}/{model}", mode,
                                      task.matrices[mode]["rows"], example.BASKET))


def exercise(data_by_year):
    kernel = adapter._r82.program().kernel
    rows, plans, counts = [], [], example.toy()
    for data in data_by_year:
        for model in ("H", "B"):
            experiments(data, model, kernel, rows, plans, counts)
    check(len(plans) == len({p["plan_sha256"] for p in plans}) == 16, "isolated plans")
    return rows, plans, counts
