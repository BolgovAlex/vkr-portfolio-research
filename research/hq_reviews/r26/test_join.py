"""Локальные тесты достаточности данных и точной границы продажи"""
import sys
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from accept import carry,index


class Boundaries(unittest.TestCase):
    def setUp(self):
        self.mark = dict(admission="CONDITIONAL",mark_usd="32.7")
        self.price = dict(admissible="OK",admissible_close_usd="31.07")

    def test_limit_round_up(self):
        self.assertEqual(carry(True,False,self.mark,self.price),(False,"FULL_EXIT",3107))
        self.price["admissible_close_usd"] = "31.069999"
        self.assertEqual(carry(True,False,self.mark,self.price),(True,"LIMIT_MISS",3107))

    def test_missing_price(self):
        self.assertTrue(carry(True,False,self.mark,{"admissible":"UNKNOWN"})[0])
        self.assertTrue(carry(True,False,{"admission":"UNKNOWN"},self.price)[0])

    def test_reentry(self):
        self.assertFalse(carry(False,False,{},{})[0])
        self.assertTrue(carry(False,True,{},{})[0])

    def test_bad_keys(self):
        with self.assertRaisesRegex(ValueError,"duplicate"):
            index([{"k":"1"}]*2,("k",))
        with self.assertRaisesRegex(ValueError,"coverage"):
            index([{"k":"1"}],("k",),{("2",)})


if __name__=="__main__":
    unittest.main()
