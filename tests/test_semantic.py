import sys
import types

import numpy as np

from jobhunter.pipeline.semantic import SemanticScorer

RESUME = "Data analyst with SQL, Power BI, Excel and Python experience building KPI dashboards."


def test_tfidf_ranks_related_text_higher():
    s = SemanticScorer(RESUME, engine="tfidf")
    near, far = s.similarities(["Analyst building Power BI dashboards and SQL KPI reports",
                                "Registered nurse for night shifts in a hospital ward"])
    assert s.engine == "tfidf" and near > far
    assert 0 <= s.to_points(near) <= 1


def test_embeddings_path(monkeypatch):
    class FakeModel:
        def __init__(self, name):
            self.name = name

        def encode(self, texts, **kw):
            vecs = np.array([[1.0, 0.0], [0.8, 0.6], [0.0, 1.0]])[: len(texts)]
            return vecs / np.linalg.norm(vecs, axis=1, keepdims=True)

    monkeypatch.setitem(sys.modules, "sentence_transformers", types.SimpleNamespace(SentenceTransformer=FakeModel))
    s = SemanticScorer(RESUME, engine="auto", model_name="m")
    sims = s.similarities(["a", "b"])
    assert s.engine == "embeddings" and sims == [0.8, 0.0]
    assert s.to_points(0.8) == 1.0 and s.to_points(0.1) == 0.0


def test_llm_request_and_parsing():
    import json as _json

    from conftest import FakeSession

    from jobhunter.models import Job
    from jobhunter.pipeline.llm import LLMExtractor

    reply = {"candidates": [{"content": {"parts": [{"text": _json.dumps(
        {"min_years": 0, "max_years": 2, "entry_level_ok": True, "key_skills": ["SQL", "Power BI"]})}]}}]}
    session = FakeSession([("gemini-flash-latest:generateContent", reply)])
    ex = LLMExtractor("KEY", "gemini-flash-latest", pause=0, session=session)
    j = Job(source="t", source_id="1", title="Data Analyst", company="A", description="x" * 400)
    assert ex.apply(j) and (j.exp_min, j.exp_max, j.exp_source) == (0.0, 2.0, "llm")
    _method, _url, kw = session.calls[0]
    assert kw["headers"]["x-goog-api-key"] == "KEY"
    assert "temperature" not in kw["json"]["generationConfig"]       # deprecated on new Gemini models
    bad = LLMExtractor("KEY", "other-model", pause=0, session=session)
    assert not bad.apply(j) and bad.failures == 1
