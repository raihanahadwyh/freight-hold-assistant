"""Embedding providers behind one interface.

* local_lsa (default): TF-IDF (word 1-2 grams + character 3-5 grams) reduced with
  truncated SVD to 256 dimensions, fitted on the *masked* chunk corpus. Runs fully on
  the local machine: no personal data, and no data at all, leaves Malaysia.
* openai_compatible: any /embeddings endpoint (OpenAI with dimensions=256, Ollama, vLLM).
  Every request passes the privacy gateway first.
* sentence_transformers: optional local neural model if the package and weights exist.
"""
from __future__ import annotations

import time
from pathlib import Path

import httpx
import joblib
import numpy as np

from backend.core.config import get_settings
from backend.privacy.gateway import get_gateway

MALAY_EN = {
    "kastam": "customs", "tahan": "held hold", "ditahan": "held hold", "kontena": "container", "caj": "charge",
    "kenapa": "why", "lesen": "licence permit", "bayar": "pay payment", "cukai": "duty tax", "gudang": "warehouse",
    "treler": "trailer haulier", "lori": "truck haulier", "lewat": "late delay", "kosong": "empty",
    "dokumen": "documents", "eksport": "export", "import": "import", "permohonan": "application",
    "pemeriksaan": "examination", "periksa": "examine examination", "denda": "penalty", "tunggu": "waiting",
    "belum": "not yet", "lepas": "release", "pelepasan": "release", "kapal": "vessel", "berlabuh": "berth",
    "tolong": "please", "masih": "still", "tinggi": "high", "mahal": "expensive charge", "sebab": "cause reason",
    "siapa": "who", "salah": "fault mistake", "bayaran": "payment", "tanggung": "pays account responsibility",
    "lulus": "approved approval", "kelulusan": "approval", "belum": "pending not yet", "perlu": "need required",
    "pelanggan": "customer", "kod": "code", "tanya": "query asks", "hantar": "send", "rosak": "damage",
    "pemandu": "driver", "agensi": "agency", "kebenaran": "permit approval", "tamat": "ends expiry",
}


def normalize_query(q: str) -> str:
    """Query normalisation: lower-case, expand Malay operational words to English."""
    words = q.lower().split()
    extra = [MALAY_EN[w.strip("?,.!")] for w in words if w.strip("?,.!") in MALAY_EN]
    return q + (" " + " ".join(extra) if extra else "")


class LocalLSAEmbedder:
    name = "local-lsa-256"

    def __init__(self, dim: int = 256, path: Path | None = None):
        self.dim = dim
        self.path = path or (get_settings().index_dir / "lsa_model.joblib")
        self.model = None

    def fit(self, texts: list[str]):
        from sklearn.decomposition import TruncatedSVD
        from sklearn.feature_extraction.text import TfidfVectorizer
        from sklearn.pipeline import FeatureUnion, make_pipeline
        from sklearn.preprocessing import Normalizer

        feats = FeatureUnion([
            ("w", TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True, min_df=1, token_pattern=r"(?u)\b\w[\w/&]+\b")),
            ("c", TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), sublinear_tf=True, min_df=2)),
        ])
        n_comp = min(self.dim, max(2, len(texts) - 1))
        self.model = make_pipeline(feats, TruncatedSVD(n_components=n_comp, random_state=42), Normalizer(copy=False))
        self.model.fit([normalize_query(t) for t in texts])
        self.path.parent.mkdir(parents=True, exist_ok=True)
        joblib.dump(self.model, self.path)

    def _load(self):
        if self.model is None:
            if not self.path.exists():
                raise RuntimeError("local embedding model not built; run python -m tools.build_index")
            self.model = joblib.load(self.path)

    def embed(self, texts: list[str]) -> list[list[float]]:
        self._load()
        X = self.model.transform([normalize_query(t) for t in texts])
        if X.shape[1] < self.dim:
            X = np.hstack([X, np.zeros((X.shape[0], self.dim - X.shape[1]))])
        return X.astype(float).tolist()


class OpenAICompatibleEmbedder:
    def __init__(self):
        s = get_settings()
        self.name = s.embedding_model
        self.dim = s.embedding_dim
        self.url = s.embedding_base_url.rstrip("/") + "/embeddings"
        self.key = s.embedding_api_key
        self.tokens_used = 0

    def fit(self, texts):  # nothing to fit
        return None

    def embed(self, texts: list[str]) -> list[list[float]]:
        payload = {"model": self.name, "input": texts, "dimensions": self.dim}
        get_gateway().assert_safe_for_external(payload, "embedding_provider")
        for attempt in range(3):
            try:
                r = httpx.post(self.url, json=payload, headers={"Authorization": f"Bearer {self.key}"}, timeout=30)
                r.raise_for_status()
                data = r.json()
                self.tokens_used += data.get("usage", {}).get("total_tokens", 0)
                return [d["embedding"] for d in data["data"]]
            except httpx.HTTPError:
                if attempt == 2:
                    raise
                time.sleep(2 ** attempt)
        return []


_embedder = None


def get_embedder():
    global _embedder
    if _embedder is None:
        s = get_settings()
        if s.embedding_provider == "openai_compatible":
            _embedder = OpenAICompatibleEmbedder()
        else:
            _embedder = LocalLSAEmbedder(dim=s.embedding_dim)
    return _embedder


def reset_embedder():
    global _embedder
    _embedder = None
