import json
import unittest
from api._live import db
from api._live.tests.test_refresh import item, T1


class Cursor:
    def __init__(self, locked=True):
        self.calls = []
        self.locked = locked
    def execute(self, sql, params=()):
        self.calls.append((sql, params))
    def fetchone(self):
        return (self.locked,)


class Connection:
    def __init__(self, locked=True):
        self.cur = Cursor(locked)
        self.committed = self.rolled_back = self.closed = False
    def cursor(self): return self.cur
    def commit(self): self.committed = True
    def rollback(self): self.rolled_back = True
    def close(self): self.closed = True


class DatabaseTests(unittest.TestCase):
    def test_commit_and_failure_cleanup(self):
        conn = Connection()
        with db.Database(lambda: conn).transaction() as tx:
            self.assertIsInstance(tx, db.Transaction)
        self.assertTrue(conn.committed and conn.closed)
        self.assertFalse(conn.rolled_back)
        conn = Connection()
        with self.assertRaises(ValueError):
            with db.Database(lambda: conn).transaction():
                raise ValueError('build failed')
        self.assertTrue(conn.rolled_back and conn.closed)
        self.assertFalse(conn.committed)

    def test_busy_lock_rolls_back_before_yield(self):
        conn = Connection(locked=False)
        with self.assertRaises(db.BusyError):
            with db.Database(lambda: conn).transaction():
                self.fail('Must not read or write state without the lock')
        self.assertTrue(conn.rolled_back and conn.closed)

    def test_state_is_parameterized_and_batched(self):
        cursor = Cursor()
        state = {'items': {}}
        for n in range(50):
            it = item(issuer_id=str(n), title="Issuer's quoted title; SELECT secret")
            state['items'][f'nws|{n}'] = dict(item=it, adapter='nws', fp='abc', rev=1,
                first_seen=T1, last_seen=T1, status='NEW')
        db.Transaction(cursor).save_state(state)
        self.assertEqual(len(cursor.calls), 2, 'One delete and one batch insert, regardless of item count')
        sql, params = cursor.calls[-1]
        self.assertNotIn("Issuer's", sql)
        self.assertEqual(len(json.loads(params[0])), 50)

    def test_utf8_size_and_oversize_rejection_before_insert(self):
        cursor = Cursor()
        body = {'meta': {'edition_id': T1, 'contract': 'edition/1'}, 'title': '地震'}
        db.Transaction(cursor).insert_edition(body)
        params = cursor.calls[-1][1]
        self.assertEqual(params[3], len(params[2].encode('utf-8')))
        self.assertEqual(json.loads(params[2]), body)
        cursor.calls.clear()
        body['title'] = 'x' * db.MAX_EDITION_BYTES
        with self.assertRaises(ValueError): db.Transaction(cursor).insert_edition(body)
        self.assertEqual(cursor.calls, [])
