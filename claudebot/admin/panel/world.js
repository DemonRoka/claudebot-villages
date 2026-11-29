// Раздел «Мир»: карта, отметки, телепорты, замеры шахтёра, жилы, дороги.
// Разнесено из panel.html 28.11 (обзор панели № 15); порядок кусков прежний.
// ---------- карта ----------
const cv = $("map"), ctx = cv.getContext("2d");
// Плитки грузятся очередью от середины экрана к краям, не больше MAX_LOADS сразу. Пока нужной плитки нет, на её месте
// рисуется соседний уровень: мельче — уменьшенным, крупнее — растянутым, так что при приближении и отдалении карта
// не пропадает. Плитки панель рисует сама из сохранения мира (worldmap.py); что дорисовано или изменилось в мире, она
// сообщает списком (gen и /api/map/changes): перегружаются только эти плитки, а старая картинка видна, пока не пришла новая.
// MAP_TOP — самый мелкий уровень: 1 пиксель = 2^7 = 128 блоков.
const MAX_LOADS = 6, MAX_TILES = 900, MAP_TOP = 7;

// pre = "p" — плитка превью всего мира (карты генератора мира, считает сервер; mappreview.py): она лежит под плитками из
// сохранения и видна там, где чанков ещё нет. Уровни превью — PREVIEW_MIN..MAP_TOP; ближе — растянутая плитка PREVIEW_MIN.
const PREVIEW_MIN = 5;
function tile(L, tx, tz, pri = 0, extra = false, pre = "") {
  const key = `${pre}${L}/${tx}/${tz}`;
  let t = M.tiles.get(key);
  if (!t) M.tiles.set(key, t = { key, img: null, ok: false, empty: false, busy: false, stale: false, rev: 0, retry: 0, used: 0 });
  t.used = M.frame;
  if ((!(t.ok || t.empty) || t.stale) && !t.busy && t.retry < Date.now()) {
    const q = extra ? M.extra : M.want;
    if (!q.has(key) || q.get(key) > pri) q.set(key, pri);
  }
  return t;
}
async function loadTile(t) {
  t.busy = true;
  M.busy++;
  try {
    const r = await fetch(`/api/map/${t.key}.png` + (t.rev ? `?r=${t.rev}` : ""));
    if (r.status === 204) { if (!t.ok) t.empty = true; t.stale = false; }      // там мир ещё не создан
    else if (r.ok) {
      const bm = await createImageBitmap(await r.blob());
      if (t.img && t.img.close) t.img.close();
      t.img = bm; t.ok = true; t.empty = false; t.stale = false;
    } else t.retry = Date.now() + 3000;          // плитка ещё рисуется или сохранение занято — попробуем чуть позже
  } catch (e) { t.retry = Date.now() + 3000; }
  t.busy = false;
  M.busy--;
  redraw(); TLX.mini(); pumpTiles();
}
function pumpTiles() {
  while (M.busy < MAX_LOADS) {
    let key, q = M.extra;
    for (key of M.extra.keys()) break;          // миникарта станции — вне очереди
    if (key === undefined) {
      q = M.want;
      let best = Infinity;
      for (const [k, p] of M.want) if (p < best) { best = p; key = k; }
    }
    if (key === undefined) return;
    q.delete(key);
    const t = M.tiles.get(key);
    if (t && !t.busy && (!(t.ok || t.empty) || t.stale)) loadTile(t);
  }
}
function evictTiles() {
  if (M.tiles.size <= MAX_TILES) return;
  const old = [...M.tiles.values()].filter(t => !t.busy && t.used < M.frame - 1).sort((a, b) => a.used - b.used);
  for (const t of old.slice(0, M.tiles.size - MAX_TILES + 100)) {
    if (t.img && t.img.close) t.img.close();
    M.tiles.delete(t.key);
  }
}
// Пока плитки нет: четыре плитки уровнем мельче (если все уже известны) или кусок плитки крупнее, растянутый.
function drawStandIn(L, tx, tz, sx, sz, size) {
  if (L > 0) {
    const kids = [0, 1, 2, 3].map(i => M.tiles.get(`${L - 1}/${2 * tx + (i & 1)}/${2 * tz + (i >> 1)}`));
    if (kids.every(k => k && (k.ok || k.empty))) {
      const h = size / 2;
      kids.forEach((k, i) => { if (k.ok) ctx.drawImage(k.img, Math.floor(sx + (i & 1) * h), Math.floor(sz + (i >> 1) * h), Math.ceil(h) + 1, Math.ceil(h) + 1); });
      return;
    }
  }
  for (let up = 1; L + up <= MAP_TOP; up++) {
    const p = M.tiles.get(`${L + up}/${tx >> up}/${tz >> up}`);
    if (!p || !(p.ok || p.empty)) continue;
    if (p.ok) {
      const part = 256 >> up;
      ctx.drawImage(p.img, (tx - ((tx >> up) << up)) * part, (tz - ((tz >> up) << up)) * part, part, part,
                    Math.floor(sx), Math.floor(sz), Math.ceil(size) + 1, Math.ceil(size) + 1);
    }
    return;
  }
}
function toScreen(wx, wz) { const r = cv.getBoundingClientRect(); return [(wx - M.x) * M.scale + r.width / 2, (wz - M.z) * M.scale + r.height / 2]; }
function toWorld(sx, sz) { const r = cv.getBoundingClientRect(); return [(sx - r.width / 2) / M.scale + M.x, (sz - r.height / 2) / M.scale + M.z]; }

function renderMapMeta() {
  if (S.map.gen !== undefined && S.map.gen !== M.gen) {      // панель дорисовала карту: обновить только эти плитки
    const since = M.gen;
    M.gen = S.map.gen;
    if (since !== null) fetch(`/api/map/changes?since=${since}`).then(r => r.json()).then(c => {
      const mark = t => { t.stale = true; t.empty = false; t.retry = 0; t.rev = c.gen; };
      if (c.all) M.tiles.forEach(mark);
      else for (const k of c.tiles || []) { const t = M.tiles.get(k); if (t) mark(t); }
      redraw(); TLX.mini();
    }).catch(() => {});
  }
  if (M.x === null) { [M.x, M.z] = spawn(); }
  const p = M.sel && liveOf(M.sel);
  if (p && $("follow").checked) { M.x = p.x; M.z = p.z; }
  $("mapDate").textContent = S.live ? "· в игре " + S.live.date : "";
  const pb = M.place ? botOf(M.placeBot) : null;
  const zb = M.zone ? botOf(M.zone.bot) : null;
  const note = M.zone && M.zone.village ? (M.zone.newName != null
      ? `Щёлкните, где центр новой деревни «${M.zone.newName}» — вокруг него жители поставят склад, дома и дороги. Esc — отмена.`
      : "Щёлкните новое место центра деревни. Esc — отмена.")
    : M.zone ? (M.zone.a ? `Теперь щёлкните противоположный угол зоны «${zb ? zb.name : ""}». Esc — отмена.`
      : `Щёлкните один угол зоны прогулок для «${zb ? zb.name : ""}» — двора, где ему гулять без дела. Esc — отмена.`)
    : M.pick ? M.pick.note + " Esc — отмена."
    : M.place ? `Щёлкните по карте, куда ${pb && npcOf(pb.id) ? "переставить" : "поставить"} ${pb ? "«" + pb.name + "»" : "жителя"}. Esc — отмена.`
    : !S.map.ok ? (S.map.error ? "Карта мира не читается: " + S.map.error : "Читаю сохранение мира для карты…")
    : (S.status !== "stopped" && !S.live) ? "Положение игроков недоступно: на сервере не отвечает мод claudebot."
    : S.map.preview && S.map.preview.pending > 2 ? `Сервер считает превью мира (без генерации чанков): ${S.map.preview.pending} плиток в очереди. Где мир уже создан, видны настоящие плитки.`
    : S.map.todo > 20 ? `Рисую карту из сохранения мира: осталось ${S.map.todo} плиток, сначала — где вы смотрите. Это делается один раз, дальше карта берётся с диска.` : "";
  $("mapNote").textContent = note;
  $("mapNote").classList.toggle("hide", !note);
  renderMapMode();
}

// ---------- карта: полоса режима «Отмена / ← назад» (пакет 5) ----------
// «✕ Отмена» видна, пока карта ждёт щелчка (поставить бота, зона прогулок, центр деревни); «← Боты» (или откуда пришли) —
// когда на карту перешли кнопкой из другой группы меню. Вызывается и из showTab до первого опроса, поэтому без S.
function renderMapMode() {
  const mode = !!(M.place || M.zone || M.pick), back = tab === "map" && NAV.back && TAB_LABEL[NAV.back] ? NAV.back : null;
  $("mapCancel").classList.toggle("hide", !mode);
  $("mapBack").classList.toggle("hide", !back);
  if (back) { $("mapBack").textContent = "← " + TAB_LABEL[back]; $("mapBack").title = "Вернуться: " + TAB_LABEL[back]; }
  $("mapMode").classList.toggle("hide", !mode && !back);

}
$("mapCancel").onclick = () => { setPlace(false); setZone(null); setPick(null); renderMapMode(); };
$("mapBack").onclick = () => {           // назад — и режим карты больше не нужен
  const to = NAV.back;
  if (M.place) setPlace(false);
  if (M.zone) setZone(null);
  if (M.pick) setPick(null);
  if (to) showTab(to, true);
  renderMapMode();
};
// Строки ботов в «Кто где»: где стоит и что делает; 📇 — его карточка в «НПС → Боты», 🧍 — поставить того, кого нет в мире.
function mapNpcRow(n) {
  return `<div class="player ${M.sel === n.sel ? "sel" : ""}" data-sel="${esc(n.sel)}">${avatar(n.name, false, true, botColor(n.botId))}
    <div class="grow"><div class="name">${esc(n.name)}</div><div class="meta">${coords(n)}</div><div class="meta">${esc(npcDoing(n))}</div></div>
    <div class="acts"><button class="small" data-npcplace="${n.botId}" title="Перенести: щёлкните по карте, куда">⤳</button>
      <button class="small" data-pplopen="${n.botId}" title="Карточка жителя">📇</button></div></div>`;
}
function mapAwayRow(b) {
  return `<div class="player off ${M.sel === b.sel ? "sel" : ""}" data-sel="${esc(b.sel)}">${avatar(b.name || "?", false, true, b.color)}
    <div class="grow"><div class="name">${esc(b.name)}</div><div class="meta">${b.removing ? "удаляется" : b.dead ? (b.female ? "погибла" : "погиб") : "не в мире"}</div></div>
    <div class="acts">${b.removing || b.dead ? "" : `<button class="small" data-npcplace="${b.id}" title="Поставить: щёлкните по карте, где он должен появиться">🧍</button>`}
      <button class="small" data-pplopen="${b.id}" title="Карточка жителя">📇</button></div></div>`;
}
// «на карте» и «Вся сеть на карте» с вкладки «Телепорты» — слева сразу список станций
document.addEventListener("click", e => { if (e.target.closest("#tab-tl button[data-tlmap], #tlAll")) setPane("map", "tl"); });

