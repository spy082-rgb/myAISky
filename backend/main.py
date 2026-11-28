"""myAISky - AI Weather & Agent Monitoring Dashboard (1교시 백엔드)

실행:  uvicorn backend.main:app --reload
"""
import os
import re
import threading
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import List, Optional

import requests
from apscheduler.schedulers.background import BackgroundScheduler
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from backend import database

BASE_DIR = Path(__file__).resolve().parent
FRONTEND_DIR = BASE_DIR.parent / "frontend"
KST = timezone(timedelta(hours=9))

# 기본 위치: 서울
LOCATION_NAME = "Seoul"
KMA_NX, KMA_NY = 55, 127  # 서울 기상청 격자
KMA_BASE_URL = "https://apis.data.go.kr/1360000/VilageFcstInfoService_2.0"


def _load_dotenv() -> None:
    """프로젝트 루트의 .env(git 제외)를 읽어 환경변수로 등록. 이미 설정된 값은 유지."""
    env = BASE_DIR.parent / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8").splitlines():
            k, sep, v = line.partition("=")
            if sep and not line.lstrip().startswith("#"):
                os.environ.setdefault(k.strip(), v.strip().strip('"'))


_load_dotenv()
KMA_SERVICE_KEY = os.getenv("KMA_SERVICE_KEY", "")  # 공공데이터포털 인증키

RUN_GUIDE = """
==================== myAISky 실행 안내 ====================
 로컬   : uvicorn backend.main:app --reload                      -> http://127.0.0.1:8000
 샌드박스: uvicorn backend.main:app --host 0.0.0.0 --port 8000
 (프로젝트 루트에서 실행 / 또는 run.bat / 기상청 사용 시 KMA_SERVICE_KEY 환경변수 설정)
===========================================================
"""


COLLECT_INTERVAL_MIN = 10   # 기상 데이터 수집 주기(분)
COLLECT_SKIP_WITHIN_MIN = 9  # 마지막 적재가 이 시간 이내면 중복 적재 방지를 위해 건너뜀


def collect_job() -> None:
    """스케줄러 작업: 기상청 데이터를 받아 weather_logs에 적재. 어떤 예외도 밖으로 던지지 않는다."""
    try:
        age = database.minutes_since_last_log()
        if age is not None and age < COLLECT_SKIP_WITHIN_MIN:
            print(f"[SCHED] 건너뜀: 마지막 적재 {age:.1f}분 전")
            return
        w = fetch_weather()
        if w.source != SOURCE_KMA:  # [cached] / fallback 값은 적재하지 않음
            print(f"[SCHED] 미적재: source={w.source}")
            return
        row = database.insert_log(w.temperature, w.condition)
        print(f"[SCHED] 적재 완료: id={row['id']} {w.temperature}C {w.condition}")
    except Exception as e:
        print(f"[SCHED] 작업 실패: {type(e).__name__}")


def build_scheduler() -> BackgroundScheduler:
    sched = BackgroundScheduler(timezone=KST)
    sched.add_job(
        collect_job, "interval", minutes=COLLECT_INTERVAL_MIN, id="collect_weather",
        next_run_time=datetime.now(KST) + timedelta(seconds=5),  # 시작 직후 1회 (최근 적재가 있으면 건너뜀)
        max_instances=1, coalesce=True, misfire_grace_time=300,
    )
    return sched


@asynccontextmanager
async def lifespan(_: FastAPI):
    database.init_db()
    sched = build_scheduler()
    sched.start()
    print(RUN_GUIDE)
    print(f"[SCHED] 스케줄러 시작: {COLLECT_INTERVAL_MIN}분 주기 수집")
    try:
        yield
    finally:
        sched.shutdown(wait=False)
        print("[SCHED] 스케줄러 종료")


app = FastAPI(title="myAISky", lifespan=lifespan)


# ---------------------------------------------------------------- 모델
class WeatherResponse(BaseModel):
    location: str
    temperature: float
    feels_like: Optional[float] = None
    humidity: Optional[int] = None
    wind_speed: Optional[float] = None
    condition: str
    source: str
    updated_at: str
    trend: List[float] = []


# ---------------------------------------------------------------- 날씨 (기상청 KMA)
SOURCE_KMA = "Korea Meteorological Administration (KMA)"
KMA_PTY = {"0": "맑음", "1": "비", "2": "비/눈", "3": "눈", "5": "빗방울", "6": "빗방울/눈날림", "7": "눈날림"}
KMA_SKY = {"1": "맑음", "3": "구름많음", "4": "흐림"}


class KmaError(Exception):
    """기상청 호출 실패. code: HTTP_403, TIMEOUT, 03(NO_DATA), 30 등 / msg는 키가 제거된 요약."""

    def __init__(self, code: str, msg: str = ""):
        super().__init__(f"{code} {msg}".strip())
        self.code, self.msg = code, msg


