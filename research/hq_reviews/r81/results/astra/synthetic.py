"""Только учебные данные. Общий формат на границе с подготовкой состояния"""

from copy import deepcopy
from fractions import Fraction as Q
from pathlib import Path
from tempfile import TemporaryDirectory

import adapter as ad


def usd(x, digits):
    ad.check(type(x) is int and x >= 0, "USD", "integer units")
    a, b = divmod(x, 10**digits)
    return f"{a}.{b:0{digits}d}"


def artificial(root):
    kernel = ad.program(root).kernel
    source = ad.R81+"/shared/artificial.json"
    ad.checked(root, source, ad.inventory()[source])
    cases = kernel.common.read_json(root/source)
    ad.check(len(cases) == 2 and all(r["label"] == "SYNTHETIC" for r in cases), source, "examples")
    return cases


def request_from(case, model, kernel):
    """Формируем только вход решения. Условия после сигнала не нужны"""
    ad.check(case["label"] == "SYNTHETIC", "label", "SYNTHETIC only")
    acc, signal = case["account"], case["signal"]
    doc = deepcopy(case["document"])
    method = kernel.common.MODELS[model]
    doc["forecasts"] = {method: doc["forecasts"][method]}
    ad.check(acc["date"] == doc["signal"] == signal, "signal", "one date")
    sums = {field: sum(r["amount_micro"] for r in acc[field]) for field in ("unsettled", "rights")}
    state = dict(model=model, signal=signal, nav_usd=usd(acc["nav_micro"], 6),
                 settled_usd=usd(acc["cash_micro"], 6), unsettled_usd=usd(sums["unsettled"], 6),
                 rights_usd=usd(sums["rights"], 6))
    holdings, quotes = [], []
    ordered = doc["ids"]+sorted(set(acc["stock"])-set(doc["ids"]))
    ad.check(ordered == case["ids"] and set(ordered) == set(case["marks_cents"]), "ids", "ordered marks")
    for code in ordered:
        cents = case["marks_cents"][code]
        if code in acc["stock"]:
            ad.check(cents == acc["marks_cents"][code], code, "incoming mark")
        mark = usd(cents, 2)
        holdings.append(dict(model=model, signal=signal, security_id=code,
                             held_shares=str(acc["stock"].get(code, 0)), mark_usd=mark))
        quotes.append(dict(signal=signal, security_id=code, active=str(int(code in doc["ids"])),
                           signal_at_utc=signal+"T23:00:00+00:00", next_session=case["date"], mark_usd=mark))
    matrices = kernel.scenarios.matrices((model, signal), doc)
    hashes = {m: v["sha256"] for m, v in matrices.items()}
    return dict(op="stage", year=case["year"], model=model, signal=signal, date=signal, synthetic=True,
                state=state, holdings=holdings, quotes=quotes, forecast=doc, matrix_sha256=hashes)


def for_start(req, year, window):
    """Переносим только датировку пустого учебного счета, история остается в прошлом"""
    r = deepcopy(req)
    signal = window["signal"]
    r.update(year=year, signal=signal, date=signal)
    r["state"]["signal"] = r["forecast"]["signal"] = signal
    for q, h in zip(r["quotes"], r["holdings"], strict=True):
        q.update(signal=signal, signal_at_utc=signal+"T23:00:00+00:00", next_session=window["next_session"])
        h.update(signal=signal)
    return r


def bad_cases(req):
    def edit(*path):
        r = deepcopy(req)
        target = r
        for k in path[:-2]:
            target = target[k]
        target[path[-2]] = path[-1]
        return r

    yield "date_after_signal", edit("date", req["quotes"][0]["next_session"])
    yield "wrong_start", edit("year", "2020")
    yield "wrong_next_session", edit("quotes", 0, "next_session", "2019-01-03")
    yield "not_synthetic", edit("synthetic", False)
    yield "amount_bool", edit("state", "nav_usd", True)
    yield "broken_nav", edit("state", "nav_usd", "100000.000001")
    yield "future_training", edit("forecast", "last_train_exit", req["date"])
    yield "matrix_manifest", edit("matrix_sha256", "once", "0"*64)
    yield "other_book", edit("model", "B" if req["model"] == "H" else "H")
    yield "unknown_field", dict(req, prices_cents={})
    for field in ("quotes", "holdings", "ids"):
        r = deepcopy(req)
        seq = r["forecast"]["ids"] if field == "ids" else r[field]
        seq[0], seq[1] = seq[1], seq[0]
        yield "permuted_"+field, r
    yield "no_forecast", {k: v for k, v in req.items() if k != "forecast"}


