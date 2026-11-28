"""myAISky - AI Weather & Agent Monitoring Dashboard (1교시 백엔드)

실행:  uvicorn app:app --reload
"""
import os
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import List, Optional

import requests
from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

BASE_DIR = Path(__file__).resolve().parent
KST = timezone(timedelta(hours=9))

# 기본 위치: 서울
LOCATION_NAME = "Seoul"
LAT, LON = 37.5665, 126.9780
KMA_NX, KMA_NY = 60, 127  # 서울 기상청 격자
KMA_SERVICE_KEY = os.getenv("KMA_SERVICE_KEY", "")  # 공공데이터포털 인증키 (선택)

RUN_GUIDE = """
==================== myAISky 실행 안내 ====================
 로컬   : uvicorn app:app --reload                      -> http://127.0.0.1:8000
 샌드박스: uvicorn app:app --host 0.0.0.0 --port 8000
 (프로젝트 루트에서 실행 / 기상청 사용 시 KMA_SERVICE_KEY 환경변수 설정)
===========================================================
"""


@asynccontextmanager
async def lifespan(_: FastAPI):
    print(RUN_GUIDE)
    yield


app = FastAPI(title="myAISky", lifespan=lifespan)
app.mount("/images", StaticFiles(directory=BASE_DIR / "images"), name="images")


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
            "https://apis.data.go.kr/1360000/VilageFcstInfoService_2.0/getUltraSrtNcst",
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
    except Exception:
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
    return fetch_weather()


