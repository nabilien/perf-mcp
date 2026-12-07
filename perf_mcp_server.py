import os
import time
import requests

from fastmcp import FastMCP

from memory.memory_manager import (
    init_db,
    save_campaign,
    get_last_campaign,
    get_last_n_campaigns,
    compare_last_campaigns
)

from rag.agent import (
    explain_last_campaign as agent_explain_last_campaign,
    performance_advisor as agent_performance_advisor
)
from rag.rag_engine import (
    search_similar_campaigns as rag_search_similar_campaigns
)

LOCUST_URL = os.getenv(
    "LOCUST_URL",
    "http://localhost:8089"
)

init_db()

mcp = FastMCP(
    "perf-testing-coordinator",
    instructions=(
        "Serveur d'ingenierie de la performance pilotant Locust. "
        "Workflow type : "
        "1) run_s1_load_test lance un test de charge sur une URL (l'URL est obligatoire) ; "
        "2) run_S2_validate_sla valide le SLA sur le p95 du test en cours ; "
        "3) analyze_test_results analyse les metriques du test en cours ; "
        "4) explain_last_campaign explique la derniere campagne enregistree ; "
        "5) get_last_test_campaign, get_last_test_campaigns et "
        "compare_previous_campaigns consultent l'historique ; "
        "6) search_similar_campaigns fait une recherche semantique (RAG) ; "
        "7) performance_advisor repond aux questions d'amelioration ; "
        "8) run_s3_stress_test cherche le point de saturation par paliers ; "
        "9) run_full_performance_campaign enchaine S1 + SLA + S3. "
        "Apres chaque test, presenter les metriques (p95, p99, taux d'erreur) "
        "et conclure avec un verdict clair."
    )
)


class LocustConnector:

    @staticmethod
    def swarm(host: str, users: int, spawn_rate: float) -> dict:

        r = requests.post(
            f"{LOCUST_URL}/swarm",
            data={
                "host": host,
                "user_count": str(users),
                "spawn_rate": str(spawn_rate)
            },
            timeout=10
        )

        return {
            "status_code": r.status_code,
            "body": r.text
        }

    @staticmethod
    def stop() -> dict:

        r = requests.post(
            f"{LOCUST_URL}/stop",
            timeout=10
        )

        return {
            "status_code": r.status_code,
            "body": r.text
        }

    @staticmethod
    def stats() -> dict:

        return requests.get(
            f"{LOCUST_URL}/stats/requests",
            timeout=10
        ).json()

    @staticmethod
    def reset() -> None:

        requests.post(
            f"{LOCUST_URL}/stats/reset",
            timeout=10
        )


def execute_load(
    host: str,
    users: int,
    spawn_rate: float,
    duration_s: int
) -> dict:

    LocustConnector.reset()

    LocustConnector.swarm(
        host,
        users,
        spawn_rate
    )

    deadline = time.time() + duration_s

    while time.time() < deadline:

        time.sleep(5)

        state = LocustConnector.stats().get(
            "state",
            ""
        )

        if state == "stopped":
            break

    LocustConnector.stop()

    time.sleep(2)

    return LocustConnector.stats()


def extract_metrics(stats: dict) -> dict:

    rows = stats.get("stats") or []

    row = next(
        (
            r
            for r in rows
            if r.get("name") == "Aggregated"
        ),
        {}
    )

    pct = stats.get(
        "current_response_time_percentiles",
        {}
    )

    return {
        "state": stats.get("state"),
        "user_count": stats.get("user_count"),
        "total_rps": stats.get("current_rps"),
        "fail_ratio": stats.get("fail_ratio"),
        "avg_response_time": row.get("avg_response_time"),
        "min_response_time": row.get("min_response_time"),
        "max_response_time": row.get("max_response_time"),
        "median_response_time": row.get("median_response_time"),
        "p95_response_time": row.get(
            "response_time_percentile_0.95",
            pct.get(
                "response_time_percentile_0.95"
            )
        ),
        "p99_response_time": row.get(
            "response_time_percentile_0.99",
            pct.get(
                "response_time_percentile_0.99"
            )
        ),
        "total_requests": row.get("num_requests"),
        "failed_requests": row.get("num_failures")
    }


