"""Запрос архивного состояния точной метки с отсечением по закрытию"""

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from api import window
from r126 import feed


INCLUDE = ("early", "funds")
FIELDS = feed.tape.FIELDS
EARLY_FIELDS = FIELDS[-3:]


def _single_base(frame, ticker):
    rows = [row for row in frame["base"] if row["ticker"] == ticker]
    if len(rows) > 1 or (rows and rows[0]["day"] != frame["day"]):
        raise ValueError(f"Конфликт состава {frame['day']} {ticker}")
    return rows[0] if rows else None


def _fields(base, extra, permno):
    values = base["values"]
    if set(values) != set(FIELDS):
        raise ValueError(f"Неверный перечень полей {base['day']} {base['ticker']}")
    known = {name for name in FIELDS if values[name] is not None}
    available = known.copy()
    if permno is not None:
        for row in extra:
            for field in FIELDS:
                if row["values"][field] is None:
                    continue
                if row["source"] == "early":
                    admissible = field in EARLY_FIELDS
                elif row["source"] in ("verified", "yahoo"):
                    admissible = (
                        row["ok253"] is True if field not in EARLY_FIELDS else
                        row["ok64"] is True if field == "atr_14_pct" else True
                    )
                else:
                    admissible = False
                if admissible:
                    available.add(field)
    return [name for name in FIELDS if name in known], [name for name in FIELDS if name in available]


def _early(frame, ticker, permno, first_session):
    candidates = []
    matches = [row for row in frame["early"] if row["ticker"] == ticker]
    sources = Counter(row["source"] for row in matches)
    for row in matches:
        source = row["source"]
        if source not in ("kibot", "yahoo") or sources[source] != 1:
            raise ValueError(f"Конфликт раннего источника {frame['day']} {ticker}")
        if permno is None or row["permno"] != permno:
            reason = "NO_DATED_MATCH"
        elif first_session is None or row["first_session"] != first_session:
            reason = "WRONG_START"
        elif row["count"] != 253 or row["agrees"] is not True:
            reason = "INCOMPLETE_OR_UNVERIFIED"
        else:
            reason = "OK"
        candidates.append({"source": source, "status": "OK" if reason == "OK" else "UNKNOWN", "reason": reason})
    candidates.sort(key=lambda row: row["source"])
    ready = any(row["status"] == "OK" for row in candidates)
    return {"status": "OK" if ready else "UNKNOWN", "candidates": candidates}


def _funds(frame, ticker, first_session):
    matches = [row for row in frame["funds"] if row["ticker"] == ticker]
    if not matches:
        reason = "NO_EXACT_TICKER"
    elif len(matches) != 1:
        reason = "AMBIGUOUS_TICKER"
    else:
        row = matches[0]
        key = row["security_id"]
        if not isinstance(key, str) or not key or sum(item["security_id"] == key for item in frame["funds"]) != 1:
            reason = "AMBIGUOUS_SECURITY"
        elif first_session is None or row["first_session"] != first_session:
            reason = "WRONG_START"
        elif row["count"] != 253:
            reason = "INCOMPLETE"
        else:
            reason = "OK"
    return {"status": "OK" if reason == "OK" else "UNKNOWN", "matches": len(matches), "reason": reason}


def snapshot(frame, ticker, first_session) -> dict:
    """Сохранить доступные статусы и названия полей без публикации значений"""
    day = frame["day"]
    base = _single_base(frame, ticker)
    events = [
        {"day": event["day"], "kind": event["kind"], "state": event["state"]}
        for event in frame["events"] if event["ticker"] == ticker
    ]
    if any(event["day"] > day for event in events):
        raise ValueError(f"Событие позже закрытия {day} {ticker}")
    result = {"day": day, "ticker": ticker, "first_session": first_session, "events": events}
    if base is None:
        return dict(
            result, membership="OUTSIDE", observed=None, base_fields=[], available_fields=[],
            early={"status": "UNKNOWN", "candidates": []},
            funds={"status": "UNKNOWN", "matches": None, "reason": "OUTSIDE"},
        )

    extra = [row for row in frame["extra"] if row["ticker"] == ticker]
    if type(base["observed"]) is not bool or any(row["day"] != day for row in extra):
        raise ValueError(f"Ошибочная дата дополнения или observed {day} {ticker}")
    ids = {row["id"] for row in extra}
    permno = next(iter(ids)) if len(ids) == 1 and all(isinstance(key, str) and key for key in ids) else None
    known, available = _fields(base, extra, permno)
    return dict(
        result, membership="PRESENT", observed=base["observed"], base_fields=known, available_fields=available,
        early=_early(frame, ticker, permno, first_session), funds=_funds(frame, ticker, first_session),
    )


