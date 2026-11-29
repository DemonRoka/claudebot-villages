// Раздел «Игроки»: карточка игрока и жителя с вещами, перетаскивание вещей, староста.
// Разнесено из panel.html 28.11 (обзор панели № 15); порядок кусков прежний.
// ---------- карточка игрока: окна как в игре ----------
// Слоты окна персонажа в том же порядке, что в игре (GuiDialogCharacter): броня, левый столбец, правый столбец.
const ARMOR = [[12, "armorhead", 1], [13, "armorbody", 3], [14, "armorlegs", 5]];      // слот, силуэт, строка
const LEFT = [[0, "hat"], [1, "cape"], [2, "shirt"], [11, "pullover"], [3, "trousers"], [4, "boots"]];
const RIGHT = [[6, "necklace"], [7, "medal"], [8, "mask"], [10, "bracers"], [5, "gloves"], [9, "belt"]];
const SKILL = 10, OFFHAND = 11, BAGS = 4;      // хотбар: 0–9 обычные слоты, 10 — слот умения, 11 — левая рука

// Закалка и жар вещи — строки как в подсказке игры (CollectibleBehaviorQuenchable, CollectibleBehaviorBuffable)
// и значок в углу слота. Поля пишут AdminLink 1.4.1 (вещи игроков) и ClaudeBot State.cs (вещи ботов): temp, quench, buffs.
const BUFF_WORD = { hardened: "Закалено", sharpened: "Заточено" };
const BUFF_STAT = { attackpower: "урона", miningspeed: "скорость добычи", maxdurability: "прочность", critchance: "шанс крит. удара" };
function metalTip(sl) {
  const lines = [], pct = v => (v >= 0 ? "+" : "−") + String(Math.round(Math.abs(v) * 1000) / 10).replace(".", ",") + "%";
  let mark = "";
  if (sl.temp != null) lines.push(`Температура: ${sl.temp} °C`);
  const q = sl.quench;
  if (q) {
    const r = q.range;
    if (r) lines.push(`Закаляется (${r[0]}–${r[1]} °C)`);
    if (r && q.q > q.t) lines.push(`Отпускается (${r[2]}–${r[3]} °C)`);
    if (q.clay) lines.push("Покрыто огнеупорной глиной: закалка даст прочность");
    if (q.t > 0) lines.push(`Отпусков: ${q.t}`);
    if (q.q > 0) lines.push(`Закалок: ${q.q}`,`Прирост силы: ${pct(q.pow || 0)}`, `Прирост прочности: ${pct(q.dur || 0)}`);
    if (q.shatter != null) lines.push(`Шанс раскола при закалке: ${pct(q.shatter).slice(1)}`);
    if (q.st === "quench") lines.push("Нагрета до закалки — можно в воду");
    else if (q.st === "temper" && q.q > q.t) lines.push("Нагрета до отпуска — остывать на воздухе");
    else if (q.st === "overheat") lines.push("Перегрета: закалка не засчитается, пока не остынет ниже 200 °C");
    if (q.q > 0) mark = `<span class="mw q">З${q.q}${q.t ? "·О" + q.t : ""}</span>`;
  }
  const hard = [];
  for (const b of sl.buffs || []) {
    const word = BUFF_WORD[b.code] || b.code, stat = BUFF_STAT[b.stat] || b.stat;
    const val = b.flat ? (b.flat > 0 ? "+" : "−") + Math.abs(b.flat) : pct((b.mul || 1) - 1);
    hard.push(`${word}. ${val} ${stat}${b.left ? ` (ещё ${b.left} исп.)` : ""}`);
  }
  if (hard.length) {
    lines.push(...hard);
    if (!mark && (sl.buffs || []).some(b => b.code === "hardened")) mark = `<span class="mw q">З</span>`;
  }
  if (sl.temp >= 100) mark = `<span class="mw hot">${sl.temp}°</span>`;      // жар важнее: видно, что вещь ещё горячая
  return { lines, mark };
}

