# Pont MCP : votre pipeline de perf testing exposé à Mistral (Vibe / Le Chat)
#
# Architecture câblée (correspond à votre schéma) :
#
#   Utilisateur ──MCP──▶ perf_testing_coordinator ──▶ s1 / s2 / s3
#                            │                           │
#                            ▼                           ▼
#                      locust_executor ◀──────────── locust_connector ──▶ Locust
#                            │
#                            ▼
#                      results_analyzer
#
# Prérequis : pip install fastmcp requests
# 1. Lancez Locust :       locust -f locustfile.py        (UI sur http://127.0.0.1:8089)
# 2. Lancez ce serveur :   python perf_mcp_server.py      (écoute sur http://0.0.0.0:8000/mcp)
# 3. Exposez en HTTPS :    ngrok http 8000
# 4. Dans Mistral : chat.mistral.ai → Connectors → + Add Connector → Custom MCP
#    Nom : perf-testing   |   URL : https://<id>.ngrok-free.app/mcp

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

LOCUST_URL = os.getenv("LOCUST_URL", "http://127.0.0.1:8089")
init_db()

# ---------------------------------------------------------------------------
# locust_connector : couche d'accès à l'API REST de Locust
# ---------------------------------------------------------------------------

class LocustConnector:
    @staticmethod
    def swarm(host: str, users: int, spawn_rate: float) -> dict:
        r = requests.post(f"{LOCUST_URL}/swarm",
                          data={
    "host": host,
    "user_count": str(users),
    "spawn_rate": str(spawn_rate)
}
                          timeout=10)
        return {"status_code": r.status_code, "body": r.text}

    @staticmethod
    def stop() -> dict:
        r = requests.post(f"{LOCUST_URL}/stop", timeout=10)
        return {"status_code": r.status_code, "body": r.text}

    @staticmethod
    def stats() -> dict:
        return requests.get(f"{LOCUST_URL}/stats/requests", timeout=10).json()

    @staticmethod
    def reset() -> None:
        requests.post(f"{LOCUST_URL}/stats/reset", timeout=10)


# ---------------------------------------------------------------------------
# locust_executor : exécute un scénario de charge et collecte les métriques
# ---------------------------------------------------------------------------

def execute_load(host: str, users: int, spawn_rate: float, duration_s: int) -> dict:
    LocustConnector.reset()
    LocustConnector.swarm(host, users, spawn_rate)
    deadline = time.time() + duration_s
    state = ""
    while time.time() < deadline:
        time.sleep(5)
        state = LocustConnector.stats().get("state", "")
        if state == "stopped":
            break
    LocustConnector.stop()
    time.sleep(2)
    return LocustConnector.stats()


def extract_metrics(stats: dict) -> dict:
    """Extrait les métriques d'une réponse /stats/requests (Locust 2.47 :
    agrégats dans la ligne "Aggregated" du tableau stats, percentiles
    nommés response_time_percentile_0.95 / 0.99)."""
    row = stats.get("total") or {}
    if not row:
        rows = stats.get("stats") or []
        row = next((r for r in rows if r.get("name") == "Aggregated"), rows[-1] if rows else {})
    pct = stats.get("current_response_time_percentiles") or {}
    return {
        "state": stats.get("state"),
        "user_count": stats.get("user_count"),
        "total_rps": stats.get("current_rps", row.get("current_rps")),
        "fail_ratio": stats.get("fail_ratio", row.get("fail_ratio")),
        "avg_response_time": row.get("avg_response_time"),
        "min_response_time": row.get("min_response_time"),
        "max_response_time": row.get("max_response_time"),
        "median_response_time": row.get("median_response_time"),
        "p95_response_time": row.get("response_time_percentile_0.95", pct.get("response_time_percentile_0.95")),
        "p99_response_time": row.get("response_time_percentile_0.99", pct.get("response_time_percentile_0.99")),
        "total_requests": row.get("num_requests"),
        "failed_requests": row.get("num_failures"),
    }


