"""Вымышленные примеры передачи отдельных и совместных событий, без рыночной ленты"""
from copy import deepcopy
from importlib.util import spec_from_file_location, module_from_spec
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = spec_from_file_location("controls_calendar", HERE.parent/"r64/practice.py")
practice = module_from_spec(spec)
spec.loader.exec_module(practice)


class Example(practice.Example):
    """Три совместных изменения в середине окна. Никаких изменений на дне подачи"""

    def __init__(self):
        super().__init__()
        self.cases = {}
        for month, number, rate, delay in ((0,1,"0.35",5),(5,16,"0.78",25),(11,3,"0.42",None)):
            window = self.windows[month]
            signal = window["signal"]
            day = window["days"][4]
            sid = practice.IDS[number]
            pay = self.days[self.days.index(day)+delay] if delay else "2021-01-08"
            actions,quotes = super().session(signal,day)
            if actions["events"] or quotes["execution"] or quotes["settlement"]:
                raise ValueError(day)
            price = next(row for row in quotes["closes"] if row["security_id"] == sid)
            observed = price["source_close_usd"]
            price.update(cash_failure="true",admissible="UNKNOWN",admissible_close_usd="",reason="CASH_FAILURE")
            event = dict(signal=signal,date=day,security_id=sid,event_type="dividends",
                         source_status="unresolved_cash_amount_or_payment",cash_failure="True",
                         basis_failure="False",cash_per_share_usd="",scheduled_date="",usability="STOP")
            self.cases[day] = dict(scope="SYNTHETIC_ONLY",signal=signal,date=day,security_id=sid,
                original=dict(event=event,close=price),
                changes=dict(event=dict(cash_per_share_usd=rate,scheduled_date=pay,usability="CONDITIONAL",
                                         source_status="cash_amount_and_payable_supported",cash_failure="False"),
                             close=dict(cash_failure="false",admissible="OK",admissible_close_usd=observed,reason="")))

    def inputs(self, signal, day):
        actions,prices = super().session(signal,day)
        pair = deepcopy(self.cases.get(day))
        if pair:
            sid = pair["security_id"]
            if signal != pair["signal"]:
                raise ValueError(signal)
            next(r for r in actions["coverage"] if r["security_id"]==sid).update(
                event_rows="1",source_observation="REPORTED")
            actions["events"].append(deepcopy(pair["original"]["event"]))
            i, = [j for j,r in enumerate(prices["closes"]) if r["security_id"]==sid]
            prices["closes"][i] = deepcopy(pair["original"]["close"])
        return actions,prices,pair
