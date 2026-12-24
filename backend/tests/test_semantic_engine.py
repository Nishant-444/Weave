import unittest
from app.services.semantic_engine import structural_intent


class StructuralIntentTests(unittest.TestCase):
    def test_intents(self):
        for query, expected in [
            ("Who is the author?", "front_matter"),
            ("Who wrote this book?", "front_matter"),
            ("List all chapters", "outline"),
            ("Show the table of contents", "outline"),
            ("Who is the CEO of Apex?", None),
            ("What is the sodium content?", None),
        ]:
            with self.subTest(query):
                self.assertEqual(structural_intent(query), expected)
