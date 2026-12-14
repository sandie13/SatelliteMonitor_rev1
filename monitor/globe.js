'use strict';
const $ = id => document.getElementById(id);
const earth = $('earth').getContext('2d'), sky = $('sky').getContext('2d');
const projection = d3.geoOrthographic().precision(.45);
const path = d3.geoPath(projection, earth), grid = d3.geoGraticule().step([15,15])();
const colors = ['#6abbff','#ffc36a','#ce9bff'];
const color = h => colors[h<2000?0:h<35000?1:2];
const palette = ['#a4d5ff','#ffbd5c','#fb8bbb','#a8f577','#c6a2ff','#ff866e'];
const rad = Math.PI/180;
let width,height,cx,cy,radius,zoom=1,center=[39,32],world,fine,showDots=true;
let pass=null;
let area=[],drawing=false,visible=[],drag,dirty=false,landDirty=false;
let satellites=[],matches=[],selected=new Map(),active,forecast,epoch=0;
function redraw(land=false){
  landDirty ||= land;
  if(dirty) return;
  dirty=true;
  requestAnimationFrame(()=>{
    dirty=false;
    if(!width||!height)return;
    if(landDirty){paintEarth();landDirty=false}
    paintSky();
  });
}
function resize(){
  width=$('space').clientWidth;height=$('space').clientHeight;
  cx=width/2;cy=height/2;
  const scale=Math.min(devicePixelRatio,2);
  for(const ctx of [earth,sky]){
    ctx.canvas.width=width*scale;ctx.canvas.height=height*scale;
    ctx.setTransform(scale,0,0,scale,0,0);
  }
  redraw(true);
}
new ResizeObserver(resize).observe($('space'));
// NASA Blue Marble, август 2004. Равнопромежуточная карта долготы и широты.
let texture;
const raster=document.createElement('canvas'), rasterCtx=raster.getContext('2d');
const photo=new Image();
photo.onload=()=>{
  const src=document.createElement('canvas');
  src.width=photo.naturalWidth;src.height=photo.naturalHeight;
  const ctx=src.getContext('2d');
  ctx.drawImage(photo,0,0);
  texture={w:src.width,h:src.height,pixels:new Uint32Array(ctx.getImageData(0,0,src.width,src.height).data.buffer)};
  src.width=src.height=1;
  redraw(true);
};
photo.src='/vendor/earth.jpg';

