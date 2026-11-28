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
  drawTrend(W.trend);log(`동기화 완료 - ${W.condition} ${W.temperature}°C [${W.source}]`,'ok');saveLog()}
 catch(e){log('동기화 실패: '+e)}}
async function saveLog(){try{const r=await fetch('/api/logs',{method:'POST',headers:{'Content-Type':'application/json'},
  body:JSON.stringify({temperature:W.temperature,condition:W.condition})});
  if(!r.ok)throw new Error(r.status);const d=await r.json();log(`DB 적재 완료 - id ${d.id} (${d.timestamp})`,'ok')}
 catch(e){log('DB 적재 실패: '+e)}}
function makeReport(){if(!W){log('먼저 데이터를 동기화하세요');return}
 log(`리포트: ${W.location} ${W.condition}, ${W.temperature}°C (체감 ${W.feels_like}°C), 습도 ${W.humidity}%, 풍속 ${W.wind_speed}m/s`,'ok')}
log('에이전트 시작: 샌드박스 연결됨','ok');syncData();setInterval(syncData,600000);
