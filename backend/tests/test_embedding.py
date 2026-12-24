"""Vectors must stay compatible with documents that were embedded earlier."""
import json
import os
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from app.services.embedding import EmbeddingService, full_model_name

REFERENCE_FILE = Path(__file__).parent / "data" / "embeddings.json"


class ModelNameTests(unittest.TestCase):
    def test_short_name_from_existing_env_files_is_accepted(self):
        self.assertEqual(full_model_name("all-MiniLM-L6-v2"), "sentence-transformers/all-MiniLM-L6-v2")

    def test_full_name_is_unchanged(self):
        self.assertEqual(full_model_name("BAAI/bge-small-en-v1.5"), "BAAI/bge-small-en-v1.5")


class ModelLoadingTests(unittest.TestCase):
    def test_question_during_startup_does_not_load_a_second_model(self):
        # Two copies of the model would not fit in 512 MB
        def slow_load(**_):
            time.sleep(0.05)
            return object()

        service = EmbeddingService()
        with patch("fastembed.TextEmbedding", side_effect=slow_load) as load, ThreadPoolExecutor(2) as pool:
            models = list(pool.map(lambda _: service.load_model(), range(2)))
        self.assertEqual(load.call_count, 1)
        self.assertIs(models[0], models[1])


@unittest.skipUnless(os.environ.get("WEAVE_MODEL_TESTS") == "1", "downloads the embedding model")
class EmbeddingCompatibilityTests(unittest.TestCase):
    def test_vectors_match_previous_library(self):
        reference = json.loads(REFERENCE_FILE.read_text(encoding="utf-8"))
        vectors = EmbeddingService().embed_texts([item["text"] for item in reference])
        self.assertEqual(len(vectors), len(reference))
        for item, vector in zip(reference, vectors):
            with self.subTest(text=item["text"][:40]):
                # Both sides are normalised, so the dot product is the cosine similarity
                self.assertAlmostEqual(sum(v * v for v in vector), 1.0, places=3)
                self.assertGreaterEqual(sum(a * b for a, b in zip(item["embedding"], vector)), 0.999)


if __name__ == "__main__":
    unittest.main()
