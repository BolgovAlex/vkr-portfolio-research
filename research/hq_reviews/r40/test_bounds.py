"""Проверка двух неравенств на всех распределениях малых пакетов"""
from pathlib import Path
from itertools import product
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[3]))
from research.hq_reviews.r40 import joint as j


def test_bounds():
    count = 0
    for buy,sell in ((100,100),(3637,105),(17,82),(112,1019),(9412,95)):
        for nb,ns in ((3,2),(47,5),(100,38)):
            total=buy*nb+sell*ns
            pos={('T','B'):{'mark_usd':j.D(buy)/100},('T','S'):{'mark_usd':j.D(sell)/100}}
            changes={('T','B'):{'cash_limited_signed':nb},('T','S'):{'cash_limited_signed':-ns}}
            low,high=j.depth_bound('T','ALL',changes,pos,j.D(total)/100)
            for i,k in product(range(nb+1),range(ns+1)):
                d=j.D(i*buy+k*sell)/100
                loss=(nb-i)*((105*buy//100)-buy)*10003+(ns-k)*(sell-((95*sell+99)//100))*9997
                assert d>=low or loss>10*total
                assert d<high or loss<=10*total
                count+=1
    print('MATCH',count,'small allocations')


if __name__=="__main__":
    test_bounds()
