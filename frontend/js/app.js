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
  $('s-temp').textContent=W.temperature+'°C';$('h-icon').textContent=icon(W.condition);$('h-temp').textContent=W.temperature+'°C';$('h-cond').textContent=W.condition;$('h-meta').textContent=`${W.location} · ${W.source} · ${W.updated_at}`;$('s-feel').textContent=(W.feels_like??'--')+'°C';
  $('s-hum').textContent=(W.humidity??'--')+'%';$('s-wind').textContent=(W.wind_speed??'--')+' m/s';
  $('analysis').textContent=`${W.location} 현재 ${W.condition}, 기온 ${W.temperature}°C. (출처: ${W.source}, ${W.updated_at})`;
  drawTrend(W.trend);log(`동기화 완료 - ${W.condition} ${W.temperature}°C [${W.source}]${W.source==='fallback'?' · DB 미적재':' · DB 적재'}`,'ok');loadLogs()}
 catch(e){log('동기화 실패: '+e)}}
const ICONS=[['뇌우','⛈️'],['눈','❄️'],['비','🌧️'],['소나기','🌦️'],['이슬비','🌦️'],['빗방울','🌧️'],['안개','🌫️'],['흐림','☁️'],['구름','⛅'],['대체로','🌤️'],['맑음','☀️']];
const icon=c=>(ICONS.find(([k])=>c.includes(k))||[0,'🌈'])[1];
async function loadLogs(){try{const r=await fetch('/api/logs?limit=5');const a=await r.json();
 $('history').innerHTML=a.length?a.map(x=>`<li><span>${x.timestamp.slice(5,16)}</span><b>${x.temperature}°C</b><span>${x.condition}</span></li>`).join(''):'<li>적재된 기록 없음</li>'}
 catch(e){}}
function makeReport(){if(!W){log('먼저 데이터를 동기화하세요');return}
 log(`리포트: ${W.location} ${W.condition}, ${W.temperature}°C (체감 ${W.feels_like}°C), 습도 ${W.humidity}%, 풍속 ${W.wind_speed}m/s`,'ok')}
log('에이전트 시작: 샌드박스 연결됨','ok');syncData();setInterval(syncData,600000);
