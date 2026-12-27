"""Время до запуска команды. Не создает задания и не вызывает решатель"""
from pathlib import Path
from unittest.mock import patch, Mock
import json
import sys
import tempfile
import unittest

HQ = Path(__file__).resolve().parents[2]
sys.path.insert(0,str(HQ/"r76/m04"))
import controller as c
from trajectory import decision


def fixture(req,data,work,execute,save):
    # Контракт R60 с перехватом исключения исполнителя и фиксацией фазы
    try:
        execute({})
    except Exception:
        save(dict(kind="decision_stop",phase="execute"))
        return dict(status="STOP")
    raise AssertionError("Unexpected callback")


class Expiry(unittest.TestCase):
    def test_before_callback_return(self):
        for reserved in (False,True):
            with tempfile.TemporaryDirectory() as d:
                home = Path(d)/"mock"
                home.mkdir()
                owner = object.__new__(c.Owner)
                owner.root, owner.clock = Path(d),Mock()
                owner.ledger,owner.start,owner.stop,owner.unchecked=c.Ledger(),"SYNTHETIC",None,True
                calls = [0.01] if reserved else []
                owner.clock.seconds.side_effect=calls+[c.Expired("TIME_STOP")]
                row = owner.ledger.rows[0]
                with (patch.object(c.g,"check_ticket",return_value=home/"decision"),
                      patch.object(c.g.DECISION,"process",side_effect=fixture),
                      patch.object(c.sp,"run",side_effect=AssertionError) as forbidden,
                      self.assertRaises(c.Expired)):
                    decision(None,owner,row,None,{},home)
                forbidden.assert_not_called()
                self.assertEqual(owner.stop,"TIME_STOP")
                self.assertEqual(owner.ledger.pending is not None,reserved)
                report=json.loads((home/"exit.json").read_bytes())
                self.assertFalse(report["launched"])
                self.assertIs(report["reserved"],reserved)

    def test_partial(self):
        for reason in ("TIME_STOP","GLOBAL_STOP"):
            with tempfile.TemporaryDirectory() as d:
                root = Path(d)
                fake = Mock()
                fake.ledger = c.Ledger()
                def result(owner,identity,rows,folder):
                    if identity==("0","year","B"):
                        if reason=="GLOBAL_STOP":
                            raise ValueError("UNCLASSIFIED")
                        raise c.Expired("TIME_STOP")
                    for row in rows:
                        owner.ledger.reserve(row)
                        owner.ledger.finish(row,"VERIFIED")
                    return 70000000000 if identity==("0","year","H") else None
                with (patch.object(c,"Owner",return_value=fake),patch.object(c,"path",side_effect=result),
                      patch.object(c.sp,"run",side_effect=AssertionError) as forbidden):
                    self.assertEqual(c.launch(root),reason)
                forbidden.assert_not_called()
                summary=json.loads((root/"totals.json").read_bytes())
                self.assertEqual(len(summary["entries"]),126)
                self.assertEqual(summary["terminal_micro"]["H"],
                                 [70000000000 if reason=="TIME_STOP" else None,None,None])
                self.assertTrue(all(v is None for m in "BM" for v in summary["terminal_micro"][m]))


if __name__=="__main__":
    unittest.main()
