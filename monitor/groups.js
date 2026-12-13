'use strict';
// Классификация по явным обозначениям, без догадок по орбите.
const systems = [
  ['Starlink', /^STARLINK\b/], ['OneWeb', /^ONEWEB\b/],
  ['Kuiper', /^KUIPER\b/], ['Qianfan', /^QIANFAN\b/],
  ['Hulianwang', /^HULIANWANG\b/], ['Iridium', /^IRIDIUM\b/],
  ['Globalstar', /^GLOBALSTAR\b/], ['ORBCOMM', /^ORBCOMM\b/],
  ['GPS', /^(NAVSTAR|GPS)\b/], ['ГЛОНАСС', /\bGLONASS\b/],
  ['Galileo', /\bGALILEO\b/], ['BeiDou', /^BEIDOU\b/],
  ['Flock', /^FLOCK\b/], ['Lemur', /^LEMUR\b/],
  ['ICEYE', /^ICEYE\b/], ['Geesat', /^GEESAT\b/],
  ['SkySat', /^SKYSAT\b/], ['Kineis', /^KINEIS\b/],
  ['Гонец', /^GONETS\b/], ['Рассвет', /^RASSVET\b/]
];
function classify(name){
  const key=name.toUpperCase().trim();
  return systems.find(([,pattern])=>pattern.test(key))?.[0] || 'Прочие';
}