def _redact(text: str) -> str:
    return text.replace(KMA_SERVICE_KEY, "***") if KMA_SERVICE_KEY else text


def _tag(text: str, name: str) -> str:
    m = re.search(rf"<{name}>\s*([^<]*?)\s*</{name}>", text)
    return m.group(1) if m else ""


_HTTP_HINT = {401: "인증 실패(키 오류/미승인)", 403: "접근 거부(키 미승인/만료/활용신청 확인)", 429: "호출 한도 초과"}


def _kma_get(operation: str, base_date: str, base_time: str, rows: int) -> list:
    """기상청 호출. 모든 실패는 KmaError(code, msg)로 구분해 올린다(키는 노출하지 않음)."""
    try:
        r = requests.get(
            f"{KMA_BASE_URL}/{operation}",
            params={
                "serviceKey": KMA_SERVICE_KEY, "dataType": "JSON", "numOfRows": rows,
                "base_date": base_date, "base_time": base_time, "nx": KMA_NX, "ny": KMA_NY,
            },
            timeout=5,
        )
    except requests.Timeout:
        raise KmaError("TIMEOUT", "응답 시간 초과") from None
    except requests.RequestException as e:
        raise KmaError("NETWORK", type(e).__name__) from None

    body = r.text or ""
    if r.status_code != 200:
        hint = _HTTP_HINT.get(r.status_code, "HTTP 오류")
        detail = _tag(body, "returnAuthMsg") or _tag(body, "resultMsg")
        raise KmaError(f"HTTP_{r.status_code}", _redact(f"{hint} {detail}".strip()))
    try:
        payload = r.json()
    except ValueError:
        # HTTP 200 + XML 오류 본문 (예: SERVICE_KEY_IS_NOT_REGISTERED_ERROR)
        code = _tag(body, "returnReasonCode") or _tag(body, "resultCode") or "NOT_JSON"
        msg = _tag(body, "returnAuthMsg") or _tag(body, "resultMsg") or "JSON이 아닌 응답"
        raise KmaError(code, _redact(msg)) from None
    try:
        resp = payload["response"]
        header = resp["header"]
        if str(header.get("resultCode")) != "00":
            raise KmaError(str(header.get("resultCode")), _redact(str(header.get("resultMsg", ""))))
        items = resp["body"]["items"]["item"]
    except KmaError:
        raise
    except (KeyError, TypeError):
        raise KmaError("BAD_STRUCTURE", "응답 구조 불일치(items.item 없음)") from None
    return [items] if isinstance(items, dict) else list(items)


def _feels_like(temp: float, wind_ms: float) -> float:
    """체감온도: 기온 10도 이하 & 풍속 1.3m/s 이상이면 윈드칠, 아니면 기온 그대로."""
    v = wind_ms * 3.6  # km/h
    if temp <= 10 and v >= 4.8:
        v16 = v ** 0.16
        return round(13.12 + 0.6215 * temp - 11.37 * v16 + 0.3965 * temp * v16, 1)
    return temp


def _ncst_items(ref: datetime) -> list:
    """초단기실황 조회. NO_DATA(03)면 한 시간 이전 base_time으로 1회 재시도."""
    try:
        return _kma_get("getUltraSrtNcst", ref.strftime("%Y%m%d"), ref.strftime("%H00"), 10)
    except KmaError as e:
        if e.code != "03":
            raise
        prev = ref - timedelta(hours=1)  # 자정 경계면 날짜도 함께 하루 전으로 이동
        print(f"[KMA] 실황 NO_DATA({ref:%Y%m%d %H00}) -> {prev:%Y%m%d %H00} 로 재시도")
        return _kma_get("getUltraSrtNcst", prev.strftime("%Y%m%d"), prev.strftime("%H00"), 10)


def fetch_kma_weather() -> Optional[dict]:
    """기상청 초단기실황(getUltraSrtNcst) + 초단기예보(getUltraSrtFcst). 실황 실패 시 None."""
    if not KMA_SERVICE_KEY:
        print("[KMA] 실황 호출 건너뜀: KMA_SERVICE_KEY 미설정")
        return None
    ref = datetime.now(KST) - timedelta(minutes=45)  # 실황은 정시 약 40분 뒤, 예보는 30분 기준 45분 뒤 제공
    try:
        items = _ncst_items(ref)
        v = {i["category"]: i["obsrValue"] for i in items}
        temp, wind = float(v["T1H"]), float(v["WSD"])
        data = {
            "temperature": temp,
            "feels_like": _feels_like(temp, wind),
            "humidity": int(float(v["REH"])),
            "wind_speed": wind,
            "condition": KMA_PTY.get(v.get("PTY", "0"), "맑음"),
            "source": SOURCE_KMA,
            "trend": [temp],
        }
    except KmaError as e:
        print(f"[KMA] 실황 호출 실패: {e.code} {e.msg}")  # 키는 노출하지 않음
        return None
    except Exception as e:
        print(f"[KMA] 실황 호출 실패: {type(e).__name__}")  # 키가 노출되지 않도록 메시지는 출력하지 않음
        return None
    try:  # 예보는 보조 정보(트렌드/하늘상태)이므로 실패해도 실황은 유지
        fc = _kma_get("getUltraSrtFcst", ref.strftime("%Y%m%d"), ref.strftime("%H30"), 60)
        fc.sort(key=lambda i: (i["fcstDate"], i["fcstTime"]))
        data["trend"] += [float(i["fcstValue"]) for i in fc if i["category"] == "T1H"][:6]
        sky = next((i["fcstValue"] for i in fc if i["category"] == "SKY"), None)
        if data["condition"] == "맑음" and sky:  # 강수가 없을 때만 구름 상태 반영
            data["condition"] = KMA_SKY.get(sky, "맑음")
    except KmaError as e:
        print(f"[KMA] 예보 호출 실패: {e.code} {e.msg}")
    except Exception as e:
        print(f"[KMA] 예보 호출 실패: {type(e).__name__}")
    return data