// Текст подсказки самой игры (sl.info: GetHeldItemInfo, общий класс PanelItems в AdminLink и ClaudeBot) размечен VTML —
// <font color>, <strong>, <i>, <a href> на справочник, <hk> клавиша, <br>. Здесь он становится HTML подсказки: цвета, жирное
// и курсив как в игре, ссылки и прочее — просто текстом. Всё остальное экранируется, так что из текста вещи ничего не исполнится.
function vtml(s) {
  const doc = new DOMParser().parseFromString(`<body>${s}</body>`, "text/html");
  const color = c => /^(#[0-9a-f]{3,8}|[a-z]+)$/i.test(c || "") ? c : "";
  const walk = n => {
    if (n.nodeType === 3) return esc(n.nodeValue);
    if (n.nodeType !== 1) return "";
    const tag = n.tagName.toLowerCase(), inner = [...n.childNodes].map(walk).join("");
    if (tag === "br") return "\n";
    if (tag === "strong" || tag === "b") return `<b>${inner}</b>`;
    if (tag === "i" || tag === "em") return `<i>${inner}</i>`;
    if (tag === "hk") return `<span class="hk">${inner}</span>`;
    if (tag === "a") return `<span class="ln">${inner}</span>`;
    if (tag === "font") {
      const c = color(n.getAttribute("color")), bold = n.getAttribute("weight") === "bold";
      const out = c ? `<span style="color:${c}">${inner}</span>` : inner;
      return bold ? `<b>${out}</b>` : out;
    }
    return inner;
  };
  return [...doc.body.childNodes].map(walk).join("");
}

// Подсказка вещи (data-tip слота, готовый HTML из slotHtml) — над слотом, а не влезает — под ним, в пределах окна.
(() => {
  let tip = null, cur = null;
  const hide = () => { cur = null; if (tip) tip.classList.add("hide"); };
  document.addEventListener("mouseover", e => {
    const s = e.target.closest ? e.target.closest(".slot.full[data-tip]") : null;
    if (s === cur) return;
    if (!s || document.body.classList.contains("dragging")) return hide();
    if (!tip) { tip = document.createElement("div"); tip.id = "slotTip"; document.body.appendChild(tip); }
    cur = s;
    tip.innerHTML = s.dataset.tip;
    tip.classList.remove("hide");
    const r = s.getBoundingClientRect(), w = tip.offsetWidth, h = tip.offsetHeight;
    let top = r.top - h - 7;
    if (top < 4) top = Math.max(4, Math.min(r.bottom + 7, innerHeight - h - 4));
    tip.style.left = Math.max(4, Math.min(innerWidth - w - 4, r.left + r.width / 2 - w / 2)) + "px";
    tip.style.top = top + "px";
  });
  document.addEventListener("scroll", hide, true);
  document.addEventListener("dragstart", hide, true);
  document.addEventListener("mouseleave", hide);
})();

// Чьи вещи в слоте (data-who): игрок — по имени, бот — «npc:номер»; liveOf находит по нему запись.
// Перекладывать можно и у игрока (мод AdminLink), и у бота в мире (мод ClaudeBot) — общим обработчиком ниже.
const whoOf = p => p.npc ? p.sel : p.name;
const canMove = p => p.npc ? p.alive !== false : !!S.mod.ok;

function slotHtml(p, inv, i, opt = {}) {
  const data = p.inv[inv], sl = data ? data.slots.find(x => x.i === i) : null;
  const cls = "slot" + (sl ? " full" : "") + (inv === "hotbar" && i === p.active ? " active" : "");
  const attrs = `data-who="${esc(whoOf(p))}" data-inv="${inv}" data-i="${i}"` + (opt.row ? ` style="grid-row:${opt.row}"` : "");
  const num = opt.num !== undefined ? `<span class="num">${opt.num}</span>` : opt.plus ? `<span class="num plus">${opt.plus}</span>` : "";
  if (!sl) return `<div class="${cls}" ${attrs}>${opt.ph ? `<img class="ph" src="/sloticons/${opt.ph}.svg" alt="" draggable="false">` : ""}${num}</div>`;
  const d = sl.durMax ? sl.dur / sl.durMax : null;
  const mw = metalTip(sl);
  // Подсказка как в игре: название, под ним текст самой игры (21.10: «ровно вся та же инфа, что и в игре» —
  // сколько до гниения, черты черенка…). Без него (мод старее AdminLink 1.6) — прочность и закалка своими строками.
  const body = sl.info != null ? vtml(sl.info)
    : esc([sl.durMax ? `прочность ${sl.dur} / ${sl.durMax}` : "", ...mw.lines].filter(Boolean).join("\n"));
  const tip = `<b class="tn">${esc(sl.name)}${sl.n > 1 ? " ×" + sl.n : ""}</b>` + (body ? "\n" + body : "")
    + (opt.tip ? "\n" + esc(opt.tip) : "") + `\n<span class="tc">${esc(sl.code)}</span>`;
  return `<div class="${cls}" ${attrs} data-tip="${esc(tip)}" draggable="${canMove(p)}">
    <img class="it" src="/api/icon?code=${encodeURIComponent(sl.code)}&v=${S.iconVer}" alt="" draggable="false" onerror="this.outerHTML='<span class=nm>'+this.dataset.n+'</span>'" data-n="${esc(esc(sl.name))}">${num}${mw.mark}
    ${d === null || d >= 1 ? "" : `<span class="dur"><i style="width:${100 * d}%;background:${d > .6 ? "#35c64b" : d > .3 ? "#d8c62b" : "#e2622b"}"></i></span>`}
    ${sl.n > 1 ? `<span class="ct">${sl.n}</span>` : ""}</div>`;
}

function renderPlayerCard() {
  if (drag) return;       // пока админ тащит предмет, разметку под курсором не трогаем
  const name = M.sel;
  if (!name) { setHtml("pcard", `<div class="empty">Выберите игрока в списке слева</div>`); return; }
  if (name.startsWith("npc:")) return renderNpcCard();
  const p = liveOf(name), k = S.known.find(x => x.name === name), on = S.online.find(x => x.name === name);
  const dis = S.canCmd ? "" : "disabled";
  const day = ts => new Date(ts * 1000).toLocaleDateString("ru", { day: "numeric", month: "short" });
  const ip = (on && on.ip) || (k && k.ip);
  const role = k && k.role ? `<span class="tag prole ${k.role === "admin" ? "admin" : ""}">${ROLES[k.role] || esc(k.role)}</span>` : "";
  const seen = [on ? `в игре ${dur(S.now - on.since)}` : k && k.last ? `был ${when(k.last)}` : "не в игре"];
  if (k && k.sessions) seen.push(`сеансов ${k.sessions}`, `всего ${dur(k.total)}`);
  const facts = [k && k.first ? `первый заход ${day(k.first)}` : "", ip ? `IP ${esc(ip)}` : ""].filter(Boolean);
  let h = `<div class="phead">${avatar(name, true)}
    <div><div class="who">${esc(name)}${role}</div>
      <div class="muted">${seen.join(" · ")}</div>
      ${facts.length ? `<div class="meta">${facts.join(" · ")}</div>` : ""}</div>
    <div class="spacer"></div>
    <div class="acts">${p ? `<button data-onmap="${esc(name)}" title="Открыть карту и следить за игроком">🗺 Показать на карте</button>` : ""}
    ${on ? `<button data-kick="${esc(name)}" ${dis} title="Выкинуть с сервера — сможет зайти снова">Кик</button><button class="warn" data-ban="${esc(name)}" ${dis} title="Запретить заходить на сервер">Бан</button>` : ""}</div>
  </div>`;
  h += elderSection(name);
  if (!p) {
    h += `<div class="empty">${!on ? "Вещи видны, только пока игрок в игре." :
      "Вещей не видно: мод claudebot не установлен или ещё не ответил."}</div>`;
    setHtml("pcard", h);
    return;
  }
  h += `<div class="vitals">
    <span>❤ <b>${(p.hp ?? 0).toFixed(1)}</b> / ${(p.hpMax ?? 0).toFixed(1)}${bar(p.hp, p.hpMax, "var(--red)")}</span>
    <span>🍖 <b>${Math.round(p.food ?? 0)}</b> / ${Math.round(p.foodMax ?? 0)}${bar(p.food, p.foodMax, "var(--accent)")}</span>
    <span class="muted">${coords(p)}</span>
    <span class="muted">режим: ${MODES[p.mode] || esc(p.mode)}</span>
    <span class="muted">пинг ${p.ping} мс</span>
    ${p.alive ? "" : `<span style="color:var(--red)">мёртв</span>`}
  </div>`;
  const range = (a, b) => Array.from({ length: Math.max(0, b - a) }, (_, i) => a + i);
  const filled = inv => (p.inv[inv] ? p.inv[inv].slots.map(x => x.i) : []);
  const slots = (inv, idx, cols, optOf = () => ({})) =>
    `<div class="inv" style="--cols:${cols}">${idx.map(i => slotHtml(p, inv, i, optOf(i))).join("")}</div>`;
  const hot = p.inv.hotbar || { size: 0, slots: [] }, bag = p.inv.backpack || { size: 0, slots: [] };

  // окно персонажа: броня, одежда, фигурка, украшения — как в игре по клавише C
  const figure = p.look ? `<img src="/api/figure?uid=${encodeURIComponent(p.uid)}&k=${p.look}" alt="" draggable="false" onerror="this.remove()">` : "";
  const charWin = p.inv.character ? `<div class="gw"><h3>${esc(name)}${p.clsName ? ", " + esc(p.clsName) : ""}</h3>
    <div class="charwin">
      <div class="ccol">${ARMOR.map(([i, ph, row]) => slotHtml(p, "character", i, { ph, row })).join("")}</div>
      <div class="ccol">${LEFT.map(([i, ph]) => slotHtml(p, "character", i, { ph })).join("")}</div>
      <div class="figure">${figure}</div>
      <div class="ccol">${RIGHT.map(([i, ph]) => slotHtml(p, "character", i, { ph })).join("")}</div>
    </div></div>` : "";

  // окно инвентаря как в игре: сверху сумки, под ними их содержимое, внизу ряд как на экране игры — левая рука и хотбар
  const contents = range(BAGS, bag.size), used = bag.slots.filter(x => x.i >= BAGS).length;
  const extra = [["В курсоре у игрока", "mouse", filled("mouse")], ["Сетка крафта", "craftinggrid", filled("craftinggrid")],
                 ["Слот умения", "hotbar", filled("hotbar").filter(i => i === SKILL)]].filter(g => g[2].length);
  const invWin = `<div class="gw grow"><h3>Инвентарь <span>в сумках занято ${used} из ${contents.length}</span></h3>
    <div class="hud bags">
      <div><div class="invname">Сумки</div>${slots("backpack", range(0, Math.min(BAGS, bag.size)), BAGS, () => ({ ph: "basket" }))}</div>
      ${extra.map(([title, inv, idx]) => `<div><div class="invname">${title}</div>${slots(inv, idx, Math.min(3, idx.length))}</div>`).join("")}
    </div>
    ${contents.length ? slots("backpack", contents, 10) : `<div class="empty">Сумок нет — складывать некуда</div>`}
    <div class="hud">
      <div><div class="invname">Левая рука</div>${slots("hotbar", hot.size > OFFHAND ? [OFFHAND] : [], 1, () => ({ ph: "offhand" }))}</div>
      <div><div class="invname">Хотбар</div>${slots("hotbar", range(0, Math.min(10, hot.size)), 10, i => ({ num: (i + 1) % 10 }))}</div>
    </div>
    <div class="hint" title="${S.mod.ok ? "Сервер переложит предмет или поменяет местами, если слот принимает такой предмет." : ""}">${S.mod.ok
      ? "Перетаскивайте предметы мышью — сервер их переложит." : "Перетаскивание заработает, когда на сервере будет мод claudebot."}</div>
  </div>`;
  setHtml("pcard", h + `<div class="gwrow">${charWin}${invWin}</div>`);
}

// ---------- староста деревни в карточке игрока ----------
// 10.11: «в уголке админа нужна возможность настроить игрока старостой деревни; игрок должен сам заложить место
// для деревни особой командой в чате — где стоит, там точка деревни, и НПС, что к нему привязаны, возрождаются там».
// Староста существующей деревни переносит её точку сам (/деревня здесь); новую деревню админ разрешает заложить —
// с названием (или игрок назовёт сам) и жителями, которые туда пойдут. Черновик полей — в ELD: карточка
// перерисовывается каждые пару секунд (здоровье, пинг), а набранное не должно пропадать.
const ELD = { who: "", vil: "new", name: "", bots: [] };
function elderSection(name) {
  const V = S.village;
  if (!V) return "";
  if (ELD.who !== name) Object.assign(ELD, { who: name, vil: "new", name: "", bots: [] });
  const key = ("p:" + name).toLowerCase(), find = o => Object.keys(o || {}).find(k => k.toLowerCase() === key);
  const mk = find(V.members), m = mk ? V.members[mk] : null, gk = find(V.grants), g = gk ? V.grants[gk] : null;
  const vils = vilPlaces(V).filter(p => p.kind === "village" && p.id != null);
  const vil = m && m.village != null ? vils.find(p => p.id === m.village) : null;
  const elder = vil && (m.elder || (vil.founded && String(vil.founded.who || "").toLowerCase() === key));
  const bname = id => (botOf(+id) || {}).name || `житель ${id}`;
  const cmd = `<code>/деревня здесь</code>`;
  let h = `<div class="gw eldsec"><h3>👑 Староста деревни</h3>`;
  if (elder) {
    const res = Object.entries(V.members || {}).filter(([k, x]) => !k.startsWith("p:") && x && x.village === vil.id).map(([k]) => +k);
    const free = (S.bots || []).filter(b => !res.includes(b.id) && !b.removing && !b.dead);
    h += `<div>${esc(name)} — староста деревни <b>«${esc(vil.name)}»</b>${vil.center ? ` <span class="muted">(середина ${vil.center[0]} ${vil.center[1]})</span>` : ""}
        <button class="small warn" data-eldoff="${vil.id}" title="Снять со старосты: игрок останется жителем деревни">снять</button></div>
      <div class="pplhint">В игре: ${cmd} — точка деревни переносится туда, где он стоит (можно сразу с новым названием: <code>/деревня здесь Сосновка</code>); жители возрождаются у этой точки. <code>/деревня</code> — где точка и кто живёт.</div>
      <div class="eldres"><b>Жители:</b> ${res.length ? res.map(id => `<span class="tag">${esc(bname(id))} <button class="small plain" data-eldbotout="${id}" title="Переселить на базу игрока — больше не житель этой деревни">✕</button></span>`).join(" ") : `<span class="muted">пока никого</span>`}</div>
      ${free.length ? `<div class="vbtns"><select id="eldAddBot">${free.map(b => `<option value="${b.id}">${esc(b.name)}</option>`).join("")}</select>
        <button class="small" data-eldbotin="${vil.id}" title="Житель переселится в эту деревню и будет возрождаться у её точки">＋ Приписать к деревне</button></div>` : ""}`;
  } else if (g) {
    h += `<div>${esc(name)} может заложить деревню${g.name ? ` <b>«${esc(g.name)}»</b>` : ""} — сам, в игре.
        <button class="small warn" data-eldungrant="1" title="Отменить: игрок не сможет заложить деревню">отменить</button></div>
      <div class="pplhint">Игрок встаёт, где быть деревне, и пишет в чате ${cmd}${g.name ? "" : " <i>Название</i>"} (название можно указать сразу: <code>/деревня здесь Сосновка</code>). Там будет точка деревни, он — её староста, жители возрождаются у точки.</div>
      <div class="eldres"><b>Пойдут жить:</b> ${(g.bots || []).length ? g.bots.map(id => esc(bname(id))).join(", ") : `<span class="muted">никто — приписать можно и потом</span>`}</div>`;
  } else {
    const bots = (S.bots || []).filter(b => !b.removing && !b.dead);
    h += `<div class="muted">${vil ? `Живёт в деревне «${esc(vil.name)}», но не староста.` : "Не староста ни одной деревни."}</div>
      <div class="vbtns"><select id="eldVil">
          <option value="new" ${ELD.vil === "new" ? "selected" : ""}>🆕 Новая деревня — заложит сам командой</option>
          ${vils.map(p => `<option value="${p.id}" ${String(ELD.vil) === String(p.id) ? "selected" : ""}>старостой деревни «${esc(p.name)}»</option>`).join("")}
        </select>
        ${ELD.vil === "new" ? `<input id="eldName" placeholder="название (или назовёт сам)" value="${esc(ELD.name)}" style="width:190px">` : ""}
        <button class="small" data-eldon="1">👑 Назначить старостой</button></div>
      ${ELD.vil === "new" && bots.length ? `<div class="eldres"><b>Жители новой деревни:</b> ${bots.map(b => `<label class="eldbot"><input type="checkbox" data-eldbot="${b.id}" ${ELD.bots.includes(b.id) ? "checked" : ""}> ${esc(b.name)}</label>`).join(" ")}</div>` : ""}
      <div class="pplhint">${ELD.vil === "new" ? `Игрок сам заложит деревню в игре: встанет на место и напишет ${cmd} <i>Название</i>. Там будет её точка; отмеченные жители переселятся туда и будут возрождаться у точки.`
        : "Игрок станет жителем и старостой этой деревни. Её точку он сможет перенести сам: " + cmd + "."} Жители берут поручения старосты целью и доводят их.</div>`;
  }
  return h + `</div>`;
}
document.addEventListener("input", e => {
  if (e.target.id === "eldName") ELD.name = e.target.value;
});
document.addEventListener("change", e => {
  const t = e.target;
  if (t.id === "eldVil") { ELD.vil = t.value; htmlCache.pcard = null; renderPlayerCard(); }
  if (t.dataset && t.dataset.eldbot !== undefined) {
    const id = +t.dataset.eldbot;
    ELD.bots = t.checked ? [...new Set([...ELD.bots, id])] : ELD.bots.filter(x => x !== id);
  }
});
document.addEventListener("click", async e => {
  const b = e.target.closest("[data-eldon],[data-eldoff],[data-eldungrant],[data-eldbotin],[data-eldbotout]");
  if (!b) return;
  const d = b.dataset, player = ELD.who;
  if (d.eldon !== undefined) {
    if (ELD.vil === "new") {
      const nm = ELD.name.trim();
      if (!await ask(`Дать игроку ${player} заложить деревню${nm ? " «" + nm + "»" : ""}?\n\nОн встанет на место в игре и напишет /деревня здесь${nm ? "" : " <название>"} — там будет точка деревни, он её староста.`)) return;
      act("village", { op: "grant", player, name: nm, bots: ELD.bots });
    } else {
      const p = vilPlaces(S.village).find(x => String(x.id) === String(ELD.vil));
      if (!await ask(`Сделать игрока ${player} старостой деревни «${p ? p.name : ELD.vil}»?\n\nОн станет жителем этой деревни, жители будут брать его поручения целью.`)) return;
      act("village", { op: "elder", place: +ELD.vil, player });
    }
  } else if (d.eldoff !== undefined) {
    if (await ask(`Снять ${player} со старосты? Игрок останется жителем деревни.`)) act("village", { op: "unelder", place: +d.eldoff, player });
  } else if (d.eldungrant !== undefined) {
    if (await ask(`Отменить: ${player} не сможет заложить деревню?`)) act("village", { op: "ungrant", player });
  } else if (d.eldbotin !== undefined) {
    const sel = $("eldAddBot"), bot = sel ? +sel.value : 0, nm = (botOf(bot) || {}).name || bot;
    if (bot && await ask(`Приписать ${nm} к деревне? Житель переселится в неё и будет возрождаться у её точки.`))
      act("village", { op: "join", bot, place: +d.eldbotin });
  } else if (d.eldbotout !== undefined) {
    const bot = +d.eldbotout, nm = (botOf(bot) || {}).name || bot;
    if (await ask(`Переселить ${nm} из деревни на базу игрока?`)) act("village", { op: "join", bot, place: "base" });
  }
});

// Выбран бот (щелчком на карте): здесь только люди, у бота своя карточка в НПС → Боты.
function renderNpcCard() {
  const b = botOf(selBot());
  if (!b) { setHtml("pcard", `<div class="empty">Такого жителя больше нет. Выберите игрока в списке слева.</div>`); return; }
  setHtml("pcard", `<div class="ptr">${avatar(b.name || "?", false, true, b.color)}
    <span>Это житель «${esc(b.name)}» — его карточка в Жители.</span>
    <button data-pplopen="${b.id}">Открыть карточку жителя</button></div>`);
}

// ---------- перетаскивание предметов между слотами ----------
// Один обработчик на все окна вещей (21.10: «перекладывать предметы в инвентаре НПС точно так же, как у
// игроков… общий обработчик»): карточка игрока и «Снаряжение» бота. Слот знает, чей он (data-who); бросить можно в слот
// того же владельца. Сервер панели (move) отдаёт перенос моду AdminLink для игрока или ClaudeBot для бота.
const slotAt = (e, full) => e.target.closest ? e.target.closest(full ? ".slot.full[data-who]" : ".slot[data-who]") : null;
function slotRef(el) {
  const p = liveOf(el.dataset.who), inv = el.dataset.inv, i = +el.dataset.i;
  const sl = p && p.inv && p.inv[inv] ? p.inv[inv].slots.find(x => x.i === i) : null;
  return { inv, i, code: sl ? sl.code : null, name: sl ? sl.name : "", n: sl ? sl.n : 0 };
}
function endDrag() {
  if (drag) drag.el.classList.remove("src");
  if (over) over.classList.remove("over");
  drag = over = null;
  document.body.classList.remove("dragging");
  if (S) render();
}
document.addEventListener("dragstart", e => {
  const el = slotAt(e, true);
  if (!el) return;
  const p = liveOf(el.dataset.who);
  if (!p || !canMove(p)) { e.preventDefault(); return; }
  drag = { el, who: el.dataset.who, ref: slotRef(el), uid: p.uid, bot: p.npc ? p.botId : null, name: p.name };
  e.dataTransfer.effectAllowed = "move";
  e.dataTransfer.setData("text/plain", drag.ref.code);
  const img = el.querySelector("img.it");
  try { if (img) e.dataTransfer.setDragImage(img, 23, 23); } catch (err) {}     // тащим сам предмет, а не рамку слота
  document.body.classList.add("dragging");
  setTimeout(() => el.classList.add("src"));    // после того как браузер снял картинку для перетаскивания
});
document.addEventListener("dragover", e => {
  const el = slotAt(e);
  if (!drag || !el || el === drag.el || el.dataset.who !== drag.who) return;
  e.preventDefault();                           // разрешает бросить предмет в этот слот
  e.dataTransfer.dropEffect = "move";
  if (over !== el) { if (over) over.classList.remove("over"); over = el; el.classList.add("over"); }
});
document.addEventListener("dragleave", e => {
  if (over && !over.contains(e.relatedTarget)) { over.classList.remove("over"); over = null; }
});
document.addEventListener("drop", e => {
  const el = slotAt(e);
  if (!drag || !el || el === drag.el || el.dataset.who !== drag.who) return;
  e.preventDefault();
  const d = drag, to = slotRef(el);
  endDrag();
  act("move", { uid: d.uid, bot: d.bot, name: d.name, what: d.ref.name + (d.ref.n > 1 ? " ×" + d.ref.n : ""),
                from: { inv: d.ref.inv, i: d.ref.i, code: d.ref.code }, to: { inv: to.inv, i: to.i, code: to.code } });
});
document.addEventListener("dragend", e => { if (drag) endDrag(); });

// часть общей отрисовки (render() ядра) и запуск раздела
SEC.ready("players", {
  render({ s, st, owned, canCmd, nobody, dis }) {
    // Игроки
    const onNames = new Set(s.online.map(p => p.name));
    const offline = s.known.filter(p => !onNames.has(p.name));
    setHtml("plList", s.online.length || offline.length
      ? `<div class="listhead">В игре<span class="n">${s.online.length}</span></div>` + (s.online.length ? s.online.map(p =>
        playerRow(p.name, `<div class="meta">в игре ${dur(s.now - p.since)}</div>`)).join("") : nobody)
      + (offline.length ? `<div class="listhead">Не в игре<span class="n">${offline.length}</span></div>` + offline.map(p =>
        playerRow(p.name, `<div class="meta">был ${when(p.last)}</div>`, "", "off")).join("") : "")
      : `<div class="empty">Никто ещё не заходил</div>`);
    renderPlayerCard();
    $("knownCount").textContent = s.known.length;
    setHtml("known", s.known.map(p => `<tr class="${p.online ? "online" : ""}" data-sel="${esc(p.name)}" title="Карточка игрока ${esc(p.name)}"><td class="${p.online ? "on" : ""}">${esc(p.name)}</td>
      <td class="muted">${ROLES[p.role] || esc(p.role || "")}</td><td>${p.first ? when(p.first) : "—"}</td>
      <td>${p.online ? "сейчас в игре" : when(p.last)}</td><td>${p.sessions || "—"}</td><td>${p.sessions ? dur(p.total) : "—"}</td>
      <td class="muted">${esc(p.ip)}</td></tr>`).join("") || `<tr><td colspan="7" class="empty">Никто ещё не заходил</td></tr>`);
    $("knownNote").textContent = s.trackedSince ? `Сеансы считаются с ${when(s.trackedSince)}.` : "";
    $("knownNote").title = s.trackedSince ? "Сеансы и время в игре посчитаны по журналам сервера: игра хранит только пять последних журналов, "
      + "более ранние не сохранились. Дальше панель ведёт историю сама." : "";
  },
});