function paintTexture(c){
  // Инвертируем ортографическую проекцию только в видимом прямоугольнике.
  const scale=drag ? .5 : Math.min(1.5,devicePixelRatio);
  const W=Math.ceil(Math.min(width,2*radius)*scale),H=Math.ceil(Math.min(height,2*radius)*scale);
  if(W!==raster.width||H!==raster.height){raster.width=W;raster.height=H}
  const frame=rasterCtx.createImageData(W,H),out=new Uint32Array(frame.data.buffer);
  const {w,h,pixels}=texture;
  const lat=center[1]*rad,s=Math.sin(lat),k=Math.cos(lat),offset=center[0]/360+1.5;
  const step=1/(scale*radius);
  for(let j=0;j<H;j++){
    const y=(H/2-j-.5)*step;
    for(let i=0;i<W;i++){
      const x=(i+.5-W/2)*step,z2=1-x*x-y*y;
      if(z2<0)continue;
      const z=Math.sqrt(z2);
      const u=Math.floor((offset+Math.atan2(x,z*k-y*s)/(2*Math.PI))*w)%w;
      const v=Math.min(h-1,Math.floor((.5-Math.asin(Math.max(-1,Math.min(1,y*k+z*s)))/Math.PI)*h));
      out[j*W+i]=pixels[v*w+u];
    }
  }
  rasterCtx.putImageData(frame,0,0);
  c.save();c.globalAlpha=.83;
  c.drawImage(raster,cx-W/(2*scale),cy-H/(2*scale),W/scale,H/scale);
  c.restore();
}
function paintEarth(){
  const c=earth;
  radius=Math.min(width*.405,height*.386)*zoom;
  projection.translate([cx,cy]).scale(radius).rotate([-center[0],-center[1]]);
  c.clearRect(0,0,width,height);
  let seed=217;
  const random=()=> (seed=seed*16807%2147483647)/2147483647;
  for(let i=0;i<width*height/3300;i++){
    c.fillStyle='rgba(188,220,255,'+random()*.55+')';
    c.fillRect(random()*width,random()*height,1,1);
  }
  const globe={type:'Sphere'};
  const gradient=c.createRadialGradient(cx-radius*.35,cy-radius*.45,0,cx,cy,radius);
  gradient.addColorStop(0,'#1b2c3f');gradient.addColorStop(.85,'#122030');gradient.addColorStop(1,'#17283c');
  c.beginPath();path(globe);
  c.fillStyle=gradient;c.fill();c.shadowBlur=0;
  if(texture)paintTexture(c);
  const data=zoom>1.65 && fine && !drag?fine:world;
  if(data){
    c.beginPath();path(data.land);
    if(!texture){c.fillStyle='#344d63';c.fill()}
    c.strokeStyle='#5e778b';c.lineWidth=.85;c.stroke();
    c.beginPath();path(data.borders);c.strokeStyle='#101820aa';c.lineWidth=1.65;c.stroke();
    c.strokeStyle='#eef4ffbc';c.lineWidth=.8;c.stroke();
  }
  c.beginPath();path(grid);c.strokeStyle='#93c4e82b';c.lineWidth=.65;c.stroke();
  const shade=c.createRadialGradient(cx-radius*.4,cy-radius*.55,0,cx,cy,radius);
  shade.addColorStop(0,'#aecce719');shade.addColorStop(.88,'#01081c55');shade.addColorStop(1,'#7497b31a');
  c.beginPath();path(globe);c.fillStyle=shade;c.fill();c.strokeStyle='#6d8294';c.lineWidth=1.2;c.stroke();
}
function paintCities(c){
  c.save();
  c.font='600 12px Segoe UI';c.textAlign='center';c.fillStyle='#fff';
  c.strokeStyle='#06101deb';c.lineWidth=3;c.lineJoin='round';
  for(const [x,y,name] of cities){
    if(d3.geoDistance(center,[x,y])>1.31 || radius<185) continue;
    const [a,b]=projection([x,y]);
    c.fillRect(a-1,b-1,2,2);c.strokeText(name,a,b-5);c.fillText(name,a,b-5);
  }
  c.restore();
}
const cities=[[37.62,55.75,'Москва'],[2.35,48.86,'Париж'],[116.4,39.9,'Пекин'],[139.69,35.68,'Токио'],[77.2,28.6,'Дели'],[31.24,30,'Каир'],[82.92,55,'Новосибирск'],[151.2,-33.87,'Сидней'],[-74,40.71,'Нью-Йорк'],[-118.24,34,'Лос-Анджелес'],[-99.13,19.43,'Мехико'],[-46.63,-23.55,'Сан-Паулу'],[-77,-12,'Лима'],[18.4,-33.92,'Кейптаун'],[36.8,-1.3,'Найроби'],[-149.9,61.2,'Анкоридж'],[-157.85,21.3,'Гонолулу'],[103.85,1.3,'Сингапур'],[-21.9,64.14,'Рейкьявик'],[132,43,'Владивосток']];
async function mapData(res){
  const t=await (await fetch('/vendor/countries-'+res+'m.json')).json();
  return {land:topojson.feature(t,t.objects.land),borders:topojson.mesh(t,t.objects.countries,(a,b)=>a!==b)};
}
mapData(110).then(data=>{world=data;redraw(true);return mapData(50)}).then(data=>{fine=data;redraw(true)}).catch(()=>toast('Не удалось загрузить границы стран'));