# 마지막 정상 KMA 응답 캐시 (메모리)
CACHE_TTL_SEC = 3 * 3600
SOURCE_KMA_CACHED = SOURCE_KMA + " [cached]"
_cache: Optional[dict] = None  # {"data": dict, "ts": epoch, "at": "YYYY-mm-dd HH:MM:SS"}
_cache_lock = threading.Lock()


def _cache_put(data: dict) -> None:
    global _cache
    with _cache_lock:
        _cache = {"data": dict(data, trend=list(data["trend"])), "ts": time.time(),
                  "at": datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S")}


def _cache_get() -> Optional[dict]:
    """TTL 이내의 캐시를 복사해 반환(없거나 만료면 None)."""
    with _cache_lock:
        c = _cache
    if not c:
        return None
    age = time.time() - c["ts"]
    if age > CACHE_TTL_SEC:
        print(f"[KMA] 캐시 만료({int(age // 60)}분 경과) -> fallback")
        return None
    print(f"[KMA] 실패 -> 캐시 사용({int(age // 60)}분 전 값)")
    return {"data": dict(c["data"], trend=list(c["data"]["trend"]), source=SOURCE_KMA_CACHED), "at": c["at"]}


def fetch_weather() -> WeatherResponse:
    """기상청 실황 -> 실패 시 마지막 정상값 캐시(3시간) -> 없으면 더미값."""
    now = datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S")
    data = fetch_kma_weather()
    if data:
        _cache_put(data)
    else:
        cached = _cache_get()
        if cached:
            data, now = cached["data"], cached["at"]  # updated_at은 실제 관측(캐시) 시각
        else:
            data = {
                "temperature": 18.0, "feels_like": 17.0, "humidity": 55, "wind_speed": 2.0,
                "condition": "맑음", "source": "fallback", "trend": [18, 18.5, 19, 19.5, 19, 18.5, 18],
            }
    return WeatherResponse(location=LOCATION_NAME, updated_at=now, **data)


@app.get("/api/weather", response_model=WeatherResponse)
def api_weather():
    """실시간 날씨 반환. 실제 API 데이터(기상청 KMA)는 weather_logs에 자동 적재."""
    w = fetch_weather()
    if w.source == SOURCE_KMA:  # fallback / [cached] 값은 적재하지 않음(가짜 시계열 방지)
        try:
            database.insert_log(w.temperature, w.condition)
        except Exception as e:
            print(f"[DB] 적재 실패: {type(e).__name__}")
    return w


# ---------------------------------------------------------------- 로그 API (SQLite)
class LogIn(BaseModel):
    temperature: float = Field(ge=-90, le=60)
    condition: str = Field(min_length=1, max_length=50)


class LogOut(LogIn):
    id: int
    timestamp: str


@app.post("/api/logs", response_model=LogOut, status_code=201)
def create_log(body: LogIn):
    return database.insert_log(body.temperature, body.condition.strip())


@app.post("/api/logs/collect", response_model=LogOut, status_code=201)
def collect_log():
    """현재 기상 데이터를 서버에서 직접 받아 DB에 적재."""
    w = fetch_weather()
    if w.source == SOURCE_KMA_CACHED:
        raise HTTPException(status_code=503, detail="기상청 호출 실패: 캐시 값은 적재하지 않습니다")
    return database.insert_log(w.temperature, w.condition)


@app.get("/api/logs", response_model=List[LogOut])
def read_logs(limit: int = Query(50, ge=1, le=500)):
    return database.list_logs(limit)


# ---------------------------------------------------------------- 화면 (frontend/)
app.mount("/static", StaticFiles(directory=FRONTEND_DIR), name="static")


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(FRONTEND_DIR / "index.html")


if __name__ == "__main__":
    print(RUN_GUIDE)
