from __future__ import annotations

import unittest

from app.merger import MergeBuffer, join_texts


class MergeBufferTests(unittest.TestCase):
    def setUp(self):
        self.buffer = MergeBuffer(window_seconds=6)

    def test_consecutive_messages_become_one_batch(self):
        self.buffer.add(1, "السلام عليكم", "أحمد", now=100.0)
        self.buffer.add(1, "عامل ايه", "أحمد", now=102.0)
        self.buffer.add(1, "وحشتني", "أحمد", now=104.0)
        self.assertEqual(self.buffer.due(107.0), [])
        batches = self.buffer.due(110.0)
        self.assertEqual(len(batches), 1)
        self.assertEqual(batches[0].merged_text, "السلام عليكم\nعامل ايه\nوحشتني")
        self.assertEqual(len(self.buffer), 0)

    def test_a_long_pause_starts_a_new_batch(self):
        self.buffer.add(1, "الأولى", "أحمد", now=100.0)
        first = self.buffer.due(106.0)
        self.buffer.add(1, "التانية", "أحمد", now=200.0)
        second = self.buffer.due(206.0)
        self.assertEqual(first[0].merged_text, "الأولى")
        self.assertEqual(second[0].merged_text, "التانية")

    def test_chats_are_independent(self):
        self.buffer.add(1, "من أحمد", "أحمد", now=100.0)
        self.buffer.add(2, "من سارة", "سارة", now=101.0)
        batches = self.buffer.due(108.0)
        self.assertEqual({b.chat_id for b in batches}, {1, 2})
        self.assertEqual(len(batches), 2)

    def test_drop_removes_a_pending_batch(self):
        self.buffer.add(1, "نص", "أحمد", now=100.0)
        self.assertIsNotNone(self.buffer.drop(1))
        self.assertEqual(self.buffer.due(200.0), [])

    def test_join_skips_empty_parts(self):
        self.assertEqual(join_texts(["أهلاً", "", "  ", "تمام"]), "أهلاً\nتمام")


if __name__ == "__main__":
    unittest.main()