def snapshots(asof, root, ticker, days, sessions, first):
    """Читать только запрошенный префикс через допущенную ролью ленту"""
    expected = days[days.index(first):]
    starts253 = dict(zip(sessions[252:], sessions[:-252], strict=True))
    frames = feed.frames(asof, root, include=INCLUDE, first=first)
    for day, frame in zip(expected, frames, strict=True):
        if frame["day"] != day or day > asof:
            raise ValueError(f"Срез не соответствует календарю запроса {day}")
        yield day, snapshot(frame, ticker, starts253.get(day))


def transition(before, after):
    return {
        ("PRESENT", "PRESENT"): "RETAINED",
        ("PRESENT", "OUTSIDE"): "EXITED",
        ("OUTSIDE", "PRESENT"): "ENTERED",
        ("OUTSIDE", "OUTSIDE"): "OUTSIDE",
    }[(before["membership"], after["membership"])]


def decision_view(schedule, known):
    asof = schedule["asof"]
    pairs = []
    for bounds in schedule["pairs"]:
        start, end = known[bounds["start"]], known[bounds["end"]]
        pairs.append(dict(
            bounds, start_state=start, end_membership=end["membership"], end_observed=end["observed"],
            transition=transition(start, end), end_events=end["events"],
        ))
    signal = known[asof]
    return {
        "mode": "DECISION_INPUT", "asof": asof, "signal_first_session": schedule["signal_first_session"],
        "signal": signal, "signal_transition": transition(known[pairs[-1]["end"]], signal),
        "pairs": pairs, "historical_availability": "UNKNOWN", "market_use": "STOP",
    }


def decision(asof, root, ticker):
    if not feed.FIRST <= asof <= feed.LAST:
        raise ValueError("Дата вне 300 сигналов, декабрь 2021 доступен в режиме state")
    days, sessions = feed.dates(asof), feed.sessions(asof)
    schedule = window(asof, days, sessions)
    known = dict(snapshots(asof, root, ticker, days, sessions, schedule["pairs"][0]["start"]))
    return decision_view(schedule, known)


def final_state(asof, root, ticker):
    if asof != feed.END:
        raise ValueError("Режим state принимает последнее оценочное закрытие 31.12.2021")
    days, sessions = feed.dates(asof), feed.sessions(asof)
    known = dict(snapshots(asof, root, ticker, days, sessions, feed.LAST))
    return {
        "mode": "EVALUATION_ONLY", "asof": asof, "last_signal": feed.LAST,
        "state": known[asof], "transition": transition(known[feed.LAST], known[asof]),
        "sessions_after_last_signal": sum(day > feed.LAST for day in sessions),
        "account_valuation": "STOP", "historical_availability": "UNKNOWN",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("decision", "state"))
    parser.add_argument("asof")
    parser.add_argument("ticker")
    parser.add_argument("data", type=Path)
    args = parser.parse_args()
    try:
        if not args.ticker:
            raise ValueError("Нужна точная архивная метка")
        lookup = decision if args.mode == "decision" else final_state
        result = lookup(args.asof, args.data, args.ticker)
    except OSError:
        raise SystemExit("STOP - нет доступа к файлам задачи") from None
    except ValueError as error:
        raise SystemExit(f"STOP - {error}") from None
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
