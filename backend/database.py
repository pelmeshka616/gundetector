import sqlite3
import json
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent.parent / "incidents.db"


@contextmanager
def get_conn():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def init_db():
    with get_conn() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS incidents (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT NOT NULL,
                camera_id TEXT NOT NULL,
                weapon_class TEXT NOT NULL,
                confidence REAL NOT NULL,
                image_path TEXT NOT NULL,
                status TEXT NOT NULL,
                location TEXT NOT NULL
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS emergency_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                incident_id INTEGER NOT NULL,
                timestamp TEXT NOT NULL,
                channel TEXT NOT NULL,
                payload TEXT NOT NULL,
                FOREIGN KEY(incident_id) REFERENCES incidents(id)
            )
        """)
        conn.commit()


def create_incident(camera_id: str, weapon_class: str, confidence: float, image_path: str, location: str) -> dict:
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO incidents (timestamp, camera_id, weapon_class, confidence, image_path, status, location)
            VALUES (?, ?, ?, ?, ?, 'PENDING', ?)
            """,
            (ts, camera_id, weapon_class, round(confidence, 3), image_path, location),
        )
        incident_id = cur.lastrowid
        conn.commit()
    return {
        "id": incident_id,
        "timestamp": ts,
        "camera_id": camera_id,
        "weapon_class": weapon_class,
        "confidence": round(confidence, 3),
        "image_path": image_path,
        "status": "PENDING",
        "location": location,
    }


def update_incident_status(incident_id: int, status: str):
    with get_conn() as conn:
        conn.execute("UPDATE incidents SET status = ? WHERE id = ?", (status, incident_id))
        conn.commit()


def get_all_incidents(limit: int = 50) -> list[dict]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM incidents ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
    return [dict(r) for r in rows]


def add_emergency_log(incident_id: int, channel: str, payload: dict) -> dict:
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    payload_str = json.dumps(payload, ensure_ascii=False)
    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO emergency_logs (incident_id, timestamp, channel, payload)
            VALUES (?, ?, ?, ?)
            """,
            (incident_id, ts, channel, payload_str),
        )
        log_id = cur.lastrowid
        conn.commit()
    return {
        "id": log_id,
        "incident_id": incident_id,
        "timestamp": ts,
        "channel": channel,
        "payload": payload,
    }


def get_emergency_logs(limit: int = 50) -> list[dict]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM emergency_logs ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
    result = []
    for r in rows:
        item = dict(r)
        item["payload"] = json.loads(item["payload"])
        result.append(item)
    return result
