"""Stockage et recherche de vecteurs : FAISS si disponible, numpy sinon.

Les vecteurs sont normalises a la creation (embeddings), donc le produit
scalaire correspond a la similarite cosinus dans les deux modes.
"""

import numpy as np

try:
    import faiss
    _FAISS_OK = True
except Exception:
    _FAISS_OK = False


class VectorStore:

    def __init__(self, dim: int):
        self.dim = dim
        if _FAISS_OK:
            self._index = faiss.IndexFlatIP(dim)
        else:
            self._vectors = None

    def backend(self) -> str:
        return "faiss" if _FAISS_OK else "numpy"

    def add(self, vectors) -> int:
        vectors = np.asarray(vectors, dtype="float32")
        if _FAISS_OK:
            self._index.add(vectors)
        else:
            self._vectors = vectors
        return len(vectors)

    def search(self, query_vector, top_k: int) -> list:
        """Retourne [(position, score)] tries par score decroissant."""
        query = np.asarray(query_vector, dtype="float32").reshape(1, -1)
        if _FAISS_OK:
            scores, positions = self._index.search(query, top_k)
            return [
                (int(p), float(s))
                for p, s in zip(positions[0], scores[0])
                if p != -1
            ]
        if self._vectors is None or len(self._vectors) == 0:
            return []
        scores = self._vectors @ query.reshape(-1)
        order = np.argsort(-scores)[:top_k]
        return [(int(i), float(scores[i])) for i in order]
