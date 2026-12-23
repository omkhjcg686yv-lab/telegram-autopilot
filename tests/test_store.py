from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from app.store import Store


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "test.sqlite3"
        self.store = Store(self.path)

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_turns_are_returned_in_order(self):
        self.store.add_turn(1, "user", "السلام عليكم", 1.0)
        self.store.add_turn(1, "assistant", "وعليكم السلام", 2.0)
        turns = self.store.recent_turns(1, 10)
        self.assertEqual([t["text"] for t in turns], ["السلام عليكم", "وعليكم السلام"])

    def test_only_the_last_n_turns_are_kept(self):
        for index in range(30):
            self.store.add_turn(1, "user", f"رسالة {index}", float(index))
        recent = self.store.recent_turns(1, 5)
        self.assertEqual([t["text"] for t in recent], [f"رسالة {i}" for i in range(25, 30)])

    def test_table_does_not_grow_without_bound(self):
        for index in range(200):
            self.store.add_turn(1, "user", f"m{index}", float(index), keep=20)
        with self.store._lock:  # noqa: SLF001 - test-only inspection
            count = self.store._conn.execute("SELECT count(*) FROM turns").fetchone()[0]
        self.assertLessEqual(count, 20)

    def test_chats_do_not_share_memory(self):
        self.store.add_turn(1, "user", "chat one", 1.0)
        self.store.add_turn(2, "user", "chat two", 2.0)
        self.assertEqual([t["text"] for t in self.store.recent_turns(1, 10)], ["chat one"])
        self.assertEqual([t["text"] for t in self.store.recent_turns(2, 10)], ["chat two"])

    def test_kv_round_trip(self):
        self.store.set_json("policy", {"paused_until": {"7": 123.0}})
        self.assertEqual(self.store.get_json("policy"), {"paused_until": {"7": 123.0}})

    def test_memory_survives_reopen(self):
        self.store.add_turn(1, "user", "قبل الريستارت", 1.0)
        self.store.close()
        reopened = Store(self.path)
        try:
            self.assertEqual([t["text"] for t in reopened.recent_turns(1, 5)], ["قبل الريستارت"])
        finally:
            reopened.close()
        self.store = Store(self.path)


if __name__ == "__main__":
    unittest.main()
