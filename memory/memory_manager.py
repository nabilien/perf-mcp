import os
import sqlite3
from datetime import datetime

DB_FILE = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "performance_memory.db"
)


def init_db():

    conn = sqlite3.connect(DB_FILE)

    conn.execute("""
        CREATE TABLE IF NOT EXISTS campaigns (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            application TEXT,
            transaction_name TEXT,
            execution_date TEXT,
            users INTEGER,
            p95 REAL,
            p99 REAL,
            avg_response_time REAL,
            error_rate REAL
        )
    """)

    conn.commit()
    conn.close()


def save_campaign(
        application,
        transaction_name,
        users,
        p95,
        p99,
        avg_response_time,
        error_rate):

    conn = sqlite3.connect(DB_FILE)

    conn.execute("""
        INSERT INTO campaigns(
            application,
            transaction_name,
            execution_date,
            users,
            p95,
            p99,
            avg_response_time,
            error_rate
        )
        VALUES (?,?,?,?,?,?,?,?)
    """, (
        application,
        transaction_name,
        datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        users,
        p95,
        p99,
        avg_response_time,
        error_rate
    ))

    conn.commit()
    conn.close()


def get_last_campaign():

    conn = sqlite3.connect(DB_FILE)
    conn.row_factory = sqlite3.Row

    row = conn.execute(
        "SELECT * FROM campaigns ORDER BY id DESC LIMIT 1"
    ).fetchone()

    conn.close()

    if row is None:
        return None

    return dict(row)


def get_last_n_campaigns(count=5):

    conn = sqlite3.connect(DB_FILE)
    conn.row_factory = sqlite3.Row

    rows = conn.execute(
        "SELECT * FROM campaigns ORDER BY id DESC LIMIT ?",
        (count,)
    ).fetchall()

    conn.close()

    return [dict(r) for r in rows]


def compare_last_campaigns():

    campaigns = get_last_n_campaigns(2)

    if len(campaigns) < 2:
        return {
            "error": "Pas assez de campagnes enregistrées pour comparer (2 minimum)."
        }

    current, previous = campaigns[0], campaigns[1]

    def delta(key):

        a = current.get(key)
        b = previous.get(key)

        if a is None or b is None:
            return None

        return round(a - b, 3)

    return {
        "current": current,
        "previous": previous,
        "delta_p95": delta("p95"),
        "delta_p99": delta("p99"),
        "delta_avg_response_time": delta("avg_response_time"),
        "delta_error_rate": delta("error_rate")
    }


def get_all_campaigns():

    conn = sqlite3.connect(DB_FILE)
    conn.row_factory = sqlite3.Row

    rows = conn.execute(
        "SELECT * FROM campaigns ORDER BY id ASC"
    ).fetchall()

    conn.close()

    return [dict(r) for r in rows]