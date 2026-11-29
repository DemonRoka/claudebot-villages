/* Geometry drafts stay local until Save. Mouse capture isolates editing from map actions. */
window.ZMAP = (() => {
  let draft=null, index=0, gesture=null, saving=false;
  const box=() => draft.boxes[index];
  const panel=document.createElement('section'); panel.id='zoneMapEdit';panel.hidden=true;
  panel.innerHTML=`<div class="row"><b id="zmTitle"></b><span class="spacer"></span><button id="zmCancel">Отмена ×</button></div>
    <p>Тяни зону за середину, меняй размер за белые ручки. Снаружи — перемещение карты.</p>
    <div class="row"><label>Объём <select id="zmVolume"></select></label><span id="zmSize"></span></div>
    <details><summary>Точные границы и высота</summary><div class="zm-coords">${['X от','Y от','Z от','X до','Y до','Z до'].map((s,i)=>`<label>${s}<input id="zmC${i}" type="number" step="1" aria-label="${s}"></label>`).join('')}</div></details>
    <p class="muted">Сенокос и огород хозяйства используют новые границы. Постройки и места работ по шагам остаются прежними.</p>
    <div class="row"><button id="zmSave" class="go">Сохранить границы</button><button id="zmReset">Сбросить</button></div><p id="zmStatus" role="status"></p>`;
  document.querySelector('#map').parentElement.append(panel);
  const style=document.createElement('style');style.textContent=`#zoneMapEdit{position:absolute;bottom:34px;left:10px;width:min(425px,calc(100% - 150px));max-height:48%;overflow:auto;background:#211d15f5;border:1px solid #d9a441;border-radius:8px;padding:12px;z-index:5;box-shadow:0 6px 22px #0008}#zoneMapEdit[hidden]{display:none}#zoneMapEdit p{margin:6px 0;font-size:12px}#zoneMapEdit label{display:flex;gap:6px;align-items:center}.zm-coords{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:5px}.zm-coords label{flex-direction:column}.zm-coords input{width:100%;min-width:0}#zmStatus{color:#edc67a}#zmSize{font-size:12px}#zoneMapEdit button{font-size:12px}`;document.head.append(style);
  function readout(){if(!draft)return;const b=box();$('zmSize').textContent=`${b[3]-b[0]+1} × ${b[5]-b[2]+1} блоков · высота ${b[4]-b[1]+1}`;for(let i=0;i<6;i++)if(document.activeElement!==$('zmC'+i))$('zmC'+i).value=b[i];redraw();}
  function focus(){const b=box(),r=cv.getBoundingClientRect();M.x=(b[0]+b[3]+1)/2;M.z=(b[2]+b[5]+1)/2;M.scale=Math.min(8,Math.max(.25,Math.min((r.width-180)/(b[3]-b[0]+12),r.height*.36/(b[5]-b[2]+12))));M.z+=r.height*.18/M.scale;readout();}
  function finish(){if(saving)return;draft=null;gesture=null;panel.hidden=true;cv.style.cursor='';M.drag=null;redraw();}
  function open(id){
    if(saving)return;
    if(draft&&JSON.stringify(draft.boxes)!==JSON.stringify(draft.original)){toast('Сначала сохрани или отмени изменение текущей зоны.');return;}
    const z=(S?.village?.zones||[]).find(z=>z.id===id);if(!z)return toast('Зона ещё не загружена.');
    $('zoneEditor').close();showTab('map');setZone(null);setPlace(false);M.drag=null;$('follow').checked=false;
    draft={id:z.id,revision:z.revision,boxes:structuredClone(z.boxes),original:structuredClone(z.boxes)};index=0;
    $('zmTitle').textContent=z.name;$('zmVolume').innerHTML=z.boxes.map((_,i)=>`<option value="${i}">Объём ${i+1}</option>`).join('');
    $('zmStatus').textContent='Изменения ещё не сохранены. Высота Y при перетаскивании сохраняется.';panel.hidden=false;requestAnimationFrame(focus);
  }
  function rect(){const b=box(),a=toScreen(b[0],b[2]),c=toScreen(b[3]+1,b[5]+1);return [a[0],a[1],c[0],c[1]];}
  function handles(){const [l,t,r,b]=rect();return [[l,t,'nw'],[(l+r)/2,t,'n'],[r,t,'ne'],[r,(t+b)/2,'e'],[r,b,'se'],[(l+r)/2,b,'s'],[l,b,'sw'],[l,(t+b)/2,'w']];}
  function hit(x,y){const h=handles().find(h=>Math.abs(h[0]-x)<=8&&Math.abs(h[1]-y)<=8);if(h)return h[2];const [l,t,r,b]=rect();return x>=l&&x<=r&&y>=t&&y<=b?'move':'pan';}
  function draw(g){if(!draft)return;g.save();draft.boxes.forEach((b,i)=>{const a=toScreen(b[0],b[2]),c=toScreen(b[3]+1,b[5]+1);g.fillStyle=i===index?'#d9a44135':'#d9a44115';g.strokeStyle=i===index?'#ffd379':'#d9a441';g.lineWidth=i===index?2.5:1;g.fillRect(...a,c[0]-a[0],c[1]-a[1]);g.strokeRect(...a,c[0]-a[0],c[1]-a[1]);});for(const [x,y] of handles()){g.fillStyle='#fff';g.strokeStyle='#332716';g.lineWidth=1;g.fillRect(x-5,y-5,10,10);g.strokeRect(x-5,y-5,10,10);}g.restore();}
  function stop(e){e.preventDefault();e.stopImmediatePropagation();}
  cv.addEventListener('mousedown',e=>{if(!draft)return;stop(e);if(saving||e.button!==0)return;const r=cv.getBoundingClientRect(),x=e.clientX-r.left,y=e.clientY-r.top;gesture={mode:hit(x,y),x:e.clientX,y:e.clientY,b:box().slice(),mx:M.x,mz:M.z,scale:M.scale};M.drag=null;},true);
  window.addEventListener('mousemove',e=>{if(!draft||(!gesture&&e.target!==cv))return;stop(e);const r=cv.getBoundingClientRect();if(!gesture){const h=hit(e.clientX-r.left,e.clientY-r.top);cv.style.cursor=h==='move'?'move':h==='pan'?'grab':({n:'ns',s:'ns',e:'ew',w:'ew',nw:'nwse',se:'nwse',ne:'nesw',sw:'nesw'}[h]+'-resize');return;}
    const d=gesture,dx=(e.clientX-d.x)/d.scale,dz=(e.clientY-d.y)/d.scale;if(d.mode==='pan'){M.x=d.mx-dx;M.z=d.mz-dz;redraw();return;}
    const b=d.b.slice(),ix=Math.round(dx),iz=Math.round(dz);if(d.mode==='move'){b[0]+=ix;b[3]+=ix;b[2]+=iz;b[5]+=iz;}else{if(d.mode.includes('w'))b[0]=Math.min(b[3],b[0]+ix);if(d.mode.includes('e'))b[3]=Math.max(b[0],b[3]+ix);if(d.mode.includes('n'))b[2]=Math.min(b[5],b[2]+iz);if(d.mode.includes('s'))b[5]=Math.max(b[2],b[5]+iz);}draft.boxes[index]=b;readout();
  },true);
  window.addEventListener('mouseup',e=>{if(!draft||!gesture)return;stop(e);gesture=null;},true);
  cv.addEventListener('wheel',e=>{if(gesture)stop(e);},true);
  window.addEventListener('blur',()=>{gesture=null;});
  window.addEventListener('keydown',e=>{if(draft&&e.key==='Escape'){stop(e);finish();}},true);
  window.addEventListener('beforeunload',e=>{if(draft&&JSON.stringify(draft.boxes)!==JSON.stringify(draft.original)){e.preventDefault();e.returnValue='';}});
  $('zmCancel').onclick=finish;$('zmVolume').onchange=e=>{index=+e.target.value;focus();};
  $('zmReset').onclick=()=>{draft.boxes=structuredClone(draft.original);focus();$('zmStatus').textContent='Исходные границы восстановлены в черновике.';};
  for(let i=0;i<6;i++)$('zmC'+i).onchange=e=>{const n=Number(e.target.value);if(!e.target.value||!Number.isSafeInteger(n))return;box()[i]=n;readout();};
  $('zmSave').onclick=async()=>{if(!draft||saving)return;const invalid=draft.boxes.some(b=>b.some(n=>!Number.isSafeInteger(n)||n<0)||b[1]<1||[0,1,2].some(i=>b[i]>b[i+3]||b[i+3]-b[i]>127));if(invalid){$('zmStatus').textContent='Проверь границы: от ≤ до, ширина до 128 блоков, Y от 1.';return;}
    saving=true;panel.querySelectorAll('button,input,select').forEach(e=>e.disabled=true);$('zmStatus').textContent='Сохраняю…';
    try{const r=await fetch('/api/zones',{method:'POST',headers:{'Content-Type':'application/json','X-Panel':'1'},body:JSON.stringify({action:'reshape',id:draft.id,revision:draft.revision,boxes:draft.boxes})});const v=await r.json();if(!v.ok)throw Error(v.error||'Не удалось сохранить');if(S?.village)S.village.zones=v.zones;saving=false;finish();MARKS.render();toast('Границы сохранены. Перед работой бот заново осмотрит зону.');}
    catch(e){$('zmStatus').textContent=e.message;}finally{saving=false;panel.querySelectorAll('button,input,select').forEach(e=>e.disabled=false);}
  };
  document.addEventListener('click',e=>{const b=e.target.closest('[data-zone-reshape]');if(b)open(b.dataset.zoneReshape);});
  return {open,draw,busy:()=>!!draft};
})();
