"""KMA 예외 처리/캐시 폴백 검증. 실행(프로젝트 루트): python -m pytest tests/test_kma_healing.py -v"""
import sys
import time
from pathlib import Path

import pytest
import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from backend import database, main  # noqa: E402

DUMMY_KEY = "DUMMY-KEY-FOR-TEST"


class Resp:
    def __init__(self, status=200, json_data=None, text=""):
        self.status_code, self._json, self.text = status, json_data, text

    def json(self):
        if self._json is None:
            raise ValueError("not json")
        return self._json


def ok(items):
    return Resp(200, {"response": {"header": {"resultCode": "00", "resultMsg": "NORMAL_SERVICE"},
                                   "body": {"items": {"item": items}}}})


NCST = [{"category": "T1H", "obsrValue": "10.5"}, {"category": "WSD", "obsrValue": "1.0"},
        {"category": "REH", "obsrValue": "50"}, {"category": "PTY", "obsrValue": "0"}]
FCST = [{"category": "T1H", "fcstValue": "11", "fcstDate": "20260101", "fcstTime": "1200"},
        {"category": "SKY", "fcstValue": "3", "fcstDate": "20260101", "fcstTime": "1200"}]
NODATA = Resp(200, {"response": {"header": {"resultCode": "03", "resultMsg": "NO_DATA"}}})
XML_ERR = Resp(200, text="<OpenAPI_ServiceResponse><cmmMsgHeader><returnAuthMsg>SERVICE_KEY_IS_NOT_REGISTERED_ERROR"
                         "</returnAuthMsg><returnReasonCode>30</returnReasonCode></cmmMsgHeader></OpenAPI_ServiceResponse>")


def good(url, **kw):
    return ok(NCST if "Ncst" in url else FCST)


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "test.db")  # 실제 DB 보호
    database.init_db()
    monkeypatch.setattr(main, "KMA_SERVICE_KEY", DUMMY_KEY)
    monkeypatch.setattr(main, "_cache", None)


def set_get(monkeypatch, fn):
    monkeypatch.setattr(requests, "get", fn)


def raiser(exc):
    def f(url, **kw):
        raise exc
    return f


def warm_cache(monkeypatch):
    set_get(monkeypatch, good)
    assert main.fetch_weather().source == main.SOURCE_KMA


def test_normal(monkeypatch):
    set_get(monkeypatch, good)
    w = main.fetch_weather()
    assert w.source == main.SOURCE_KMA and w.temperature == 10.5 and w.condition == "구름많음"


def test_403_no_cache_fallback_and_key_not_logged(monkeypatch, capsys):
    set_get(monkeypatch, lambda url, **kw: Resp(403, text="Forbidden"))
    w = main.fetch_weather()
    out = capsys.readouterr().out
    assert w.source == "fallback"
    assert "HTTP_403" in out and DUMMY_KEY not in out


def test_http200_error_body_is_diagnosed(monkeypatch, capsys):
    set_get(monkeypatch, lambda url, **kw: XML_ERR)
    assert main.fetch_weather().source == "fallback"
    out = capsys.readouterr().out
    assert "30" in out and "SERVICE_KEY_IS_NOT_REGISTERED" in out and DUMMY_KEY not in out


def test_timeout(monkeypatch, capsys):
    set_get(monkeypatch, raiser(requests.Timeout("x")))
    assert main.fetch_weather().source == "fallback"
    assert "TIMEOUT" in capsys.readouterr().out


def test_no_data_retries_previous_base_time(monkeypatch):
    calls = []

    def f(url, **kw):
        if "Ncst" in url:
            calls.append(kw["params"]["base_time"])
            return NODATA if len(calls) == 1 else ok(NCST)
        return ok(FCST)

    set_get(monkeypatch, f)
    w = main.fetch_weather()
    assert w.source == main.SOURCE_KMA and len(calls) == 2 and calls[0] != calls[1]


def test_no_data_twice_gives_fallback(monkeypatch):
    set_get(monkeypatch, lambda url, **kw: NODATA)
    assert main.fetch_weather().source == "fallback"


def test_cache_used_on_failure(monkeypatch):
    warm_cache(monkeypatch)
    set_get(monkeypatch, lambda url, **kw: Resp(403))
    w = main.fetch_weather()
    assert w.source == main.SOURCE_KMA_CACHED and w.temperature == 10.5


def test_cache_expired_gives_fallback(monkeypatch):
    warm_cache(monkeypatch)
    main._cache["ts"] = time.time() - main.CACHE_TTL_SEC - 60
    set_get(monkeypatch, raiser(requests.Timeout()))
    assert main.fetch_weather().source == "fallback"


def test_cached_and_fallback_not_inserted_but_live_is(monkeypatch):
    set_get(monkeypatch, good)
    main.api_weather()
    assert len(database.list_logs()) == 1
    set_get(monkeypatch, lambda url, **kw: Resp(403))
    assert main.api_weather().source == main.SOURCE_KMA_CACHED
    assert len(database.list_logs()) == 1
    monkeypatch.setattr(main, "_cache", None)
    assert main.api_weather().source == "fallback"
    assert len(database.list_logs()) == 1
