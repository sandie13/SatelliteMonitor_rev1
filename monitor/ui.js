'use strict';
let byId=new Map(), page=0, rows=[], stats=false, previousArea=[], requestId=0, timer;
const fmt=n=>n.toLocaleString('ru-RU');
const utc=t=>new Date(t*1000).toISOString().slice(11,19);
const date=t=>new Date(t*1000).toLocaleDateString('ru-RU',{timeZone:'UTC'});
const esc=s=>String(s).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;');
const perPage=30;
function toast(message){
  clearTimeout(timer);
  $('toast').textContent=message;$('toast').hidden=false;
  timer=setTimeout(()=>$('toast').hidden=true,4200);
}
async function get(path,ms=25000){
  if(/^\/(orbit|forecast|track)\?/.test(path))path+='&version='+version;
  const res=await fetch(path,{signal:AbortSignal.timeout(ms)});
  if(!res.ok)throw Error(res.status);
  return res.json();
}
async function updateOrbit(item){
  if(item.busy)return;
  item.busy=true;
  const t=epoch;
  try{
    const orbit=await get('/orbit?id='+item.s.id+'&epoch='+new Date(t*1000).toISOString());
    item.points=orbit.points;item.time=t;redraw();
  }catch{
    if(!item.failed)toast('Не удалось построить орбиту '+item.s.name);
    item.failed=true;
  }finally{item.busy=false}
}
function choose(s,multi=false,move=true){
  if(groupView){setTab(false);move=true}
  pass=null;
  $('history').hidden=true;
  if(multi&&selected.has(s.id)){
    selected.delete(s.id);active=[...selected.values()].at(-1)?.s;
  }else{
    if(!multi)selected.clear();
    if(selected.size>=palette.length)return toast('Можно сравнить до шести орбит');
    const shade=palette.find(c=>![...selected.values()].some(i=>i.color===c));
    const item={s,color:shade};selected.set(s.id,item);active=s;
    if(move)focus(s);
    updateOrbit(item);
  }
  $('tooltip').hidden=true;
  $('scroll').scrollTop=0;render();
}
function metric(label,value){return '<div><small>'+label+'</small><b>'+value+'</b></div>'}
function details(){
  const s=active,box=$('details');
  box.hidden=!s;
  if(!s)return;
  const [lon,lat,h,v]=s.pos||[];
  const item=selected.get(s.id);
  box.innerHTML=`<div class="line"><h2 style="color:${item.color}">${esc(s.name)}</h2><button id="close" title="Убрать все орбиты">×</button></div>
    <small>NORAD ${s.id} · ${esc(s.designation)}${s.group==="Прочие"?"":" · "+s.group}</small>
    <div class="metrics">${s.pos?metric('Высота',h.toFixed(1)+' км')+metric('Скорость',v.toFixed(3)+' км/с'):''}
    ${metric('Период',s.period.toFixed(1)+' мин')+metric('Наклонение',s.inc.toFixed(2)+'°')}</div>
    <p>${s.pos?'Широта '+lat.toFixed(3)+'° · Долгота '+lon.toFixed(3)+'°':'Координаты недоступны'}<br>
    Эксцентриситет ${s.ecc}<br>Эпоха OMM · ${esc(s.time.slice(0,19).replace('T',' '))} UTC</p>
    <div class="line"><button id="locate">В центр</button><button id="historyButton">История</button></div>
    <small>${recording?.last?(!recording.missing.includes(s.id)?'Есть в последнем пакете MongoDB':'Вне последнего пакета MongoDB'):'Ctrl + клик для сравнения орбит'}</small>
    <div id="pass">${pass?.track?'Трасса над областью · '+(pass.openLeft?'до ':'')+utc(pass.entry)+' – '+(pass.openRight?'после ':'')+utc(pass.exit)+' UTC'+
    (pass.before.length||pass.after.length?'<br>Пунктир — вне окна прогноза.':'')+
    (pass.openLeft||pass.openRight?'<br>За 2 часа граница не достигнута.':'')+(pass.preview?'<br>По точкам прогноза, шаг 20 с.':''):''}</div>
    <div class="line" id="pins"></div>`;
  $('historyButton').onclick=historyChart;
  $('close').onclick=()=>{pass=null;$('history').hidden=true;active=null;selected.clear();render()};
  $('locate').onclick=()=>focus(s);
  if(selected.size>1)for(const {s:other,color} of selected.values()){
    const btn=document.createElement('button');btn.textContent=other.name+' ×';
    btn.style.color=color;btn.title='Убрать орбиту';btn.onclick=()=>choose(other,true,false);
    $('pins').append(btn);
  }
}
function drawHint(){
  $('hint').textContent='Точек '+area.length+' · '+(area.length<3?'Нужно минимум 3':'Замкните контур');
  $('undo').disabled=!area.length;$('finish').disabled=area.length<3;
  redraw();
}
function setDrawing(value){
  if(!value)$('toast').hidden=true;
  drawing=value;$('draw').hidden=value;$('drawing').hidden=!value;
  $('resetArea').hidden=value||!area.length;
  $('area').hidden=groupView||value||!area.length;
  surface.style.cursor=value?'crosshair':'grab';
  drawHint();page=0;render();
}
function clearForecast(){pass=null;requestId++;forecast=null;$('period').replaceChildren();$('predict').disabled=false;$('predict').textContent='Рассчитать прогноз'}
$('draw').onclick=()=>{
  previousArea=area;area=[];clearForecast();setDrawing(true);
  toast('Нажимайте на глобус, чтобы добавить вершины. Перетаскивайте для вращения.');
};
$('cancel').onclick=()=>{area=previousArea;setDrawing(false)};
$('undo').onclick=()=>{area.pop();drawHint()};
$('resetArea').onclick=()=>{area=[];clearForecast();setDrawing(false)};
function finishArea(){
  if(area.length<3)return;
  const middle=d3.geoCentroid({type:'MultiPoint',coordinates:area});
  if(area.some(p=>d3.geoDistance(p,middle)>1.39))return toast('Уменьшите область до одного полушария');
  const g=d3.geoGnomonic().rotate([-middle[0],-middle[1]]).scale(1).translate([0,0]);
  const pts=area.map(v=>g(v));
  const cross=(a,b,c)=> (b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0]);
  for(let i=0;i<pts.length;i++)for(let j=i+2;j<pts.length;j++){
    if(i===0&&j===pts.length-1)continue;
    const a=pts[i],b=pts[i+1],c=pts[j],d=pts[(j+1)%pts.length];
    if(cross(a,b,c)*cross(a,b,d)<=0&&cross(c,d,a)*cross(c,d,b)<=0)
      return toast('Границы пересекаются. Отмените последнюю точку.');
  }
  if(Math.abs(d3.polygonArea(pts))<1e-10)return toast('Добавьте точку вне прямой');
  $('history').hidden=true;selected.clear();active=null;setTab(groupView?'groups':false);setDrawing(false);
  $('scroll').scrollTop=0;
}
$('finish').onclick=finishArea;
document.addEventListener('keydown',e=>{
  if(e.target.matches('input,select,button')&&e.key!=='Escape')return;
  if(e.key==='Escape'&&drawing)$('cancel').click();
  if(e.key==='Enter'&&drawing)finishArea();
  if(!e.ctrlKey&&!e.metaKey&&['+','=','-'].includes(e.key))magnify(e.key==='-'?1/1.35:1.35);
});
$('minutes').onchange=()=>{clearForecast();page=0;render()};
$('predict').onclick=async()=>{
  const key=++requestId;
  $('predict').disabled=true;$('predict').textContent='Расчёт…';
  try{
    const data=await get('/forecast?minutes='+$('minutes').value+'&area='+encodeURIComponent(JSON.stringify(area)));
    if(key!==requestId)return;
    pass=null;forecast=data;page=0;
    $('period').innerHTML=`${date(data.start)} · ${utc(data.start)} – ${utc(data.end)} UTC<br>Только будущие входы. Начавшиеся пролёты автоматически исчезают из списка. Высота и скорость указаны на входе. Нажмите строку, чтобы увидеть трассу. Пунктир показывает продолжение за пределами прогноза.<button id="now">Вернуться к текущим</button>`;
    $('now').onclick=()=>{clearForecast();page=0;render()};
    render();
  }catch{if(key===requestId)toast('Прогноз недоступен. Повторите расчёт.')}
  finally{if(key===requestId){$('predict').disabled=false;$('predict').textContent='Обновить прогноз'}}
};
async function showPass(s,entry){
  choose(s,false,false);
  const target={track:entry[5],before:[],after:[],entry:entry[1],exit:entry[2],preview:true};
  pass=target;
  center=d3.geoCentroid({type:'MultiPoint',coordinates:area});
  const angle=Math.max(...area.map(v=>d3.geoDistance(center,v)));
  zoom=Math.min(25,1/Math.sin(Math.min(Math.PI/2,angle)));
  details();redraw(true);
  try{
    const result=await get('/track?id='+s.id+'&start='+entry[1]+'&end='+entry[2]+
      '&left='+forecast.start+'&right='+forecast.end+'&area='+encodeURIComponent(JSON.stringify(area)),8000);
    if(pass!==target)return;
    Object.assign(target,result,{preview:false});details();redraw();
  }catch{if(pass===target){target.fallback=true;details();redraw()}}
}
let historyKey=0,recording=null;
function renderHistory(box,result,notice){
  const values=result.rows;
  const series=result.series||[[0,values.length]];
  const stamp=t=>date(t)+' '+utc(t);
  const duration=seconds=>{
    const minutes=Math.floor(seconds/60),days=Math.floor(minutes/1440);
    return (days?days+' дн. ':'')+(minutes>=60?Math.floor(minutes%1440/60)+' ч ':'')+(minutes%60)+' мин';
  };
  box.innerHTML=notice+'<p>Всего измерений · '+fmt(result.count)+
    (result.series?' &nbsp; / &nbsp; Серий · '+fmt(series.length):'')+
    (result.step>1?'<br>Средние за '+result.step/60+' мин · диапазон по всем измерениям':'')+'</p>'+
    '<div id="historyPlots"></div>';
  const plots=$('historyPlots');
  function plot(index=-1){
    const ranges=index<0?series:[series[index]];
    const start=values[ranges[0][0]][0],end=index<0?result.end:values[ranges[0][1]-1][0];
    const x=d3.scaleLinear().domain([start,end]).range([4,276]);
    plots.innerHTML=(index<0?'':'<p>Выбранная серия · '+fmt(series[index][1]-series[index][0])+' изм.</p>')+'<small>'+stamp(start)+' – '+stamp(end)+' UTC</small>';
    for(const i of [1,2]){
      const limits=index<0?result.limits[i-1]:d3.extent(values.slice(...series[index]),v=>v[i]);
      const y=d3.scaleLinear().domain(limits).range([70,6]);
      const line=d3.line().x(v=>x(v[0])).y(v=>y(v[i]));
      const title=i===1?'Высота, км':'Скорость, км/с';
      plots.insertAdjacentHTML('beforeend','<div class="line">'+title+'<small>'+limits.map(v=>v.toFixed(3)).join(' – ')+'</small></div>');
      const svg=d3.select(plots).append('svg').attr('viewBox','0 0 280 76');
      for(const [a,b] of ranges){
        let first=a;
        for(let j=a;j<b;j++){
          if(j+1<b&&(result.series||values[j+1][0]-values[j][0]<=Math.max(30,result.step*2)))continue;
          if(first!==j)svg.append('path').attr('d',line(values.slice(first,j+1)));
          if(x(values[j][0])-x(values[first][0])<3)
            svg.append('circle').attr('cx',x(values[j][0])).attr('cy',y(values[j][i])).attr('r',2.4).attr('fill','currentColor');
          first=j+1;
        }
      }
    }
    box.querySelectorAll('[data-series]').forEach(btn=>btn.setAttribute('aria-pressed',+btn.dataset.series===index));
  }
  if(series.length>1){
    box.insertAdjacentHTML('beforeend','<p>Перерыв больше минуты разделяет серии. Выберите строку, чтобы увеличить участок.</p><button data-series="-1">Весь период</button><div id="sessions"></div>');
    const list=$('sessions');
    for(let i=series.length-1;i>=0;i--){
      const [a,b]=series[i], first=values[a][0],last=values[b-1][0];
      const label=stamp(first)+(b-a===1?'':' – '+(date(first)===date(last)?utc(last):stamp(last)));
      list.insertAdjacentHTML('beforeend','<button data-series="'+i+'"><span>'+label+'</span><b>'+fmt(b-a)+'</b></button>');
      if(i)list.insertAdjacentHTML('beforeend','<small>Перерыв · '+duration(first-values[a-1][0])+'</small>');
    }
    box.querySelectorAll('[data-series]').forEach(btn=>btn.onclick=()=>{
      plot(+btn.dataset.series);plots.scrollIntoView({block:'nearest'});
    });
  }
  plot();
}
async function historyChart(){
  if(!active)return;
  const key=++historyKey;
  const panel=$('history'),box=$('graphs');
  panel.hidden=false;box.textContent='Загрузка…';
  try{
    const period=$('hours').value;
    const result=await get('/history?summary=1&id='+active.id+'&hours='+period,period==='all'?52000:25000);
    const values=result.rows;
    if(key!==historyKey)return;
    const notice=(result.warnings?.includes('no_config')?'<p>Подключение MongoDB не настроено.</p>':
      result.warnings?.length?'<p>Не удалось прочитать часть архива ('+esc(result.warnings.join(', '))+').</p>':'')+
      (result.cached?'<p>Из памяти сервера добавлено '+fmt(result.cached)+' точек. Запись этих точек в базе не подтверждена запросом.</p>':'');
    if(!values.length){
      box.innerHTML=notice||(period==='all'?'<p>Для этого спутника в архиве пока нет записей.</p>':'<p>За этот период записей нет. Выберите «За всё время».</p>');return;
    }
    renderHistory(box,result,notice);
    panel.scrollIntoView({block:'start'});
  }catch(err){if(key===historyKey)box.textContent=err.name==='TimeoutError'?'Сервер не успел ответить. Обновите историю.':'Ошибка чтения истории. Проверьте статус записи в аналитике и повторите запрос.'}
}
$('hours').onchange=historyChart;
$('refreshHistory').onclick=historyChart;
$('hideHistory').onclick=()=>$('history').hidden=true;
function setTab(value){
  const wasGroups=groupView;
  groupView=value==='groups';stats=value===true;
  $('area').hidden=groupView||drawing||!area.length;
  $('query').hidden=groupView;$('groupQuery').hidden=!groupView;
  if(wasGroups!==groupView){$('query').value='';$('groupQuery').value='';page=0}
  $('groups').classList.toggle('active',groupView);
  $('analytics').classList.toggle('active',stats);$('catalog').classList.toggle('active',!stats&&!groupView);
  $('source').hidden=stats;$('archive').hidden=!stats;$('stats').hidden=!stats;$('fleet').hidden=!groupView;$('results').hidden=groupView;
  if(groupView){
    selected.clear();active=null;pass=null;$('history').hidden=true;
  }
  $('scroll').scrollTop=0;render();redraw(true);
}
$('catalog').onclick=()=>setTab(false);
$('analytics').onclick=()=>setTab(true);
function charts(){
  if(!stats)return;
  const n=matches.length;
  const upcoming=forecast?'<h3>Будущие входы в область</h3><p>До '+utc(forecast.end)+' UTC. Учитываются поиск, группировки, высота и скорость на входе. Повторный вход того же спутника считается отдельным пролётом.</p><div class="line"><small>Пролётов</small>'+fmt(rows.length)+'</div>'+
    '<div class="line"><small>Уникальных спутников</small>'+fmt(new Set(rows.map(r=>r[0])).size)+'</div>'+
    (rows.length?'<div class="line"><small>Среднее время над областью до конца прогноза</small>'+Math.round(d3.mean(rows,r=>r[2]-r[1]))+' с</div>':''):'';
  function distribution(title,field,limits){
    const bins=limits.map(()=>0);
    for(const s of matches)bins[d3.bisectRight(limits,s.pos[field])-1]++;
    const max=Math.max(1,...bins);
    return '<h3>'+title+'</h3>'+bins.map((v,i)=>`<div class="line"><small>${fmt(limits[i])}${i+1<limits.length?' – '+fmt(limits[i+1]):'+'}</small>${fmt(v)}</div><div class="bar"><div style="width:${100*v/max}%"></div></div>`).join('');
  }
  $('stats').innerHTML='<h2>Сейчас'+(area.length&&!drawing?' над областью':' в выборке')+' · '+fmt(n)+'</h2>'+
    (n?'<div class="metrics">'+metric('Ср. высота',d3.mean(matches,s=>s.pos[2]).toFixed(1)+' км')+
    metric('Ср. скорость',d3.mean(matches,s=>s.pos[3]).toFixed(2)+' км/с')+'</div>'+
    '<div class="line"><small>Диапазон высот, км</small>'+d3.extent(matches,s=>s.pos[2]).map(v=>v.toFixed(1)).join(' – ')+'</div>'+
    '<div class="line"><small>Скорости, км/с</small>'+d3.extent(matches,s=>s.pos[3]).map(v=>v.toFixed(3)).join(' – ')+'</div>'+
    distribution('Высота, км',2,[0,500,1000,2000,35000])+distribution('Скорость, км/с',3,[0,3,5,7,8]):'<p>Нет совпадений</p>')+upcoming;
}
function render(){
  const text=$('query').value.trim().toUpperCase();
  const ids=new Set(text.split(/[,\s]+/).map(Number));
  const min=id=>$(id).value===''?-Infinity:+$(id).value;
  const max=id=>$(id).value===''?Infinity:+$(id).value;
  const low=min('lo'),high=max('hi'),slow=min('slow'),fast=max('fast');
  const valid=(s,h,v)=> (s.name.toUpperCase().includes(text)||s.group.toUpperCase().includes(text)||ids.has(s.id)||String(s.id).includes(text)||(text==='МКС'&&s.id===25544))&&h>=low&&h<=high&&v>=slow&&v<=fast;
  const shape=!drawing&&area.length>=3?polygon(area):null;
  const base=satellites.filter(s=>s.pos&&valid(s,s.pos[2],s.pos[3])&&(!shape||d3.geoContains(shape,s.pos)));
  matches=picked.length?base.filter(accepts):base;
  groupPanel(base);
  const over=new Set(matches.map(s=>s.id));
  rows=forecast?forecast.rows.filter(([id,enter,,h,v])=>{
    const sat=byId.get(id);
    return enter>Math.max(epoch,forecast.start)&&sat&&accepts(sat)&&valid(sat,h,v)&&
      !over.has(id)&&!(sat.pos&&shape&&d3.geoContains(shape,sat.pos));
  }):matches;
  $('filter').setAttribute('aria-pressed',[low,high,slow,fast].some(Number.isFinite));
  $('count').innerHTML=(forecast?'Будущие входы':shape?'Сейчас над областью':'В выборке')+' · <b>'+fmt(rows.length)+'</b>';
  $('export').disabled=!rows.length;
  $('export').title=forecast?'Скачать будущие входы с временем и параметрами в CSV':'Скачать все строки выборки с параметрами в CSV';
  const pages=Math.max(1,Math.ceil(rows.length/perPage));
  page=Math.min(pages-1,Math.max(0,page));
  $('page').textContent=(page+1)+' из '+fmt(pages);$('back').disabled=!page;$('next').disabled=page===pages-1;
  $('list').replaceChildren();
  if(!rows.length)$('list').innerHTML='<p>'+(low>high||slow>fast?'Нижняя граница больше верхней.':forecast&&epoch>=forecast.end?'Время прогноза истекло. Обновите прогноз.':forecast?'Новых входов по этим условиям пока нет.':'Нет совпадений. Измените фильтры или область.')+'</p>';
  for(const entry of rows.slice(page*perPage,(page+1)*perPage)){
    const s=forecast?byId.get(entry[0]):entry;
    const h=forecast?entry[3]:s.pos[2],v=forecast?entry[4]:s.pos[3];
    const button=document.createElement('button');
    if(selected.has(s.id))button.className='chosen';
    button.innerHTML=`<i style="background:${marker(s,h)}"></i><span>${esc(s.name)}<small>${forecast?(entry[1]===forecast.start?'← ':'')+utc(entry[1])+' – '+utc(entry[2])+(entry[2]===forecast.end?' →':''):'NORAD '+s.id}</small></span><em>${fmt(Math.round(h))} км<small>${v.toFixed(2)} км/с</small></em>`;
    button.title=s.name+' · NORAD '+s.id;
    button.onclick=ev=>{
      if(forecast&&!ev.ctrlKey&&!ev.metaKey)showPass(s,entry);
      else choose(s,ev.ctrlKey||ev.metaKey);
    };
    $('list').append(button);
  }
  details();charts();redraw();
}
for(const id of ['query','lo','hi','slow','fast'])$(id).oninput=()=>{page=0;render()};
$('query').onkeydown=ev=>{
  if(ev.key!=='Enter'||!rows.length)return;
  const exact=byId.get(Number($('query').value));
  if(exact&&!forecast&&matches.includes(exact))return choose(exact);
  if(forecast)return showPass(byId.get(rows[0][0]),rows[0]);
  selected.clear();
  const ids=new Set();
  for(const row of rows){
    const s=forecast?byId.get(row[0]):row;
    if(!ids.has(s.id)){choose(s,true,!ids.size);ids.add(s.id)}
    if(ids.size>=6||!$('query').value.includes(','))break;
  }
};
$('filter').onclick=()=>$('ranges').hidden=!$('ranges').hidden;
$('reset').onclick=()=>{for(const id of ['query','lo','hi','slow','fast'])$(id).value='';page=0;render()};
for(const [id,delta] of [['back',-1],['next',1]])$(id).onclick=()=>{page+=delta;render();$('count').scrollIntoView({block:'start'})};
$('export').onclick=()=>{
  const header=['NORAD','Название','Группировка','Начало UTC','Конец UTC','Высота км','Скорость км/с','Период мин','Наклонение °','Эксцентриситет'];
  const iso=t=>new Date(t*1000).toISOString();
  const data=rows.map(row=>{
    const s=forecast?byId.get(row[0]):row;
    const values=forecast?[iso(row[1]),iso(row[2]),row[3],row[4]]:[iso(epoch),'',s.pos[2],s.pos[3]];
    return [s.id,s.name,s.group,...values,s.period,s.inc,s.ecc];
  });
  downloadCsv(header,data,forecast?'passes':'satellites');
};
function downloadCsv(header,data,stem){
  const csv=[header,...data].map(line=>line.map(v=>'"'+String(v).replace(/^[=+@-]/,"'$&").replaceAll('"','""')+'"').join(';')).join('\r\n');
  const link=document.createElement('a');
  link.href=URL.createObjectURL(new Blob(['\ufeff'+csv],{type:'text/csv;charset=utf-8'}));
  link.download=stem+'-'+epoch+'.csv';link.click();setTimeout(()=>URL.revokeObjectURL(link.href),3000);
};
let source,version,first=true;
function applyCatalog(catalog){
  const fresh=catalog.rows.map(([id,name,designation,time,period,inc,ecc])=>({id,name,designation,time,period,inc,ecc,group:classify(name)}));
  const index=new Map(fresh.map(s=>[s.id,s]));
  if(version){
    const hadForecast=!!forecast;
    clearForecast();
    for(const [id,item] of selected){
      if(index.has(id))selected.set(id,{s:index.get(id),color:item.color});
      else selected.delete(id);
    }
    active=index.get(active?.id)||[...selected.values()].at(-1)?.s;
    if(!active)$('history').hidden=true;
    $('tooltip').hidden=true;
    toast(hadForecast?'Каталог обновлён. Рассчитайте прогноз заново.':'Орбитальные данные обновлены');
  }
  satellites=fresh;byId=index;
  source=catalog.source;version=catalog.version;
}
function showArchive(r){
  recording=r;
  if(!r)return;
  const late=r.last && epoch-r.last>30;
  const state=r.state==='ok'&&late?'late':r.state;
  const labels={off:'Не настроена MongoDB',waiting:'Ожидание первой записи',error:'Ошибка записи',ok:'Запись идёт',late:'Задержка записи'};
  const line=(name,v)=>'<div class="line"><small>'+name+'</small>'+v+'</div>';
  const mb=bytes=>(bytes/1000000).toFixed(1)+' МБ';
  $('analytics').classList.toggle('warn',state==='error'||state==='late');
  $('archive').innerHTML='<div class="line"><strong>MongoDB · История</strong><small class="'+state+'">'+labels[state]+'</small></div>'+
    (state==='error'?'<p class="error">'+esc(r.error)+'</p>':'')+
    line('Последняя запись, UTC',r.last?date(r.last)+' '+utc(r.last):'—')+
    line('Пакет / интервал',fmt(r.batch)+' / '+r.interval+' с')+
    line('Добавлено за запуск',fmt(r.total))+
    (r.failures||r.skipped?line('Ошибки / пропуски',r.failures+' / '+r.skipped):'')+
    line('Без координат',fmt(r.missing.length))+(r.rotation?line('Удалено измерений',fmt(r.removed)):'')+
    (r.measured?line(r.scope==='cluster'?'Весь кластер Atlas':'Только база, оценка',mb(r.used)+' / '+mb(r.quota)):'')+
    '<p>Каждые 10 с сохраняется один снимок всех корректных позиций. '+(r.rotation?'Ротация с 80% до 70% квоты. Старые измерения удаляются.':'При 96% квоты запись приостанавливается. Проверка места каждую минуту. Во время паузы до 60 снимков остаются только в памяти.')+' Для графиков выберите спутник и нажмите «История».</p>';
}
function showSync(status,old){
  showArchive(status.recording);
  const label={waiting:'Ожидание проверки',running:'Синхронизация…',ok:'Синхронизация завершена',error:'Сбой синхронизации'};
  const stamp=t=>t?date(t)+' '+utc(t):'Нет данных';
  const line=(name,value)=>'<div class="line"><span>'+name+'</span>'+value+'</div>';
  $('syncButton').className=status.warning?'warn':status.state;
  $('syncButton').querySelector('span').textContent=status.warning?'Каталог ⚠':status.state==='running'?'Обновление…':'Каталог';
  $('syncInfo').innerHTML='<p>'+label[status.state]+' · каждые 6 часов</p>'+
    (status.warning?'<p class="warn">'+esc(status.warning)+'</p>':'')+
    line('Последняя, UTC',stamp(status.last))+line('Следующая, UTC',status.state==='running'?'После завершения':stamp(status.next))+
    line('Объектов в каталоге',fmt(satellites.length))+line('Эпоха отличается > 7 дней',fmt(old))+
    (status.counts?'<p>Последняя успешная синхронизация</p>'+
      line('Новые',fmt(status.counts.added))+line('Обновлены',fmt(status.counts.updated))+
      line('Стали неактивными',fmt(status.counts.inactive))+line('Сохранены более свежие',fmt(status.counts.retained)):'');
}
async function refresh(){
  try{
    const [data,status]=await Promise.all([get('/positions'),get('/sync')]);
    if(data.version!==version){
      const catalog=await get('/catalog');
      if(catalog.version!==data.version||catalog.rows.length!==data.rows.length)return;
      applyCatalog(catalog);
    }
    epoch=data.time;
    let count=0,old=0;
    satellites.forEach((s,i)=>{
      s.pos=data.rows[i];
      if(s.pos)count++;
      if(Math.abs(epoch-Date.parse(s.time+'Z')/1000)>7*86400)old++;
    });
    showSync(status,old);
    $('clock').textContent=utc(epoch)+' UTC';
    $('status').className='live';$('status').textContent=fmt(count)+' объектов · '+date(epoch);
    $('source').textContent=source+' · Каталог '+fmt(satellites.length)+' · Без координат '+(satellites.length-count)+'. Расчёт каждые 5 с. На карте близкие маркеры прорежены. Линия — мгновенная орбита.'+(old?' Эпоха элементов отличается более чем на 7 дней у '+fmt(old)+' объектов. Прогноз менее надёжен.':'');
    if(first){
      first=false;
      $('results').hidden=groupView;
    }
    for(const item of selected.values())if(!item.time||epoch-item.time>=15)updateOrbit(item);
    render();
  }catch(err){
    $('archive').textContent='Нет связи с сервером. Статус записи неизвестен.';
    $('syncButton').className='warn';$('syncInfo').textContent='Нет связи с сервером';
    $('status').className='';$('status').textContent='Нет обновлений · повтор через 5 с';
    console.error(err);
  }finally{setTimeout(refresh,5000)}
}
refresh();