// Map-only preferences are separate from the settlement's working definitions.
const MARK_GROUPS={zone:'Зоны',building:'Постройки',plot:'Участки и прогулки',place:'Поселения и спавн',who:'Игроки, жители, звери',layer:'Слои'};
const markGroup=r=>r.zone?'zone':r.layer?'layer':r.dynamic?'who':/^building:/.test(r.id)?'building':/^(plot|wander):/.test(r.id)?'plot':'place';
const MARKS = (() => {
  let key='', prefs={on:true,removed:[]}, cache=[];
  function load(){const k='mapMarks.v1:'+String(S?.map?.world||S?.live?.world||S?.data||'default');if(k===key)return;key=k;try{prefs=JSON.parse(localStorage.getItem(k))||{};}catch(e){prefs={};}prefs={on:prefs.on!==false,zones:prefs.zones!==false,collapsed:prefs.collapsed===true,removed:Array.isArray(prefs.removed)?prefs.removed:[]};}
  function save(){try{localStorage.setItem(key,JSON.stringify(prefs));}catch(e){toast('Браузер не сохранил настройки карты.');}}
  function enabled(){load();return prefs.on;}
  function visible(id){return enabled()&&!prefs.removed.includes(id)&& (prefs.zones!==false||! /^(zone|building|plot|wander):/.test(id));}
  function items(){
    const out=[],zones=S?.village?.zones||[],linkedBuildings=new Set(zones.filter(z=>z.source?.building!=null).map(z=>String(z.source.building))),linkedPlots=new Set(zones.filter(z=>z.source?.plot!=null).map(z=>String(z.source.plot)));
    const add=(id,name,type,boxes,extra={})=>out.push({id,name,type,boxes,...extra});
    for(const z of zones)add(z.source?.building!=null?'building:'+z.source.building:z.source?.plot!=null?'plot:'+z.source.plot:'zone:'+z.id,z.name,z.kindName,z.boxes,{zone:z.id,place:z.place,procedures:[...z.procedures,...(z.farm?.rules||[])],assignedBot:z.assignedBot,run:z.run,color:z.kind==='firing'?'#e8743b':z.kind==='dig'?'#b99a62':z.kind==='reeds'?'#6fae5b':'#79c1b3'});
    for(const b of S?.village?.boxes||[])if(!linkedBuildings.has(String(b.id)))add('building:'+b.id,b.name||'Постройка','Постройка',[b.box],{color:'#e8c27a'});
    for(const v of vilPlaces(S?.village)){
      if(v.id!=null&&v.center)add('village:'+v.id,v.name,'Поселение',[],{point:v.center,color:'#d9a441'});
      for(const p of v.plots||[])if(!linkedPlots.has(String(p.id)))add('plot:'+p.id,p.name||VIL_PURPOSE[p.purpose]||p.purpose||'Участок','Участок',[],{rect:p.area,color:botColor(p.bot)});
    }
    for(const b of S?.bots||[])if(b.zone&&b.wander)add('wander:'+b.id,'Прогулки: '+b.name,'Зона прогулок',[],{rect:b.zone,color:botColor(b.id)});
    add('spawn','Спавн','Ориентир',[],{point:spawn(),color:'#fff'});
    for(const p of S?.live?.players||[])add('player:'+p.name,p.name,'Игрок',[],{point:[p.x,p.z],dynamic:true});
    for(const n of S?.npcs||[])add('npc:'+n.botId,n.name,'житель',[],{point:[n.x,n.z],dynamic:true});
    for(const m of S?.live?.mounts||[])add('mount:'+m.id,m.name+' · '+m.owner,'Ездовой зверь',[],{point:[m.x,m.z],dynamic:true});
    for(const [id,name] of [['tl','Телепорты и связи'],['pr','Геологические замеры'],['road','Планы дорог']])add('layer:'+id,name,'Слой',[],{layer:true});
    return out;
  }
  function render(){
    load();$('mapMarksToggle').textContent=prefs.on?'С отметками':'Без отметок';$('mapMarksToggle').setAttribute('aria-pressed',String(prefs.on));
    $('mapZonesToggle').textContent=prefs.zones?'Зоны: вкл.':'Зоны: выкл.';$('mapZonesToggle').setAttribute('aria-pressed',String(prefs.zones));$('tab-map').classList.toggle('registry-collapsed',prefs.collapsed);$('mapMarksCollapse').textContent=prefs.collapsed?'‹':'›';$('mapMarksCollapse').setAttribute('aria-expanded',String(!prefs.collapsed));
    // 28.11 (обзор панели № 6): строка реестра — имя (щелчок — показать на карте) и одна кнопка «⋯» с меню действий; поиск и вид
    cache=items();const q=$('mapMarksSearch').value.trim().toLocaleLowerCase(),removed=$('mapMarksRemoved').checked,kind=$('mapMarksKind').value;
    const shown=cache.filter(r=>prefs.removed.includes(r.id)===removed),counts={};for(const r of shown)counts[markGroup(r)]=(counts[markGroup(r)]||0)+1;
    setHtml('mapMarksKind',`<option value="">Все · ${shown.length}</option>`+Object.entries(MARK_GROUPS).filter(([k])=>counts[k]||k===kind).map(([k,n])=>`<option value="${k}" ${k===kind?'selected':''}>${n} · ${counts[k]||0}</option>`).join(''));
    const rows=shown.filter(r=>(!kind||markGroup(r)===kind)&&(!q||(r.name+' '+r.type+' '+(botOf(r.run?.bot||r.assignedBot)?.name||'')).toLocaleLowerCase().includes(q)));
    $('mapMarksCount').textContent=cache.filter(r=>!prefs.removed.includes(r.id)).length;
    setHtml('mapMarksList',rows.map(r=>{const n=r.procedures?.length,w=r.run?'работает '+(botOf(r.run.bot)?.name||r.run.bot):r.assignedBot?(botOf(r.assignedBot)?.name||r.assignedBot):'';
      return `<div class="mapmark mrow"><div class="grow"><b${r.layer?'':` class="lnk" data-mark-goto="${esc(r.id)}" title="${esc(r.name+' — показать на карте')}"`}>${esc(r.name)}</b><div class="muted">${esc(r.type)}${n?` · работ по шагам ${n}`:''}${w?' · '+esc(w):''}</div></div><button class="small mmore" data-mark-menu="${esc(r.id)}" aria-haspopup="menu" title="Действия" aria-label="${esc('Действия: '+r.name)}">⋯</button></div>`;}).join('')||'<p class="muted">Нет отметок по этому фильтру.</p>');
  }
  function menu(btn){
    const r=cache.find(x=>x.id===btn.dataset.markMenu),m=$('markMenu');if(!r)return;
    if(!m.classList.contains('hide')&&m.dataset.for===r.id){m.classList.add('hide');return;}
    const removed=prefs.removed.includes(r.id);
    m.innerHTML=(r.zone?`<button role="menuitem" data-zone-manage="${esc(r.zone)}">Открыть зону</button><button role="menuitem" data-zone-reshape="${esc(r.zone)}">Изменить границы</button>`:'')
      +(!r.layer?`<button role="menuitem" data-mark-goto="${esc(r.id)}">Показать на карте</button>`:'')
      +`<button role="menuitem" data-mark-remove="${esc(r.id)}" data-restore="${removed?'1':'0'}">${removed?'Вернуть на карту':'Убрать с карты'}</button>`;
    m.dataset.for=r.id;m.classList.remove('hide');
    const b=btn.getBoundingClientRect(),h=m.offsetHeight,w=m.offsetWidth;
    m.style.left=Math.max(8,Math.min(innerWidth-w-8,b.right-w))+'px';m.style.top=(b.bottom+4+h>innerHeight-8?Math.max(8,b.top-4-h):b.bottom+4)+'px';
    m.querySelector('button')?.focus();
  }
  const menuClose=()=>$('markMenu').classList.add('hide');
  document.addEventListener('click',e=>{const b=e.target.closest('[data-mark-menu]');if(b){menu(b);return;}menuClose();});
  document.addEventListener('keydown',e=>{if(e.key==='Escape'&&!$('markMenu').classList.contains('hide')){menuClose();$('mapMarksList').querySelector(`[data-mark-menu="${CSS.escape($('markMenu').dataset.for||'')}"]`)?.focus();}});
  $('mapMarksList').closest('.mapmarks-body').addEventListener('scroll',menuClose);window.addEventListener('resize',menuClose);
  function draw(g,label){for(const row of items()){
    if(row.dynamic||row.layer||!visible(row.id))continue;
    const col=row.color||'#79c1b3';
    const rects=row.boxes.map(b=>({rect:[b[0],b[2],b[3],b[5]],height:` · Y ${b[1]}–${b[4]}`}));if(row.rect)rects.push({rect:row.rect,height:''});
    let labelled=false;
    for(const {rect:q,height} of rects){const [x,z]=toScreen(q[0],q[1]),[x2,z2]=toScreen(q[2]+1,q[3]+1);g.save();g.strokeStyle=col;g.fillStyle='rgba(120,180,150,.09)';g.setLineDash([5,3]);g.lineWidth=1.4;g.fillRect(x,z,x2-x,z2-z);g.strokeRect(x,z,x2-x,z2-z);g.restore();if(!labelled&&x2-x>22){label(row.name+height,(x+x2)/2,z-5,col);labelled=true;}}
    if(row.point){const [x,z]=toScreen(...row.point);g.beginPath();g.arc(x,z,4,0,Math.PI*2);g.fillStyle=col;g.fill();label(row.name,x,z-10,col);}
  }}
  $('mapMarksToggle').onclick=()=>{load();prefs.on=!prefs.on;save();TLX.hover(null);if(PRX)PRX.leave();if(RDX)RDX.hover(null);render();redraw();};
  $('mapZonesToggle').onclick=()=>{load();prefs.zones=!prefs.zones;save();render();redraw();};
  $('mapMarksCollapse').onclick=()=>{load();prefs.collapsed=!prefs.collapsed;save();render();requestAnimationFrame(redraw);};
  $('mapMarksSearch').oninput=render;$('mapMarksRemoved').onchange=render;$('mapMarksKind').onchange=render;
  document.addEventListener('click',e=>{const b=e.target.closest('[data-mark-remove],[data-mark-goto]');if(!b)return;load();if(b.dataset.markRemove){const id=b.dataset.markRemove;prefs.removed=prefs.removed.filter(x=>x!==id);if(b.dataset.restore!=='1')prefs.removed.push(id);save();render();redraw();}else{const r=cache.find(x=>x.id===b.dataset.markGoto);if(!r)return;const q=r.boxes[0],a=r.rect,p=r.point||(q?[(q[0]+q[3]+1)/2,(q[2]+q[5]+1)/2]:[(a[0]+a[2]+1)/2,(a[1]+a[3]+1)/2]);[M.x,M.z]=p;M.scale=Math.max(M.scale,4);$('follow').checked=false;redraw();}});
  return {enabled,visible,items,render,draw};
})();


// Фигурка игрока с карты самой игры (IconUtil.DrawMapPlayer: шар и носик туда, куда смотрит; 26×39, середина
// картинки — 13, 19.5) — одна у игроков, жителей и ездовых зверей, как в игре.
const MAP_FIGURE = (() => { const p = new Path2D(); p.ellipse(13, 14.836, 6.75, 12.703, 0, 0, Math.PI * 2);
  p.moveTo(24.016, 25.852); p.arc(13, 25.852, 11.016, 0, Math.PI * 2); return p; })();
function mapFigure(x, y, a, fill, sel) {
  const k = sel ? 0.74 : 0.6;
  ctx.save(); ctx.translate(x, y); ctx.rotate(a + Math.PI / 2); ctx.scale(k, k); ctx.translate(-13, -19.5);
  ctx.lineWidth = sel ? 6 : 4; ctx.lineJoin = "round"; ctx.strokeStyle = sel ? "#d9a441" : "rgba(20,18,15,.92)"; ctx.stroke(MAP_FIGURE);
  ctx.fillStyle = fill; ctx.fill(MAP_FIGURE); ctx.restore();
}

function drawMap() {
  if (M.x === null || tab !== "map") return;
  const r = cv.getBoundingClientRect(), d = window.devicePixelRatio || 1;
  if (!r.width) return;
  if (cv.width !== Math.round(r.width * d) || cv.height !== Math.round(r.height * d)) { cv.width = Math.round(r.width * d); cv.height = Math.round(r.height * d); }
  ctx.setTransform(d, 0, 0, d, 0, 0);
  ctx.fillStyle = "#0f0d0a"; ctx.fillRect(0, 0, r.width, r.height);
  M.frame++;
  M.want.clear();
  const L = Math.max(0, Math.min(MAP_TOP, Math.ceil(Math.log2(1 / M.scale) - 0.01)));
  const span = 256 << L, size = span * M.scale;
  const [x0, z0] = toWorld(0, 0), [x1, z1] = toWorld(r.width, r.height);
  const tx0 = Math.floor(x0 / span), tx1 = Math.floor(x1 / span), tz0 = Math.floor(z0 / span), tz1 = Math.floor(z1 / span);
  ctx.imageSmoothingEnabled = M.scale < 1;
  for (let tz = tz0 - 1; tz <= tz1 + 1; tz++)
    for (let tx = tx0 - 1; tx <= tx1 + 1; tx++) {
      const inside = tx >= tx0 && tx <= tx1 && tz >= tz0 && tz <= tz1;
      const away = Math.hypot((tx + .5) * span - M.x, (tz + .5) * span - M.z) / span;
      const t = tile(L, tx, tz, inside ? away : 100 + away);      // кольцо за краем экрана — про запас
      const PL = Math.max(L, PREVIEW_MIN), up = PL - L;
      const pt = tile(PL, tx >> up, tz >> up, (inside ? away : 100 + away) + 0.5, false, "p");
      if (!inside) continue;
      const [sx, sz] = toScreen(tx * span, tz * span);
      if (pt.ok) {          // превью под плиткой из сохранения
        const part = 256 >> up;
        ctx.imageSmoothingEnabled = up > 0 || M.scale < 1;      // растянутое превью — мягко, не квадратами
        ctx.drawImage(pt.img, (tx - ((tx >> up) << up)) * part, (tz - ((tz >> up) << up)) * part, part, part,
                      Math.floor(sx), Math.floor(sz), Math.ceil(size) + 1, Math.ceil(size) + 1);
      }
      ctx.imageSmoothingEnabled = M.scale < 1;
      if (t.ok) ctx.drawImage(t.img, Math.floor(sx), Math.floor(sz), Math.ceil(size) + 1, Math.ceil(size) + 1);
      else if (!t.empty) drawStandIn(L, tx, tz, sx, sz, size);
    }
  if (L < MAP_TOP)          // уровень крупнее — чтобы при отдалении сразу было что показать
    for (let tz = Math.floor(tz0 / 2); tz <= Math.floor(tz1 / 2); tz++)
      for (let tx = Math.floor(tx0 / 2); tx <= Math.floor(tx1 / 2); tx++) tile(L + 1, tx, tz, 50);
  pumpTiles();
  evictTiles();
  if (MARKS.visible("layer:tl")) TLX.overlay(ctx);     // связи телепортов, если включены
  if (PRX && MARKS.visible("layer:pr")) PRX.overlay(ctx);     // замеры шахтёра, если включены
  if (VNX && MARKS.visible("layer:pr")) VNX.overlay(ctx);     // жилы по плану — тем же слоем ⛏
  if (RDX && MARKS.visible("layer:road")) RDX.overlay(ctx);
  ctx.font = "600 12px 'Segoe UI', sans-serif"; ctx.textAlign = "center"; ctx.lineJoin = "round";
  const label = (text, x, y, col) => { ctx.lineWidth = 3; ctx.strokeStyle = "rgba(0,0,0,.85)"; ctx.strokeText(text, x, y); ctx.fillStyle = col; ctx.fillText(text, x, y); };
  MARKS.draw(ctx,label);
  // ездовые звери игроков (медальон; AdminLink 1.7 «mounts») — цветом, каким игра рисует своего зверя
  for (const m of (S && S.live && S.live.mounts) || []) {
    if (!MARKS.visible("mount:" + m.id)) continue;
    const [mx, mz] = toScreen(m.x, m.z), sel = "mount:" + m.id === M.sel;
    mapFigure(mx, mz, Math.atan2(m.lookZ, m.lookX), "#0e9d51", sel);
    label(m.name + " · " + m.owner, mx, mz - 15, "#9fd9b4");
  }
  // игроки
  for (const p of (S && S.live ? S.live.players : [])) {
    if(!MARKS.visible("player:"+p.name))continue;
    const [px, pz] = toScreen(p.x, p.z), col = color(p.name), sel = p.name === M.sel;
    const a = Math.atan2(p.lookZ, p.lookX), len = Math.hypot(p.lookX, p.lookZ);
    if (len > 0.05) {   // конус взгляда
      ctx.beginPath(); ctx.moveTo(px, pz); ctx.arc(px, pz, 30, a - 0.45, a + 0.45); ctx.closePath();
      ctx.fillStyle = "rgba(255,255,255,.28)"; ctx.fill();
    }
    mapFigure(px, pz, a, col, sel);
    label(p.name, px, pz - 15, "#fff");
  }
  if (MARKS.enabled() && M.zone && M.zone.a && M.mouse) {
    const [ax, az] = toScreen(M.zone.a[0], M.zone.a[1]);
    ctx.save(); ctx.setLineDash([4, 3]); ctx.lineWidth = 2; ctx.strokeStyle = "#d9a441";
    ctx.strokeRect(ax, az, M.mouse[0] - ax, M.mouse[1] - az); ctx.restore();
  }
  // боты-компаньоны: та же фигурка, их цветом
  for (const n of (S && S.npcs) || []) {
    if(!MARKS.visible("npc:"+n.botId))continue;
    const [nx, nz] = toScreen(n.x, n.z), sel = n.sel === M.sel, a = Math.atan2(n.lookZ, n.lookX);
    ctx.beginPath(); ctx.moveTo(nx, nz); ctx.arc(nx, nz, 30, a - 0.45, a + 0.45); ctx.closePath();
    ctx.fillStyle = "rgba(169,200,236,.25)"; ctx.fill();
    mapFigure(nx, nz, a, botColor(n.botId), sel);
    label(n.name + " · житель", nx, nz - 15, "#cfe0f5");
  }
  if (PRX && MARKS.visible("layer:pr")) PRX.top(ctx);     // окошко замера шахтёра — поверх подписей
  window.ZMAP?.draw(ctx);
  if (!window.ZMAP?.busy?.()) window.ZDRAG?.draw(ctx);       // край зоны под мышью и черновик перетягивания (zone-drag.js)
  const m = M.mouse ? toWorld(...M.mouse) : [M.x, M.z], sp = spawn();
  $("mapInfo").textContent = (MARKS.visible("layer:tl") && TLX.info()) || (MARKS.visible("layer:pr") && PRX && PRX.info()) || (MARKS.visible("layer:road") && RDX && RDX.info()) || `X ${Math.floor(m[0] - sp[0])} · Z ${Math.floor(m[1] - sp[1])}   ×${M.scale >= 1 ? M.scale : "1/" + 1 / M.scale}`;
}

