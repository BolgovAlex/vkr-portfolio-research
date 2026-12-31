"""Исторический риск на переданных годовых потерях"""

from r141 import feed


def risk(x):
    q, weights = feed.tail(x)
    return dict(n=len(x), above=sum(loss > feed.LIMIT for loss in x),
                var=q, es=feed.average(x, weights))
