import os
import time
import requests
from fastmcp import FastMCP

LOCUST_URL = os.getenv("LOCUST_URL", "http://localhost:8089")

print("=" * 80)
print("PERF MCP SERVER STARTED")
print("LOCUST_URL =", LOCUST_URL)
print("=" * 80)


class LocustConnector:

    @staticmethod
    def swarm(host: str, users: int, spawn_rate: float) -> dict:
        payload = {
            "user_count": str(users),
            "spawn_rate": str(spawn_rate),
            "host": host
        }
        print("SWARM PAYLOAD =", payload)
        r = requests.post(f"{LOCUST_URL}/swarm", data=payload, timeout=30)
        print("SWARM RESPONSE =", r.status_code)
        r.raise_for_status()
        return {"status_code": r.status_code, "body": r.text}

    @staticmethod
    def stop() -> dict:
        r = requests.post(f"{LOCUST_URL}/stop", timeout=10)
        return {"status_code": r.status_code, "body": r.text}

    @staticmethod
    def stats() -> dict:
        r = requests.get(f"{LOCUST_URL}/stats/requests", timeout=10)
        r.raise_for_status()
        return r.json()

    @staticmethod
    def reset() -> None:
        r = requests.post(f"{LOCUST_URL}/stats/reset", timeout=10)
        print("RESET RESPONSE =", r.status_code)
        if r.status_code not in [200, 201, 204]:
            raise Exception(f"Reset failed: {r.status_code} - {r.text}")


def execute_load(host, users, spawn_rate, duration_s) -> dict:
    print("=" * 80)
    print("START LOAD TEST")
    print("HOST =", host, "| USERS =", users, "| DURATION =", duration_s)
    print("=" * 80)
    LocustConnector.reset()
    LocustConnector.swarm(host, users, spawn_rate)
    deadline = time.time() + duration_s
    while time.time() < deadline:
        time.sleep(5)
        stats = LocustConnector.stats()
        print("LOCUST STATE =", stats.get("state", ""))
        if stats.get("state") == "stopped":
            break
    LocustConnector.stop()
    time.sleep(2)
    return LocustConnector.stats()


def extract_metrics(stats: dict) -> dict:
    rows = stats.get("stats", [])
    aggregated = next((r for r in rows if r.get("name") == "Aggregated"), {})
    percentiles = stats.get("current_response_time_percentiles", {})
    return {
        "state": stats.get("state"),
        "user_count": stats.get("user_count"),
        "total_rps": stats.get("current_rps"),
        "fail_ratio": stats.get("fail_ratio"),
        "avg_response_time": aggregated.get("avg_response_time"),
        "min_response_time": aggregated.get("min_response_time"),
        "max_response_time": aggregated.get("max_response_time"),
        "median_response_time": aggregated.get("median_response_time"),
        "p95_response_time": aggregated.get("response_time_percentile_0.95",
                              percentiles.get("response_time_percentile_0.95")),
        "p99_response_time": aggregated.get("response_time_percentile_0.99",
                              percentiles.get("response_time_percentile_0.99")),
        "total_requests": aggregated.get("num_requests"),
        "failed_requests": aggregated.get("num_failures"),
    }


def s1_load_testing(url, transaction, users, spawn_rate, duration_minutes) -> dict:
    stats = execute_load(url, users, spawn_rate, duration_minutes * 60)
    metrics = extract_metrics(stats)
    return {
        "test_type": "S1",
        "configuration": {"url": url, "transaction": transaction,
                          "users": users, "spawn_rate": spawn_rate,
                          "duration_minutes": duration_minutes},
        "metrics": metrics,
        "observations": "Test S1 terminé"
    }


mcp = FastMCP("perf-testing-coordinator")


@mcp.tool()
def run_s1_load_test(url: str, transaction: str, users: int = 100,
                     spawn_rate: float = 10, duration_minutes: int = 5):
    """S1 - Load & concurrency test: throughput, P95, P99, fail rate."""
    return s1_load_testing(url, transaction, users, spawn_rate, duration_minutes)


@mcp.tool()
def run_s2_response_time(url: str, transaction: str, users: int = 50,
                         spawn_rate: float = 10, duration_minutes: int = 5,
                         sla_threshold_ms: int = 2000, sla_percentile: str = "P95"):
    """S2 - Response time vs SLA threshold at P50/P95/P99."""
    stats = execute_load(url, users, spawn_rate, duration_minutes * 60)
    m = extract_metrics(stats)
    key = "p95_response_time" if sla_percentile == "P95" else \
          ("p99_response_time" if sla_percentile == "P99" else "median_response_time")
    value = m[key]
    return {
        "test_type": "S2",
        "sla": {"percentile": sla_percentile, "threshold_ms": sla_threshold_ms,
                "value_ms": value, "ok": value is not None and value <= sla_threshold_ms},
        "metrics": m
    }


@mcp.tool()
def run_s3_stress_test(url: str, transaction: str, max_users: int = 500,
                       spawn_rate: float = 50, step_users: int = 100,
                       step_minutes: int = 2):
    """S3 - Stress: ramps up by steps until failure or max_users."""
    results = []
    users = step_users
    while users <= max_users:
        stats = execute_load(url, users, spawn_rate, step_minutes * 60)
        m = extract_metrics(stats)
        results.append({"users": users, "metrics": m})
        print(f"S3 STEP users={users} fail_ratio={m['fail_ratio']} p95={m['p95_response_time']}")
        if (m["fail_ratio"] or 0) > 0.05:   # >5% failures = breaking point
            return {"test_type": "S3", "breaking_point_users": users,
                    "steps": results, "observations": "Breaking point reached (>5% errors)"}
        users += step_users
    return {"test_type": "S3", "breaking_point_users": None,
            "steps": results, "observations": f"Stable up to {max_users} users"}


@mcp.tool()
def analyze_test_results(stats: dict):
    """Analyze raw Locust stats JSON and extract key metrics."""
    return extract_metrics(stats)


if __name__ == "__main__":
    mcp.run(transport="streamable-http", host="0.0.0.0", port=8000)