def record_failure(bucket, label, request, response, wanted="STOP"):
    key = request["year"], request["signal"], request["model"]
    ad.check(set(response) == {"status", "issues"} and response["status"] == wanted
             and response["issues"] and all(set(e) == {"key", "reason"} and e["key"]
                                           and e["reason"] for e in response["issues"]),
             label, str(response["status"]))
    bucket.append(dict(test=label, year=key[0], signal=key[1], model=key[2],
                       op=request["op"], **response))


def check_refusal(probes, label, req, kernel, function, *args):
    try:
        function(*args)
    except kernel.common.Reject as exc:
        body = exc.body
        issue = dict(key="/".join(map(str, body["key"])), reason=body["reason"])
        record_failure(probes, label, req, dict(status=body["status"], issues=[issue]))
        return
    raise ad.Invalid(label, "expected refusal")


def must_stage(req, folder, kernel):
    result = ad.process(req, folder)
    ad.check(result["status"] == "OK", "stage", str(result.get("issues", [])))
    pin = result["files"]["plan.json"]
    ad.check(result["cwd"] == "." and result["argv"] == ["-I", "-B", "-S", "solve.py", pin],
             "stage", "command format")
    observed = {p.relative_to(folder).as_posix(): ad.digest(p.read_bytes())
                for p in folder.rglob("*") if p.is_file()}
    ad.check(observed == result["files"], "stage", "files")
    task = kernel.task.read_task(folder, pin)
    ad.check(task.key == (req["model"], req["date"]) and task.source["matrix_sha256"] == req["matrix_sha256"],
             "stage", "request binding")
    return result


def demonstrate(root):
    old = ad.program(root)
    kernel = old.kernel
    cases = artificial(root)
    windows = ad.schedule(root)
    examples, starts, probes = [], [], []
    with TemporaryDirectory() as work:
        base = Path(work)
        for i, case in enumerate(cases, 1):
            for model in ("H", "B"):
                req = request_from(case, model, kernel)
                original = deepcopy(req)
                folder = base/f"case{i}_{model}"
                result = must_stage(req, folder, kernel)
                ad.check(req == original, "stage", "request changed")
                examples.append(dict(case=i, model=model, op="stage", request=req, response=result))
                verify = dict(req, op="verify")
                record_failure(probes, "no_evidence", verify, ad.process(verify, folder))
                check_refusal(probes, "wrong_plan_pin", req, kernel, kernel.task.read_task,
                              folder, "0"*64)
                check_refusal(probes, "program_manifest", req, kernel, old.check_program,
                              {"kelly/common.py": b"changed"})

                # Отделяем второй прогноз и физически убираем все факты дня исполнения
                stripped = deepcopy(case)
                for k in ("targets", "events", "prices_cents"):
                    del stripped[k]
                other = kernel.common.MODELS["B" if model == "H" else "H"]
                del stripped["document"]["forecasts"][other]
                copy = request_from(stripped, model, kernel)
                ad.check(copy == original and must_stage(copy, base/f"only{i}_{model}", kernel) == result,
                         "stage", "isolation")
                for name, bad in bad_cases(req):
                    target = base/"rejected"
                    record_failure(probes, name, bad, ad.process(bad, target),
                                   "UNKNOWN" if name == "no_forecast" else "STOP")
                    ad.check(not target.exists(), name, "partial stage")
                if i == 2:
                    bad = deepcopy(req)
                    bad["state"].update(rights_usd="0", nav_usd="222")
                    record_failure(probes, "omitted_right", bad, ad.process(bad, base/"rejected"))
                    continue
                for year in ad.YEARS:
                    slot = windows[year, f"{int(year)-1}-12-31"]
                    empty = for_start(req, year, slot)
                    response = must_stage(empty, base/f"{model}_{year}", kernel)
                    fake = deepcopy(empty)
                    fake["holdings"][0]["held_shares"] = "1"
                    fake["state"]["settled_usd"] = "99990.000000"
                    ad.check(Q(fake["state"]["nav_usd"]) == Q(fake["state"]["settled_usd"])
                             +Q(fake["holdings"][0]["mark_usd"]), "probe", "balanced NAV")
                    refused = ad.process(fake, base/"rejected")
                    record_failure(probes, "nonempty_initial", fake, refused)
                    invalid = dict(fake, op="verify")
                    record_failure(probes, "verify_nonempty_initial", invalid, ad.process(invalid, folder))
                    starts.append(dict(year=year, model=model, signal=slot["signal"],
                                       next_session=slot["next_session"], empty=response["status"],
                                       plan_sha256=response["files"]["plan.json"],
                                       balanced_nonempty=refused["status"]))
    return examples, starts, probes