# ---------------------------------------------------------------- 화면
HTML = """<!doctype html>
<html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>myAISky</title>
<style>
*{box-sizing:border-box}
body{margin:0;min-height:100vh;font-family:'Segoe UI','Malgun Gothic',sans-serif;color:#2d2a26;
 background:#9ec5e8 url('/images/sky.jpg');background-size:cover;background-position:center;background-attachment:fixed;
 display:flex;justify-content:center;padding:32px 16px}
.container{width:100%;max-width:1100px;background:rgba(248,245,238,.93);border-radius:28px;padding:28px 32px;
 box-shadow:0 20px 60px rgba(30,50,80,.25);height:fit-content}
header{display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap}
h1{margin:0;font-size:2rem;letter-spacing:-.5px}
.sub{color:#7a746a;font-size:.9rem;margin-top:2px}
.badge{display:flex;align-items:center;gap:8px;background:#e6f3e8;color:#2f6b3b;padding:8px 14px;border-radius:999px;font-size:.85rem;font-weight:600}
.dot{width:9px;height:9px;border-radius:50%;background:#34c759;box-shadow:0 0 0 4px rgba(52,199,89,.25)}
.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:14px;margin:24px 0}
.card{background:#fff;border-radius:18px;padding:18px;box-shadow:0 4px 14px rgba(0,0,0,.06)}
.card .label{font-size:.78rem;color:#8a8478;text-transform:uppercase;letter-spacing:.06em}
.card .value{font-size:1.9rem;font-weight:700;margin-top:6px}
.main{display:grid;grid-template-columns:1.4fr 1fr;gap:16px}
@media(max-width:800px){.main{grid-template-columns:1fr}}
h2{margin:0 0 12px;font-size:1.05rem}
#analysis{color:#5a554c;line-height:1.6;margin-bottom:12px}
svg{width:100%;height:150px}
.log{background:#2b2d31;color:#d7dae0;border-radius:18px;padding:18px;display:flex;flex-direction:column}
.log h2{color:#fff}
#log{font:12.5px/1.7 Consolas,monospace;overflow-y:auto;max-height:260px;flex:1}
#log .t{color:#7d8590}#log .ok{color:#7ee787}
.panel{margin-top:16px;display:flex;align-items:center;gap:12px;flex-wrap:wrap}
.panel h2{margin:0 12px 0 0}
button{border:0;border-radius:12px;padding:11px 18px;font-size:.9rem;font-weight:600;cursor:pointer;background:#3b6ea5;color:#fff}
button.alt{background:#e4ddcf;color:#3d3a33}button:hover{opacity:.88}
</style></head><body>
<div class="container">
 <header>
  <div><h1>myAISky</h1><div class="sub">AI Weather &amp; Agent Monitoring Dashboard</div></div>
  <div class="badge"><span class="dot"></span>24/7 Sandbox Active</div>
 </header>

 <section class="stats">
  <div class="card"><div class="label">현재 기온</div><div class="value" id="s-temp">--</div></div>
  <div class="card"><div class="label">체감 온도</div><div class="value" id="s-feel">--</div></div>
  <div class="card"><div class="label">습도</div><div class="value" id="s-hum">--</div></div>
  <div class="card"><div class="label">풍속</div><div class="value" id="s-wind">--</div></div>
 </section>

 <section class="main">
  <div class="card">
   <h2>실시간 기상 데이터 분석</h2>
   <div id="analysis">데이터를 불러오는 중…</div>
   <h2>온도 트렌드 (±6시간)</h2>
   <svg id="chart" viewBox="0 0 400 150" preserveAspectRatio="none"></svg>
  </div>
  <div class="log"><h2>AI 에이전트 실시간 로그</h2><div id="log"></div></div>
 </section>

 <section class="card panel" style="margin-top:16px">
  <h2>Manual Control Panel</h2>
  <button onclick="syncData()">데이터 동기화</button>
  <button class="alt" onclick="makeReport()">리포트 생성</button>
 </section>
</div>
<script>
let W=null;
const $=id=>document.getElementById(id);
function log(msg,cls){const t=new Date().toLocaleTimeString('ko-KR',{hour12:false});
 $('log').insertAdjacentHTML('beforeend',`<div><span class="t">[${t}]</span> <span class="${cls||''}">${msg}</span></div>`);
 $('log').scrollTop=1e9}
function drawTrend(a){if(!a||a.length<2)return;const mn=Math.min(...a),mx=Math.max(...a),r=(mx-mn)||1;
 const pts=a.map((v,i)=>[i*400/(a.length-1),130-(v-mn)/r*100]);
 $('chart').innerHTML=`<polyline fill="none" stroke="#3b6ea5" stroke-width="3" points="${pts.map(p=>p.join(',')).join(' ')}"/>`+
  pts.map(p=>`<circle cx="${p[0]}" cy="${p[1]}" r="3.5" fill="#3b6ea5"/>`).join('')}
async function syncData(){log('날씨 데이터 동기화 요청…');
 try{const r=await fetch('/api/weather');W=await r.json();
  $('s-temp').textContent=W.temperature+'°C';$('s-feel').textContent=(W.feels_like??'--')+'°C';
  $('s-hum').textContent=(W.humidity??'--')+'%';$('s-wind').textContent=(W.wind_speed??'--')+' m/s';
  $('analysis').textContent=`${W.location} 현재 ${W.condition}, 기온 ${W.temperature}°C. (출처: ${W.source}, ${W.updated_at})`;
  drawTrend(W.trend);log(`동기화 완료 - ${W.condition} ${W.temperature}°C [${W.source}]`,'ok')}
 catch(e){log('동기화 실패: '+e)}}
function makeReport(){if(!W){log('먼저 데이터를 동기화하세요');return}
 log(`리포트: ${W.location} ${W.condition}, ${W.temperature}°C (체감 ${W.feels_like}°C), 습도 ${W.humidity}%, 풍속 ${W.wind_speed}m/s`,'ok')}
log('에이전트 시작: 샌드박스 연결됨','ok');syncData();setInterval(syncData,600000);
</script></body></html>"""


@app.get("/", response_class=HTMLResponse)
def index():
    return HTML


if __name__ == "__main__":
    print(RUN_GUIDE)
