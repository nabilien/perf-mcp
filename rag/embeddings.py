"""Generation d'embeddings pour la recherche semantique de campagnes.

Mode principal : sentence-transformers (all-MiniLM-L6-v2), bonne qualite
semantique multilingue.
Mode de repli : TF-IDF numpy, sans dependance lourde, utilise si
sentence-transformers n'est pas installable (ex. Python 3.14 sans wheel
torch) ou si le telechargement du modele echoue.
"""

import math
import os
import re
import sys

import numpy as np

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

MODEL_NAME = os.getenv(
    "RAG_EMBEDDING_MODEL",
    "sentence-transformers/all-MiniLM-L6-v2"
)

_st_model = None


def _tokenize(text: str) -> list:
    return re.findall(r"[a-z0-9%]+", str(text).lower())


def _get_st_model():
    global _st_model
    if _st_model is None:
        from sentence_transformers import SentenceTransformer
        _st_model = SentenceTransformer(MODEL_NAME)
    return _st_model


class SentenceTransformerEmbedder:

    def __init__(self, corpus):
        self._model = _get_st_model()

    def mode(self) -> str:
        return "sentence-transformers"

    def embed(self, texts) -> np.ndarray:
        return self._model.encode(
            list(texts),
            normalize_embeddings=True
        )


class TfidfEmbedder:

    def __init__(self, corpus):
        docs = [_tokenize(t) for t in corpus]
        n_docs = len(docs) or 1
        df = {}
        for tokens in docs:
            for token in set(tokens):
                df[token] = df.get(token, 0) + 1
        self._vocab = {}
        for token, count in df.items():
            idf = math.log((n_docs + 1) / (count + 1)) + 1.0
            self._vocab[token] = (len(self._vocab), idf)
        self.dim = max(len(self._vocab), 1)

    def mode(self) -> str:
        return "tfidf-numpy"

    def embed(self, texts) -> np.ndarray:
        vectors = []
        for text in texts:
            vec = [0.0] * self.dim
            for token in _tokenize(text):
                entry = self._vocab.get(token)
                if entry is not None:
                    idx, idf = entry
                    vec[idx] += idf
            norm = math.sqrt(sum(v * v for v in vec)) or 1.0
            vectors.append([v / norm for v in vec])
        return np.asarray(vectors, dtype="float32")


def build_embedder(corpus):
    """Retourne un embedder ajuste sur le corpus.

    Essaie sentence-transformers, se replie sur le TF-IDF numpy si
    indisponible.
    """
    if corpus:
        try:
            return SentenceTransformerEmbedder(corpus)
        except Exception:
            print(
                "[rag] sentence-transformers indisponible : repli TF-IDF"
            )
    return TfidfEmbedder(corpus)
