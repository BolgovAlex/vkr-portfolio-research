"""Искусственные подмены без чтения годовых лент"""
from copy import deepcopy
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run as a


def fixture():
    # Только искусственные даты и числа
    def when(i, day):
        return f"{2014+i//12:04}-{1+i%12:02}-{day:02}"

    ids = [f"X{i:02}" for i in range(16)]
    spans = [[when(i, 26), when(i+1, 2), when(i+2, 2)] for i in range(60)]
    f = dict(ids=ids, training_rows=1000, training_dates=[spans[0][0], spans[-1][0]],
             last_train_exit=spans[-1][2], forecasts={"history":[[-1., 0., 0.] for _ in ids]})
    r = dict(ids=ids.copy(), complete_intervals=spans, incomplete_intervals=[], matched=60,
             ranks=[[(k+.5)/60]*16 for k in range(60)], probability_per_row=1/60)
    return when(61, 26), f, r, ids


class Cases(unittest.TestCase):
    def test_training(self):
        day, f, r, ids = fixture()
        self.assertEqual(len(a.timeline(day, f, r, ids)), 60)
        for patch in (dict(training_rows=0), dict(training_rows=True), dict(last_train_exit=day),
                      dict(training_dates=f["training_dates"][::-1]),
                      dict(training_dates=[r["complete_intervals"][1][0], f["training_dates"][1]])):
            with self.assertRaises(ValueError):
                a.timeline(day, dict(f, **patch), r, ids)

    def test_intervals(self):
        day, f, r, ids = fixture()
        for change in ("gap", "duplicate", "cutoff", "swap", "missing", "incomplete"):
            altered = deepcopy(r)
            spans = altered["complete_intervals"]
            if change == "gap":
                spans[30][1] = spans[30][1][:-1]+"3"
            elif change == "duplicate":
                spans[2] = spans[1]
            elif change == "cutoff":
                spans[-1][2] = day
            elif change == "swap":
                spans[1], spans[2] = spans[2], spans[1]
            elif change == "missing":
                spans.pop()
            else:
                altered["incomplete_intervals"].append(spans[0])
            with self.assertRaises(ValueError):
                a.timeline(day, f, altered, ids)

    def test_ranks(self):
        day, f, r, ids = fixture()
        for x in (0., 1., float("nan"), r["ranks"][0][0]):
            other = deepcopy(r)
            other["ranks"][1][0] = x
            with self.assertRaises(ValueError):
                a.timeline(day, f, other, ids)
        for patch in (dict(ids=ids[::-1]), dict(probability_per_row=1/59), dict(matched=59)):
            with self.assertRaises(ValueError):
                a.timeline(day, f, dict(r, **patch), ids)

    def test_quantiles(self):
        day, f, _, _ = fixture()
        self.assertEqual(len(a.triples(day, "history", f)), 16)
        for q in ([-1.001, 0, 1], [1, 0, 2], [0, 1], [False, 1, 2], [0, 1, float("inf")]):
            f["forecasts"]["history"][9] = q
            with self.assertRaises(ValueError):
                a.triples(day, "history", f)

    def test_book_separation(self):
        day, f, r, _ = fixture()
        snap = a.document(day, f, r)
        price = a.digest(a.encode(snap))
        key = "H_"+day
        def inputs(held):
            prefix = {"state.csv":[dict(model="H",signal=day, cash="10")],
                      "holdings.csv":[dict(model="H",signal=day,security_id=s,held=held) for s in f["ids"]]}
            hashes = {key+"/"+k:a.digest(a.table(v,list(v[0]))) for k,v in prefix.items()}
            return prefix, dict(hashes, **{key+"/forecast.json":price})
        _, old = inputs(1)
        prefix, own = inputs(2)
        kit = [dict(role="astra", file=k, sha256=v) for k,v in old.items()]
        journal = [dict(label=key, event=e, inputs=own) for e in ("begin","verified")]
        self.assertEqual(a.balance(day,"H","history",snap,kit,journal,prefix)[-4:], [0,1,1,"PASS"])
        snap["ranks"].reverse()
        with self.assertRaisesRegex(ValueError, "forecast"):
            a.balance(day,"H","history",snap,kit,journal,prefix)

    def test_control(self):
        proofs = [dict(interp=m, current=c, matrix_sha256=m) for m in a.MODES for c in ("exact","binary64")]
        for case in range(4):
            altered = deepcopy(proofs)
            altered[case]["matrix_sha256"] = "altered"
            mode = proofs[case]["interp"]
            with self.assertRaises(ValueError):
                a.compare_proofs(a.JAN, "H", "history", mode, mode, proofs, altered)
        with self.assertRaises(ValueError):
            a.proof_hashes(proofs[:3]+[proofs[0]], a.JAN, "B", "once")

    def test_sources(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            (root/"changed").write_bytes(b"2")
            issues = []
            a.verify_inputs(root, {"missing":"0", "changed":a.digest(b"1")}, issues)
            self.assertEqual([r[3] for r in issues], ["UNKNOWN", "STOP"])


if __name__ == "__main__":
    unittest.main()
