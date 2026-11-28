"""SQLite 적재 허브 - weather_logs.db (backend/ 내부에 자동 생성)."""
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterator, List, Optional

DB_PATH = Path(__file__).resolve().parent / "weather_logs.db"
KST = timezone(timedelta(hours=9))

SCHEMA = """
CREATE TABLE IF NOT EXISTS weather_logs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    temperature REAL    NOT NULL,
    condition   TEXT    NOT NULL,
    timestamp   TEXT    NOT NULL
)
"""


@contextmanager
def get_conn() -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    """DB 파일과 테이블이 없으면 자동 생성."""
    with get_conn() as conn:
        conn.execute(SCHEMA)


def insert_log(temperature: float, condition: str) -> dict:
    """파라미터 바인딩으로 안전하게 적재하고 저장된 행을 반환."""
    ts = datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S")
    with get_conn() as conn:
        cur = conn.execute(
            "INSERT INTO weather_logs (temperature, condition, timestamp) VALUES (?, ?, ?)",
            (temperature, condition, ts),
        )
        return {"id": cur.lastrowid, "temperature": temperature, "condition": condition, "timestamp": ts}


def list_logs(limit: int = 50) -> List[dict]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT id, temperature, condition, timestamp FROM weather_logs ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return [dict(r) for r in rows]


def minutes_since_last_log() -> Optional[float]:
    """마지막 적재 후 경과 분. 적재 기록이 없으면 None."""
    with get_conn() as conn:
        row = conn.execute("SELECT timestamp FROM weather_logs ORDER BY id DESC LIMIT 1").fetchone()
    if not row:
        return None
    last = datetime.strptime(row["timestamp"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=KST)
    return (datetime.now(KST) - last).total_seconds() / 60
