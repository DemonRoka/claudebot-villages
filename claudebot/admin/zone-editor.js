/* The zone window. 28.11 (docs/panel-ux-review-2026-11-28.md № 11): every zone setting lives here — name, state, type,
   bounds, survey, the resident and his note, works by steps (run, stop, record a resident's draft), a new zone and
   deleting one; the tab «Зоны» of «Поселения» is only a list with «Открыть». Plain words: «работа по шагам» (was
   «процедура», «цепочка»), «что в зоне» (was «паспорт»), «кто работает» (was «исполнитель»).
   A draft is isolated from state polling; existing command parameters survive edits. */
const ZEDIT = (() => {
  let zone, catalog, farmState, pid, revision, steps=[], drag=null, folded=new WeakSet(), itemCodes=new Map(), itemNames=new Map(), newPlace=null;
  const KIND_NAMES={garden:'Огород',orchard:'Сад',home:'Дом',storage:'Склад',workshop:'Мастерская',kiln:'Печь',charcoal:'Угольная камера',firing:'Обжиг (ямные печи)',
    mine:'Шахта',quarry:'Карьер',dig:'Раскопка',husbandry:'Хозяйство',reeds:'Рогоз',custom:'Рабочая зона'};
  const PHASES={draft:'составляется',ready:'готова к работе',working:'идёт',waiting:'ждёт условий',review:'нужна проверка',done:'выполнена и проверена',cancelled:'отменена'};
  const labels={what:'Предмет / исходный материал',recipe:'Изделие ковки',n:'Количество за действие',r:'Радиус',swings:'Взмахов',qty:'Количество',fuel:'Топливо',stone:'Камень',metal:'Металл',per:'Выход за действие',fetch:'Взять недостающее',all:'Включая недозрелые',look:'Только осмотреть',need:'Только по потребности',dead:'Убирать погибшие',minNutrient:'Минимум питания почвы, %',workRecipe:'Вариант рецепта',pos:'Место работы',at:'Точка взаимодействия',forge:'Горн',anvil:'Наковальня',quern:'Жернова',oven:'Печь',firepit:'Костёр',table:'Стол'};
  const pointKeys=['pos','at','forge','anvil','quern','oven','firepit','table'];
  const itemKeys=['what','recipe','stone','fuel'];
  async function api(a){const r=await fetch('/api/zones',{method:'POST',headers:{'Content-Type':'application/json','X-Panel':'1'},body:JSON.stringify(a)});const v=await r.json();if(!v.ok)throw Error(v.error||'Ошибка');if(v.zones&&S?.village)S.village.zones=v.zones;return v;}
  const message=e=>$('zeMessage').textContent=e.message||e;
  const zonesOf=place=>(S?.village?.zones||[]).filter(z=>z.place===place);
  const view=()=>zone&&(S?.village?.zones||[]).find(z=>z.id===zone.id);
  const who=id=>botOf(id)?.name||(id?'житель '+id:'');
  const workers=()=> (S?.bots||[]).filter(b=>placeOf(S.village,b.id)===zone.place);
  const options=(id,inherit)=>`<option value="">${inherit}</option>`+workers().map(b=>`<option value="${b.id}" ${b.id===id?'selected':''}>${esc(b.name)}</option>`).join('');
  const opt=(v,n,chosen)=>`<option value="${esc(v)}" ${String(v)===String(chosen)?'selected':''}>${esc(n)}</option>`;
  const kindOptions=chosen=>Object.entries(KIND_NAMES).map(([k,n])=>opt(k,n,chosen)).join('');
  const sizeOf=b=>[0,1,2].map(i=>b[i+3]-b[i]+1).join('×');
  const title=code=>catalog.items.find(x=>x.code===String(code).replace(/^=/,''))?.name||code||'';
  function itemInput(value,attr){return `<span class="ze-item">${value?MECH.icon(String(value).replace(/^=/,'')):''}<input list="zeItemChoices" ${attr} value="${esc(itemNames.get(String(value).replace(/^=/,''))||value||'')}" placeholder="Найти предмет по игровому названию"><small>${esc(title(value))}</small></span>`;}
  function pointSelect(value,attr){const s=value?.join(',')||'';let list=catalog.points.map(p=>opt(p.pos.join(','),p.name+' · '+posText(p.pos),s));if(s&&!catalog.points.some(p=>p.pos.join(',')===s))list.push(opt(s,'Сохранённая точка · '+posText(value),s));return `<select ${attr}>${opt('','Выбрать точку внутри зоны',s)}${list.join('')}</select>`;}
  function field(key,value,path){const attr=`data-path="${path}" data-key="${esc(key)}"`;let control;
    if(pointKeys.includes(key))control=pointSelect(value,attr+' data-type="point"');
    else if(itemKeys.includes(key))control=itemInput(value,attr+' data-type="string"');
    else if(typeof value==='boolean')control=`<select ${attr} data-type="boolean">${opt('true','Да',String(value))}${opt('false','Нет',String(value))}</select>`;
    else if(typeof value==='number')control=`<input type="number" step="any" ${attr} data-type="number" value="${value}">`;
    else if(Array.isArray(value)&&['box','area'].includes(key))control=`<span class="ze-coordinates">${value.map((n,j)=>`<input type="number" ${attr} data-type="coordinate" data-index="${j}" aria-label="${key} ${j+1}" value="${n}">`).join('')}</span>`;
    else if(value!=null&&typeof value==='object')return `<p class="muted">Дополнительные настройки «${esc(key)}» сохранены без изменений.</p>`;
    else control=`<input ${attr} data-type="string" value="${esc(value??'')}">`;
    return `<label>${esc(labels[key]||key)}${control}</label>`;
  }
  function fields(){
    $('zeSteps').innerHTML=steps.map((s,i)=>{
      const action=s.order?.do||'supplies',proof=s.proof||{kind:'supplies'};
      let actions={...catalog.actions};if(!actions[action])actions[action]='Сохранённое действие: '+action;
      const orders=Object.entries(s.order||{}).filter(([k])=>!['do','workplace','id'].includes(k));
      return `<section class="mapmark ze-step" data-step="${i}"><div class="row"><button type="button" draggable="true" data-drag="${i}" class="ze-grip" title="Перетащить шаг" aria-label="Перетащить шаг ${i+1}">⠿</button><b>Шаг ${i+1} · ${esc(s.label)}</b><span class="spacer"></span><button type="button" data-fold="${i}">${folded.has(s)?'Развернуть':'Свернуть'}</button><button type="button" data-move="${i}" data-dir="-1" ${i===0?'disabled':''}>↑</button><button type="button" data-move="${i}" data-dir="1" ${i===steps.length-1?'disabled':''}>↓</button><button type="button" data-delete="${i}">Удалить</button></div><div ${folded.has(s)?'hidden':''}>
        <label>Название<input data-label value="${esc(s.label||'')}"></label>
        <label>Действие<select data-action>${Object.entries(actions).map(([k,n])=>opt(k,n,action)).join('')}</select></label>
        <div class="ze-grid">${orders.map(([k,v])=>field(k,v,'order')).join('')}</div>
        ${action!=='supplies'?`<div class="row"><select data-new-param aria-label="Добавить параметр">${['pos','at','anvil','forge','quern','oven','firepit','table','what','recipe','n','r','swings','look','all','need','minNutrient'].filter(k=>!(k in (s.order||{}))).map(k=>opt(k,labels[k],null)).join('')}</select><button type="button" data-param="${i}">Добавить параметр</button></div>`:''}
        <details open><summary>Когда шаг сделан</summary><label>Проверка<select data-proof>${Object.entries({supplies:'Нужное собрано',inventory:'Вещи в сумке',position:'Житель дошёл до места',delivery:'Вещи в хранилище'}).map(([k,n])=>opt(k,n,proof.kind)).join('')}</select></label>
        ${['inventory','delivery'].includes(proof.kind)?`<label>Что должно получиться${itemInput(proof.item,'data-proof-item')}</label><label>Сколько должно быть после шага<input data-target type="number" min="1" value="${proof.target||1}"></label>`:''}
        ${['position','delivery'].includes(proof.kind)?`<label>Место проверки${pointSelect(proof.pos,'data-proof-pos')}</label>`:''}</details>
        <details><summary>Что нужно для шага · ${(s.needs||[]).length+(s.tools||[]).length}</summary>
          ${(s.needs||[]).map((n,j)=>`<div class="ze-resource" data-need="${j}">${itemInput(n.item,'data-need-item')}<label>Количество<input data-need-n type="number" min="1" value="${n.n}"></label><label>Расход<select data-need-per>${opt('true','На каждое действие',String(n.per===true))}${opt('false','Один раз',String(n.per===true))}</select></label><button type="button" data-need-delete="${j}" data-owner="${i}">×</button></div>`).join('')}
          <button type="button" data-need-add="${i}">Добавить вещь</button>
          ${(s.tools||[]).map((t,j)=>`<div class="row">${itemInput(t,`data-tool="${j}"`)}<button type="button" data-tool-delete="${j}" data-owner="${i}">×</button></div>`).join('')}<button type="button" data-tool-add="${i}">Добавить инструмент</button>
          ${field('per',s.per||1,'step')}
        </details></div></section>`;
    }).join('');
  }
  function code(value,old=''){const v=value.trim(),c=itemCodes.get(v)||v;return String(old).startsWith('=')&&c===String(old).slice(1)?old:c;}
  function read(){
    for(const c of $('zeSteps').querySelectorAll('[data-step]')){
      const s=steps[+c.dataset.step];s.label=c.querySelector('[data-label]').value;
      for(const el of c.querySelectorAll('[data-path]')){
        const obj=el.dataset.path==='step'?s:(s.order??={});const k=el.dataset.key,v=el.value;
        if(el.dataset.type==='point'){if(v)obj[k]=v.split(',').map(Number);else delete obj[k];}
        else if(el.dataset.type==='coordinate')obj[k][+el.dataset.index]=Number(v);
        else obj[k]=el.dataset.type==='number'?Number(v):el.dataset.type==='boolean'?v==='true':itemKeys.includes(k)?code(v,obj[k]):v;
      }
      const p=s.proof??={};p.kind=c.querySelector('[data-proof]').value;
      if(c.querySelector('[data-proof-item]')){p.item=code(c.querySelector('[data-proof-item]').value,p.item);p.target=Number(c.querySelector('[data-target]').value);}
      if(c.querySelector('[data-proof-pos]')){const v=c.querySelector('[data-proof-pos]').value;p.pos=v?v.split(',').map(Number):null;}
      if(p.kind==='inventory'&&!p.item&&s.order?.do==='craft')p.item=s.order.what;
      if(['position','delivery'].includes(p.kind)&&!p.pos&&['goto','store'].includes(s.order?.do))p.pos=s.order.pos;
      for(const row of c.querySelectorAll('[data-need]')){const n=s.needs[+row.dataset.need];n.item=code(row.querySelector('[data-need-item]').value,n.item);n.n=Number(row.querySelector('[data-need-n]').value);n.per=row.querySelector('[data-need-per]').value==='true';}
      for(const el of c.querySelectorAll('[data-tool]'))s.tools[+el.dataset.tool]=code(el.value,s.tools[+el.dataset.tool]);
    }
  }
  function edit(id){pid=id;const p=id?zone.procedures[id]:null;revision=p?.revision||0;steps=structuredClone(p?.steps||[{label:'Подготовить нужное',proof:{kind:'supplies'},needs:[]}]);$('zeChainName').value=p?.name||'';$('zeChainPrompt').value=p?.prompt||'';$('zeChainWorker').innerHTML=options(p?.assignedBot,'Житель зоны');$('zeChain').hidden=false;fields();$('zeChain').scrollIntoView({block:'nearest'});}
  function farm(){
    const box=$('zeFarm');box.hidden=!zone.farm;if(!zone.farm)return;
    const cfg=zone.farm.config;
    box.innerHTML=`<h3>Хозяйство само по правилам</h3><p>${esc(farmState.current?.label||'Ждёт обхода')} · ${esc(who(zone.assignedBot)||'житель не назначен')}</p>
      <p class="muted">Правила выполняются без ИИ. Чем выше правило, тем раньше эта работа. Еда, сон и начатое дело всегда идут первыми.</p>
      <div class="ze-grid"><label>Запас сена, снопов<input id="zeHay" type="number" min="0" max="10000" value="${cfg.hay_target}"></label><label>Холод поздней осенью, °C<input id="zeCold" type="number" min="-30" max="20" value="${cfg.winter_temperature??2}"></label><label>Минимум питания почвы, %<input id="zeNutrient" type="number" min="0" max="100" value="${cfg.sow_min_nutrient??35}"></label></div>
      <div id="zeFarmRules">${zone.farm.rules.map(r=>`<section class="mapmark" data-farm-rule="${r.id}"><div class="row"><button draggable="true" data-farm-drag="${r.id}" type="button" class="ze-grip" title="Перетащить правило">⠿</button><b>${esc(r.name)}</b><span class="spacer"></span><label class="chk"><input type="checkbox" data-rule-enabled ${r.enabled?'checked':''}> Включено</label></div><p><b>Если:</b> ${esc(r.condition)}</p><p>${esc(r.actions)}</p><label>Пояснение жителю<textarea data-rule-prompt rows="2">${esc(r.prompt||'')}</textarea></label></section>`).join('')}</div>
      <button id="zeSaveFarm">Сохранить правила хозяйства</button><p>${esc(farmState.last?.result||'')}</p>${Object.values(farmState.issues||{}).map(x=>`<p class="mech-short">${esc(x.text)}</p>`).join('')}`;
    $('zeSaveFarm').onclick=async()=>{try{const rules=[...$('zeFarmRules').children].map(c=>({id:c.dataset.farmRule,enabled:c.querySelector('[data-rule-enabled]').checked,prompt:c.querySelector('[data-rule-prompt]').value}));await api({action:'farm-settings',id:zone.id,revision:zone.farm.revision||0,rules,config:{hay_target:+$('zeHay').value,winter_temperature:+$('zeCold').value,sow_min_nutrient:+$('zeNutrient').value}});zone.farm.revision=(zone.farm.revision||0)+1;message('Правила сохранены. Следующий обход пойдёт по ним.');}catch(e){message(e);}};
  }
  // What changes while the window is open (survey, the running work) — redrawn on every state poll, the drafts untouched.
  function live(){
    if(!zone||!$('zoneEditor').open||!$('zeCreate').hidden)return;
    const v=view()||{},o=v.observation||{},c=o.charcoal;
    const scan=v.pending?'осматривается…':o.scanned?`осмотрена ${new Date(o.scanned*1000).toLocaleString('ru-RU')}${o.complete?'':' (не целиком)'}`:'ещё не осмотрена';
    setHtml('zeState',`${esc(KIND_NAMES[zone.kind]||zone.kind)} · ${esc((zoneStatuses[v.status||zone.status]||'').toLowerCase())} · ${esc(scan)}${o.changed?' · с прошлого осмотра внутри что-то изменилось':''}`);
    setHtml('zeNotes',(v.scanError?`<p class="mech-short">Осмотр: ${ruLogHtml(v.scanError)}</p>`:'')
      +(c&&c.piles!=null?`<p>Угольная камера: ${c.piles??0} поленниц, ${c.empty?.length??0} пустых клеток; не хватает ${c.missingFirewood??'?'} дров. ${esc(c.reason||'')}</p>`:c?`<p>${esc(c.reason||'')}</p>`:'')
      +(v.orchardState?`<p><b>Сад</b> · ведёт распорядок: ${ruLogHtml(v.orchardState.summary||'')}</p>`:'')
      +(v.suggested?.length?`<p class="muted">Обычно здесь: ${v.suggested.map(esc).join(', ')}.</p>`:''));
    const blocks=Object.entries(o.blocks||{}).filter(([k])=>k!=='air').sort((a,b)=>b[1]-a[1]),items=Object.entries(o.items||{}).sort((a,b)=>b[1]-a[1]);
    const list=rows=>rows.slice(0,12).map(([k,n])=>`${esc(itemRu(k))} ${n}`).join(' · ')+(rows.length>12?` · ещё ${rows.length-12}`:'');
    setHtml('zePassport',o.scanned?`<p><b>Блоки:</b> ${list(blocks)||'—'}</p><p><b>Вещи внутри:</b> ${list(items)||'нет'}</p>`
      +`<p>${(o.portals||[]).length?`Телепортов: ${o.portals.length} · `:''}Существ: ${(o.entities||[]).length}${o.entitiesTruncated?'+':''}</p>`
      +`<details><summary class="muted">Подробно (для разработки)</summary><pre style="white-space:pre-wrap;max-height:260px;overflow:auto">${esc(JSON.stringify({blocks:o.blocks,items:o.items,portals:o.portals,entities:o.entities,entitiesTruncated:o.entitiesTruncated,charcoal:c},null,2))}</pre></details>`
      :'<p class="muted">Зону ещё не осматривали: «Осмотреть заново» — при запущенном сервере.</p>');
    const run=v.run,name=p=>zone.procedures?.[p]?.name||'работа';
    setHtml('zeRunBox',run?`<div class="mapmark"><b>Сейчас: ${esc(who(run.bot))} — «${esc(name(run.procedure))}»</b>, ${esc(run.paused?'пауза':PHASES[run.phase]||run.phase||'')}, шаг ${(run.step||0)+1}. ${ruLogHtml(run.reason||'')}
      <div class="row"><button type="button" data-ze-control="stop">Остановить</button><button type="button" data-ze-control="resume">Продолжить</button><button type="button" data-ze-control="cancel">Отменить</button></div></div>`
      :v.lastRun?`<p class="muted">В прошлый раз: ${esc(who(v.lastRun.bot))}, «${esc(name(v.lastRun.procedure))}» — ${esc(PHASES[v.lastRun.phase]||v.lastRun.phase||'')}.</p>`:'');
  }
  function overview(){
    const building=(zone.source||{}).building!=null;
    $('zeCreate').hidden=true;$('zeMain').hidden=false;
    $('zeTitle').textContent=zone.name;$('zeName').value=zone.name;
    $('zeStatus').innerHTML=Object.entries(zoneStatuses).map(([k,n])=>opt(k,n,zone.status)).join('');
    const parent=(S?.village?.zones||[]).find(q=>q.id===zone.parent);
    $('zeBounds').innerHTML=zone.boxes.map((b,i)=>`<div>${zone.boxes.length>1?`Объём ${i+1}: `:''}<span title="${esc('абсолютные: '+b.slice(0,3).join(', ')+' → '+b.slice(3).join(', '))}">${esc(posText(b.slice(0,3)))} → ${esc(posText(b.slice(3)))}</span> · ${sizeOf(b)}</div>`).join('')
      +(parent?`<div>Внутри зоны «${esc(parent.name)}»</div>`:'')+(building?'<div class="muted">Рамка постройки: границы следуют за постройкой.</div>':'');
    $('zeKind').innerHTML=kindOptions(zone.kind);
    $('zeParent').innerHTML=opt('','— ни в какой —',zone.parent||'')+zonesOf(zone.place).filter(q=>q.id!==zone.id).map(q=>opt(q.id,q.name,zone.parent||'')).join('');
    $('zeCode').textContent=zone.id;
    $('zeDelete').disabled=building;$('zeDelete').title=building?'Рамка постройки возвращается сама, пока постройка стоит: уберите её отметку с карты или поставьте состояние «Выведена из работы»':'Удалить зону насовсем';
    $('zeShowMap').dataset.zoneMap=zone.id;
    $('zeWorker').innerHTML=options(zone.assignedBot,'Выбрать при запуске');$('zeInstructions').value=zone.instructions||'';
    $('zeRunWorker').innerHTML=options(null,'Кто назначен работе или зоне');$('zeDraftBot').innerHTML=options(null,'Выберите жителя');
    const counts=new Map();for(const x of catalog.items)counts.set(x.name,(counts.get(x.name)||0)+1);
    itemNames=new Map(catalog.items.map(x=>[x.code,counts.get(x.name)>1?`${x.name} [${x.code}]`:x.name]));itemCodes=new Map([...itemNames].map(([c,n])=>[n,c]));
    $('zeItemChoices').innerHTML=catalog.items.map(x=>`<option value="${esc(itemNames.get(x.code))}">${esc(x.code)}</option>`).join('');
    $('zeProcedures').innerHTML=Object.entries(zone.procedures).map(([id,p])=>`<div class="mapmark"><div class="row"><b>${esc(p.name)}</b><span class="spacer"></span><button type="button" data-ze-run="${esc(id)}" title="Запустить работу: житель из «Кто выполнит»">▶ Запустить</button><button type="button" data-ze-edit="${esc(id)}">Изменить</button></div>
      <details><summary class="muted">${p.steps.length} шагов · ${esc(who(p.assignedBot||zone.assignedBot)||'житель не назначен')}</summary><ol>${p.steps.map(s=>`<li>${esc(s.label)}</li>`).join('')}</ol></details></div>`).join('')||'<p class="muted">Работ по шагам пока нет.</p>';
    $('zeChain').hidden=true;farm();message('');
    for(const k of ['zeNotes','zePassport','zeRunBox','zeState'])delete htmlCache[k];
    live();
  }
  async function open(id){try{const r=await api({action:'detail',id});zone=r.zone;catalog=r.editor;farmState=r.farmState;overview();if(!$('zoneEditor').open)$('zoneEditor').showModal();live();}catch(e){toast(e.message);}}
  // A new zone: name, type and bounds as the game shows them (X, Y, Z from the spawn); fine-tuning — on the map afterwards.
  function boxRow(b){return `<div class="zm-coords ze-newbox">${['X от','Y от','Z от','X до','Y до','Z до'].map((s,i)=>`<label>${s}<input type="number" step="1" data-i="${i}" value="${b?.[i]??''}"></label>`).join('')}</div>`;}
  function create(place){
    zone=null;newPlace=place??null;
    $('zeMain').hidden=true;$('zeCreate').hidden=false;$('zeTitle').textContent='Новая зона';message('');
    const P=vilPlaces(S?.village)||[],v=P.find(p=>p.id===newPlace),sp=spawn();
    $('zeCreatePlace').textContent=v?(v.id==null?'база игрока':v.name):'база игрока';
    $('zeNewName').value='';$('zeNewKind').innerHTML=kindOptions('custom');
    $('zeNewParent').innerHTML=opt('','— ни в какой —','')+zonesOf(newPlace).map(q=>opt(q.id,q.name,'')).join('');
    const c=v?.center?[Math.floor(v.center[0]-sp[0]),Math.floor(v.center[v.center.length-1]-sp[1])]:null;
    $('zeNewBoxes').innerHTML=boxRow(c?[c[0]-3,'',c[1]-3,c[0]+3,'',c[1]+3]:null);
    $('zeNewId').value='zone-'+Date.now().toString(36);
    if(!$('zoneEditor').open)$('zoneEditor').showModal();$('zeNewName').focus();
  }
  async function createGo(){
    const sp=spawn(),boxes=[];
    for(const row of $('zeNewBoxes').querySelectorAll('.ze-newbox')){
      const n=[...row.querySelectorAll('input')].map(e=>e.value.trim()===''?NaN:Number(e.value));
      if(n.every(Number.isNaN))continue;
      if(n.some(x=>!Number.isInteger(x)))return message('Границы: шесть целых чисел — X, Y, Z от и до, как на экране игры.');
      const a=[n[0]+Math.round(sp[0]),n[1],n[2]+Math.round(sp[1]),n[3]+Math.round(sp[0]),n[4],n[5]+Math.round(sp[1])];
      boxes.push([0,1,2].map(i=>Math.min(a[i],a[i+3])).concat([0,1,2].map(i=>Math.max(a[i],a[i+3]))));
    }
    const name=$('zeNewName').value.trim(),id=$('zeNewId').value.trim();
    if(!name)return message('Назовите зону.');if(!boxes.length)return message('Укажите границы зоны.');
    try{await api({action:'define',id,name,kind:$('zeNewKind').value,boxes,parent:$('zeNewParent').value||null,place:newPlace});
      renderVillage();if(SEC.has('world'))MARKS.render();redraw();await open(id);message('Зона создана. Границы можно поправить на карте.');}catch(e){message(e);}
  }
  const after=()=>{renderVillage();if(SEC.has('world'))MARKS.render();redraw();};
  document.addEventListener('click',e=>{const b=e.target.closest('[data-zone-manage],[data-ze-edit],[data-zone-new]');if(!b)return;if(b.dataset.zoneManage)open(b.dataset.zoneManage);else if(b.dataset.zeEdit)edit(b.dataset.zeEdit);else create(b.dataset.zoneNew==='base'?null:+b.dataset.zoneNew);});
  $('zoneEditor').addEventListener('click',async e=>{const b=e.target.closest('[data-ze-run],[data-ze-control]');if(!b||!zone)return;try{
    if(b.dataset.zeRun){await api({action:'run',id:zone.id,procedure:b.dataset.zeRun,bot:Number($('zeRunWorker').value)||null});message('Работа запущена.');}
    else{await api({action:b.dataset.zeControl,id:zone.id});message({stop:'Работа остановлена.',resume:'Работа продолжается.',cancel:'Работа отменена.'}[b.dataset.zeControl]);}
    delete htmlCache.zeRunBox;live();after();}catch(err){message(err);}});
  $('zeSteps').addEventListener('change',e=>{try{
    const c=e.target.closest('[data-step]');if(!c)return;const i=+c.dataset.step;
    if(e.target.matches('[data-action]')){
      read();const a=e.target.value,order=a==='supplies'?undefined:a==='goto'?{do:a,pos:null}:{do:a,what:'',n:1};
      const station={take:'pos',store:'pos',smith:'anvil',grind:'quern',bake:'oven',roast:'firepit',knap:'pos',harvest:'pos',mow:'pos'}[a];
      if(station)order[station]=null;if(a==='smith'){order.forge=null;order.recipe='';}
      steps[i]={label:catalog.actions[a]||a,order,proof:{kind:a==='supplies'?'supplies':a==='goto'?'position':a==='store'?'delivery':'inventory',target:1}};fields();
    }else if(e.target.matches('[data-proof],input[list="zeItemChoices"],[data-key="pos"]')){
      read();const s=steps[i];
      if(e.target.dataset.key==='pos'&&['goto','store'].includes(s.order?.do)&&!s.proof.pos)s.proof.pos=s.order.pos;
      if(e.target.dataset.key==='what'&&s.order?.do==='craft'&&!s.proof.item)s.proof.item=s.order.what;
      fields();
    }
  }catch(e){message(e);}});
  $('zeSteps').onclick=e=>{const b=e.target.closest('button');if(!b)return;try{
    read();
    if(b.dataset.fold!=null){const s=steps[+b.dataset.fold];if(folded.has(s))folded.delete(s);else folded.add(s);}
    else if(b.dataset.move!=null){const i=+b.dataset.move,j=i+(+b.dataset.dir);if(j>=0&&j<steps.length)[steps[i],steps[j]]=[steps[j],steps[i]];}
    else if(b.dataset.delete!=null)steps.splice(+b.dataset.delete,1);
    else if(b.dataset.param!=null){const i=+b.dataset.param,k=b.closest('[data-step]').querySelector('[data-new-param]').value;if(k)steps[i].order[k]=pointKeys.includes(k)?null:['look','all','need'].includes(k)?false:['what','recipe'].includes(k)?'':1;}
    else if(b.dataset.needAdd!=null)(steps[+b.dataset.needAdd].needs??=[]).push({item:'',n:1,per:true});
    else if(b.dataset.toolAdd!=null)(steps[+b.dataset.toolAdd].tools??=[]).push('');
    else if(b.dataset.needDelete!=null)steps[+b.dataset.owner].needs.splice(+b.dataset.needDelete,1);
    else if(b.dataset.toolDelete!=null)steps[+b.dataset.owner].tools.splice(+b.dataset.toolDelete,1);
    else return;fields();
  }catch(e){message(e);}};
  $('zoneEditor').addEventListener('dragstart',e=>{const h=e.target.closest('[data-drag],[data-farm-drag]');if(!h)return;read();drag=h.dataset.farmDrag?{farm:h.dataset.farmDrag}:{step:+h.dataset.drag};e.dataTransfer.effectAllowed='move';e.dataTransfer.setData('text/plain','zone-step');});
  $('zoneEditor').addEventListener('dragover',e=>{if(drag&&e.target.closest(drag.farm?'[data-farm-rule]':'[data-step]')){e.preventDefault();e.dataTransfer.dropEffect='move';}});
  $('zoneEditor').addEventListener('drop',e=>{if(!drag)return;const c=e.target.closest(drag.farm?'[data-farm-rule]':'[data-step]');if(!c)return;e.preventDefault();if(drag.farm){const src=$('zeFarmRules').querySelector(`[data-farm-rule="${drag.farm}"]`);if(src!==c){const children=[...c.parentNode.children];c.parentNode.insertBefore(src,children.indexOf(src)<children.indexOf(c)?c.nextSibling:c);}}else{const to=+c.dataset.step;const [s]=steps.splice(drag.step,1);steps.splice(to,0,s);fields();}drag=null;});
  $('zoneEditor').addEventListener('dragend',()=>drag=null);
  $('zeClose').onclick=()=>$('zoneEditor').close();$('zeNew').onclick=()=>edit(null);
  $('zeAdd').onclick=()=>{read();steps.push({label:'Новый шаг',proof:{kind:'supplies'}});fields();};
  $('zeRefresh').onclick=()=>open(zone.id);
  $('zeMapBounds').onclick=()=>SEC.need('world').then(()=>window.ZMAP.open(zone.id));
  $('zeShowMap').addEventListener('click',()=>$('zoneEditor').close());
  $('zeNewBoxAdd').onclick=()=>$('zeNewBoxes').insertAdjacentHTML('beforeend',boxRow(null));
  $('zeCreateGo').onclick=createGo;
  $('zeSaveName').onclick=async()=>{try{const v=await api({action:'rename',id:zone.id,name:$('zeName').value});zone.name=$('zeName').value.trim();$('zeTitle').textContent=zone.name;message('Название сохранено.');after();}catch(e){message(e);}};
  $('zeStatus').onchange=async e=>{try{await api({action:'status',id:zone.id,status:e.target.value});zone.status=e.target.value;message('Состояние: '+zoneStatuses[e.target.value].toLowerCase()+'.');delete htmlCache.zeState;live();after();}catch(err){message(err);}};
  $('zeSaveKind').onclick=async()=>{try{await api({action:'define',id:zone.id,name:zone.name,kind:$('zeKind').value,boxes:zone.boxes,parent:$('zeParent').value||null,place:zone.place});await open(zone.id);message('Тип и вложенность сохранены; зона осматривается заново.');after();}catch(e){message(e);}};
  $('zeDelete').onclick=async()=>{if(!zone||!await ask(`Удалить зону «${zone.name}»?\n\nПропадут её работы по шагам, житель зоны и пояснение. Постройки и вещи в мире останутся. Отменить удаление нельзя.`, { danger: true, yes: "Удалить" }))return;
    try{await api({action:'remove',id:zone.id});const n=zone.name;zone=null;$('zoneEditor').close();toast(`Зона «${n}» удалена.`);after();}catch(e){message(e);}};
  $('zeDraftSave').onclick=async()=>{const bot=Number($('zeDraftBot').value);if(!bot)return message('Выберите жителя, чей черновик записать.');
    try{await api({action:'save',id:zone.id,name:$('zeDraftName').value,bot});await open(zone.id);message('Черновик записан как работа по шагам.');after();}catch(e){message(e);}};
  $('zeSaveSettings').onclick=async()=>{try{await api({action:'settings',id:zone.id,instructions:$('zeInstructions').value,bot:Number($('zeWorker').value)||null,revision:zone.settingsRevision||0});zone.settingsRevision=(zone.settingsRevision||0)+1;zone.assignedBot=Number($('zeWorker').value)||null;message('Житель и пояснение сохранены.');if(SEC.has('world'))MARKS.render();}catch(e){message(e);}};
  $('zeSaveChain').onclick=async()=>{try{read();await api({action:'edit-procedure',id:zone.id,procedure:pid,name:$('zeChainName').value,prompt:$('zeChainPrompt').value,bot:Number($('zeChainWorker').value)||null,steps,revision});await open(zone.id);message('Работа сохранена.');if(SEC.has('world'))MARKS.render();renderVillage();}catch(e){message(e);}};
  return {open,create,live};
})();
