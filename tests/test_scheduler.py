"""10분 주기 수집 스케줄러 검증. 실행(프로젝트 루트): python -m pytest tests/ -v"""
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from backend import database, main  # noqa: E402


@pytest.fixture(autouse=True)
def tmp_db(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "t.db")
    database.init_db()


def weather(source, temp=10.0, cond="맑음"):
    return main.WeatherResponse(location="Seoul", temperature=temp, condition=cond, source=source,
                                updated_at="2026-01-01 00:00:00")


def set_last_log_minutes_ago(minutes):
    ts = (datetime.now(database.KST) - timedelta(minutes=minutes)).strftime("%Y-%m-%d %H:%M:%S")
    with database.get_conn() as c:
        c.execute("INSERT INTO weather_logs (temperature, condition, timestamp) VALUES (1, 'x', ?)", (ts,))


def test_job_inserts_real_kma_data(monkeypatch):
    monkeypatch.setattr(main, "fetch_weather", lambda: weather(main.SOURCE_KMA, 7.5, "흐림"))
    main.collect_job()
    rows = database.list_logs()
    assert len(rows) == 1 and rows[0]["temperature"] == 7.5 and rows[0]["condition"] == "흐림"


@pytest.mark.parametrize("source", ["fallback", main.SOURCE_KMA_CACHED])
def test_job_does_not_store_cached_or_fallback(monkeypatch, source):
    monkeypatch.setattr(main, "fetch_weather", lambda: weather(source))
    main.collect_job()
    assert database.list_logs() == []


def test_job_skips_when_recent_row_exists(monkeypatch):
    set_last_log_minutes_ago(3)
    monkeypatch.setattr(main, "fetch_weather", lambda: pytest.fail("최근 적재가 있으면 호출하면 안 됨"))
    main.collect_job()
    assert len(database.list_logs()) == 1


def test_job_runs_when_last_row_is_old(monkeypatch):
    set_last_log_minutes_ago(11)
    monkeypatch.setattr(main, "fetch_weather", lambda: weather(main.SOURCE_KMA))
    main.collect_job()
    assert len(database.list_logs()) == 2


def test_job_swallows_exceptions(monkeypatch):
    def boom():
        raise RuntimeError("x")
    monkeypatch.setattr(main, "fetch_weather", boom)
    main.collect_job()  # 예외가 밖으로 나오면 스케줄러 스레드가 죽을 수 있음
    assert database.list_logs() == []


def test_minutes_since_last_log_empty_and_value():
    assert database.minutes_since_last_log() is None
    set_last_log_minutes_ago(5)
    assert 4.5 < database.minutes_since_last_log() < 6


def test_scheduler_registers_10_minute_job():
    s = main.build_scheduler()
    job = s.get_job("collect_weather")
    assert job is not None
    assert job.trigger.interval == timedelta(minutes=10)
    assert job.max_instances == 1 and job.coalesce is True


def test_app_lifespan_starts_and_stops_scheduler(monkeypatch):
    started, stopped = [], []
    real = main.build_scheduler()

    class Fake:
        def start(self): started.append(1)
        def shutdown(self, wait=False): stopped.append(1)

    monkeypatch.setattr(main, "build_scheduler", lambda: Fake())
    with TestClient(main.app):
        assert started == [1] and stopped == []
    assert stopped == [1]
    assert real.get_job("collect_weather")
