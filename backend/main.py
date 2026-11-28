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
LAT, LON = 37.5665, 126.9780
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


# ---------------------------------------------------------------- 날씨
WMO_KO = {
    0: "맑음", 1: "대체로 맑음", 2: "구름 조금", 3: "흐림",
    45: "안개", 48: "안개", 51: "이슬비", 53: "이슬비", 55: "이슬비",
    61: "비", 63: "비", 65: "강한 비", 71: "눈", 73: "눈", 75: "강한 눈",
    80: "소나기", 81: "소나기", 82: "강한 소나기", 95: "뇌우",
}
KMA_PTY = {"0": "맑음", "1": "비", "2": "비/눈", "3": "눈", "5": "빗방울", "6": "빗방울/눈날림", "7": "눈날림"}


def fetch_kma_weather() -> Optional[dict]:
    """기상청 초단기실황 (공공데이터포털). 키가 없거나 실패하면 None."""
    if not KMA_SERVICE_KEY:
        return None
    now = datetime.now(KST) - timedelta(minutes=45)  # 실황은 정시 이후 약 40분 뒤 제공
    try:
        r = requests.get(
            f"{KMA_BASE_URL}/getUltraSrtNcst",
            params={
                "serviceKey": KMA_SERVICE_KEY, "dataType": "JSON", "numOfRows": 10,
                "base_date": now.strftime("%Y%m%d"), "base_time": now.strftime("%H00"),
                "nx": KMA_NX, "ny": KMA_NY,
            },
            timeout=5,
        )
        r.raise_for_status()
        items = r.json()["response"]["body"]["items"]["item"]
        v = {i["category"]: i["obsrValue"] for i in items}
        return {
            "temperature": float(v["T1H"]),
            "humidity": int(float(v["REH"])),
            "wind_speed": float(v["WSD"]),
            "condition": KMA_PTY.get(v.get("PTY", "0"), "맑음"),
            "source": "KMA",
        }
    except Exception as e:
        print(f"[KMA] 호출 실패: {type(e).__name__}")  # 키가 노출되지 않도록 메시지는 출력하지 않음
        return None


def fetch_open_meteo() -> Optional[dict]:
    """Open-Meteo (키 불필요). 현재값 + 최근 시간별 기온 트렌드."""
    try:
        r = requests.get(
            "https://api.open-meteo.com/v1/forecast",
            params={
                "latitude": LAT, "longitude": LON, "timezone": "Asia/Seoul",
                "current": "temperature_2m,apparent_temperature,relative_humidity_2m,wind_speed_10m,weather_code",
                "hourly": "temperature_2m", "past_hours": 6, "forecast_hours": 6,
            },
            timeout=5,
        )
        r.raise_for_status()
        d = r.json()
        c = d["current"]
        return {
            "temperature": c["temperature_2m"],
            "feels_like": c["apparent_temperature"],
            "humidity": int(c["relative_humidity_2m"]),
            "wind_speed": c["wind_speed_10m"],
            "condition": WMO_KO.get(c["weather_code"], "알 수 없음"),
            "source": "Open-Meteo",
            "trend": d["hourly"]["temperature_2m"][:13],
        }
    except Exception:
        return None


def fetch_weather() -> WeatherResponse:
    """기상청 -> Open-Meteo -> 더미값 순으로 시도."""
    data = fetch_kma_weather()
    meteo = fetch_open_meteo()
    if data and meteo:  # 기상청 실황 + Open-Meteo 트렌드/체감온도 보강
        data.setdefault("feels_like", meteo["feels_like"])
        data["trend"] = meteo["trend"]
    data = data or meteo or {
        "temperature": 18.0, "feels_like": 17.0, "humidity": 55, "wind_speed": 2.0,
        "condition": "맑음", "source": "fallback", "trend": [16, 16.5, 17, 18, 19, 19.5, 19, 18.5, 18, 17.5, 17, 16.5, 16],
    }
    return WeatherResponse(location=LOCATION_NAME, updated_at=datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S"), **data)


@app.get("/api/weather", response_model=WeatherResponse)
def api_weather():
    """실시간 날씨 반환. 실제 API 데이터(기상청/Open-Meteo)는 weather_logs에 자동 적재."""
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
