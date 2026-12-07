import sqlite3
import unittest
from collections import Counter
from contextlib import closing

from semantics import Entry, Fixture, Query, catalog, evaluate, fixtures, may_reduce_ab, render, trace


class OuterJoinTests(unittest.TestCase):
    def setUp(self):
        self.q = Query('nested','all','bag')
        self.db = Fixture('demo', (1,2,None), (Entry(1,None),), ())

    def test_expected_with_stored_and_padded_null(self):
        self.assertEqual(evaluate(self.q,self.db), Counter([(1,None,42,None),
                         (2,None,None,None), (None,None,None,None)]))
        r = trace(self.q,self.db)['before_where']
        self.assertEqual((r[0]['b_origin'],r[1]['b_origin']), ('stored:B','pad:AB'))

    def test_null_key_never_matches(self):
        db = Fixture('nulls',(None,), (Entry(None,9),),())
        self.assertEqual(evaluate(self.q,db), Counter([(None,None,None,None)]))

    def test_multiplicity(self):
        db = Fixture('dup',(1,1), (Entry(1,9),)*2, (Entry(1,None),)*2)
        for view, want in [('bag',8),('distinct',1)]:
            self.assertEqual(sum(evaluate(Query('chain','all',view),db).values()), want)
        self.assertEqual(evaluate(Query('chain','all','counts'),db),Counter([(8,8,8,0)]))

    def test_where_unknown_and_coalesce(self):
        for pred, n in [('b_nine',0),('coalesce',3),('tag_exists',1),('either',3)]:
            self.assertEqual(sum(evaluate(Query('chain',pred,'bag'),self.db).values()),n)

    def test_empty_aggregate(self):
        self.assertEqual(evaluate(Query('nested','all','counts'),Fixture('empty',(),(),())),
                         Counter([(0,0,0,0)]))

    def test_associated_boundaries(self):
        def origins(shape):
            return [r['c_origin'] for r in trace(Query(shape,'all','bag'),self.db)['before_where']]
        self.assertEqual(origins('nested'),['pad:BC','pad:AB','pad:AB'])
        self.assertEqual(origins('chain'),['pad:BC']*3)

    def test_guard_is_selective(self):
        self.assertTrue(may_reduce_ab(Query('chain','b_nine','bag')))
        self.assertFalse(may_reduce_ab(Query('nested','either','bag')))

    def test_guarded_and_unguarded_behavior(self):
        with closing(sqlite3.connect(':memory:')) as db:
            for q in catalog():
                if may_reduce_ab(q):
                    self.assertEqual(Counter(db.execute(render(q,self.db,True))),
                                     Counter(db.execute(render(q,self.db))))
            self.assertNotEqual(Counter(db.execute(render(self.q,self.db,True))),
                                evaluate(self.q,self.db))

    def test_fixture_keys_unique(self):
        self.assertEqual(len({f.name for f in fixtures()}),245)
        self.assertEqual(len({q.name for q in catalog()}),48)


if __name__ == '__main__':
    unittest.main()