let groupView=true, picked=[], summaries=[];
const groupColors=['#84c1ff','#f5b765'];
const accepts=s=>!picked.length || picked.includes(s.group);
function marker(s,h){
  return picked.length ? groupColors[picked.indexOf(s.group)] || '#89949f' :
    groupView ? '#99bde2' : color(h);
}
const standardLegend=$('legend').innerHTML;
function changeGroups(names){
  picked=names;
  $('groupQuery').value='';
  page=0;
  selected.clear();active=null;pass=null;$('history').hidden=true;
  showDots=true;$('dots').setAttribute('aria-pressed',true);
  render();
  if(!area.length){
    const high=d3.quantile(matches.map(s=>s.pos[2]),.99)||0;
    zoom=groupView||!picked.length ? 1 : Math.min(1,1.14/(1+high/6378));
    redraw(true);
  }
  $('scroll').scrollTop=0;
}
function toggleGroup(name){
  if(picked.includes(name))changeGroups(picked.filter(n=>n!==name));
  else if(picked.length<2)changeGroups([...picked,name]);
  else changeGroups([picked[0],name]);
}
$('allGroups').onclick=()=>changeGroups([]);
$('editGroups').onclick=$('groups').onclick=()=>setTab('groups');
const indicators=[
  ['Спутники',a=>a.length,0],
  ['Доля выборки, %',(a,n)=>n?100*a.length/n:NaN,2],
  ['Ср. высота, км',a=>d3.mean(a,s=>s.pos[2]),1],
  ['Мин. высота, км',a=>d3.min(a,s=>s.pos[2]),1],
  ['Макс. высота, км',a=>d3.max(a,s=>s.pos[2]),1],
  ['Ср. скорость, км/с',a=>d3.mean(a,s=>s.pos[3]),3],
  ['Ср. наклонение, °',a=>d3.mean(a,s=>s.inc),1],
  ['Ср. период, мин',a=>d3.mean(a,s=>s.period),1]
];
function numberCell(n,i){
  return Number.isFinite(n)?n.toLocaleString('ru-RU',{maximumFractionDigits:indicators[i][2]}):'—';
}
$('groupQuery').oninput=()=>render();
$('groupQuery').onkeydown=ev=>{
  if(ev.key==='Enter')$('fleetRows').querySelector('button')?.click();
};
function showDistribution(groups){
  $('breakdown').hidden=!picked.length;
  if(!picked.length)return;
  function distribution(title,limits,value){
    const columns=picked.map(name=>{
      const bins=limits.map(()=>0);
      for(const sat of groups.get(name)||[])bins[d3.bisectRight(limits,value(sat))-1]++;
      return bins;
    });
    let html='<table><tr><th>'+title+'</th>'+picked.map((name,i)=>'<th style="color:'+groupColors[i]+'">'+name+'</th>').join('')+'</tr>';
    limits.forEach((start,i)=>{
      if(!columns.some(col=>col[i]))return;
      const label=(i===limits.length-1 ? fmt(start)+'+' : fmt(start)+' – '+fmt(limits[i+1]));
      html+='<tr><td>'+label+'</td>'+columns.map((col,j)=>{
        const percent=100*col[i]/(groups.get(picked[j])?.length||1);
        return '<td style="background:linear-gradient(to left,'+groupColors[j]+'25 '+percent+'%,transparent '+percent+'%)">'+fmt(col[i])+'</td>';
      }).join('')+'</tr>';
    });
    return html+'</table>';
  }
  $('bins').innerHTML=distribution('Высота, км',[0,400,500,600,800,1000,1500,2000,10000,20000,25000,35000],s=>s.pos[2])+
    distribution('Наклонение, °',[0,30,45,50,55,60,70,80,90,100,120],s=>s.inc);
}
function groupPanel(base){
  $('selection').hidden=!picked.length;
  $('editGroups').textContent=picked.join(' + ');
  $('legend').innerHTML=picked.length||groupView?
    (groupView?'<span>Проекции на Землю</span>':'')+picked.map((g,i)=>'<i style="background:'+groupColors[i]+'"></i>'+g).join(''):standardLegend;
  if(!groupView)return;
  const groups=d3.group(base,s=>s.group);
  const names=[...new Set([...groups.keys(),...picked])].sort((a,b)=>
    (a==='Прочие')-(b==='Прочие') || (groups.get(b)?.length||0)-(groups.get(a)?.length||0) || a.localeCompare(b));
  summaries=names.map(name=>{
    const members=groups.get(name)||[];
    return {name,values:indicators.map(([,fn])=>fn(members,base.length))};
  });
  $('fleetTitle').textContent=(area.length&&!drawing?'Над областью':'В выборке')+' · '+fmt(base.length);
  $('fleetCsv').disabled=!base.length;
  const chosen=picked.map(name=>summaries.find(g=>g.name===name));
  const table=$('comparison');
  table.innerHTML=chosen.length?
    '<table><thead><tr><th>Сейчас</th>'+chosen.map(({name},i)=>'<th style="color:'+groupColors[i]+'">'+name+'</th>').join('')+
    '</tr></thead><tbody>'+indicators.map(([label],i)=>'<tr><td>'+label+'</td>'+chosen.map(g=>'<td>'+numberCell(g.values[i],i)+'</td>').join('')+'</tr>').join('')+
    '</tbody></table><button id="openMembers">К спутникам ('+fmt(matches.length)+') →</button>':'';
  if(chosen.length)$('openMembers').onclick=()=>setTab(false);
  showDistribution(groups);
  const search=$('groupQuery').value.trim().toUpperCase();
  const found=summaries.filter(g=>g.name.toUpperCase().includes(search));
  $('pickHint').textContent=picked.length===2?'Следующий выбор заменит вторую группировку.':picked.length?'Выберите вторую группировку для сравнения.':'Выберите до двух группировок для сравнения.';
  const box=$('fleetRows');
  box.innerHTML=base.length?'<div class="fleetRow"><span>Группировка</span><span>Число</span><span>Доля</span></div>':'<p>Нет объектов с такими параметрами.</p>';
  if(!found.length&&base.length)box.innerHTML='<p>Группировка не найдена.</p>';
  for(const {name,values} of found){
    const button=document.createElement('button'), index=picked.indexOf(name);
    button.className='fleetRow';
    button.setAttribute('aria-pressed',index>=0);
    button.style.setProperty('--ink',groupColors[index]||'#90abc6');
    button.innerHTML='<span>'+name+'</span><span>'+fmt(values[0])+'</span><span>'+numberCell(values[1],1)+'%</span>';
    button.style.setProperty('--fraction',(values[1]||0)/100);
    button.onclick=()=>toggleGroup(name);
    box.append(button);
  }
}
$('fleetCsv').onclick=()=>downloadCsv(['Группировка',...indicators.map(([title])=>title),'UTC'],
  summaries.filter(g=>!picked.length||picked.includes(g.name)).map(g=>[g.name,...g.values.map((n,i)=>Number.isFinite(n)?n.toFixed(indicators[i][2]):''),new Date(epoch*1000).toISOString()]),'groups');