def s1_load_testing(
    url: str,
    transaction: str,
    users: int,
    spawn_rate: float,
    duration_minutes: int
) -> dict:

    stats = execute_load(
        url,
        users,
        spawn_rate,
        duration_minutes * 60
    )

    m = extract_metrics(stats)

    save_campaign(
        application=url,
        transaction_name=transaction,
        users=users,
        p95=m.get("p95_response_time"),
        p99=m.get("p99_response_time"),
        avg_response_time=m.get("avg_response_time"),
        error_rate=m.get("fail_ratio")
    )

    return {
        "test_type": "S1",
        "configuration": {
            "url": url,
            "transaction": transaction,
            "users": users,
            "spawn_rate": spawn_rate,
            "duration_minutes": duration_minutes
        },
        "metrics": m
    }


def s2_sla_validation(
    metrics: dict,
    sla_objective_ms: float
) -> dict:

    p95 = metrics.get("p95_response_time")

    if p95 is None:
        return {
            "test_type": "S2",
            "sla_objective_ms": sla_objective_ms,
            "error": "Aucune métrique disponible (aucun test en cours ?)"
        }

    met = p95 <= sla_objective_ms

    return {
        "test_type": "S2",
        "sla_objective_ms": sla_objective_ms,
        "p95_response_time_ms": p95,
        "sla_met": met,
        "verdict": "PASSED" if met else "FAILED"
    }


def analyze_results(
    metrics: dict,
    test_type: str
) -> dict:

    findings = []

    p95 = metrics.get("p95_response_time")
    fail = metrics.get("fail_ratio") or 0

    if p95 is None:
        findings.append("Aucune métrique disponible : aucun test en cours ?")
    elif p95 > 2000:
        findings.append(f"Temps de réponse p95 élevé : {p95} ms (> 2000 ms).")
    else:
        findings.append(f"Temps de réponse p95 acceptable : {p95} ms.")

    if fail > 0.05:
        findings.append(f"Taux d'erreur élevé : {fail * 100:.2f} %.")
    else:
        findings.append(f"Taux d'erreur faible : {fail * 100:.2f} %.")

    return {
        "test_type": test_type,
        "metrics": metrics,
        "findings": findings
    }


def s3_stress_testing(
    url: str,
    transaction: str,
    start_users: int,
    increment_step: int,
    max_users: int,
    duration_per_step_minutes: int
) -> dict:

    steps = []
    users = start_users

    while users <= max_users:

        stats = execute_load(
            url,
            users,
            10,
            duration_per_step_minutes * 60
        )

        m = extract_metrics(stats)
        m["users"] = users
        steps.append(m)

        if (m.get("fail_ratio") or 0) >= 0.10:
            break

        users += increment_step

    return {
        "test_type": "S3",
        "steps": steps
    }


def run_performance_campaign(
    url: str,
    transaction: str,
    users: int,
    spawn_rate: float,
    duration_minutes: int,
    sla_objective_ms: float,
    max_users: int
) -> dict:

    s1 = s1_load_testing(
        url,
        transaction,
        users,
        spawn_rate,
        duration_minutes
    )

    s2 = s2_sla_validation(
        s1["metrics"],
        sla_objective_ms
    )

    s3 = s3_stress_testing(
        url,
        transaction,
        users,
        100,
        max_users,
        1
    )

    return {
        "test_type": "FULL",
        "s1_load": s1,
        "s2_sla": s2,
        "s3_stress": s3
    }


@mcp.tool()
def run_s1_load_test(
    url: str,
    transaction: str,
    users: int = 100,
    spawn_rate: float = 10,
    duration_minutes: int = 5
):
    """Lance un test de charge S1 sur une URL cible avec Locust.

    Parametres :
    - url : URL complete de l'application cible (ex : https://exemple.com). Obligatoire.
    - transaction : nom logique de la transaction testee (ex : Home, Login).
    - users : nombre d'utilisateurs simultanes.
    - spawn_rate : nombre d'utilisateurs demarres par seconde.
    - duration_minutes : duree de la charge en minutes.

    Montee en charge, maintien pendant la duree, puis collecte des metriques
    (p95, p99, RPS, taux d'erreur) et enregistrement de la campagne en memoire.
    Retourne la configuration du test et les metriques complete.
    """
    return s1_load_testing(
        url,
        transaction,
        users,
        spawn_rate,
        duration_minutes
    )


@mcp.tool()
def get_last_test_campaign():
    """Retourne la derniere campagne de test enregistree en memoire :
    date, application, transaction, utilisateurs, p95, p99, taux d'erreur."""
    return get_last_campaign()


@mcp.tool()
def get_last_test_campaigns(
    count: int = 5
):
    """Retourne les N dernieres campagnes enregistrees en memoire,
    de la plus recente a la plus ancienne."""
    return get_last_n_campaigns(count)