function polygon(points){
  const ring=[...points,points[0]];
  const shape={type:'Polygon',coordinates:[ring]};
  if(d3.geoArea(shape)>2*Math.PI) ring.reverse();
  return shape;
}
function paintSky(){
  const c=sky;
  c.clearRect(0,0,width,height);
  if(area.length){
    const p=d3.geoPath(projection,c);
    c.beginPath();
    if(area.length>=3){p(polygon(area));c.fillStyle='#53e0ce40';c.fill()}
    else p({type:'LineString',coordinates:area});
    c.lineWidth=2;c.strokeStyle='#60ffdc';c.stroke();
    if(drawing) for(const v of area) if(d3.geoDistance(center,v)<Math.PI/2){
      c.beginPath();c.arc(...projection(v),4,0,7);c.fillStyle='white';c.fill();
    }
  }
  if(pass?.track){
    c.save();
    for(const segment of [pass.before,pass.after,pass.track]){
      if(!segment.length)continue;
      c.beginPath();
      d3.geoPath(projection,c)({type:'LineString',coordinates:segment});
      c.setLineDash(segment===pass.track?[]:[7,4]);
      c.lineWidth=5;c.strokeStyle='#251806aa';c.stroke();
      c.lineWidth=3;c.strokeStyle='#ffbe54';c.stroke();
    }
    c.setLineDash([]);
    const ends=[pass.before[0]||pass.track[0],pass.after.at(-1)||pass.track.at(-1)];
    for(const [i,v] of ends.entries())if(d3.geoDistance(center,v)<Math.PI/2){
      c.beginPath();c.arc(...projection(v),5,0,7);
      c.fillStyle=(i?pass.openRight:pass.openLeft)?'#302a20':'#ffbe54';c.fill();
      c.strokeStyle=(i?pass.openRight:pass.openLeft)?'#ffbe54':'#162236';c.lineWidth=1.5;c.stroke();
    }
    c.restore();
  }
  const [lon,lat]=center.map(x=>x*rad);
  const a=Math.cos(lon),b=Math.sin(lon),d=Math.cos(lat),e=Math.sin(lat);
  function project(x,y,z){
    const u=a*x+b*y, X=a*y-b*x, Y=d*z-e*u;
    if(d*u+e*z<0 && X*X+Y*Y<1) return null;
    return [cx+radius*X,cy-radius*Y];
  }
  function position(s){
    const [x,y,h]=s.pos, t=y*rad, n=1/Math.sqrt(1-.00669438*Math.sin(t)**2);
    const r=(n+h/6378.137)*Math.cos(t);
    return project(r*Math.cos(x*rad),r*Math.sin(x*rad),(n*.99330562+h/6378.137)*Math.sin(t));
  }
  visible=[];
  const highlighted=area.length>=3&&!drawing;
  const candidates=matches;
  const cells=new Set(), spacing=candidates.length>2500?8:2;
  if(showDots) for(const s of candidates){
    if(!s.pos || selected.has(s.id)) continue;
    if(groupView&&d3.geoDistance(center,s.pos)>Math.PI/2)continue;
    const p=groupView?projection(s.pos):position(s);
    if(!p) continue;
    const [x,y]=p;
    if(x<0||y<0||x>width||y>height) continue;
    const cell=Math.floor(y/spacing)*100000+Math.floor(x/spacing)+(picked[1]===s.group ? .5 : 0);
    if(cells.has(cell)) continue;
    cells.add(cell);
    visible.push([x,y,s]);c.fillStyle=marker(s,s.pos[2]);
    const size=highlighted||candidates.length<200?3.3:picked.length&&s.group===picked[1]?2.6:Math.max(1.48,Math.min(2.5,zoom*1.35));
    c.globalAlpha=pass?.track ? .25 : (highlighted||candidates.length<200 ? 1 : .86);
    c.beginPath();c.arc(x,y,size,0,7);c.strokeStyle='#061424cf';c.lineWidth=1.45;c.stroke();c.fill();
  }
  c.globalAlpha=1;
  paintCities(c);
  if(pass?.track)return;
  for(const [id,item] of selected){
    const s=item.s;
    if(!s.pos) continue;
    c.strokeStyle=item.color;c.lineWidth=1.8;c.beginPath();
    let line=false;
    for(const xyz of item.points||[]){
      const p=project(xyz[0]/6378137,xyz[1]/6378137,xyz[2]/6378137);
      if(!p){line=false;continue}
      if(line)c.lineTo(...p);else c.moveTo(...p);
      line=true;
    }
    c.shadowColor=item.color;c.shadowBlur=6;c.stroke();c.shadowBlur=0;
    const point=position(s);
    if(!point) continue;
    const [x,y]=point;
    visible.push([x,y,s]);
    if(d3.geoDistance(center,s.pos)<Math.PI/2){
      c.beginPath();c.moveTo(...projection(s.pos));c.lineTo(x,y);c.setLineDash([3,4]);c.stroke();c.setLineDash([]);
    }
    c.beginPath();c.arc(x,y,10,0,7);c.fillStyle=item.color+'44';c.fill();c.stroke();
    c.beginPath();c.arc(x,y,4.5,0,7);c.fillStyle='white';c.fill();
    c.font='600 13px Segoe UI';
    const labelY=pass ? (y>60 ? y-40 : y+40) : y;
    const label=s.name,w=c.measureText(label).width+18,left=x+w+14<width?x+14:x-w-14;
    c.fillStyle='#071422ed';c.beginPath();c.roundRect(left,labelY-14,w,28,6);c.fill();
    c.fillStyle=item.color;c.fillText(label,left+9,labelY+5);
  }
}
function magnify(factor){
  zoom=Math.max(.045,Math.min(55,zoom*factor));redraw(true);
}
function focus(s){
  if(!s.pos)return;
  center=s.pos.slice(0,2);
  zoom=Math.min(1.1,1.13/(1+s.pos[2]/6378));redraw(true);
}
$('home').onclick=()=>{center=[39,32];zoom=1;redraw(true)};
$('plus').onclick=()=>magnify(1.35);
$('minus').onclick=()=>magnify(1/1.35);
$('dots').onclick=()=>{$('dots').setAttribute('aria-pressed',showDots=!showDots);redraw()};
const surface=$('sky');
surface.onwheel=event=>{event.preventDefault();magnify(Math.exp(-Math.sign(event.deltaY)*.14))};
surface.onpointerdown=ev=>{
  surface.setPointerCapture(ev.pointerId);
  drag={x:ev.offsetX,y:ev.offsetY,center,moved:false};$('tooltip').hidden=true;
};
function pick(x,y){
  let best,dist=100;
  for(const [u,v,s] of visible){
    const delta=(x-u)**2+(y-v)**2;
    if(selected.has(s.id)&&delta<130)return s;
    if(delta<dist){dist=delta;best=s}
  }
  return best;
}
surface.onpointermove=ev=>{
  const x=ev.offsetX,y=ev.offsetY;
  if(drag){
    const dx=x-drag.x,dy=y-drag.y;
    if(Math.hypot(dx,dy)>4)drag.moved=true;
    if(!drag.moved)return;
    const k=1/(Math.max(80,radius)*rad);
    center=[((drag.center[0]-dx*k)%360+540)%360-180,Math.max(-90,Math.min(90,drag.center[1]+dy*k))];
    redraw(true);return;
  }
  const hit=!drawing&&pick(x,y),tip=$('tooltip');
  surface.style.cursor=drawing?'crosshair':hit?'pointer':'grab';
  tip.hidden=!hit;
  if(hit){
    tip.textContent=(hit.group==='Прочие'?'':hit.group+' · ')+hit.name+' · '+Math.round(hit.pos[2])+' км';
    tip.style.left=Math.max(0,Math.min(width-tip.offsetWidth,x+12))+'px';
    tip.style.top=Math.max(0,y-48)+'px';
  }
};
surface.onpointerleave=()=>$('tooltip').hidden=true;
surface.onpointercancel=()=>{drag=null;redraw(true)};
surface.onpointerup=ev=>{
  const click=drag&&!drag.moved;drag=null;redraw(true);
  if(!click)return;
  const x=ev.offsetX,y=ev.offsetY;
  if(drawing){
    if(Math.hypot(x-cx,y-cy)>radius)return toast('Поставьте точку на поверхности Земли');
    if(area.length>=48)return toast('Можно добавить до 48 вершин');
    const v=projection.invert([x,y]);
    if(area.length>=3&&d3.geoDistance(area[0],v)*radius<7)return finishArea();
    if(!area.some(p=>d3.geoDistance(p,v)<1e-6))area.push(v);
    drawHint();
  }else{
    const hit=pick(x,y);
    if(hit)choose(hit,ev.ctrlKey||ev.metaKey,false);
  }
};
