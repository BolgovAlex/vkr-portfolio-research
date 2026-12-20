"""Проверка разделения входов и независимой сверки выходов пяти ролей"""
import csv
import runpy
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
kit = runpy.run_path(str(HERE/"role.py"))


class RoleTests(unittest.TestCase):
    def test_isolated_inputs(self):
        for role, (_, output, _, _) in kit["ROLES"].items():
            with self.subTest(role=role), tempfile.TemporaryDirectory() as tmp:
                folder = Path(tmp)/"inputs"
                kit["run"]("prepare",role,folder)
                self.assertFalse((folder/("expected_"+output+".csv")).exists())
                with self.assertRaises(FileExistsError):
                    kit["run"]("prepare",role,folder)

    def test_outputs(self):
        for role, (_, output, keys, _) in kit["ROLES"].items():
            with self.subTest(role=role), tempfile.TemporaryDirectory() as tmp:
                folder = Path(tmp)
                file = folder/("expected_"+output+".csv")
                with (HERE/"prefix"/file.name).open() as f:
                    header, *rows = csv.reader(f)
                def save(cols, data):
                    with file.open("w",newline="") as stream:
                        csv.writer(stream).writerows([cols]+data)
                save(header,rows[::-1])
                kit["run"]("check",role,folder)
                altered = [r[:] for r in rows]
                altered[0][-1] = "123456789"
                self.assertNotIn(header[-1],keys)
                for data in (rows[1:], rows+[rows[0]], altered):
                    save(header,data)
                    with self.assertRaises(ValueError):
                        kit["run"]("check",role,folder)


if __name__ == "__main__":
    unittest.main()