@mcp.tool()
def compare_previous_campaigns():
    """Compare les deux dernieres campagnes : deltas de p95, p99, temps de
    reponse moyen et taux d'erreur. Utile pour juger une amelioration ou une
    degradation de performance entre deux tests."""
    return compare_last_campaigns()


@mcp.tool()
def run_S2_validate_sla(
    sla_objective_ms: float = 2000
):
    """Valide le SLA sur le test en cours ou le dernier test execute :
    verifie si le p95 respecte l'objectif en millisecondes (2000 ms par
    defaut). Retourne PASSED ou FAILED."""
    return s2_sla_validation(
        extract_metrics(
            LocustConnector.stats()
        ),
        sla_objective_ms
    )


@mcp.tool()
def run_s3_stress_test(
    url: str,
    transaction: str,
    start_users: int = 100,
    increment_step: int = 100,
    max_users: int = 2000,
    duration_per_step_minutes: int = 2
):
    """Lance un test de stress S3 par paliers : la charge augmente par
    increments jusqu'a max_users ou jusqu'a un taux d'erreur >= 10 %.
    Permet de determiner le point de saturation de l'application.

    Parametres :
    - url : URL complete de la cible. Obligatoire.
    - transaction : nom logique de la transaction testee.
    - start_users : nombre d'utilisateurs du premier palier.
    - increment_step : utilisateurs ajoutes a chaque palier.
    - max_users : limite d'utilisateurs a ne pas depasser.
    - duration_per_step_minutes : duree de chaque palier en minutes.

    Attention : test long (somme des durees de tous les paliers).
    """
    return s3_stress_testing(
        url,
        transaction,
        start_users,
        increment_step,
        max_users,
        duration_per_step_minutes
    )


@mcp.tool()
def analyze_test_results(
    test_type: str = "S1"
):
    """Analyse les metriques du test en cours ou du dernier test execute
    (p95, taux d'erreur) et retourne une liste de constats avec un verdict."""
    return analyze_results(
        extract_metrics(
            LocustConnector.stats()
        ),
        test_type
    )


@mcp.tool()
def run_full_performance_campaign(
    url: str,
    transaction: str,
    users: int = 100,
    spawn_rate: float = 10,
    duration_minutes: int = 5,
    sla_objective_ms: float = 2000,
    max_users: int = 2000
):
    """Execute une campagne de performance complete en une seule fois :
    1) test de charge S1, 2) validation SLA sur le p95, 3) test de stress
    S3 par paliers jusqu'a max_users.

    Parametres :
    - url : URL complete de la cible. Obligatoire.
    - transaction : nom logique de la transaction testee.
    - users / spawn_rate / duration_minutes : parametres du test de charge S1.
    - sla_objective_ms : objectif p95 en millisecondes.
    - max_users : limite d'utilisateurs pour le stress S3.

    Attention : campagne longue (duree S1 + duree de chaque palier de stress).
    Retourne les resultats des trois etapes.
    """

    return run_performance_campaign(
        url,
        transaction,
        users,
        spawn_rate,
        duration_minutes,
        sla_objective_ms,
        max_users
    )


@mcp.tool()
def search_similar_campaigns(question: str, top_k: int = 3):
    """Recherche semantique des campagnes de performance les plus proches
    d'une question, dans la memoire des campagnes.

    Exemples : "campagnes de charge stables a 100 utilisateurs",
    "tests avec un taux d'erreur eleve",
    "stress tests similaires au dernier".

    Retourne les campagnes les plus similaires avec leur score.
    """
    return rag_search_similar_campaigns(question, top_k)


@mcp.tool()
def explain_last_campaign():
    """Analyse la derniere campagne de performance : comparaison avec la
    precedente (deltas p95/p99/erreurs), causes probables et campagnes
    similaires via RAG.

    Retourne le contexte complet permettant d'expliquer les resultats.
    """
    return agent_explain_last_campaign()


@mcp.tool()
def performance_advisor(question: str):
    """Conseiller expert en performance : repond a une question en
    s'appuyant sur l'historique des campagnes, les campagnes similaires
    (RAG), la detection de saturation et l'analyse SLA, puis propose
    des recommandations.

    Exemples : "Why did my SLA fail?",
    "What user count is causing saturation?",
    "Suggest performance improvements".
    """
    return agent_performance_advisor(question)


if __name__ == "__main__":

    if os.getenv("MCP_TRANSPORT") == "stdio":
        mcp.run(transport="stdio")
    else:
        mcp.run(
            transport="streamable-http",
            host="127.0.0.1",
            port=8000
        )
