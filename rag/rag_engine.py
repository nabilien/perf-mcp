"""Moteur RAG : indexe les campagnes SQLite et recherche par similarite.

Chaque campagne est convertie en document texte, embarquee en vecteur,
puis cherchee semantiquement. L'index est reconstruit a chaque appel :
le corpus reste petit et le modele d'embeddings reste charge en memoire.
"""

import threading

from memory.memory_manager import get_all_campaigns
from rag.embeddings import build_embedder
from rag.vector_store import VectorStore

_lock = threading.Lock()


def campaign_to_text(campaign: dict) -> str:

    error_pct = (campaign.get("error_rate") or 0) * 100
    stability = (
        "Result stable"
        if error_pct < 5
        else "Result degraded"
    )

    return (
        "Campaign {id}\n"
        "Application {application}\n"
        "Transaction {transaction}\n"
        "Executed on {date}\n"
        "Load test with {users} users\n"
        "P95 = {p95} ms\n"
        "P99 = {p99} ms\n"
        "Average response time = {avg} ms\n"
        "Error rate = {error:.2f}%\n"
        "{stability}"
    ).format(
        id=campaign.get("id"),
        application=campaign.get("application"),
        transaction=campaign.get("transaction_name") or "not specified",
        date=campaign.get("execution_date"),
        users=campaign.get("users"),
        p95=campaign.get("p95"),
        p99=campaign.get("p99"),
        avg=campaign.get("avg_response_time"),
        error=error_pct,
        stability=stability
    )


def _build_index():

    campaigns = get_all_campaigns()

    if not campaigns:
        return None

    texts = [campaign_to_text(c) for c in campaigns]
    embedder = build_embedder(texts)
    vectors = embedder.embed(texts)

    store = VectorStore(vectors.shape[1])
    store.add(vectors)

    return {
        "campaigns": campaigns,
        "embedder": embedder,
        "store": store
    }


def search_similar_campaigns(question: str, top_k: int = 3) -> dict:

    """Recherche les campagnes les plus proches semantiquement."""

    with _lock:
        index = _build_index()

        if index is None:
            return {
                "results": [],
                "note": "Aucune campagne enregistree dans la memoire."
            }

        query_vector = index["embedder"].embed([question])
        hits = index["store"].search(
            query_vector,
            min(top_k, len(index["campaigns"]))
        )

    results = []
    for position, score in hits:
        results.append({
            "similarity": round(score, 4),
            "campaign": index["campaigns"][position]
        })

    return {
        "question": question,
        "embedding_mode": index["embedder"].mode(),
        "vector_backend": index["store"].backend(),
        "results": results
    }