function zoom(f, sx, sz) {
  const r = cv.getBoundingClientRect();
  sx ??= r.width / 2; sz ??= r.height / 2;
  const [wx, wz] = toWorld(sx, sz);
  M.scale = Math.max(1 / (1 << MAP_TOP), Math.min(8, M.scale * f));
  M.x = wx - (sx - r.width / 2) / M.scale; M.z = wz - (sz - r.height / 2) / M.scale;
  drawMap();
}
cv.addEventListener("wheel", e => { e.preventDefault(); zoom(e.deltaY < 0 ? 2 : 0.5, e.offsetX, e.offsetY); }, { passive: false });
cv.addEventListener("mousedown", e => { M.drag = { x: e.clientX, z: e.clientY, mx: M.x, mz: M.z, moved: false }; cv.classList.add("drag"); });
window.addEventListener("mousemove", e => {
  const r = cv.getBoundingClientRect();
  M.mouse = e.target === cv ? [e.clientX - r.left, e.clientY - r.top] : null;
  if (M.drag) {
    const dx = e.clientX - M.drag.x, dz = e.clientY - M.drag.z;
    if (Math.abs(dx) + Math.abs(dz) > 3) { M.drag.moved = true; $("follow").checked = false; }
    M.x = M.drag.mx - dx / M.scale; M.z = M.drag.mz - dz / M.scale;
  }
  const hovered = TLX.hover(M.drag || !MARKS.visible("layer:tl") ? null : M.mouse) | (PRX ? PRX.hover(M.drag || !MARKS.visible("layer:pr") ? null : M.mouse) : false);
  if (RDX) RDX.hover(M.drag || !MARKS.visible("layer:road") ? null : M.mouse);
  if (M.drag || M.mouse || hovered) redraw();
});
cv.addEventListener("mouseleave", () => {     // мышь ушла с карты (за край окна, в другое приложение): подсказки прячутся
  M.mouse = null;
  const a = TLX.hover(null), b = PRX ? PRX.leave() : false;
  if (RDX) RDX.hover(null);
  if (a || b) redraw();
});
window.addEventListener("mouseup", e => {
  if (M.drag && !M.drag.moved && e.target === cv) {
    const r = cv.getBoundingClientRect(), mx = e.clientX - r.left, mz = e.clientY - r.top;
    if (M.zone) {                     // режим «зона прогулок»: первый щелчок — угол, второй — противоположный
      const [wx, wz] = toWorld(mx, mz), pt = [Math.floor(wx), Math.floor(wz)];
      if (M.zone.village) {           // деревня — один щелчок: центр новой или перенос центра
        const z = M.zone;
        setZone(null);
        if (z.newName != null) act("village", { op: "newvillage", name: z.newName, purpose: z.purpose || "", pos: pt }).then(ok => { if (ok) { VPLACE = "newest"; showTab("village"); } });
        else act("village", { op: "center", place: z.vid, pos: pt });
      }
      else if (!M.zone.a) { M.zone.a = pt; renderMapMeta(); }
      else {
        const z = M.zone;
        setZone(null);
        act("npc", { op: "set", bot: z.bot, zone: [z.a[0], z.a[1], pt[0], pt[1]] });
      }
    } else if (M.pick) {                     // режим «выберите точку»
      const [wx, wz] = toWorld(mx, mz), pk = M.pick;
      setPick(null);
      pk.cb(Math.floor(wx), Math.floor(wz));
    } else if (M.place) {                    // режим «поставить НПС»: точка щелчка — куда
      const [wx, wz] = toWorld(mx, mz);
      setPlace(false);
      toast("Ставлю жителя…", true);
      act("npc", { op: "place", bot: M.placeBot, x: Math.floor(wx), z: Math.floor(wz) });
    } else {
      const tl = MARKS.visible("layer:tl") && TLX.hit(mx, mz);       // щелчок по телепорту — выбрать его станцию в списке слева
      const pr = !tl && MARKS.visible("layer:pr") && PRX && PRX.hit(mx, mz);    // по замеру шахтёра — его строка остаётся под картой
      const near = (x, z) => { const [px, pz] = toScreen(x, z); return Math.hypot(px - mx, pz - mz) < 12; };
      const hit = !tl && !pr && S && S.live && S.live.players.find(p => MARKS.visible("player:"+p.name) && near(p.x, p.z));
      if (tl) { TLX.pick(tl); setPane("map", "tl"); }
      else if (pr) PRX.pick(pr);
      else if (hit) { selectPlayer(hit.name, false); setPane("map", "who"); }    // щелчок по метке игрока — он выбран в «Кто где»
      else {
        const n = S && (S.npcs || []).find(n => MARKS.visible("npc:"+n.botId) && near(n.x, n.z));
        if (n) { selectPlayer(n.sel, false); setPane("map", "who"); }
      }
    }
  }
  M.drag = null; cv.classList.remove("drag");
});
window.addEventListener("resize", drawMap);
$("zIn").onclick = () => zoom(2);
$("zOut").onclick = () => zoom(0.5);
$("toSpawn").onclick = () => { $("follow").checked = false; [M.x, M.z] = spawn(); drawMap(); };
window.addEventListener("keydown", e => {
  if (e.key === "Escape" && M.place) setPlace(false);
  if (e.key === "Escape" && M.zone) setZone(null);
  if (e.key === "Escape" && M.pick) setPick(null);
  if (e.key === "Escape") $("botdlg").classList.add("hide");
});
$("follow").onchange = () => S && render();

