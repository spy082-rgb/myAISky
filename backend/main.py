"""myAISky - AI Weather & Agent Monitoring Dashboard (1교시 백엔드)

실행:  uvicorn backend.main:app --reload
"""
import os
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import List, Optional

import requests
from fastapi import FastAPI, Query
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


@asynccontextmanager
async def lifespan(_: FastAPI):
    database.init_db()
    print(RUN_GUIDE)
    yield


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


def _kma_get(operation: str, base_date: str, base_time: str, rows: int) -> list:
    r = requests.get(
        f"{KMA_BASE_URL}/{operation}",
        params={
            "serviceKey": KMA_SERVICE_KEY, "dataType": "JSON", "numOfRows": rows,
            "base_date": base_date, "base_time": base_time, "nx": KMA_NX, "ny": KMA_NY,
        },
        timeout=5,
    )
    r.raise_for_status()
    return r.json()["response"]["body"]["items"]["item"]


def _feels_like(temp: float, wind_ms: float) -> float:
    """체감온도: 기온 10도 이하 & 풍속 1.3m/s 이상이면 윈드칠, 아니면 기온 그대로."""
    v = wind_ms * 3.6  # km/h
    if temp <= 10 and v >= 4.8:
        v16 = v ** 0.16
        return round(13.12 + 0.6215 * temp - 11.37 * v16 + 0.3965 * temp * v16, 1)
    return temp


def fetch_kma_weather() -> Optional[dict]:
    """기상청 초단기실황(getUltraSrtNcst) + 초단기예보(getUltraSrtFcst). 실황 실패 시 None."""
    if not KMA_SERVICE_KEY:
        return None
    ref = datetime.now(KST) - timedelta(minutes=45)  # 실황은 정시 약 40분 뒤, 예보는 30분 기준 45분 뒤 제공
    try:
        items = _kma_get("getUltraSrtNcst", ref.strftime("%Y%m%d"), ref.strftime("%H00"), 10)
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
    except Exception as e:
        print(f"[KMA] 예보 호출 실패: {type(e).__name__}")
    return data


def fetch_weather() -> WeatherResponse:
    """기상청 실황 -> 실패 시 더미값."""
    data = fetch_kma_weather() or {
        "temperature": 18.0, "feels_like": 17.0, "humidity": 55, "wind_speed": 2.0,
        "condition": "맑음", "source": "fallback", "trend": [18, 18.5, 19, 19.5, 19, 18.5, 18],
    }
    return WeatherResponse(location=LOCATION_NAME, updated_at=datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S"), **data)


@app.get("/api/weather", response_model=WeatherResponse)
def api_weather():
    """실시간 날씨 반환. 실제 API 데이터(기상청 KMA)는 weather_logs에 자동 적재."""
    w = fetch_weather()
    if w.source != "fallback":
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
