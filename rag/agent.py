"""Agent d'analyse et conseiller performance.

Construit le contexte d'analyse (derniere campagne, comparaison avec la
precedente, campagnes similaires via RAG, detection de saturation, SLA)
et produit une analyse deterministe : deltas, verdicts, causes probables,
recommandations. L'explication en langage naturel est formulee par l'agent
Mistral appelant a partir de ce contexte.
"""

from memory.memory_manager import get_last_campaign, get_last_n_campaigns
from rag.rag_engine import campaign_to_text, search_similar_campaigns

SLA_MS = 2000
STABILITY_PCT = 10


def _pct(previous, current):

    if previous in (None, 0) or current is None:
        return None

    return round((current - previous) / previous * 100, 1)


def analyze_pair(previous: dict, current: dict) -> dict:

    p95 = _pct(previous.get("p95"), current.get("p95"))
    p99 = _pct(previous.get("p99"), current.get("p99"))
    avg = _pct(
        previous.get("avg_response_time"),
        current.get("avg_response_time")
    )
    users = _pct(previous.get("users"), current.get("users"))

    prev_error = (previous.get("error_rate") or 0) * 100
    curr_error = (current.get("error_rate") or 0) * 100
    error_pp = round(curr_error - prev_error, 2)

    if p95 is None:
        verdict = "unknown"
    elif p95 > STABILITY_PCT:
        verdict = "slower"
    elif p95 < -STABILITY_PCT:
        verdict = "faster"
    else:
        verdict = "stable"

    causes = []

    if verdict == "slower" and error_pp <= 1:
        causes.append(
            "augmentation de la latence backend "
            "(p95 en hausse sans hausse des erreurs)"
        )

    if error_pp > 2:
        causes.append(
            "hausse du taux d'erreur : saturation probable "
            "ou instabilite applicative"
        )

    if users is not None and p95 is not None and users > 20 and p95 > 20:
        causes.append(
            "charge utilisateur superieure avec degradation "
            "proportionnelle des temps de reponse"
        )

    if verdict == "stable":
        causes.append("comportement conforme a la campagne precedente")

    if not causes:
        causes.append(
            "variation non significative par rapport a la campagne precedente"
        )

    summary = "Comparaison avec la campagne precedente : "

    if verdict == "slower":
        summary += "la campagne est %s%% plus lente (p95 : %s ms -> %s ms)." % (
            abs(p95), previous.get("p95"), current.get("p95")
        )
    elif verdict == "faster":
        summary += "la campagne est %s%% plus rapide (p95 : %s ms -> %s ms)." % (
            abs(p95), previous.get("p95"), current.get("p95")
        )
    elif verdict == "stable":
        summary += "temps de reponse stables (p95 : %s ms -> %s ms)." % (
            previous.get("p95"), current.get("p95")
        )
    else:
        summary += "donnees insuffisantes pour comparer."

    summary += " Cause probable : %s." % causes[0]

    return {
        "verdict": verdict,
        "deltas": {
            "p95_pct": p95,
            "p99_pct": p99,
            "avg_response_time_pct": avg,
            "users_pct": users,
            "error_rate_points": error_pp
        },
        "p95_ms": {
            "previous": previous.get("p95"),
            "current": current.get("p95")
        },
        "probable_causes": causes,
        "summary": summary
    }


def explain_last_campaign() -> dict:

    campaigns = get_last_n_campaigns(2)

    if not campaigns:
        return {"error": "Aucune campagne enregistree dans la memoire."}

    current = campaigns[0]

    comparison = None
    if len(campaigns) > 1:
        comparison = analyze_pair(campaigns[1], current)

    similar = search_similar_campaigns(
        campaign_to_text(current),
        top_k=3
    )

    return {
        "current_campaign": current,
        "comparison_with_previous": comparison,
        "similar_campaigns": similar.get("results", []),
        "rag_context": {
            "embedding_mode": similar.get("embedding_mode"),
            "note": (
                "Contexte pret pour l'agent : utiliser la comparaison, "
                "les campagnes similaires et les causes probables pour "
                "formuler l'explication."
            )
        }
    }


def _detect_saturation(campaigns: list) -> dict:

    ordered = sorted(campaigns, key=lambda c: c.get("users") or 0)

    for previous, current in zip(ordered, ordered[1:]):

        p95_previous = previous.get("p95")
        p95_current = current.get("p95")
        error_pct = (current.get("error_rate") or 0) * 100

        if p95_previous and p95_current and p95_current > 2 * p95_previous:
            return {
                "detected": True,
                "around_users": current.get("users"),
                "evidence": (
                    "p95 passe de %s ms a %s ms entre %s et %s utilisateurs" % (
                        p95_previous, p95_current,
                        previous.get("users"), current.get("users")
                    )
                )
            }

        if error_pct > 5:
            return {
                "detected": True,
                "around_users": current.get("users"),
                "evidence": (
                    "taux d'erreur de %.1f%% a %s utilisateurs" % (
                        error_pct, current.get("users")
                    )
                )
            }

    return {"detected": False}


def _sla_status(campaign: dict) -> dict:

    p95 = campaign.get("p95")

    if p95 is None:
        return {"evaluated": False}

    return {
        "evaluated": True,
        "sla_objective_ms": SLA_MS,
        "p95_ms": p95,
        "met": p95 <= SLA_MS
    }


def performance_advisor(question: str) -> dict:

    similar = search_similar_campaigns(question, top_k=5)
    campaigns = get_last_n_campaigns(20)
    last = get_last_campaign()

    saturation = _detect_saturation(campaigns)
    sla = _sla_status(last) if last else {"evaluated": False}

    recommendations = []

    if sla.get("evaluated") and not sla.get("met"):
        recommendations.append(
            "Le p95 (%s ms) depasse l'objectif SLA (%s ms) : investiguer "
            "les transactions les plus lentes avant d'augmenter la charge." % (
                sla["p95_ms"], SLA_MS
            )
        )

    if saturation.get("detected"):
        recommendations.append(
            "Saturation observee autour de %s utilisateurs : dimensionner "
            "l'infrastructure pour ce seuil ou limiter la charge en dessous." % (
                saturation["around_users"]
            )
        )

    if last and (last.get("error_rate") or 0) > 0.05:
        recommendations.append(
            "Taux d'erreur eleve : verifier la sante applicative "
            "et les timeouts avant tout test supplementaire."
        )

    if not recommendations:
        recommendations.append(
            "Aucun probleme majeur detecte : poursuivre les campagnes et "
            "comparer systematiquement avec l'historique "
            "(compare_previous_campaigns) pour valider les ameliorations."
        )

    return {
        "question": question,
        "similar_campaigns": similar.get("results", []),
        "history": {
            "campaign_count": len(campaigns),
            "campaigns": campaigns
        },
        "saturation_analysis": saturation,
        "sla_analysis": sla,
        "recommendations": recommendations,
        "advisor_note": (
            "Contexte assemble pour l'agent Mistral : formuler la "
            "recommandation a partir de recommendations, "
            "saturation_analysis, sla_analysis et similar_campaigns."
        )
    }
