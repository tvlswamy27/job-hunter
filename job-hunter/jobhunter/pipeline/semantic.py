"""How close is a job description to your resume, in meaning rather than keywords?

Uses a small sentence-embedding model (all-MiniLM-L6-v2, runs on CPU, free) when
`sentence-transformers` is installed. Falls back to TF-IDF cosine similarity so the
project still works with only the basic requirements.
"""
from __future__ import annotations

import logging

log = logging.getLogger("jobhunter.semantic")


class SemanticScorer:
    def __init__(self, resume_text: str, engine: str = "auto", model_name: str = ""):
        self.resume = resume_text or ""
        self.engine = "tfidf"
        self._model = None
        if engine in ("auto", "embeddings"):
            try:
                from sentence_transformers import SentenceTransformer  # noqa: PLC0415
                self._model = SentenceTransformer(model_name or "sentence-transformers/all-MiniLM-L6-v2")
                self.engine = "embeddings"
            except Exception as e:  # noqa: BLE001 - missing package or no model download
                if engine == "embeddings":
                    raise
                log.info("Embeddings unavailable (%s); using TF-IDF.", type(e).__name__)

    def similarities(self, texts: list[str]) -> list[float]:
        """0..1 similarity of each text to the resume."""
        if not texts:
            return []
        if self.engine == "embeddings":
            vecs = self._model.encode([self.resume] + texts, normalize_embeddings=True,
                                      batch_size=32, show_progress_bar=False)
            return [max(0.0, float(v @ vecs[0])) for v in vecs[1:]]
        from sklearn.feature_extraction.text import TfidfVectorizer  # noqa: PLC0415
        from sklearn.metrics.pairwise import cosine_similarity  # noqa: PLC0415
        vec = TfidfVectorizer(stop_words="english", ngram_range=(1, 2), sublinear_tf=True, min_df=1)
        m = vec.fit_transform([self.resume] + texts)
        return [float(x) for x in cosine_similarity(m[0], m[1:])[0]]

    def to_points(self, sim: float) -> float:
        """Map raw similarity to 0..1. The two engines live on different scales."""
        lo, hi = (0.25, 0.65) if self.engine == "embeddings" else (0.03, 0.25)
        return max(0.0, min(1.0, (sim - lo) / (hi - lo)))
