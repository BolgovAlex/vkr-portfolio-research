import unittest
from coverage import CLOSE_NS, evaluate


def record(seq,loc,symbol,category='Q',auth='P',ts=1):
    return {'type':'R','sequence':seq,'locate':loc,'symbol':symbol,'time_ns':ts,'category':category,'authenticity':auth}


def action(seq,loc,symbol,state,ts):
    return {'type':'H','sequence':seq,'locate':loc,'symbol':symbol,'time_ns':ts,'state':state,'reason':''}


def cross(seq,loc,symbol,price=10000,shares=100,match=0,ts=CLOSE_NS+1):
    return {'type':'Q','sequence':seq,'locate':loc,'symbol':symbol,'time_ns':ts,'price_raw_1e4':price,'shares':shares,'match_id':match}


class CoverageTests(unittest.TestCase):
    def test_distinct_groups_and_h_before_q(self):
        names=('AAA','BBB','CCC','DDD','EEE','FFF','GGG','HHH','III','JJJ','KKK')
        universe=[{'ticker':n,'security_id':'CUSIP.'+n,'cusip':n} for n in names]
        events=[record(1,1,'AAA'),record(2,2,'BBB'),record(3,3,'CCC'),record(4,4,'DDD'),
                record(5,6,'FFF'),record(6,7,'FFF'),record(7,8,'GGG','N'),record(8,9,'HHH'),
                record(9,10,'III'),record(10,11,'JJJ',ts=CLOSE_NS+2),record(11,12,'KKK'),
                action(12,1,'AAA','T',CLOSE_NS),
                cross(13,1,'AAA',match=101),action(14,1,'AAA','H',CLOSE_NS+2),
                cross(15,2,'BBB',shares=0,match=102),cross(16,4,'DDD',match=103),
                {'type':'B','sequence':17,'match_id':103},cross(18,8,'GGG',match=104),
                cross(19,9,'OTHER',match=105),cross(20,10,'III',match=106),
                cross(21,10,'III',match=107),cross(22,12,'KKK',match=108)]
        result=evaluate(universe,events)
        summary=result['summary']; rows={r['ticker']:r for r in result['rows']}
        self.assertEqual(summary['directory_status_counts'],{'unique':8,'missing':1,'ambiguous':1,'not_available_by_close':1})
        self.assertEqual(summary['listing_status_counts'],{'nasdaq_production':7,'not_nasdaq':1,'not_production':0,'unknown':3})
        self.assertEqual(summary['q_status_counts_among_nasdaq_production'],{'positive':2,'zero_price_or_volume':1,'missing':1,'matching_b':1,'multiple':1,'ambiguous_key':1,'directory_not_known_at_q':0})
        self.assertEqual(rows['AAA']['crosses'][0]['last_h_before_q']['state'],'T')
        self.assertIsNone(rows['KKK']['crosses'][0]['last_h_before_q'])
        self.assertIsNone(rows['HHH']['crosses'][0]['last_h_before_q'])
        self.assertEqual(rows['GGG']['q_status'],'positive')
        self.assertTrue(rows['DDD']['crosses'][0]['matching_b_seen'])

    def test_directory_after_q_and_duplicate_sequence(self):
        universe=[{'ticker':'AAA','security_id':'CUSIP.AAA','cusip':'AAA'}]
        events=[cross(1,1,'AAA',ts=20),record(2,1,'AAA',ts=21)]
        self.assertEqual(evaluate(universe,events)['rows'][0]['q_status'],'directory_not_known_at_q')
        with self.assertRaisesRegex(ValueError,'duplicate event sequence'):
            evaluate(universe,[record(1,1,'AAA'),cross(1,1,'AAA')])

    def test_nonmonotone_h_does_not_invent_state(self):
        universe=[{'ticker':'AAA','security_id':'CUSIP.AAA','cusip':'AAA'}]
        events=[record(1,1,'AAA',ts=1),action(2,1,'AAA','T',5),action(3,1,'AAA','H',4),cross(4,1,'AAA',ts=6)]
        row=evaluate(universe,events)['rows'][0]
        self.assertEqual(row['h_history_status'],'nonmonotone')
        self.assertIsNone(row['last_h_by_1600'])
        self.assertIsNone(row['crosses'][0]['last_h_before_q'])

    def test_same_timestamp_uses_sequence_and_not_later_h(self):
        universe=[{'ticker':'AAA','security_id':'CUSIP.AAA','cusip':'AAA'}]
        events=[record(1,1,'AAA',ts=1),action(2,1,'AAA','T',5),cross(3,1,'AAA',ts=5),action(4,1,'AAA','H',5)]
        row=evaluate(universe,events)['rows'][0]
        self.assertEqual(row['crosses'][0]['last_h_before_q']['state'],'T')
        self.assertEqual(row['last_h_by_1600']['state'],'H')


if __name__=='__main__':
    unittest.main()