# ---------------------------------------------------------------------------
# s1_load_testing : test de charge & concurrence (S1)
# ---------------------------------------------------------------------------

def s1_load_testing(url: str, transaction: str, users: int, spawn_rate: float,
                    duration_minutes: int) -> dict:
    stats = execute_load(url, users, spawn_rate, duration_minutes * 60)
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
        "configuration": {"url": url, "transaction": transaction, "users": users,
                          "spawn_rate": spawn_rate, "duration_minutes": duration_minutes},
        "metrics": m,
        "observations": "Test S1 terminé — vérifier P95/P99 et taux d'erreur ci-dessus.",
    }


# ---------------------------------------------------------------------------
# s2_sla_validation : validation des SLA de temps de réponse (S2)
# ---------------------------------------------------------------------------

def s2_sla_validation(metrics: dict, sla_objective_ms: float) -> dict:
    p95 = metrics.get("p95_response_time") or 0
    p99 = metrics.get("p99_response_time") or 0
    avg = metrics.get("avg_response_time") or 0
    compliant = p95 <= sla_objective_ms and p99 <= sla_objective_ms * 1.5
    return {
        "test_type": "S2",
        "sla_objective_ms": sla_objective_ms,
        "avg_response_time": avg,
        "p95": p95,
        "p99": p99,
        "max_response_time": metrics.get("max_response_time"),
        "compliance": "Compliant" if compliant else "Non-Compliant",
        "findings": "P95 conforme au SLA" if p95 <= sla_objective_ms
                    else f"P95 ({p95} ms) dépasse l'objectif SLA ({sla_objective_ms} ms)",
    }


# ---------------------------------------------------------------------------
# s3_stress_testing : test de stress & breakpoint (S3)
# ---------------------------------------------------------------------------