// ---------- телепорты (статические транслокаторы) ----------
// Панель читает их из сохранения мира (/api/translocators): станция — телепорты в пределах ~250 блоков, линия — пара
// связанных телепортов. Вкладка «Телепорты» рисует сеть схемой как в метро, на карте мира — связи поверх местности.
// «Обновить» просит сервер сохранить мир и перечитывает его: новые телепорты встают в сеть с временными названиями.
const TLX = (() => {
  const st = { d: null, err: "", at: 0, busy: false, sel: null, mapSel: null, show: false, hover: null, spiral: null, lay: null, laySp: "" };
  try { st.show = localStorage.getItem("tlShow") === "1"; } catch (e) {}

  const fmtN = n => Math.round(n).toLocaleString("ru-RU");
  const sgn = n => (n < 0 ? "−" : "") + Math.abs(Math.round(n));
  const xyz = t => { const sp = spawn(); return `X ${sgn(t.pos[0] - sp[0])} · Y ${t.pos[1]} · Z ${sgn(t.pos[2] - sp[1])}`; };
  const plural = (n, [one, few, many]) => { const a = n % 100, b = n % 10; return a > 10 && a < 20 ? many : b === 1 ? one : b >= 2 && b <= 4 ? few : many; };
  function textOn(hex) {       // цифра на кружке линии: белая или тёмная — что лучше читается
    const v = [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16) / 255).map(x => x <= .04045 ? x / 12.92 : ((x + .055) / 1.055) ** 2.4);
    const L = .2126 * v[0] + .7152 * v[1] + .0722 * v[2];
    return 1.05 / (L + .05) >= (L + .05) / .062 ? "#fff" : "#10201a";
  }
  const badge = l => l ? `<span class="lb" style="background:${l.color};color:${textOn(l.color)}">${l.n}</span>` : "";
  const fromSpawn = (d, s) => { const sp = spawn(); return Math.min(...s.tls.map(id => Math.hypot(d.T[id].pos[0] - sp[0], d.T[id].pos[2] - sp[1]))); };
  const farEnd = (l, id) => l.a === id ? l.b : l.a;
  const stName = (d, tid) => d.S[d.T[tid].station].name;

  // ---------- данные ----------
  function index(d) {
    d.S = {}; d.T = {}; d.L = {};
    for (const s of d.stations) d.S[s.id] = s;
    for (const t of d.tls) d.T[t.id] = t;
    for (const l of d.lines) d.L[l.id] = l;
    return d;
  }
  // Выбор хранится по координатам телепорта: номера станций после пересканирования могут сдвинуться.
  function resolve(sel) {
    const d = st.d;
    if (!sel || !d) return null;
    const t = d.tls.find(x => x.key === sel.key);
    if (!t) return null;
    if (sel.kind === "station") return { kind: "station", s: d.S[t.station] };
    return t.line ? { kind: "line", l: d.L[t.line] } : null;
  }
  async function load() {
    if (st.busy) return;
    st.busy = true;
    try {
      const r = await fetch("/api/translocators"), d = await r.json();
      if (d.ok) { st.d = index(d); st.err = d.error || ""; st.lay = null; }
      else st.err = r.status === 404 ? "Панель запущена в старой версии — перезапустите её, и здесь появятся телепорты."
                                     : d.error || "Не удалось прочитать телепорты";
    } catch (e) { st.err = "Панель не отвечает"; }
    st.at = Date.now();
    st.busy = false;
    render(); renderMapCard(); drawMap();
  }
  async function refresh(btn) {
    const btns = document.querySelectorAll("[data-tlrefresh]");
    if (btn.disabled) return;
    btns.forEach(b => { b.disabled = true; b.textContent = S && S.canCmd ? "Сохраняю мир…" : "Читаю…"; });
    try { await act("tlrefresh"); } finally { btns.forEach(b => { b.disabled = false; b.textContent = "Обновить"; }); }
    await load();
  }

  // ---------- раскладка схемы ----------
  // Каждая связь идёт по одному из 8 направлений — ближайшему к настоящему; станции раскладываются деревом от самой большой.
  const CELL = 52, OFF = 15, RAD = 8, K = 4;
  const DIRS = [[1, 0], [1, 1], [0, 1], [-1, 1], [-1, 0], [-1, -1], [0, -1], [1, -1]];   // В, ЮВ, Ю, ЮЗ, З, СЗ, С, СВ
  const add = (a, b) => [a[0] + b[0], a[1] + b[1]], sub = (a, b) => [a[0] - b[0], a[1] - b[1]], mul = (a, k) => [a[0] * k, a[1] * k];
  const vlen = a => Math.hypot(a[0], a[1]), unit = a => { const l = vlen(a) || 1; return [a[0] / l, a[1] / l]; };
  const lerp = (a, b, t) => [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t];
  const ang = v => Math.atan2(v[1], v[0]);
  const angDiff = (a, b) => { const x = Math.abs(a - b) % (2 * Math.PI); return x > Math.PI ? 2 * Math.PI - x : x; };
  const byAngle = v => DIRS.map((dd, i) => [i, angDiff(ang(dd), ang(v))]).sort((p, q) => p[1] - q[1]).map(p => p[0]);
  const f1 = v => Math.round(v * 10) / 10;
  const mctx = document.createElement("canvas").getContext("2d");
  const measure = (text, font) => { mctx.font = font; return mctx.measureText(text).width; };
  const FONT_NAME = "600 15px 'Segoe UI', system-ui, sans-serif", FONT_XYZ = "11px 'Cascadia Mono', Consolas, monospace";
  const FONT_PILL = "600 11px 'Cascadia Mono', Consolas, monospace", FONT_SPAWN = "12.5px 'Segoe UI', system-ui, sans-serif";
  const stXYZ = s => { const sp = spawn(); return (s.tls.length > 1 ? "≈ " : "") + `X ${sgn(s.pos[0] - sp[0])} · Z ${sgn(s.pos[1] - sp[1])}`; };

  function schemeGrid(d, edges) {
    const pos = new Map(), used = new Map(d.stations.map(s => [s.id, new Set()])), segs = [];
    const cheb = (p, q) => Math.max(Math.abs(p[0] - q[0]), Math.abs(p[1] - q[1]));
    const orient = (a, b, c) => Math.sign((b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]));
    const eq = (a, b) => a[0] === b[0] && a[1] === b[1];
    const inBox = (a, b, c) => Math.min(a[0], b[0]) <= c[0] && c[0] <= Math.max(a[0], b[0]) && Math.min(a[1], b[1]) <= c[1] && c[1] <= Math.max(a[1], b[1]);
    const crosses = (p1, p2, p3, p4) => {
      if (eq(p1, p3) || eq(p1, p4) || eq(p2, p3) || eq(p2, p4)) return false;
      const d1 = orient(p3, p4, p1), d2 = orient(p3, p4, p2), d3 = orient(p1, p2, p3), d4 = orient(p1, p2, p4);
      if (d1 * d2 < 0 && d3 * d4 < 0) return true;
      return (!d1 && inBox(p3, p4, p1)) || (!d2 && inBox(p3, p4, p2)) || (!d3 && inBox(p1, p2, p3)) || (!d4 && inBox(p1, p2, p4));
    };
    const tryPlace = (fromId, dir, k) => {
      const from = pos.get(fromId), s = DIRS[dir], p = [from[0] + s[0] * k, from[1] + s[1] * k];
      for (const [id, q] of pos) {
        if (id === fromId) continue;
        if (cheb(p, q) < 2) return null;
        for (let i = 1; i < k; i++) if (cheb([from[0] + s[0] * i, from[1] + s[1] * i], q) < 1) return null;
      }
      return segs.some(([a, b]) => crosses(from, p, a, b)) ? null : p;
    };
    const degree = id => edges.filter(e => e.a === id || e.b === id).length;
    const roots = [...d.stations].sort((p, q) => degree(q.id) - degree(p.id) || fromSpawn(d, p) - fromSpawn(d, q));
    for (const root of roots) {
      if (pos.has(root.id)) continue;
      const xs = [...pos.values()].map(p => p[0]);
      pos.set(root.id, [xs.length ? Math.max(...xs) + K + 2 : 0, 0]);
      const queue = [root.id];
      while (queue.length) {
        const s = queue.shift();
        for (const e of edges) {
          if (e.a !== s && e.b !== s) continue;
          const t = e.a === s ? e.b : e.a;
          if (pos.has(t)) continue;
          const order = byAngle(sub(d.S[t].pos, d.S[s].pos));
          let p = null, dir = order[0];
          search: for (const dd of order) {
            if (used.get(s).has(dd)) continue;
            for (let k = K; k <= K + 4; k++) { p = tryPlace(s, dd, k); if (p) { dir = dd; break search; } }
          }
          const from = pos.get(s);
          if (!p) p = add(from, mul(DIRS[dir], K + 6));
          pos.set(t, p);
          used.get(s).add(dir); used.get(t).add((dir + 4) % 8);
          segs.push([from, p]);
          e.grid = e.a === s ? [from, p] : [p, from];
          queue.push(t);
        }
      }
    }
    for (const e of edges) {        // связи вне дерева — уголком: сначала диагональ, потом прямо
      if (e.grid) continue;
      const a = pos.get(e.a), b = pos.get(e.b), dx = b[0] - a[0], dy = b[1] - a[1], m = Math.min(Math.abs(dx), Math.abs(dy));
      e.grid = (!dx || !dy || Math.abs(dx) === Math.abs(dy)) ? [a, b] : [a, [a[0] + Math.sign(dx) * m, a[1] + Math.sign(dy) * m], b];
    }
    return pos;
  }

  const boxHit = (a, b, m = 0) => a.x - m < b.x + b.w && b.x < a.x + a.w + m && a.y - m < b.y + b.h && b.y < a.y + a.h + m;
  const circleHitsBox = (c, r, b) => {
    const x = Math.max(b.x, Math.min(c[0], b.x + b.w)), y = Math.max(b.y, Math.min(c[1], b.y + b.h));
    return Math.hypot(c[0] - x, c[1] - y) < r;
  };
  const segHitsBox = ([p, q], b, m) => {
    const n = Math.max(1, Math.ceil(vlen(sub(q, p)) / 4));
    for (let i = 0; i <= n; i++) {
      const t = lerp(p, q, i / n);
      if (t[0] > b.x - m && t[0] < b.x + b.w + m && t[1] > b.y - m && t[1] < b.y + b.h + m) return true;
    }
    return false;
  };
  const along = (pts, dist) => {
    for (let i = 1; i < pts.length; i++) {
      const sl = vlen(sub(pts[i], pts[i - 1]));
      if (dist <= sl || i === pts.length - 1) return lerp(pts[i - 1], pts[i], Math.min(1, dist / (sl || 1)));
      dist -= sl;
    }
    return pts[0];
  };
  const CAND = [[0, 0], [4, .4], [1, 1], [7, 1], [3, 1.3], [5, 1.3], [2, 2], [6, 2]];    // [направление подписи, штраф]

  function layout(d) {
    const edges = d.lines.map(l => ({ id: l.id, a: d.T[l.a].station, b: d.T[l.b].station }));
    const g = schemeGrid(d, edges);
    const C = {}, TC = {}, P = {}, dirs = {}, routes = {};
    for (const s of d.stations) { const p = g.get(s.id); C[s.id] = [p[0] * CELL, p[1] * CELL]; dirs[s.id] = []; }
    for (const e of edges) {
      const l = d.L[e.id], pts = e.grid.map(p => [p[0] * CELL, p[1] * CELL]);
      const ua = unit(sub(pts[1], pts[0])), ub = unit(sub(pts[pts.length - 2], pts[pts.length - 1]));
      TC[l.a] = add(C[e.a], mul(ua, d.S[e.a].tls.length > 1 ? OFF : 0));
      TC[l.b] = add(C[e.b], mul(ub, d.S[e.b].tls.length > 1 ? OFF : 0));
      dirs[e.a].push(ua); dirs[e.b].push(ub);
      routes[e.id] = pts;
    }
    for (const t of d.tls) if (!TC[t.id]) TC[t.id] = C[t.station].slice();
    for (const s of d.stations)          // два телепорта в одну сторону — раздвинуть
      for (let i = 1; i < s.tls.length; i++) for (let j = 0; j < i; j++) {
        const a = TC[s.tls[j]], b = TC[s.tls[i]];
        if (vlen(sub(a, b)) < 2 * RAD + 3) {
          const away = sub(b, C[s.id]);
          TC[s.tls[i]] = add(b, mul(vlen(away) ? unit(away) : [1, 0], 2 * RAD + 3));
        }
      }
    for (const e of edges) {
      const l = d.L[e.id], pts = routes[e.id], a = TC[l.a], b = TC[l.b];
      P[e.id] = [a, pts.length === 3 ? pts[1] : lerp(a, b, .5), b];
    }
    const lay = { C, TC, P, dirs, labels: {}, pills: {} };
    lay.blob = s => Math.max(...s.tls.map(id => vlen(sub(TC[id], C[s.id])))) + RAD + 3;

    // спавн — рядом с ближайшей станцией, в его настоящую сторону
    const sp = spawn(), near = d.stations.reduce((b, s) => fromSpawn(d, s) < fromSpawn(d, b) ? s : b, d.stations[0]);
    if (near && fromSpawn(d, near) < 3000) {
      const taken = dirs[near.id].map(ang), order = byAngle(sub(sp, near.pos));
      const dir = order.find(i => taken.every(a => angDiff(a, ang(DIRS[i])) > .6)) ?? order[0];
      lay.spawn = add(C[near.id], mul(unit(DIRS[dir]), 58));
      lay.spawnText = `спавн · ${fmtN(fromSpawn(d, near))} бл.`;
      const w = measure(lay.spawnText, FONT_SPAWN) + 14, right = lay.spawn[0] >= C[near.id][0];
      lay.spawnAnchor = right ? "start" : "end";
      lay.spawnBox = { x: right ? lay.spawn[0] - 8 : lay.spawn[0] - w - 6, y: lay.spawn[1] - 10, w: w + 14, h: 20 };
    }

    // подписи станций: сторона, где нет линий, чужих станций и других подписей
    const boxes = lay.spawnBox ? [lay.spawnBox] : [], segs = Object.values(P).flatMap(p => [[p[0], p[1]], [p[1], p[2]]]);
    for (const s of [...d.stations].sort((p, q) => q.tls.length - p.tls.length)) {
      const c = C[s.id], rb = lay.blob(s);
      const w = Math.max(measure(s.name, FONT_NAME), measure(stXYZ(s), FONT_XYZ)), h = 33;
      let best = null;
      for (const [di, pref] of CAND) {
        const dir = DIRS[di], u = unit(dir), a = add(c, mul(u, rb + 5));
        const box = { x: dir[0] > 0 ? a[0] : dir[0] < 0 ? a[0] - w : a[0] - w / 2, y: dir[1] > 0 ? a[1] : dir[1] < 0 ? a[1] - h : a[1] - h / 2,
                      w, h, anchor: dir[0] > 0 ? "start" : dir[0] < 0 ? "end" : "middle" };
        let score = pref;
        for (const v of dirs[s.id]) if (angDiff(ang(v), ang(u)) < .75) score += 100;
        for (const sg of segs) if (segHitsBox(sg, box, 6)) score += 60;
        for (const o of d.stations) if (o.id !== s.id && circleHitsBox(C[o.id], lay.blob(o) + 4, box)) score += 80;
        for (const b of boxes) if (boxHit(b, box, 6)) score += 80;
        if (!best || score < best.score) best = { score, box };
      }
      boxes.push(best.box);
      lay.labels[s.id] = best.box;
    }
    // длина прыжка — на линии, мимо подписей и станций
    for (const l of d.lines) {
      const pts = P[l.id], text = `${fmtN(l.length)} бл.`, w = measure(text, FONT_PILL) + 16, h = 19;
      const total = vlen(sub(pts[1], pts[0])) + vlen(sub(pts[2], pts[1]));
      let pick = null;
      for (const f of [.5, .42, .58, .34, .66, .27, .73]) {
        const p = along(pts, total * f), box = { x: p[0] - w / 2, y: p[1] - h / 2, w, h };
        if (boxes.some(b => boxHit(b, box, 4)) || d.stations.some(s => circleHitsBox(C[s.id], lay.blob(s) + 3, box))) continue;
        pick = { p, box };
        break;
      }
      if (!pick) { const p = along(pts, total / 2); pick = { p, box: { x: p[0] - w / 2, y: p[1] - h / 2, w, h } }; }
      boxes.push(pick.box);
      lay.pills[l.id] = { ...pick, w, text };
    }
    // рамка по содержимому, справа место под стрелку севера
    const e = { x0: Infinity, y0: Infinity, x1: -Infinity, y1: -Infinity };
    const put = b => { e.x0 = Math.min(e.x0, b.x); e.y0 = Math.min(e.y0, b.y); e.x1 = Math.max(e.x1, b.x + b.w); e.y1 = Math.max(e.y1, b.y + b.h); };
    for (const s of d.stations) { const c = C[s.id], r = lay.blob(s); put({ x: c[0] - r, y: c[1] - r, w: 2 * r, h: 2 * r }); }
    boxes.forEach(put);
    lay.vb = { x: e.x0 - 24, y: e.y0 - 30, w: e.x1 - e.x0 + 78, h: e.y1 - e.y0 + 54 };
    return lay;
  }

  function svg(d, lay, sel) {
    const vb = lay.vb, o = ["<g>"];
    for (let x = Math.ceil(vb.x / CELL) * CELL; x <= vb.x + vb.w; x += CELL)
      for (let y = Math.ceil(vb.y / CELL) * CELL; y <= vb.y + vb.h; y += CELL) o.push(`<circle class="dotg" cx="${x}" cy="${y}" r="1.4"/>`);
    o.push("</g>");
    if (sel && sel.kind === "station") {
      const c = lay.C[sel.s.id];
      o.push(`<circle class="halo" cx="${f1(c[0])}" cy="${f1(c[1])}" r="${f1(lay.blob(sel.s) + 11)}"/>`);
    }
    const on = l => sel && sel.kind === "line" && sel.l.id === l.id ? " on" : "";
    for (const l of d.lines) {
      const [a, m, b] = lay.P[l.id];
      o.push(`<path class="ln${on(l)}" data-ln="${l.id}" stroke="${l.color}" d="M${f1(a[0])} ${f1(a[1])}L${f1(m[0])} ${f1(m[1])}L${f1(b[0])} ${f1(b[1])}"/>`);
    }
    for (const l of d.lines) {
      const p = lay.pills[l.id];
      o.push(`<g class="lpill${on(l)}" data-ln="${l.id}" transform="translate(${f1(p.p[0])} ${f1(p.p[1])})">` +
             `<rect x="${f1(-p.w / 2)}" y="-9.5" width="${f1(p.w)}" height="19" rx="9.5" stroke="${l.color}"/><text text-anchor="middle" y="4">${p.text}</text></g>`);
    }
    for (const s of d.stations) {           // переходы: кружки станции соединены кратчайшими перемычками
      if (s.tls.length < 2) continue;
      const pts = s.tls.map(id => lay.TC[id]), done = [0], segs = [];
      while (done.length < pts.length) {
        let best = null;
        for (const i of done) pts.forEach((p, j) => {
          if (!done.includes(j) && (!best || vlen(sub(p, pts[i])) < best[2])) best = [i, j, vlen(sub(p, pts[i]))];
        });
        done.push(best[1]);
        segs.push(`M${f1(pts[best[0]][0])} ${f1(pts[best[0]][1])}L${f1(pts[best[1]][0])} ${f1(pts[best[1]][1])}`);
      }
      o.push(`<path class="xo" d="${segs.join("")}"/><path class="xi" d="${segs.join("")}"/>`);
    }
    for (const s of d.stations) {
      const c = lay.C[s.id], b = lay.labels[s.id], x = b.anchor === "start" ? b.x : b.anchor === "end" ? b.x + b.w : b.x + b.w / 2;
      const isSel = sel && sel.kind === "station" && sel.s.id === s.id;
      o.push(`<g class="st${isSel ? " on" : ""}" data-st="${s.id}" tabindex="0" role="button" aria-label="Станция ${esc(s.name)}">` +
        `<circle class="hit" cx="${f1(c[0])}" cy="${f1(c[1])}" r="${f1(lay.blob(s) + 8)}"/>` +
        s.tls.map(id => { const l = d.L[d.T[id].line];
          return `<circle class="tc" cx="${f1(lay.TC[id][0])}" cy="${f1(lay.TC[id][1])}" r="${RAD}" stroke="${l ? l.color : "#e9e0cf"}"/>`; }).join("") +
        `<text class="nm" x="${f1(x)}" y="${f1(b.y + 14)}" text-anchor="${b.anchor}">${esc(s.name)}</text>` +
        `<text class="xyz" x="${f1(x)}" y="${f1(b.y + 29)}" text-anchor="${b.anchor}">${stXYZ(s)}</text></g>`);
    }
    if (lay.spawn) o.push(`<g class="spawn" transform="translate(${f1(lay.spawn[0])} ${f1(lay.spawn[1])})"><path d="M0 -7L7 0L0 7L-7 0Z"/>` +
      `<text x="${lay.spawnAnchor === "start" ? 12 : -12}" y="4.5" text-anchor="${lay.spawnAnchor}">${lay.spawnText}</text></g>`);
    o.push(`<g class="cmp" transform="translate(${f1(vb.x + vb.w - 26)} ${f1(vb.y + 20)})"><path d="M0 -4L7 14L0 10L-7 14Z"/><text y="31" text-anchor="middle">С</text></g>`);
    return o.join("");
  }

  // ---------- вкладка «Телепорты» ----------
  function renameForm(kind, keys, name) {
    return `<form class="tlform" data-rename="${kind}" data-keys="${esc(keys.join("|"))}">` +
      `<input type="text" name="nm" maxlength="40" value="${esc(name)}" autocomplete="off" aria-label="Название"><button>Переименовать</button></form>`;
  }
  function endHtml(d, id, head) {
    const t = d.T[id], l = d.L[t.line], depth = t.surface == null ? null : t.surface - t.pos[1];
    return `<div class="tlend">${badge(l)}<div>
      <div><b>${head}</b>${l ? ` <span class="km">${fmtN(l.length)} бл.</span>` : ""}</div>
      <div class="xyz">${xyz(t)}</div>
      ${depth == null ? "" : `<div class="dp">${depth <= 1 ? "на поверхности" : `${depth} бл. под землёй (поверхность на Y ${t.surface})`}</div>`}
      <button class="small" data-tlmap="${esc(t.key)}">на карте</button></div></div>`;
  }
  function cardHtml(d, sel) {
    if (!d) return `<h2>Телепорты</h2><div class="empty">${esc(st.err || "Читаю сохранение мира…")}</div>`;
    if (!sel) {
      const fresh = d.stations.filter(s => s.auto).length + d.lines.filter(l => l.auto).length;
      return `<h2>Сеть телепортов</h2><div class="kv">
          <span>Станций</span><span>${d.stations.length}</span><span>Линий</span><span>${d.lines.length}</span>
          <span>Телепортов</span><span>${d.tls.length}</span><span>Сохранение мира</span><span>${when(d.saved)}</span></div>
        ${fresh ? `<div class="tlhint" style="color:var(--accent)">С временным названием: ${fresh} — выберите их на схеме и переименуйте.</div>` : ""}
        ${d.unpaired ? `<div class="tlhint">Без пары: ${d.unpaired} — второй конец ещё не записан в мир.</div>` : ""}
        <div class="tlhint">Нажмите на станцию на схеме или на линию в списке: там координаты, глубина и переименование.</div>
        <div class="tlhint">Починили в игре новый транслокатор — нажмите «Обновить». Панель попросит сервер сохранить мир,
          найдёт новые телепорты и добавит их в сеть с временными названиями.</div>`;
    }
    if (sel.kind === "station") {
      const s = sel.s, ls = s.tls.map(id => d.L[d.T[id].line]).filter(Boolean);
      const kind = ls.length > 1 ? `пересадочная, ${ls.length} ${plural(ls.length, ["линия", "линии", "линий"])}` : ls.length ? "конечная" : "без линий";
      const order = id => (d.L[d.T[id].line] || { n: 99 }).n;
      const rows = [...s.tls].sort((a, b) => order(a) - order(b)).map(id => {
        const l = d.L[d.T[id].line];
        return endHtml(d, id, l ? `→ ${esc(stName(d, farEnd(l, id)))}` : "без пары");
      }).join("");
      const lineName = id => { const l = d.L[d.T[id].line]; return l ? esc(l.name) : "?"; };
      const xf = s.transfers.length ? `<div class="tlxf"><b>Переходы пешком</b>${s.transfers.map(x =>
        `<div class="muted">${lineName(x.a)} ↔ ${lineName(x.b)}: ${fmtN(x.walk)} бл.${Math.abs(x.dy) > 1 ? `, перепад ${Math.abs(x.dy)} бл.` : ""}</div>`).join("")}</div>` : "";
      return `<h2>Станция ${s.auto ? `<span class="tag wait plain">временное название</span>` : ""}</h2>
        ${renameForm("station", s.tls.map(id => d.T[id].key), s.name)}
        <div class="muted">${kind} · от спавна ${fmtN(fromSpawn(d, s))} бл.</div>
        <canvas class="tlmini" id="tlMini" width="256" height="256" title="Местность вокруг станции: 256 × 256 блоков, север сверху"></canvas>
        ${rows}${xf}`;
    }
    const l = sel.l, a = d.T[l.a], b = d.T[l.b];
    return `<h2>Линия ${badge(l)} ${l.auto ? `<span class="tag wait plain">временное название</span>` : ""}</h2>
      ${renameForm("line", [a.key, b.key], l.name)}
      <div class="muted">прыжок ${fmtN(l.length)} бл. · работает в обе стороны</div>
      ${endHtml(d, l.a, esc(stName(d, l.a)))}${endHtml(d, l.b, esc(stName(d, l.b)))}`;
  }
  function linesHtml(d, sel) {
    if (!d) return `<div class="empty">${esc(st.err || "Загрузка…")}</div>`;
    if (!d.lines.length) return `<div class="empty">Линий пока нет</div>`;
    return d.lines.map(l => `<div class="tlline${sel && sel.kind === "line" && sel.l.id === l.id ? " sel" : ""}" data-ln="${l.id}">
      ${badge(l)}<div><b>${esc(l.name)}</b>${l.auto ? ` <span class="tag wait">новая</span>` : ""}
      <div class="rt">${esc(stName(d, l.a))} ⇄ ${esc(stName(d, l.b))}</div></div><span class="km">${fmtN(l.length)} бл.</span></div>`).join("");
  }

  function render() {
    const d = st.d, sel = resolve(st.sel);
    const fresh = d ? d.stations.filter(s => s.auto).length + d.lines.filter(l => l.auto).length : 0;
    $("navTl").textContent = fresh;
    $("navTl").classList.toggle("hide", !fresh);
    $("tlDate").textContent = d ? "· по сохранению мира " + when(d.saved) : "";
    $("tlLineCount").textContent = d ? d.lines.length : 0;
    const note = !d ? (st.err || "Читаю сохранение мира…")
      : !d.stations.length ? "Работающих телепортов в мире пока нет. Почините транслокатор в игре и нажмите «Обновить»."
      : st.err;
    $("tlNote").textContent = note;
    $("tlNote").classList.toggle("hide", !note);
    const svgEl = $("metro");
    if (d && d.stations.length) {
      const sp = spawn().join();
      if (!st.lay || st.laySp !== sp) { st.lay = layout(d); st.laySp = sp; }
      const vb = st.lay.vb;
      svgEl.setAttribute("viewBox", `${f1(vb.x)} ${f1(vb.y)} ${f1(vb.w)} ${f1(vb.h)}`);
      svgEl.classList.toggle("hl", !!(sel && sel.kind === "line"));
      setHtml("metro", svg(d, st.lay, sel));
    } else setHtml("metro", "");
    setHtml("tlLines", linesHtml(d, sel));
    setHtml("tlCard", cardHtml(d, sel));
    mini();
  }
  function select(sel) { st.sel = sel; render(); }
  function hl(id) {        // подсветка линии на схеме, пока мышь над строкой списка
    const sel = resolve(st.sel), keep = sel && sel.kind === "line" ? sel.l.id : null, lit = id || keep, svgEl = $("metro");
    svgEl.classList.toggle("hl", !!lit);
    for (const el of svgEl.querySelectorAll("[data-ln]")) el.classList.toggle("on", el.dataset.ln === lit);
  }

  // Миникарта станции: квадрат 256 × 256 блоков из плиток карты игрока (1 пиксель = 1 блок).
  function mini() {
    const c = $("tlMini"), sel = resolve(st.sel);
    if (!c || !sel || sel.kind !== "station") return;
    const g = c.getContext("2d"), s = sel.s, d = st.d, x0 = s.pos[0] - 128, z0 = s.pos[1] - 128;
    g.fillStyle = "#0f0d0a"; g.fillRect(0, 0, 256, 256);
    g.imageSmoothingEnabled = false;
    for (let tz = Math.floor(z0 / 256); tz <= Math.floor((z0 + 255) / 256); tz++)
      for (let tx = Math.floor(x0 / 256); tx <= Math.floor((x0 + 255) / 256); tx++) {
        const t = tile(0, tx, tz, 0, true);
        if (t.ok) g.drawImage(t.img, tx * 256 - x0, tz * 256 - z0);
      }
    pumpTiles();
    g.font = "700 13px 'Segoe UI', sans-serif"; g.lineJoin = "round";
    for (const id of s.tls) {
      const t = d.T[id], l = d.L[t.line], x = t.pos[0] - x0 + .5, y = t.pos[2] - z0 + .5;
      g.beginPath(); g.arc(x, y, 9, 0, 7);
      g.lineWidth = 6; g.strokeStyle = "rgba(0,0,0,.6)"; g.stroke();
      g.lineWidth = 3.5; g.strokeStyle = l ? l.color : "#fff"; g.stroke();
      if (l) { g.lineWidth = 3.5; g.strokeStyle = "rgba(0,0,0,.8)"; g.strokeText(l.n, x + 12, y + 5); g.fillStyle = "#fff"; g.fillText(l.n, x + 12, y + 5); }
    }
  }

  // ---------- слой на карте мира ----------
  function setShow(on) {
    st.show = on;
    try { localStorage.setItem("tlShow", on ? "1" : "0"); } catch (e) {}
    $("tlShow").checked = on;
    if (on && !st.d) load();
    drawMap();
  }
  function centerOn(x, z, key, minScale) {
    M.x = x; M.z = z;
    if (minScale && M.scale < minScale) M.scale = minScale;
    $("follow").checked = false;
    st.mapSel = key;
    renderMapCard(); drawMap();
  }
  function showOnMap(key) {           // кнопка «на карте» во вкладке телепортов
    const t = st.d && st.d.tls.find(x => x.key === key);
    if (!t) return;
    setShow(true); showTab("map");
    centerOn(t.pos[0] + .5, t.pos[2] + .5, key, 1 / 2);
  }
  function fitAll() {
    const d = st.d;
    if (!d || !d.tls.length) return;
    setShow(true); showTab("map");
    const xs = d.tls.map(t => t.pos[0]), zs = d.tls.map(t => t.pos[2]), r = cv.getBoundingClientRect();
    const fit = Math.min(r.width / (Math.max(...xs) - Math.min(...xs) + 800), r.height / (Math.max(...zs) - Math.min(...zs) + 800));
    M.scale = Math.max(1 / (1 << MAP_TOP), Math.min(8, 2 ** Math.floor(Math.log2(fit))));
    centerOn((Math.min(...xs) + Math.max(...xs)) / 2, (Math.min(...zs) + Math.max(...zs)) / 2, st.mapSel);
  }
  function renderMapCard() {
    const d = st.d;
    $("tlShow").checked = st.show;
    $("tlMapCount").textContent = d ? d.tls.length : 0;
    if (!d) { setHtml("tlMapList", `<div class="empty">${esc(st.err || "Загрузка…")}</div>`); return; }
    if (!d.stations.length) { setHtml("tlMapList", `<div class="empty">Работающих телепортов пока нет</div>`); return; }
    const cur = resolve(st.mapSel ? { kind: "station", key: st.mapSel } : null);
    setHtml("tlMapList", [...d.stations].sort((a, b) => fromSpawn(d, a) - fromSpawn(d, b)).map(s => {
      const on = cur && cur.s.id === s.id, ls = s.tls.map(id => d.L[d.T[id].line]).filter(Boolean);
      const go = on ? `<div class="tlgo">${s.tls.map(id => { const l = d.L[d.T[id].line]; if (!l) return "";
        const f = d.T[farEnd(l, id)];
        return `<button class="small" data-tljump="${esc(f.key)}" title="Перейти к другому концу">${badge(l)} → ${esc(stName(d, f.id))}</button>`; }).join("")}</div>` : "";
      return `<div class="tlst${on ? " sel" : ""}" data-tlst="${esc(d.T[s.tls[0]].key)}"><div class="row">
        <span class="dots">${ls.map(l => `<i style="background:${l.color}"></i>`).join("")}</span><b>${esc(s.name)}</b>
        <span class="spacer"></span><span class="km">${fmtN(fromSpawn(d, s))} бл.</span></div>${go}</div>`;
    }).join(""));
  }

  // Значок-спираль меток карты — тот же, что в игре; берётся из её файлов.
  function loadSpiral() {
    if (st.spiral !== null) return;
    st.spiral = false;
    fetch("/wpicons/spiral.svg").then(r => r.ok ? r.text() : Promise.reject()).then(txt => {
      const doc = new DOMParser().parseFromString(txt, "image/svg+xml"), p = doc.querySelector("path"), e = doc.querySelector("ellipse");
      if (!p) return;
      st.spiral = { path: new Path2D(p.getAttribute("d")), cx: +p.getAttribute("sodipodi:cx") || 114.15, cy: +p.getAttribute("sodipodi:cy") || 119.54,
                    r: (+p.getAttribute("sodipodi:radius") || 13.2) + 1.3,
                    dot: e ? ["cx", "cy", "rx", "ry"].map(k => +e.getAttribute(k)) : null };
      drawMap();
    }).catch(() => {});
  }
  function marker(g, x, y, col, sel) {
    g.beginPath(); g.arc(x, y, 11, 0, 7);
    g.fillStyle = "rgba(15,13,10,.88)"; g.fill();
    g.lineWidth = sel ? 2.5 : 1.5; g.strokeStyle = sel ? "#d9a441" : "rgba(233,224,207,.55)"; g.stroke();
    const sp = st.spiral;
    if (!sp) { g.beginPath(); g.arc(x, y, 5.5, 0, 7); g.lineWidth = 3; g.strokeStyle = col; g.stroke(); return; }
    const k = 8 / sp.r;
    g.save(); g.translate(x, y); g.scale(k, k); g.translate(-sp.cx, -sp.cy);
    g.lineWidth = 3.4; g.lineCap = "round"; g.strokeStyle = col; g.stroke(sp.path);
    if (sp.dot) { g.beginPath(); g.ellipse(sp.dot[0], sp.dot[1], sp.dot[2] + 1, sp.dot[3] + 1, 0, 0, 7); g.fillStyle = col; g.fill(); }
    g.restore();
  }
  function overlay(g) {
    const d = st.d;
    if (!st.show || !d) return;
    loadSpiral();
    const P = t => toScreen(t.pos[0] + .5, t.pos[2] + .5), cur = resolve(st.mapSel ? { kind: "station", key: st.mapSel } : null);
    const hotLine = st.hover && st.hover.line;
    g.save();
    g.lineCap = "round";
    for (const l of d.lines) {
      const a = P(d.T[l.a]), b = P(d.T[l.b]), hot = hotLine === l.id;
      g.beginPath(); g.moveTo(a[0], a[1]); g.lineTo(b[0], b[1]);
      g.strokeStyle = "rgba(10,8,6,.7)"; g.lineWidth = hot ? 10 : 7.5; g.stroke();
      g.strokeStyle = l.color; g.lineWidth = hot ? 5.5 : 4; g.stroke();
    }
    g.font = "600 11px 'Cascadia Mono', Consolas, monospace"; g.textAlign = "center"; g.textBaseline = "middle";
    for (const l of d.lines) {
      const a = P(d.T[l.a]), b = P(d.T[l.b]);
      if (Math.hypot(b[0] - a[0], b[1] - a[1]) < 170) continue;
      const mx = (a[0] + b[0]) / 2, my = (a[1] + b[1]) / 2, text = `${fmtN(l.length)} бл.`, w = g.measureText(text).width + 14;
      g.beginPath(); g.roundRect(mx - w / 2, my - 9.5, w, 19, 9.5);
      g.fillStyle = "rgba(23,20,15,.92)"; g.fill(); g.lineWidth = 2; g.strokeStyle = l.color; g.stroke();
      g.fillStyle = "#e9e0cf"; g.fillText(text, mx, my + .5);
    }
    for (const t of d.tls) { const [x, y] = P(t), l = d.L[t.line]; marker(g, x, y, l ? l.color : "#e9e0cf", cur && cur.s.id === t.station); }
    g.font = "600 12px 'Segoe UI', sans-serif"; g.textBaseline = "alphabetic"; g.lineJoin = "round";
    for (const s of d.stations) {
      const [x, y] = toScreen(s.pos[0] + .5, s.pos[1] + .5), on = cur && cur.s.id === s.id;
      g.lineWidth = 3; g.strokeStyle = "rgba(0,0,0,.85)"; g.strokeText(s.name, x, y - 17);
      g.fillStyle = on ? "#d9a441" : "#fff"; g.fillText(s.name, x, y - 17);
    }
    g.restore();
  }
  function hit(mx, my) {
    const d = st.d;
    if (!st.show || !d) return null;
    let best = null, bd = 13;
    for (const t of d.tls) {
      const [x, y] = toScreen(t.pos[0] + .5, t.pos[2] + .5), dist = Math.hypot(x - mx, y - my);
      if (dist < bd) { bd = dist; best = t; }
    }
    return best;
  }
  function hover(m) {
    const h = m ? hit(m[0], m[1]) : null;
    cv.style.cursor = h ? "pointer" : "";
    if (h !== st.hover) { st.hover = h; return true; }
    return false;
  }
  function info() {         // строка под картой, пока мышь над телепортом
    const t = st.hover, d = st.d;
    if (!t || !d) return null;
    const l = d.L[t.line];
    return `${stName(d, t.id)}${l ? ` · ${l.name} → ${stName(d, farEnd(l, t.id))}, ${fmtN(l.length)} бл.` : ""} · ${xyz(t)}`;
  }
  function pick(t) { st.mapSel = t.key; renderMapCard(); drawMap(); }

  // ---------- события ----------
  $("metro").addEventListener("click", e => {
    const d = st.d, g = e.target.closest("[data-st]"), ln = e.target.closest("[data-ln]");
    if (!d) return;
    if (g) select({ kind: "station", key: d.T[d.S[g.dataset.st].tls[0]].key });
    else if (ln) select({ kind: "line", key: d.T[d.L[ln.dataset.ln].a].key });
    else if (st.sel) select(null);
  });
  $("metro").addEventListener("keydown", e => {
    const g = e.target.closest && e.target.closest("[data-st]");
    if (g && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); select({ kind: "station", key: st.d.T[st.d.S[g.dataset.st].tls[0]].key }); }
  });
  $("tlLines").addEventListener("click", e => {
    const r = e.target.closest("[data-ln]");
    if (r && st.d) select({ kind: "line", key: st.d.T[st.d.L[r.dataset.ln].a].key });
  });
  $("tlLines").addEventListener("mouseover", e => { const r = e.target.closest("[data-ln]"); hl(r ? r.dataset.ln : null); });
  $("tlLines").addEventListener("mouseleave", () => hl(null));
  $("tlCard").addEventListener("submit", e => {
    const f = e.target.closest("form[data-rename]");
    if (!f) return;
    e.preventDefault();
    const name = f.elements.nm.value.trim();
    if (!name) { toast("Введите название"); return; }
    act("tlname", { kind: f.dataset.rename, tl: f.dataset.keys.split("|"), name }).then(ok => ok && load());
  });
  $("tab-tl").addEventListener("click", e => {
    const b = e.target.closest("button[data-tlmap]");
    if (b) showOnMap(b.dataset.tlmap);
  });
  $("tlAll").onclick = fitAll;
  $("tlShow").onchange = e => setShow(e.target.checked);
  $("tlMapList").addEventListener("click", e => {
    const d = st.d, j = e.target.closest("[data-tljump]"), r = e.target.closest("[data-tlst]");
    if (!d) return;
    const t = (j || r) && d.tls.find(x => x.key === (j ? j.dataset.tljump : r.dataset.tlst));
    if (!t) return;
    if (!st.show) setShow(true);
    if (j) centerOn(t.pos[0] + .5, t.pos[2] + .5, t.key, 1 / 2);         // к другому концу линии
    else { const s = d.S[t.station]; centerOn(s.pos[0] + .5, s.pos[1] + .5, t.key, 1 / 8); }
  });
  for (const b of document.querySelectorAll("[data-tlrefresh]")) b.addEventListener("click", () => refresh(b));

  return {
    load, render, renderMapCard, overlay, hit, hover, info, pick, mini,
    onTab(name) {
      if (name === "tl") { if (!st.d || Date.now() - st.at > 30000) load(); render(); }
      if (name === "map") { if (st.show && !st.d) load(); renderMapCard(); }
    },
    tick() { if ((tab === "tl" || (tab === "map" && st.show)) && Date.now() - st.at > 120000) load(); },
  };
})();

