import unittest

from app.services.ranking import fuse_rankings


class FuseRankingsTests(unittest.TestCase):
    def test_item_in_both_lists_wins(self):
        self.assertEqual(fuse_rankings([["a", "b"], ["b", "c"]])[0], "b")

    def test_one_empty_list_keeps_the_other_order(self):
        self.assertEqual(fuse_rankings([["a", "b"], []]), ["a", "b"])

    def test_no_duplicates(self):
        self.assertEqual(sorted(fuse_rankings([["a", "b"], ["b", "a"]])), ["a", "b"])

    def test_ties_keep_first_appearance(self):
        self.assertEqual(fuse_rankings([["b", "x"], ["a", "y"]]), ["b", "a", "x", "y"])


if __name__ == "__main__":
    unittest.main()