def s3_stress_testing(url: str, transaction: str, start_users: int, increment_step: int,
                      max_users: int, duration_per_step_minutes: int) -> dict:
    history = []
    degradation_point = None
    breaking_point = None
    users = start_users
    while users <= max_users:
        stats = execute_load(url, users, max(1, users // 10), duration_per_step_minutes * 60)
        m = extract_metrics(stats)
        m["step_users"] = users
        history.append(m)
        if degradation_point is None and (m["fail_ratio"] or 0) > 0.01:
            degradation_point = users
        if (m["fail_ratio"] or 0) > 0.10 or (m["p99_response_time"] or 0) > 10000:
            breaking_point = users
            break
        users += increment_step
    return {
        "test_type": "S3",
        "configuration": {"url": url, "transaction": transaction, "start_users": start_users,
                          "increment_step": increment_step, "max_users": max_users,
                          "duration_per_step_minutes": duration_per_step_minutes},
        "load_progression": history,
        "first_degradation_point": degradation_point,
        "breaking_point": breaking_point,
    }


# ---------------------------------------------------------------------------
# results_analyzer : analyse intelligente des résultats (S1/S2/S3)
# ---------------------------------------------------------------------------

def analyze_results(metrics: dict, test_type: str) -> dict:
    avg = metrics.get("avg_response_time") or 0
    p95 = metrics.get("p95_response_time") or 0
    p99 = metrics.get("p99_response_time") or 0
    rps = metrics.get("total_rps") or 0
    err = metrics.get("fail_ratio") or 0
    if err > 0.05 or p99 > 5000:
        risk, readiness = "Critical", "Not Ready"
    elif err > 0.01 or p95 > 2000:
        risk, readiness = "High", "Conditionally Ready"
    elif err > 0 or p95 > 1000:
        risk, readiness = "Medium", "Conditionally Ready"
    else:
        risk, readiness = "Low", "Ready"
    return {
        "test_type": test_type,
        "kpi": {"avg_response_time": avg, "p95": p95, "p99": p99,
                "throughput_rps": rps, "error_rate": err},
        "risk_level": risk,
        "production_readiness": readiness,
        "recommendations": [
            "Vérifier la saturation CPU/mémoire côté backend" if risk in ("High", "Critical") else "Aucune action urgente requise",
            "Analyser les requêtes lentes (P99) et les indexes base de données",
            "Rejouer le test après optimisation pour confirmer la conformité SLA",
        ],
    }


# ---------------------------------------------------------------------------
# perf_testing_coordinator : orchestre la campagne complète S1 → S2 → S3
# ---------------------------------------------------------------------------

def run_performance_campaign(url: str, transaction: str, users: int, spawn_rate: float,
                             duration_minutes: int, sla_objective_ms: float,
                             max_users: int, step_duration_minutes: int = 2) -> dict:
    s1 = s1_load_testing(url, transaction, users, spawn_rate, duration_minutes)
    s2 = s2_sla_validation(s1["metrics"], sla_objective_ms)
    s3 = s3_stress_testing(url, transaction, users, max(10, users // 2), max_users,
                           step_duration_minutes)
    s3_final = s3["load_progression"][-1] if s3["load_progression"] else {}
    report = analyze_results(s3_final, "S3")
    return {
        "campaign": {"url": url, "transaction": transaction},
        "s1_load_testing": s1,
        "s2_sla_validation": s2,
        "s3_stress_testing": {k: s3[k] for k in ("first_degradation_point", "breaking_point")},
        "results_analysis": report,
    }


# ---------------------------------------------------------------------------
# Exposition MCP à Mistral — perf_testing_coordinator en façade
# ---------------------------------------------------------------------------

mcp = FastMCP("perf-testing-coordinator")


@mcp.tool()
def run_s1_load_test(url: str, transaction: str, users: int = 100,
                     spawn_rate: float = 10, duration_minutes: int = 5) -> dict:
    """S1 — Test de charge & concurrence : simule `users` utilisateurs sur `url` (transaction) et retourne throughput, P95, P99, taux d'erreur."""
    return s1_load_testing(url, transaction, users, spawn_rate, duration_minutes)


@mcp.tool()
def run_S2_validate_sla(sla_objective_ms: float = 2000) -> dict:
    """S2 — Valide le SLA de temps de réponse du dernier test Locust contre `sla_objective_ms` (ex: 2000 ms). Retourne Compliant / Non-Compliant."""
    return s2_sla_validation(extract_metrics(LocustConnector.stats()), sla_objective_ms)


@mcp.tool()
def run_s3_stress_test(url: str, transaction: str, start_users: int = 100,
                       increment_step: int = 100, max_users: int = 2000,
                       duration_per_step_minutes: int = 2) -> dict:
    """S3 — Test de stress progressif : monte la charge par paliers jusqu'à `max_users` et identifie les points de dégradation et de rupture."""
    return s3_stress_testing(url, transaction, start_users, increment_step,
                             max_users, duration_per_step_minutes)


@mcp.tool()
def analyze_test_results(test_type: str = "S1") -> dict:
    """Analyse les résultats du dernier test Locust (S1, S2 ou S3) : KPIs, niveau de risque, recommandations, production readiness."""
    return analyze_results(extract_metrics(LocustConnector.stats()), test_type)


@mcp.tool()
def run_full_performance_campaign(url: str, transaction: str, users: int = 100,
                                  spawn_rate: float = 10, duration_minutes: int = 5,
                                  sla_objective_ms: float = 2000, max_users: int = 2000) -> dict:
    """Campagne complète orchestrée : S1 (charge) → S2 (SLA) → S3 (stress/breakpoint) → analyse des résultats."""
    return run_performance_campaign(url, transaction, users, spawn_rate,
                                    duration_minutes, sla_objective_ms, max_users)


@mcp.tool()
def get_last_test_campaign():
    return get_last_campaign()


@mcp.tool()
def get_last_test_campaigns(count: int = 5):
    return get_last_n_campaigns(count)


@mcp.tool()
def compare_previous_campaigns():
    return compare_last_campaigns()
    mcp.run(transport="streamable-http", host="0.0.0.0", port=8000)