// ---------- замеры шахтёра (слой ⛏ карты) ----------
// 13.10: «отметки шахтёра после замера геологическим молотом — на карте в уголке админа, включать и выключать,
// как порталы». Панель читает журнал шахтёра (/api/prospects ← claudebots/N/mine-ledger.json): замер плотности (по трём
// пробам — ответ игры, как в окне кирки), измеренные чанки32×32, замер узла и пробы без итога.
// var, а не const: drawMap обращается к слою и тогда, когда скрипт ещё не дошёл до этой строки.
var RDX = (() => {
  const st={roads:[],at:0,busy:false,show:true,hover:null};
  try { st.show=localStorage.getItem("roadShow")!=="0"; } catch(e) {}
  const names={unknown:"ещё не осмотрено",survey:"обмер",resurvey:"осмотр после рубки",trees:"рубка",treeaside:"лесоруб освобождает проход",grade:"срезка и расчистка",gradeaside:"шахтёр освобождает проход",check:"проверка прохода",clear:"проход расчищен",paved:"покрытие готово",blocked:"нужно устранить препятствие"};
  const colors={unknown:"#b5b2aa",survey:"#e7c567",resurvey:"#e7c567",trees:"#e7c567",treeaside:"#e7c567",grade:"#e7c567",gradeaside:"#e7c567",check:"#e7c567",clear:"#74cf86",paved:"#b88148",blocked:"#ee7777"};
  async function load() {
    if(st.busy)return;st.busy=true;
    try { const d=await (await etagFetch("/api/roadplans")).json();if(d.ok)st.roads=d.roads; }
    catch(e) {} finally {st.at=Date.now();st.busy=false;} drawMap();
  }
  function overlay(g) {
    if(!st.show)return;g.save();g.lineCap="round";
    for(const r of st.roads){let along=0;for(const s of r.segments) {
      const a=toScreen(...s.a),b=toScreen(...s.b);g.strokeStyle=colors[s.state]||colors.unknown;
      g.lineWidth=Math.max(3,r.width*M.scale);g.setLineDash(s.state==="unknown"?[6,5]:[]);g.lineDashOffset=-along;
      g.beginPath();g.moveTo(...a);g.lineTo(...b);g.stroke();
      along+=Math.hypot(b[0]-a[0],b[1]-a[1]);
    }} g.restore();
  }
  function hover(m) {
    st.hover=null;if(!m||!st.show)return;
    let best=8;
    for(const r of st.roads)for(let i=0;i<r.segments.length;i++) {
      const s=r.segments[i],a=toScreen(...s.a),b=toScreen(...s.b),dx=b[0]-a[0],dy=b[1]-a[1];
      const t=Math.max(0,Math.min(1,((m[0]-a[0])*dx+(m[1]-a[1])*dy)/(dx*dx+dy*dy||1)));
      const d=Math.hypot(m[0]-a[0]-t*dx,m[1]-a[1]-t*dy);
      if(d<best){best=d;st.hover={r,s,i};}
    }
  }
  function info() {
    const h=st.hover;if(!h||!st.show)return null;const {r,s,i}=h;
    return `🛤 ${r.title} · участок ${i+1}/${r.segments.length}: ${names[s.state]||s.state}`+
      (s.cut==null?"":` · срез по плану ${s.cut}, снято ${s.removed}, деревьев ${s.trees}`)+(s.why?` · ${s.why}`:"");
  }
  $("roadShow").checked=st.show;
  $("roadShow").onchange=e=>{st.show=e.target.checked;try{localStorage.setItem("roadShow",st.show?"1":"0");}catch(e){}if(st.show)load();drawMap();};
  return {overlay,hover,info,tick(){if(tab==="map"&&st.show&&Date.now()-st.at>5000)load();}};
})();

