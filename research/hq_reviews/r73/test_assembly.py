"""Сверка ставки и границы заявки, без обращения к рыночным входам"""
from fractions import Fraction
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import assemble as a


def module(root, bp, relative):
    name = "fees_" + str(bp) + "_" + relative.replace("/", "_").replace(".", "_")
    spec = spec_from_file_location(name, root / relative)
    mod = module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


class Assembly(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.paths = {bp: a.build(Path(tmp.name) / str(bp), bp) for bp in (3, 10)}

    def test_rates(self):
        for bp, root in self.paths.items():
            for path in a.CASH:
                self.assertEqual(module(root, bp, path).FEE_BP, bp)
            k = module(root, bp, a.K + "adapter.py").kernel
            self.assertEqual(k.common.FEE, Fraction(bp, 10000))
            self.assertEqual(k.geometry.F, Fraction(bp, 10000))
            m = module(root, bp, a.M + "adapter.py")
            self.assertEqual(sys.modules[m.__package__ + ".solver.certificate"].FEE, Fraction(bp, 10000))
            self.assertEqual(a.verify(root, bp), 28)

    def test_exact_reserve(self):
        sid = "SYNTHETIC.ONE"
        for bp, root in self.paths.items():
            api = module(root, bp, a.CASH[0])
            for cash, n in [(1001000, 1), (1000999, int(bp == 3))]:
                out = api.packet({sid: {"shares": 1, "rule": "CELL"}},
                                 SimpleNamespace(active={sid}), SimpleNamespace(cash=cash, stock={}),
                                 {sid: SimpleNamespace(cents=96)}, "sample")
                self.assertEqual(len(out["orders"]), n)
                self.assertEqual(out["reserve_micro"], n * 100 * (10000 + bp))

    def test_mixed(self):
        for name in (*a.CHANGES, a.PROGRAM):
            file = self.paths[10] / name
            original = file.read_bytes()
            file.write_bytes((self.paths[3] / name).read_bytes())
            with self.assertRaises(ValueError):
                a.verify(self.paths[10], 10)
            file.write_bytes(original)

    def test_invalid_rate(self):
        for value in (True, 3.0, "10", 0, 5, None):
            with self.assertRaises(ValueError):
                a.variant(value)


if __name__ == "__main__":
    unittest.main()
