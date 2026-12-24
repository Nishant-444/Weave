import logging
import threading
from typing import List
import numpy as np
from app.core.config import get_settings

logger = logging.getLogger("uvicorn.error")

# Small batches keep peak memory low enough for a 512 MB server
BATCH_SIZE = 8


def full_model_name(name: str) -> str:
    """Accept the short names that sentence-transformers allowed, as used in existing .env files."""
    return name if "/" in name else f"sentence-transformers/{name}"


class EmbeddingService:
    """Local batch embedding generator using fastembed (ONNX, all-MiniLM-L6-v2)."""

    def __init__(self) -> None:
        self._model = None
        self._load_lock = threading.Lock()

    def load_model(self):
        """Explicitly warm up / load the model into memory."""
        return self._get_model()

    def _get_model(self):
        """Lazy load the ONNX model on CPU. FASTEMBED_CACHE_PATH sets where it is stored."""
        # A question can arrive while startup is still loading the model, so wait instead of loading it twice
        with self._load_lock:
            if self._model is None:
                model_name = full_model_name(get_settings().embedding_model)
                logger.info(f"Loading embedding model: {model_name} on CPU...")
                from fastembed import TextEmbedding

                self._model = TextEmbedding(model_name=model_name)
                logger.info(f"Embedding model {model_name} loaded successfully.")
            return self._model

    def embed_texts(self, texts: List[str]) -> List[List[float]]:
        """
        Batch embed a list of texts into normalized 384-dimensional float vectors.
        Fast and deterministic for 10k-scale document processing.
        """
        if not texts:
            return []

        vectors = []
        for vector in self._get_model().embed(texts, batch_size=BATCH_SIZE):
            vectors.append((vector / np.linalg.norm(vector)).tolist())
        return vectors

    def embed_query(self, query: str) -> List[float]:
        """Embed a single query string."""
        return self.embed_texts([query])[0]


embedding_service = EmbeddingService()
