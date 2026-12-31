import unittest

from evals.retrieval import rank_of, summarize


class RetrievalScoreTests(unittest.TestCase):
    def test_rank_needs_the_right_file_and_page(self):
        pages = {"a": ("sales.csv", 2), "b": ("report.pdf", 1), "c": ("report.pdf", 2)}
        self.assertEqual(rank_of(["a", "b", "c"], pages, ("report.pdf", 2)), 3)
        self.assertIsNone(rank_of(["a", "b"], pages, ("report.pdf", 2)))

    def test_summary_counts_pages_that_were_not_found(self):
        self.assertEqual(summarize([1, 2, None, 4]), {"hit@1": 0.25, "hit@3": 0.5, "hit@8": 0.75, "MRR": 1.75 / 4})


if __name__ == "__main__":
    unittest.main()