var PRX = (() => {
  const st = { d: null, err: "", at: 0, busy: false, show: true, hover: null, sel: null };
  try { st.show = localStorage.getItem("prShow") !== "0"; } catch (e) {}
  const COL = ["#7d7466", "#a3784a", "#c9933d", "#d9b03c", "#8fbf4f", "#4fbf8a", "#4fa3e0"];    // по лучшему показанию
  const when = t => new Date(t * 1000).toLocaleString("ru-RU", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
  const xyz = p => { const sp = spawn(); return `X ${p[0] - sp[0]} · Y ${p[1]} · Z ${p[2] - sp[1]}`; };
  const lower = s => s ? s[0].toLowerCase() + s.slice(1) : s;
  // «Руды» (22.10: «фильтровать ресурсы… что найдено, какие ресы, в каком количестве и где на карте»): отмеченные
  // руды красят свои чанки на карте по содержанию (слова и ‰ — те, что игра пишет в окне кирки), остальные чанки бледнеют;
  // под отмеченной рудой — её чанки, богатые выше, щелчок ведёт карту туда. Красный пунктир — чанк, который разведчик ещё
  // не смог замерить (причина и число заходов — при наведении).
  const flt = { sel: new Set(), min: 4, q: "", focus: null };
  try { const v = JSON.parse(localStorage.getItem("oreFilter") || "{}"); flt.sel = new Set(v.sel || []); if (v.min != null) flt.min = +v.min; } catch (e) {}
  const keep = () => { try { localStorage.setItem("oreFilter", JSON.stringify({ sel: [...flt.sel], min: flt.min })); } catch (e) {} };
  const mapXZ = (x, z) => { const sp = spawn(); return `X ${x - sp[0]} · Z ${z - sp[1]}`; };
  const pmText = v => v ? String(Math.round(v * 100) / 100).replace(".", ",") + "‰" : "";
  function oreIn(r) {          // лучшая из отмеченных руд в замере: {ore, rank, level, pm} или null
    let best = null;
    for (const o of r.ores || []) if (flt.sel.has(o.ore) && (!best || (o.rank || 0) > best.rank)) best = { ...o, rank: o.rank || 0 };
    if (!best) for (const t of r.traces || []) if (flt.sel.has(t)) best = { ore: t, rank: 0, level: "небольшие частицы", pm: "" };
    return best;
  }
  function shown(r) {          // замер проходит фильтр (без фильтра — все)
    if (!flt.sel.size) return true;
    const o = oreIn(r);
    return !!o && (r.mode === "node" || o.rank >= flt.min);
  }
  function renderOres() {
    const d = st.d;
    $("oreMin").value = String(flt.min);
    $("oreCount").textContent = d && d.ores ? d.ores.length : 0;
    if (!d) { setHtml("oreList", `<div class="empty">${esc(st.err || "Загрузка…")}</div>`); setHtml("oreScout", ""); return; }
    const scouts = (d.scouts || []).map(s => `⛏ <b>${esc(s.name)}</b>: кольцо ${s.ring} из ${s.rings} · замерено ${s.measured}` +
      ` · ждут повторного захода ${s.waiting}${s.enabled ? "" : " · выключен"}`);
    setHtml("oreScout", scouts.concat(`Замерено чанков: ${(d.chunks || []).length}` + ((d.pending || []).length ? ` · не замерено: ${d.pending.length}` : "")).join("<br>"));
    const q = flt.q.trim().toLowerCase();
    const ores = (d.ores || []).filter(o => !q || o.ore.toLowerCase().includes(q));
    if (!ores.length) { setHtml("oreList", `<div class="empty">${(d.ores || []).length ? "Такой руды в замерах нет" : "Замеров пока нет"}</div>`); return; }
    setHtml("oreList", ores.map(o => {
      const places = o.places.filter(p => p.rank >= flt.min), on = flt.sel.has(o.ore);
      const head = `<div class="orerow${on ? " sel" : ""}" data-ore="${esc(o.ore)}" title="Отметить — карта покажет чанки этой руды; ещё раз — снять">` +
        `<i style="background:${COL[Math.max(0, Math.min(6, o.best))]}"></i><b>${esc(o.ore)}</b>` +
        `<span class="n">${places.length} из ${o.chunks} · лучшее: ${esc(lower(o.bestLevel))}${o.maxPm ? " " + pmText(o.maxPm) : ""}</span></div>`;
      if (!on) return head;
      const list = places.slice(0, 40).map(p => `<div class="oreplace${flt.focus && flt.focus.join() === p.chunk.join() ? " on" : ""}" ` +
        `data-orechunk="${p.chunk.join(",")}" title="${esc(p.level)} · показать на карте · замерил ${esc(p.name)} ${when(p.at)}">` +
        `<i style="background:${COL[Math.max(0, Math.min(6, p.rank))]}"></i><span class="xz">${mapXZ(p.rect[0] + 16, p.rect[1] + 16)}</span>` +
        `<span class="pm">${esc(p.pmText || lower(p.level))}</span></div>`).join("");
      return head + (list || `<div class="orenone">Нет чанков с содержанием не ниже выбранного</div>`) +
        (places.length > 40 ? `<div class="orenone">…и ещё ${places.length - 40}</div>` : "");
    }).join(""));
  }
  function orePaneOpen() { const b = $("oreList").closest("[data-pane-body]"); return !!b && !b.classList.contains("hide"); }

  async function load() {
    if (st.busy) return;
    st.busy = true;
    try {
      const r = await etagFetch("/api/prospects"), d = await r.json();
      if (d.ok) { st.d = d; st.err = ""; for (const p of d.pending || []) { p.kind = "pending"; p.pos = [p.rect[0] + 16, 0, p.rect[1] + 16]; } }
      else st.err = r.status === 404 ? "Панель запущена в старой версии — перезапустите её" : d.error || "Не удалось прочитать замеры";
    } catch (e) { st.err = "Панель не отвечает"; }
    st.at = Date.now();
    st.busy = false;
    renderOres();
    drawMap();
  }
  function setShow(on) {
    st.show = on;
    try { localStorage.setItem("prShow", on ? "1" : "0"); } catch (e) {}
    $("prShow").checked = on;
    if (on && !st.d) load();
    if (on && st.d && !st.d.readings.length && !st.d.samples.length) toast("Замеров шахтёра пока нет", true);
    drawMap();
  }
  function marker(g, x, y, r, sel) {
    const s = sel ? 9 : 7;
    g.beginPath();
    if (r.mode === "node") g.rect(x - s, y - s, 2 * s, 2 * s);
    else { g.moveTo(x, y - s - 2); g.lineTo(x + s, y); g.lineTo(x, y + s + 2); g.lineTo(x - s, y); g.closePath(); }
    g.fillStyle = COL[Math.max(0, Math.min(6, r.best || 0))]; g.fill();
    g.lineWidth = sel ? 3 : 2; g.strokeStyle = sel ? "#d9a441" : "#fff"; g.stroke();
  }
  // Мини-окошко у метки, как подсказка игры над отметкой кирки на карте: весь спектр руд с долями (‰), частицы, откуда.
  function popupLines(r) {
    const L = [];
    if (r.kind === "pending") {
      L.push({ t: `⛏ Чанк ещё не замерен · ${r.name}`, c: "#b7ab96", s: 11 });
      L.push({ t: r.tries >= 3 ? `Заходов ${r.tries} — больше не пробует` : `Заходов ${r.tries} из 3 — вернётся, когда отойдёт на два кольца`, c: "#e9e0cf", b: true });
      if (r.why) L.push({ t: "Почему: " + r.why, c: "#cbbfa8", wrap: true });
      L.push({ t: mapXZ(r.rect[0] + 16, r.rect[1] + 16), c: "#8f8572", s: 11 });
      return L;
    }
    if (!r.mode) {
      L.push({ t: `⛏ Проба · ${r.name} · ${when(r.at)}`, c: "#b7ab96", s: 11 });
      L.push({ t: r.left > 0 ? `До замера ещё ${r.left} ${r.left === 1 ? "проба" : "пробы"} рядом` : "Проба без итога", c: "#e9e0cf" });
    } else if (r.mode === "node") {
      L.push({ t: `⛏ Замер узла (куб ±${r.radius || "?"}) · ${r.name} · ${when(r.at)}`, c: "#b7ab96", s: 11 });
      if (!r.ores.length) L.push({ t: "Руды в кубе нет", c: "#e9e0cf" });
      for (const o of r.ores) L.push({ t: o.ore, v: o.amount, dot: COL[Math.min(6, (o.rank || 1) + 1)] });
    } else {
      L.push({ t: `⛏ Плотность${r.chunk ? " чанка 32×32" : ""} · ${r.name} · ${when(r.at)}`, c: "#b7ab96", s: 11 });
      L.push({ t: (r.head || "").replace(/\s*\(руководство\)/i, "") || "Итог замера", c: "#e9e0cf", b: true });
      if (!r.ores.length && !(r.traces || []).length) L.push({ t: "Следов руды не найдено", c: "#e9e0cf" });
      for (const o of r.ores) L.push({ t: `${o.level}, ${o.ore}`, v: o.pm, dot: COL[Math.max(0, Math.min(6, o.rank || 0))] });
      if ((r.traces || []).length) L.push({ t: "Небольшие частицы: " + r.traces.join(", "), c: "#cbbfa8", wrap: true });
    }
    L.push({ t: xyz(r.pos), c: "#8f8572", s: 11 });
    return L;
  }
  function popup(g, r) {
    // у курсора, где мышь вошла на метку или чанк (28.11, владелец: подписи руд — только при наведении)
    const [mx, my] = st.at || toScreen(r.pos ? r.pos[0] + .5 : r.rect[0] + 16, r.pos ? r.pos[2] + .5 : r.rect[1] + 16), cw = cv.getBoundingClientRect();
    const pad = 9, lh = 17, maxW = 330, font = (s, b) => `${b ? 700 : 400} ${s || 12}px 'Segoe UI', sans-serif`;
    const rows = [];
    for (const l of popupLines(r)) {      // перенос длинных строк по словам
      g.font = font(l.s, l.b);
      if (!l.wrap || g.measureText(l.t).width <= maxW) { rows.push(l); continue; }
      let cur = "";
      for (const w of l.t.split(" ")) {
        const next = cur ? cur + " " + w : w;
        if (cur && g.measureText(next).width > maxW) { rows.push({ ...l, t: cur }); cur = w; } else cur = next;
      }
      if (cur) rows.push({ ...l, t: cur });
    }
    let w = 0;
    for (const l of rows) {
      g.font = font(l.s, l.b);
      w = Math.max(w, g.measureText(l.t).width + (l.dot ? 14 : 0) + (l.v ? g.measureText(" " + l.v).width + 18 : 0));
    }
    w = Math.ceil(w) + 2 * pad;
    const h = rows.length * lh + 2 * pad - 3;
    let x = mx + 16, y = my - h / 2;
    if (x + w > cw.width - 6) x = mx - 16 - w;           // не вылезать за край карты
    y = Math.max(6, Math.min(cw.height - h - 6, y));
    g.save();
    g.beginPath(); g.roundRect(x, y, w, h, 7);
    g.fillStyle = "rgba(20,17,13,.95)"; g.fill(); g.lineWidth = 1.5; g.strokeStyle = "#d9a441"; g.stroke();
    g.textAlign = "left"; g.textBaseline = "middle";
    rows.forEach((l, i) => {
      const cy = y + pad + i * lh + 6;
      let tx = x + pad;
      if (l.dot) { g.beginPath(); g.arc(tx + 4, cy, 4, 0, 7); g.fillStyle = l.dot; g.fill(); tx += 14; }
      g.font = font(l.s, l.b); g.fillStyle = l.c || "#fff"; g.fillText(l.t, tx, cy);
      if (l.v) { g.textAlign = "right"; g.font = font(12, true); g.fillStyle = "#e8c27a"; g.fillText(l.v, x + w - pad, cy); g.textAlign = "left"; }
    });
    g.restore();
  }
  function top(g) {                 // поверх всего на карте: окошко замера — только пока мышь на метке
    const r = st.show && st.hover;
    if (r) popup(g, r);
  }
  function overlay(g) {
    const d = st.d;
    if (!st.show || !d) return;
    g.save();
    g.font = "600 11px 'Segoe UI', sans-serif"; g.textAlign = "center"; g.lineJoin = "round";
    const label = (text, x, y, col) => { g.lineWidth = 3; g.strokeStyle = "rgba(0,0,0,.85)"; g.strokeText(text, x, y); g.fillStyle = col; g.fillText(text, x, y); };
    const filt = flt.sel.size > 0;
    const box = (q, col, fill, w, dash) => {
      const [x1,y1]=toScreen(q[0],q[1]), [x2,y2]=toScreen(q[2]+1,q[3]+1);
      g.save(); g.setLineDash(dash || []); if (fill) { g.fillStyle=col; g.globalAlpha=fill; g.fillRect(x1,y1,x2-x1,y2-y1); }
      g.globalAlpha=.95; g.strokeStyle=col; g.lineWidth=w; g.strokeRect(x1,y1,x2-x1,y2-y1); g.restore();
      return [x1,y1,x2,y2];
    };
    for (const r of d.chunks || []) {  // завершённый замер: настоящий чанк 32×32 по первой пробе
      const sel=st.hover===r, o=filt ? oreIn(r) : null, pass=!filt || (o && o.rank >= flt.min);
      // С фильтром — цвет по содержанию отмеченной руды; чанк без неё бледнеет.
      const col=pass ? COL[Math.max(0,Math.min(6,(filt ? o.rank : r.best) || 0))] : "#6b645a";
      const [x1,,x2,y2]=box(r.rect,col,pass ? (filt ? (sel ? .55 : .4) : (sel ? .28 : .16)) : .04,sel ? 3 : pass ? 2 : 1);
      // 28.11 (владелец): без постоянных подписей — что за руда, видно в окошке при наведении; искать — фильтром слева
    }
    for (const p of d.pending || []) box(p.rect,"#ee7777",st.hover===p ? .18 : .06,st.hover===p ? 3 : 1.5,[5,4]);  // разведчик ещё не смог замерить: красный пунктир
    for (const s of d.scouts || []) if (s.rect) box(s.rect,"#e8c27a",0,2,[3,3]);    // где разведчик сейчас
    if (flt.focus) box([flt.focus[0]*32,flt.focus[1]*32,flt.focus[0]*32+31,flt.focus[1]*32+31],"#d9a441",0,4);
    if (!filt) for (const p of d.samples) {        // пробы без итога: сюда он бил молотом, замер ещё не сложился
      const [x, y] = toScreen(p.pos[0] + .5, p.pos[2] + .5);
      g.beginPath(); g.arc(x, y, st.hover === p ? 4.5 : 3, 0, 7);
      g.fillStyle = "#9a8f7e"; g.fill(); g.lineWidth = 1.5; g.strokeStyle = "rgba(0,0,0,.8)"; g.stroke();
    }
    for (const r of d.readings) {
      if (!shown(r)) continue;
      const [x, y] = toScreen(r.pos[0] + .5, r.pos[2] + .5), sel = st.hover === r;
      marker(g, x, y, r, sel);         // подпись — только окошком при наведении (top → popup), не постоянно
    }
    g.restore();
  }
  function hit(mx, my) {
    const d = st.d;
    if (!st.show || !d) return null;
    let best = null, bd = 12;
    for (const r of d.readings) {
      if (!shown(r)) continue;
      const [x, y] = toScreen(r.pos[0] + .5, r.pos[2] + .5), dist = Math.hypot(x - mx, y - my);
      if (dist < bd) { bd = dist; best = r; }
    }
    if (best) return best;
    bd = 7;
    if (!flt.sel.size) for (const p of d.samples) {
      const [x, y] = toScreen(p.pos[0] + .5, p.pos[2] + .5), dist = Math.hypot(x - mx, y - my);
      if (dist < bd) { bd = dist; best = p; }
    }
    const inside = q => { const a=toScreen(q[0],q[1]), b=toScreen(q[2]+1,q[3]+1);
      return mx>=Math.min(a[0],b[0]) && mx<=Math.max(a[0],b[0]) && my>=Math.min(a[1],b[1]) && my<=Math.max(a[1],b[1]); };
    if (!best) for (const r of (d.chunks || []).slice().reverse()) if (shown(r) && inside(r.rect)) return r;
    if (!best) for (const p of d.pending || []) if (inside(p.rect)) return p;
    return best;
  }
  function hover(m) {
    const h = m ? hit(m[0], m[1]) : null;
    if (h) cv.style.cursor = "pointer";
    if (h !== st.hover) { st.hover = h; st.at = h && m ? [m[0], m[1]] : null; return true; }
    return false;
  }
  function text(r) {
    if (r.kind === "pending")
      return `⛏ ${r.name} · чанк не замерен (заходов ${r.tries}): ${r.why || "—"} · ${mapXZ(r.rect[0] + 16, r.rect[1] + 16)}`;
    if (!r.mode) {                      // проба
      const left = r.left > 0 ? `, до замера ещё ${r.left} ${r.left === 1 ? "проба" : "пробы"} рядом` : "";
      return `⛏ ${r.name} · проба ${when(r.at)}${left} · ${xyz(r.pos)}`;
    }
    const ores = r.mode === "node"
      ? r.ores.map(o => `${o.ore} — ${o.amount}`).join("; ")
      : r.ores.map(o => `${o.level}: ${o.ore} ${o.pm}`).join("; ");
    const head = r.mode === "node" ? `замер узла (куб ±${r.radius || "?"})` : "замер плотности";
    return `⛏ ${r.name} · ${head} ${when(r.at)} · ${ores || "руды нет"}${r.traces && r.traces.length ? " · частицы: " + r.traces.join(", ") : ""} · ${xyz(r.pos)}`;
  }
  function info() {         // строка под картой: замер под мышью, иначе выбранный щелчком
    const r = st.show ? st.hover : null;
    return r ? text(r) : null;
  }
  // Щелчок по метке ничего не закрепляет (13.10: окошко — только при наведении); он лишь не выбирает то, что под ней.
  function pick() { }
  function leave() {                // мышь ушла с карты (в другое окно, за край): окошко прячется
    if (!st.hover) return false;
    st.hover = null;
    return true;
  }
  $("prShow").checked = st.show;
  $("prShow").onchange = e => setShow(e.target.checked);
  $("oreList").addEventListener("click", e => {
    const place = e.target.closest("[data-orechunk]"), row = e.target.closest("[data-ore]");
    if (place) {                      // к чанку на карте, он обведён
      const [cx, cz] = place.dataset.orechunk.split(",").map(Number);
      flt.focus = [cx, cz];
      if (!st.show) setShow(true);
      $("follow").checked = false;
      M.x = cx * 32 + 16; M.z = cz * 32 + 16; if (M.scale < 2) M.scale = 2;
      renderOres(); drawMap();
      return;
    }
    if (!row) return;
    const k = row.dataset.ore;
    if (flt.sel.has(k)) flt.sel.delete(k); else flt.sel.add(k);
    if (!flt.sel.size) flt.focus = null;
    keep();
    if (flt.sel.size && !st.show) setShow(true);
    renderOres(); drawMap();
  });
  $("oreSearch").oninput = e => { flt.q = e.target.value; renderOres(); };
  document.querySelector('[data-panes="map"]').addEventListener("pane", e => { if (e.detail === "ore") { if (!st.d) load(); else renderOres(); } });
  $("oreMin").onchange = e => { flt.min = +e.target.value; keep(); renderOres(); drawMap(); };
  return {
    overlay, top, hit, hover, info, pick, leave, load,
    onTab(name) { if (name === "map" && (st.show || orePaneOpen()) && !st.d) load(); },
    tick() { if (tab === "map" && (st.show || orePaneOpen()) && Date.now() - st.at > 5000) load(); },
  };
})();

// ---------- жилы по плану (панель «Руды», слой ⛏ карты) ----------
// 22.10, e456: «…я имел план в виде последовательности добытых блоков + учёт прохода и досягаемости до узких
// мест». /api/veins ← claudebots/veins/*.json (claudebot/veinplan.py) и vein-job.json (veinjob.py): жила, её шаги по
// порядку (руда, проход, выход), что сделано, промахи, узкие места, ходки на склад. На карте открытая жила — клетками:
// выкопанное серое, руда жёлтая, проходы голубые, выход зелёный (и его путь линией), вскрыша (гравий и песок над рудой,
// снимаются сверху до руды) коричневая, следующий шаг обведён.
var VNX = (() => {
  const st = { d: null, at: 0, busy: false, open: null, step: null };
  try { st.open = localStorage.getItem("veinOpen") || null; } catch (e) {}
  const KIND = { ore: "руда", way: "проход", exit: "выход", strip: "вскрыша" };
  const COLK = { ore: "#e8c27a", way: "#8fb3d9", exit: "#74cf86", strip: "#b07a4a" };
  const rel = p => { const sp = spawn(); return `${p[0] - sp[0]} ${p[1]} ${p[2] - sp[1]}`; };
  const paneOpen = () => { const b = $("veinBox").closest("[data-pane-body]"); return !!b && !b.classList.contains("hide"); };
  async function load() {
    if (st.busy) return;
    st.busy = true;
    try { const d = await (await fetch("/api/veins")).json(); if (d.ok) st.d = d; } catch (e) {}
    st.at = Date.now(); st.busy = false;
    render(); drawMap();
  }
  function render() {
    const vs = (st.d && st.d.veins) || [];
    if (!vs.length) { setHtml("veinBox", ""); return; }
    setHtml("veinBox", `<div class="veinhead">Жилы по плану — щелчок открывает план и показывает жилу на карте</div>` + vs.map(v => {
      const on = st.open === v.id;
      const strip = v.steps.filter(s => s.k === "strip").length, stripDone = v.steps.filter((s, i) => s.k === "strip" && i < v.next).length;
      const head = `<div class="veinrow${on ? " sel" : ""}" data-vein="${esc(v.id)}"><b>${esc(v.fam)}</b> · ${esc(v.name || "")} · ${esc(v.phaseText)}` +
        `<span class="n">шаг ${Math.min(v.next, v.steps.length)}/${v.steps.length} · руды ${v.mined}/${v.ore}` +
        `${strip ? ` · вскрыша ${stripDone}/${strip}` : ""} · ходок ${v.tripsDone}</span></div>`;
      if (!on) return head;
      const log = (v.log || []).slice(-4).map(l => `<div class="veinlog">${esc(new Date(l[0] * 1000).toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" }))} ${esc(l[1])}</div>`).join("");
      const steps = v.steps.map((s, i) => {
        const miss = v.missed[String(s.n)], cls = i < v.next ? (miss ? " miss" : " done") : i === v.next ? " next" : "";
        const tip = `${KIND[s.k] || s.k} ${s.code} · стоять ${s.stand ? rel(s.stand) : "—"}` + (s.walk != null ? ` · ${s.walk} шагов от начала` : "") +
          (s.narrow ? ` · узко у ${rel(s.narrow)}` : "") + (s.trip ? " · перед ним ходка на склад" : "") + (miss ? ` · не вышло: ${miss}` : "");
        return `<div class="veinstep${cls}" data-veinstep="${i}" title="${esc(tip)}"><i style="background:${COLK[s.k] || "#999"}"></i>${s.n}. ${KIND[s.k] || s.k} ${esc(s.code)}` +
          `${s.trip ? " 🧺" : ""}${s.narrow ? " ⚠" : ""}<span class="xz">${rel(s.c)}</span></div>`;
      }).join("");
      const left = (v.left || []).length ? `<div class="veinsum">Не взять по плану: ${v.left.length} — ` +
        esc([...new Set(v.left.map(l => l.why))].join("; ")) + `</div>` : "";
      return head + `<div class="veinsum">${esc(v.summary)}${v.planV > 1 ? ` · план переделан ${v.planV - 1} раз` : ""}</div>` + log + left + steps;
    }).join(""));
  }
  function overlay(g) {
    const v = st.d && (st.d.veins || []).find(x => x.id === st.open);
    if (!v) return;
    g.save();
    const cell = (c, col, a, w, line) => {
      const [x1, y1] = toScreen(c[0], c[2]), [x2, y2] = toScreen(c[0] + 1, c[2] + 1);
      if (col) { g.globalAlpha = a; g.fillStyle = col; g.fillRect(x1, y1, Math.max(2, x2 - x1), Math.max(2, y2 - y1)); }
      if (line) { g.globalAlpha = 1; g.strokeStyle = line; g.lineWidth = w; g.strokeRect(x1, y1, Math.max(2, x2 - x1), Math.max(2, y2 - y1)); }
    };
    v.steps.forEach((s, i) => cell(s.c, i < v.next ? "#6b645a" : COLK[s.k] || "#999", i < v.next ? .45 : .8, 0, v.missed[String(s.n)] ? "#ee7777" : null));
    for (const l of v.left || []) cell(l.c, "#ee7777", .7);
    const ex = (v.exit && v.exit.path) || [];
    if (ex.length > 1) {
      g.globalAlpha = 1; g.strokeStyle = "#74cf86"; g.lineWidth = 2; g.setLineDash([4, 3]); g.beginPath();
      ex.forEach((p, i) => { const [x, y] = toScreen(p[0] + .5, p[2] + .5); if (i) g.lineTo(x, y); else g.moveTo(x, y); }); g.stroke(); g.setLineDash([]);
    }
    const nx = v.steps[v.next] || (st.step != null ? v.steps[st.step] : null);
    if (nx) cell(nx.c, null, 1, 3, "#ffffff");
    if (st.step != null && v.steps[st.step]) cell(v.steps[st.step].c, null, 1, 3, "#d9a441");
    g.restore();
  }
  $("veinBox").addEventListener("click", e => {
    const row = e.target.closest("[data-vein]"), stp = e.target.closest("[data-veinstep]");
    const v = st.d && (st.d.veins || []).find(x => x.id === st.open);
    if (stp && v) {                   // шаг — карта к его клетке
      st.step = +stp.dataset.veinstep; const s = v.steps[st.step];
      $("follow").checked = false; M.x = s.c[0] + .5; M.z = s.c[2] + .5; if (M.scale < 4) M.scale = 4;
      drawMap(); return;
    }
    if (!row) return;
    st.open = st.open === row.dataset.vein ? null : row.dataset.vein; st.step = null;
    try { localStorage.setItem("veinOpen", st.open || ""); } catch (e) {}
    const o = st.d.veins.find(x => x.id === st.open);
    if (o && o.seed) { $("follow").checked = false; M.x = o.seed[0] + .5; M.z = o.seed[2] + .5; if (M.scale < 4) M.scale = 4; }
    render(); drawMap();
  });
  document.querySelector('[data-panes="map"]').addEventListener("pane", e => { if (e.detail === "ore") load(); });
  return { overlay, load, tick() { if (tab === "map" && (paneOpen() || st.open) && Date.now() - st.at > 5000) load(); } };
})();

// часть общей отрисовки (render() ядра) и запуск раздела
SEC.ready("world", {
  init() { TLX.load(); },        // как прежде при запуске страницы: телепорты для карты и вкладки «Телепорты»
  render({ s, st, owned, canCmd, nobody, dis }) {
    // Карта
    const onMap = s.live ? s.live.players : [];
    const npcs = s.npcs || [];
    $("mapCount").textContent = onMap.length + npcs.length;
    const awayBots = s.npcMod ? (s.bots || []).filter(b => !b.inWorld && !npcOf(b.id)) : [];
    setHtml("mapPlayers", onMap.length || npcs.length || awayBots.length
      ? `<div class="listhead">Игроки</div>` + (onMap.length ? onMap.map(p => playerRow(p.name,
          `<div class="meta">${coords(p)}</div><div class="meta">❤ ${Math.round(p.hp ?? 0)} / ${Math.round(p.hpMax ?? 0)} · пинг ${p.ping} мс</div>`,
          `<div class="acts"><button class="small" data-tpplayer="${esc(p.name)}" title="Перенести: щёлкните по карте, куда"${dis ? " disabled" : ""}>⤳</button>`
          + `<button class="small" data-deathtp="${esc(p.name)}" title="Перенести к месту последней смерти"${dis ? " disabled" : ""}>☠</button>`
          + `<button class="small" data-inv="${esc(p.name)}" title="Карточка и инвентарь">🎒</button></div>`)).join("")
          : `<div class="empty">${s.live ? "Никого нет" : "Нет данных о положении"}</div>`)
        + (npcs.length || awayBots.length ? `<div class="listhead">Жители</div>` + npcs.map(mapNpcRow).join("") + awayBots.map(mapAwayRow).join("") : "")
      : `<div class="empty">${st === "stopped" ? "Сервер выключен" : s.live ? "Никого нет" : "Нет данных о положении игроков"}</div>`);
    renderMapMeta();
    MARKS.render();
    drawMap();
  },
});
