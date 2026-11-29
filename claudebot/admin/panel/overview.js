// Раздел «Обзор»: пульт, «Мир сейчас» (календарь и точки), кто в мире. Грузится сразу после ядра (сезон и дата в шапке).
// Разнесено из panel.html 28.11 (обзор панели № 15); порядок кусков прежний.
function ovFrom() {             // от чьего имени строка «сказать всем»: как в «Чате» — запомненное имя, иначе админ
  try { const v = localStorage.getItem("chatFrom"); if (v) return v; } catch (e) {}
  const bots = new Set((S.bots || []).map(b => (b.name || "").toLowerCase()));
  const known = (S.known || []).filter(p => !bots.has((p.name || "").toLowerCase()));
  const a = known.find(p => p.role === "admin") || known[0];
  return a ? a.name : "";
}
let ovSending = false;
function renderOverview() {
  const s = S, st = s.status, up = st === "running" || st === "external", B = s.brains || {};
  const card = id => `<button class="small" data-pplopen="${id}" title="Карточка жителя">Карточка</button>`;
  const go = (t, label, tip) => `<button class="small" data-gotab="${t}"${tip ? ` title="${esc(tip)}"` : ""}>${label}</button>`;

  // Сервер: состояние одной строкой, метки, частые кнопки
  const how = st === "external" ? (s.canCmd ? "через мод" : "не из панели · только смотрю") : st === "running" ? (s.owned ? "из панели" : "") : "";
  const cls = st === "external" && s.canCmd ? "running" : st;
  const facts = [how, s.started && up ? "аптайм " + dur(s.now - s.started) : "", s.mem && up ? "память " + $("stMem").textContent : ""].filter(Boolean);
  setHtml("ovSrvLine", `<div class="statline ${esc(cls)}"><span class="dot"></span><b>${esc(ST[st] ? ST[st].replace(/ \(.*\)$/, "") : st)}</b>`
    + (facts.length ? `<span class="meta">${esc(facts.join(" · "))}</span>` : "") + `</div>`);
  const newest = (s.backups || []).reduce((t, b) => Math.max(t, b.ts || 0), 0);
  // Мод один — claudebot (с 10.11 в нём и мост панели, бывший AdminLink): одна отметка (обзор № 10), что не так — в подсказке
  const modMark = (s, up) => {
    const link = !!(s.mod && s.mod.ok), npc = !!s.npcMod, ver = s.mod && s.mod.ver ? ` (версия моста ${s.mod.ver})` : "";
    const [txt, cls, tip] = !up ? ["сервер выключен", "", "Мод claudebot заработает вместе с сервером"]
      : link && npc ? ["✓", "ok", `Мод claudebot отвечает${ver}: вещи игроков, перенос, календарь; жители слышат приказы`]
      : link || npc ? ["⚠ частично", "no", link ? "Мост панели отвечает, а часть жителей — нет: жители не слышат приказы. Посмотрите «Сервер → Консоль»"
        : "Жители отвечают, а мост панели — нет: нет вещей игроков, переноса и календаря. Посмотрите «Сервер → Консоль»"]
      : ["✗ не отвечает", "no", "Мод claudebot не отвечает: нет вещей игроков и переноса, жители не слышат приказы"];
    return `<span class="ovmark" title="${esc(tip)}">Мод claudebot: <span class="${cls}">${esc(txt)}</span></span>`;
  };
  setHtml("ovSrvMarks", `<div class="ovmarks">`
    + modMark(s, up)
    + `<span class="ovmark" title="Последняя копия мира в папке Backups">${newest ? "Копия: " + esc(when(newest)) : "Копий нет"}</span>`
    + `<span class="ovmark" title="Перезапускать сервер, если он упал — галочка в «Управлении»">Автоперезапуск: ${s.autoRestart ? "вкл" : "выкл"}</span></div>`);
  const delay = $("delay").selectedOptions[0] ? $("delay").selectedOptions[0].text : "";
  const off = id => $(id).disabled ? " disabled" : "";
  // «🎮 Играть» (18.10): игра открывается сразу на этом сервере; выключенный сервер панель сначала запускает и ждёт
  const G = s.game || {}, addr = `127.0.0.1:${s.port}`;
  const play = !G.found ? `<button disabled title="Не найдена игра (Vintagestory.exe в %APPDATA%\\Vintagestory)">🎮 Играть</button>`
    : G.pid ? `<button data-play title="Игра уже открыта (PID ${G.pid}) — переключитесь на её окно">🎮 Игра открыта</button>`
    : G.wait ? `<button data-play disabled title="Игра откроется сама, как только сервер загрузится">⏳ Игра ждёт сервер…</button>`
    : st === "stopping" ? `<button disabled title="Сервер выключается — играть можно будет после">🎮 Играть</button>`
    : `<button class="go" data-play title="${esc(st === "stopped" ? `Запустит сервер, дождётся загрузки и откроет игру — она сама войдёт на ${addr}`
        : st === "starting" ? `Сервер загружается — игра откроется, как только он будет готов, и сама войдёт на ${addr}`
        : `Откроет игру — она сама войдёт на этот сервер (${addr})`)}">🎮 Играть</button>`;
  setHtml("ovSrvBtns", `<div class="ovbtns">` + play + (st === "stopped" ? `<button data-srv="Start"${off("bStart")}>▶ Запустить</button>`
    : `<button data-srv="Restart"${off("bRestart")} title="Перезапуск ${esc(delay)} — игроки получат предупреждение; задержка — в «Управлении»">⟳ Перезапустить</button>`
    + `<button data-srv="Save"${off("bSave")} title="Записать мир на диск сейчас — это не копия">💾 Сохранить мир</button>`
    + `<button class="warn" data-srv="Stop"${off("bStop")} title="Выключить сервер ${esc(delay)} — игроки получат предупреждение; задержка — в «Управлении»">■ Выключить</button>`) + `</div>`);


  // Кто в мире: боты
  const L = s.life;
  const bots = s.bots || [];
  $("ovBotCount").textContent = `${bots.filter(b => npcOf(b.id)).length} / ${bots.length}`;
  setHtml("ovBots", bots.length ? bots.map(b => {
    const n = npcOf(b.id), col = b.color || "#7aa2d6";
    let meta;
    if (n) {
      const a = activityOf(b.id), bits = [n.alive === false ? `<span class="low">💀 ${b.female ? "погибла" : "погиб"}</span>`
        : `${a.icon && a.icon !== "·" ? a.icon + " " : ""}${esc(a.text)}${a.who ? ` <span class="muted">(${esc(a.who)})</span>` : ""}`];
      // сытость: бот сам ест при трети, поэтому метка — только ниже трети (красная — ниже четверти); у погибшего меток нет
      const sat = n.satMax ? n.sat / n.satMax : 1, hp = n.hpMax ? n.hp / n.hpMax : 1, dead = n.alive === false;
      if (!dead && sat < 1 / 3) bits.push(`<span class="${sat < 0.25 ? "low" : ""}" title="Сытость: при трети житель ест сам">🍖 ${Math.round(sat * 100)}%</span>`);
      if (!dead && hp < 0.5) bits.push(`<span class="low" title="Здоровье">❤ ${Math.round(n.hp)}/${Math.round(n.hpMax)}</span>`);
      meta = bits.join(" · ");
    } else meta = b.removing ? "удаляется" : b.dead ? `<span class="low">💀 ${b.female ? "погибла" : "погиб"}</span> · ${esc(deadWords(b).cause)}` : "не в мире";
    const acts = !s.npcMod ? "" : (n && n.task ? `<button class="small" data-npcstop="${b.id}" title="Остановить текущее дело">■</button>` : "")
      + (n ? `<button class="small" data-onmap="${esc(n.sel)}" title="Показать на карте">🗺</button>`
          + `<button class="small" data-npcplace="${b.id}" title="Перенести: откроется карта — щёлкните, куда">⤳</button>`
        : !b.removing && !b.dead ? `<button class="small" data-npcplace="${b.id}" title="Поставить в мир: щёлкните по карте, где он должен появиться">▶</button>` : "");
    return `<div class="ovbot ${n ? "" : "off"}">${avatar(b.name || "?", false, true, col)}<div class="grow">
      <div class="name"><span class="lnk" data-pplopen="${b.id}" style="color:${esc(col)}" title="Карточка жителя">${esc(b.name)}</span>`
      + `</div>
      <div class="meta" title="${esc(meta.replace(/<[^>]+>/g, ""))}">${meta}</div></div><div class="acts">${acts}</div></div>`;
  }).join("") : `<div class="empty">${s.npcMod ? "Жителей пока нет — «＋ Новый» в Жители" : "Мод жителей не отвечает"}</div>`);
  const livePl = L && L.available ? lifePlaces(L).filter(p => p.on === true).map(p => p.name) : null;
  const lifeWord = livePl == null ? "" : livePl.length ? ` · живёт: ${livePl.join(", ")}` : " · деревни выключены";
  setHtml("ovBotFoot", `<span class="meta">агенты ${B.on ? "включены" : "выключены"} · характер ${s.mindsOn ? "включён" : "выключен"}${lifeWord}</span>`
    + `<button class="small plain" data-gotab="people" title="Жители: карточки, агенты и характер">Все жители →</button>`);
  const eng = engineerLine(true);         // инженер-конвейер: чинит ли сейчас и что (17.10)
  $("ovEngFoot").classList.toggle("hide", !eng);
  setHtml("ovEngFoot", eng);

  $("calToggle").classList.toggle("hide", !(s.live && s.live.cal && s.live.cal.dpm));
}
// «Год ▾»: полоса года с температурой раскрывается по кнопке; выбор помнится (calOpen)
function calSetOpen(open) {
  $("calCard").classList.toggle("open", open);
  $("calToggle").textContent = open ? "Год ▴" : "Год ▾";
  try { localStorage.setItem("calOpen", open ? "1" : "0"); } catch (e) {}
}
try { calSetOpen(localStorage.getItem("calOpen") === "1"); } catch (e) { calSetOpen(false); }
$("calToggle").onclick = () => { calSetOpen(!$("calCard").classList.contains("open")); CAL.render(); };

// ---------- календарь и сезоны ----------
// Сезон игра берёт из доли года (GameCalendar.GetSeason): весна с 0,2164, лето с 0,4685, осень с 0,726, зима с 0,9726 —
// равноденствия и солнцестояния. В южном полушарии год сдвинут на половину. Данные шлёт мод AdminLink 1.4+.
const CAL = (() => {
  const SEASONS = {
    Winter: { name: "Зима", icon: "❄️", col: "#8fb6d6", to: "весны", parts: ["начало зимы", "середина зимы", "конец зимы"] },
    Spring: { name: "Весна", icon: "🌱", col: "#94c472", to: "лета", parts: ["ранняя весна", "середина весны", "поздняя весна"] },
    Summer: { name: "Лето", icon: "☀️", col: "#e3bc52", to: "осени", parts: ["начало лета", "середина лета", "конец лета"] },
    Fall: { name: "Осень", icon: "🍂", col: "#d4884c", to: "зимы", parts: ["ранняя осень", "середина осени", "поздняя осень"] },
  };
  const STARTS = [["Spring", .2164], ["Summer", .4685], ["Fall", .726], ["Winter", .9726]];
  const MONTHS = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября", "ноября", "декабря"];
  const SHORT = ["янв", "фев", "мар", "апр", "май", "июн", "июл", "авг", "сен", "окт", "ноя", "дек"];
  const MOON = [["🌑", "новолуние"], ["🌒", "молодая луна"], ["🌓", "первая четверть"], ["🌔", "луна растёт"],
                ["🌕", "полнолуние"], ["🌖", "луна убывает"], ["🌗", "последняя четверть"], ["🌘", "старая луна"]];
  const DAY_COL = "#e8a75a", NIGHT_COL = "#86b6dc";
  const mod = (a, n) => ((a % n) + n) % n;
  const sign = t => (t > 0 ? "+" : t < 0 ? "−" : "") + Math.abs(t);
  const deg = t => sign(Math.round(t)) + "°";
  let cur = null, geo = null;        // что нарисовано сейчас: для подсказки при наведении

  function seasonAt(r) { let s = "Winter"; for (const [k, b] of STARTS) if (r >= b) s = k; return s; }
  // Какая доля сезона s прошла к моменту r и сколько года осталось до следующего сезона.
  function within(s, r) {
    const i = STARTS.findIndex(x => x[0] === s), a = STARTS[i][1], len = mod(STARTS[(i + 1) % 4][1] - a, 1);
    return { f: mod(r - a, 1) / len, left: mod(a + len - r, 1) };
  }
  const partName = (s, r) => SEASONS[s].parts[Math.min(2, Math.floor(within(s, r).f * 3))];
  // Число и месяц для дня года d так же, как их пишет игра (GameCalendar.PrettyDate).
  function dateOf(d, dpm) {
    const dpy = dpm * 12;
    return `${Math.floor(mod(d, dpm)) + 1} ${MONTHS[Math.max(1, Math.ceil(mod(d, dpy) / dpy * 12)) - 1]}`;
  }
  function gameDays(d, hpd) {
    if (d < 1) return Math.max(1, Math.round(d * hpd)) + " ч";
    const n = Math.floor(d), h = Math.floor((d - n) * hpd);
    return n + " дн." + (n < 3 && h ? ` ${h} ч` : "");
  }
  // Самый длинный (по кругу года) отрезок дней, где ok: [первый день, длина], "all" — весь год, null — ни дня.
  function longest(arr, ok) {
    if (arr.every(ok)) return "all";
    let best = null;
    for (let i = 0; i < arr.length; i++) {
      if (!ok(arr[i]) || ok(arr[mod(i - 1, arr.length)])) continue;
      let l = 0;
      while (ok(arr[(i + l) % arr.length])) l++;
      if (!best || l > best[1]) best = [i, l];
    }
    return best;
  }

  // Точка «Мира сейчас»: спавн (home) или сохранённое место (admin-cal-points.json → AdminLink cal.points).
  let SEL = "home";
  try { SEL = localStorage.getItem("calPoint") || "home"; } catch (e) {}
  function sel() {
    const pts = (S && S.calPoints) || [];
    if (SEL === "newest" && pts.length) select(pts[pts.length - 1].id);
    if (SEL !== "home" && SEL !== "newest" && S && S.calPoints && !pts.some(p => p.id === SEL)) select("home");
    return SEL;
  }
  function select(id) {
    SEL = id || "home";
    try { localStorage.setItem("calPoint", SEL); } catch (e) {}
    render();
  }
  function place(c) {           // {h: данные точки, where: «у спавна» / «в «Деревне»», wait: точка ещё грузится}
    const id = sel(), p = id !== "home" && ((S && S.calPoints) || []).find(x => x.id === id);
    if (!p) return { h: c.home || {}, where: "у спавна" };
    const d = (c.points || []).find(x => x.id === id);
    if (d && d.loaded !== false && d.season) return { h: d, where: `в «${p.name}»` };
    return { h: c.home || {}, where: "у спавна", wait: p.name };
  }
  function chips() {
    const pts = (S && S.calPoints) || [], id = sel();
    const one = (pid, name, tip, extra = "") => `<span class="calpt ${id === pid ? "on" : ""}"><button data-calpt="${esc(pid)}" title="${esc(tip)}">${esc(name)}</button>${extra}</span>`;
    setHtml("calPts", one("home", "📍 Спавн", "Сезон, погода и температура у точки появления мира")
      + pts.map(p => one(p.id, p.name, `${p.x - 512000}, ${p.z - 512000} на карте игры`,
          id === p.id ? `<button data-calptren="${esc(p.id)}" title="Переименовать">✎</button><button data-calptdel="${esc(p.id)}" title="Убрать точку">✕</button>` : "")).join("")
      + `<span class="calpt add"><button data-calptadd title="Сохранить место: щёлкните по карте, где оно">＋ Точка на карте</button></span>`);
  }

  function model(c) {
    const dpy = c.dpm * 12, doy = mod(c.days, dpy), pl = place(c), h = pl.h;
    const off = h.hemi === "South" ? .5 : 0;
    const rel = c.fixed ?? h.seasonRel ?? mod(doy / dpy + off, 1);
    const season = h.season in SEASONS ? h.season : seasonAt(rel);
    const hour = c.hour ?? mod(c.days, 1) * c.hpd;
    return { c, h, where: pl.where, wait: pl.wait, dpy, doy, off, rel, season, part: partName(season, rel),
             left: c.fixed != null ? null : within(season, rel).left * dpy,
             temps: Array.isArray(h.night) && h.night.length === dpy && Array.isArray(h.day) && h.day.length === dpy,
             date: `${dateOf(doy, c.dpm)} ${Math.floor(c.days / dpy)} года`,
             time: String(Math.floor(hour)).padStart(2, "0") + ":" + String(Math.floor(mod(hour, 1) * 60)).padStart(2, "0"),
             dayLen: c.speed > 0 ? 3600 * c.hpd / c.speed : null };
  }

  // Полоса года: сезоны цветом, месяцы подписями, «сегодня» — чертой; над ней — температура у спавна на каждый день.
  function chart(m, W) {
    const { c, h, dpy, doy } = m;
    const L = m.temps ? 40 : 8, R = 8, top = 20, ch = m.temps ? 88 : 0, barY = top + ch + (m.temps ? 12 : 0), barH = 28;
    const H = barY + barH + 22, iw = W - L - R, x = d => L + d / dpy * iw;
    geo = { L, R, W, iw, dpy, top, barY, barH };
    let s = `<svg width="${W}" height="${H}" viewBox="0 0 ${W} ${H}">
      <defs><clipPath id="calClip"><rect x="${L}" y="${barY}" width="${iw}" height="${barH}" rx="6"/></clipPath></defs>`;
    let y = null;
    if (m.temps) {
      const lo = Math.min(0, Math.floor(Math.min(...h.night) / 5) * 5), hi = Math.max(0, Math.ceil(Math.max(...h.day) / 5) * 5);
      const step = hi - lo > 40 ? 10 : 5;
      y = t => top + (hi - t) / (hi - lo || 1) * ch;
      s += `<rect x="${L}" y="${y(0)}" width="${iw}" height="${y(lo) - y(0)}" fill="rgba(111,163,200,.08)"/>`;     // ниже нуля
      for (let t = Math.ceil(lo / step) * step; t <= hi; t += step) {
        s += `<line x1="${L}" x2="${W - R}" y1="${y(t)}" y2="${y(t)}" stroke="${t ? "#2e271e" : "#6fa3c8"}"${t ? "" : ` stroke-dasharray="5 4"`}/>
          <text x="${L - 6}" y="${y(t) + 3.5}" text-anchor="end" font-size="10.5" fill="${t ? "#9c8f78" : "#8fb6d6"}">${deg(t)}</text>`;
      }
      const line = arr => {
        const edge = y((arr[0] + arr[dpy - 1]) / 2).toFixed(1);       // год замкнут: 31 декабря переходит в 1 января
        return [`${x(0)},${edge}`, ...arr.map((t, d) => `${x(d + .5).toFixed(1)},${y(t).toFixed(1)}`), `${x(dpy)},${edge}`];
      };
      const dl = line(h.day), nl = line(h.night);
      s += `<polygon points="${dl.join(" ")} ${nl.slice().reverse().join(" ")}" fill="rgba(227,188,82,.10)"/>
        <polyline points="${dl.join(" ")}" fill="none" stroke="${DAY_COL}" stroke-width="1.8" stroke-linejoin="round"/>
        <polyline points="${nl.join(" ")}" fill="none" stroke="${NIGHT_COL}" stroke-width="1.8" stroke-linejoin="round"/>`;
    }
    // сезоны на полосе: где начинается каждый в этом полушарии
    const segs = [];
    if (c.fixed != null) segs.push([m.season, 0, 1]);
    else {
      const at = STARTS.map(([k, b]) => [k, mod(b - m.off, 1)]).sort((a, b) => a[1] - b[1]);
      let prev = at[3][0], from = 0;
      for (const [k, p] of at) { if (p > from) segs.push([prev, from, p]); prev = k; from = p; }
      segs.push([prev, from, 1]);
    }
    const tx = x(doy);
    s += `<g clip-path="url(#calClip)">`;
    for (const [k, a, b] of segs) s += `<rect x="${x(a * dpy)}" y="${barY}" width="${x(b * dpy) - x(a * dpy)}" height="${barH}" fill="${SEASONS[k].col}"/>`;
    for (let i = 1; i < 12; i++) s += `<line x1="${x(i * c.dpm)}" x2="${x(i * c.dpm)}" y1="${barY}" y2="${barY + barH}" stroke="rgba(23,20,15,.25)"/>`;
    s += `<rect x="${tx}" y="${barY}" width="${x(dpy) - tx}" height="${barH}" fill="rgba(23,20,15,.45)"/></g>`;     // впереди — приглушено
    for (const [k, a, b] of segs) {
      const x1 = x(a * dpy), x2 = x(b * dpy), mid = (x1 + x2) / 2;
      if (x2 - x1 >= 56) s += `<text x="${mid}" y="${barY + barH / 2 + 4}" text-anchor="middle" font-size="11.5" font-weight="700" letter-spacing=".8"
        fill="${mid < tx ? "#1d1810" : "rgba(240,230,214,.85)"}">${SEASONS[k].name.toUpperCase()}</text>`;
    }
    const month = Math.max(1, Math.ceil(doy / dpy * 12)) - 1;
    for (let i = 0; i < 12; i++) s += `<text x="${x((i + .5) * c.dpm)}" y="${barY + barH + 15}" text-anchor="middle" font-size="11"
      fill="${i === month ? "#e9e0cf" : "#9c8f78"}"${i === month ? ` font-weight="700"` : ""}>${SHORT[i]}</text>`;
    // сегодня
    s += `<line x1="${tx}" x2="${tx}" y1="${top - 4}" y2="${barY + barH + 2}" stroke="#f3ead9" stroke-width="2"/>
      <path d="M${tx - 6},${barY - 8} L${tx + 6},${barY - 8} L${tx},${barY - 1} Z" fill="#f3ead9"/>
      <text x="${Math.max(L + 26, Math.min(W - R - 26, tx))}" y="${top - 8}" text-anchor="middle" font-size="11" font-weight="600" fill="#f3ead9">сегодня</text>`;
    if (y && h.temp != null) {        // температура у спавна прямо сейчас — точкой на черте «сегодня»
      const right = tx < W - R - 60, ty = y(h.temp);
      s += `<circle cx="${tx}" cy="${ty}" r="4.5" fill="#f3ead9" stroke="#17140f" stroke-width="2"/>
        <text x="${right ? tx + 10 : tx - 10}" y="${ty + 4.5}" text-anchor="${right ? "start" : "end"}" font-size="12.5" font-weight="700" fill="#f3ead9"
          paint-order="stroke" stroke="#211c15" stroke-width="5" stroke-linejoin="round">${deg(h.temp)}</text>`;
    }
    return s + `</svg>`;
  }

  function render() {
    const live = S && S.live, c = live && live.cal;
    if (S) chips();
    if (!c || !c.dpm) {
      cur = geo = null;
      hideTip();
      $("stCal").classList.add("hide");
      setHtml("calHead", !S ? "" : `<div class="calnote">${S.status === "stopped" ? "Сервер выключен — дата и сезон появятся после запуска."
        : live ? `В игре ${esc(live.date)}. Полосу сезонов рисует мод claudebot — она появится после перезапуска сервера.`
        : "Мод claudebot пока не прислал данные."}</div>`);
      setHtml("calChart", "");
      setHtml("calFoot", "");
      return;
    }
    const m = cur = model(c), se = SEASONS[m.season], stand = c.run === false;
    $("stCal").classList.remove("hide");
    setHtml("stCal", `<span class="sdot" style="background:${se.col}"></span><b>${se.name}</b> · ${m.date.replace(/ \d+ года$/, "")}, ${m.time}`);
    const left = m.left == null ? "сезон закреплён настройкой мира «Сезоны»"
      : `до ${se.to} ${gameDays(m.left, c.hpd)}` + (m.dayLen && !stand ? ` · ≈ ${dur(m.left * m.dayLen)} реального времени` : "");
    const moon = MOON[c.moon];
    setHtml("calHead", `<div class="calhead">
      <div class="calseason"><span class="sdot big" style="background:${se.col}">${se.icon}</span>
        <div><div class="big" style="color:${se.col}">${se.name}</div><div class="sub">${m.part} · ${left}</div></div></div>
      <div><div class="val">${m.date}, ${m.time}</div><div class="sub">${m.dayLen ? `сутки в игре длятся ${dur(m.dayLen)}` : "время в игре остановлено"}</div></div>
      ${m.h.temp != null ? `<div><div class="val">${sign(Math.round(m.h.temp))} °C</div><div class="sub">${esc(m.where)} сейчас</div></div>` : ""}
      ${m.wait ? `<div class="calnote">Точка «${esc(m.wait)}» ещё не прочитана${(c.points || []).length || S.status === "stopped" ? "" : " — нужен мод claudebot поновее (после перезапуска сервера)"}; пока показан спавн</div>` : ""}
      ${moon ? `<div><div class="val">${moon[0]} ${moon[1]}</div><div class="sub">луна</div></div>` : ""}
      ${stand ? `<div class="calnote">⏸ Время в игре стоит${S.online.length ? "" : " — на сервере никого нет"}</div>` : ""}
    </div>`);
    const W = $("calWrap").clientWidth;
    if (W > 200) setHtml("calChart", chart(m, W));      // на скрытой вкладке ширины нет — дорисуем при открытии
    let foot = "";
    if (m.temps) {
      const per = r => r === "all" ? "весь год" : r ? `${dateOf(r[0] + .5, c.dpm)} — ${dateOf(r[0] + r[1] - .5, c.dpm)}` : "не бывает";
      foot += `<div class="calleg"><span><i style="background:${DAY_COL}"></i>днём (16:00)</span><span><i style="background:${NIGHT_COL}"></i>ночью (4:00)</span>
        <span>ночи без заморозков: <b>${per(longest(m.h.night, t => t >= 0))}</b></span>
        <span>мороз и днём: <b>${per(longest(m.h.day, t => t < 0))}</b></span>
        <span>${esc(m.where)} · наведите на полосу — любой день</span></div>`;
    }
    const away = (live.players || []).filter(p => p.season in SEASONS && p.season !== m.season);
    if (away.length) foot += `<div class="calnote" style="margin-top:4px">` + away.map(p => `У ${esc(p.name)} сейчас <b>${SEASONS[p.season].name.toLowerCase()}</b>`
      + (p.hemi === "South" ? " — это южное полушарие" : "")).join("; ") + `</div>`;
    setHtml("calFoot", foot);
  }

  function hideTip() { $("calGuide").classList.add("hide"); $("calTip").classList.add("hide"); }
  $("calWrap").addEventListener("mouseleave", hideTip);
  $("calWrap").addEventListener("mousemove", e => {
    if (!geo || !cur) return;
    const px = e.clientX - $("calWrap").getBoundingClientRect().left;
    if (px < geo.L || px > geo.W - geo.R) return hideTip();
    const d = Math.min(geo.dpy - 1, Math.floor((px - geo.L) / geo.iw * geo.dpy)), c = cur.c, h = cur.h;
    const rel = c.fixed ?? mod((d + .5) / geo.dpy + cur.off, 1), s = c.fixed != null ? cur.season : seasonAt(rel);
    let txt = `<b>${dateOf(d + .5, c.dpm)}</b> · ${partName(s, rel)}`;
    if (cur.temps) txt += ` · днём ${deg(h.day[d])}, ночью ${deg(h.night[d])}`;
    const gx = geo.L + (d + .5) / geo.dpy * geo.iw, g = $("calGuide"), t = $("calTip");
    g.style.left = gx + "px"; g.style.top = (geo.top - 4) + "px"; g.style.height = (geo.barY + geo.barH - geo.top + 6) + "px";
    t.innerHTML = txt;
    g.classList.remove("hide"); t.classList.remove("hide");
    const half = t.offsetWidth / 2;
    t.style.left = Math.max(half, Math.min(geo.W - half, gx)) + "px"; t.style.top = (geo.top - 4) + "px";
  });
  window.addEventListener("resize", () => render());
  $("stCal").onclick = () => showTab("overview");
  return { render, select, sel };
})();

// часть общей отрисовки (render() ядра) и запуск раздела
SEC.ready("home", {
  render({ s, st, owned, canCmd, nobody, dis }) {
    // Обзор
    $("onCount").textContent = s.online.length;
    setHtml("ovOnline", s.online.length ? s.online.map(p => {      // строка — взгляд: где и сколько в игре; IP, кик и бан — в карточке игрока
      const l = liveOf(p.name);
      const temp = l && l.temp != null ? ` · 🌡 ${l.temp > 0 ? "+" : l.temp < 0 ? "−" : ""}${Math.abs(Math.round(l.temp))} °C` : "";
      const meta = `в игре ${dur(s.now - p.since)}${l ? " · " + coords(l) + temp : ""}`;
      return playerRow(p.name, `<div class="meta" title="${esc(meta)} — щёлкните: карточка и вещи">${meta}</div>`,
        `<div class="acts"><button class="small" data-onmap="${esc(p.name)}" title="Показать на карте">🗺</button>`
        + `<button class="small" data-tpplayer="${esc(p.name)}" title="Перенести: откроется карта — щёлкните, куда"${dis ? " disabled" : ""}>⤳</button>`
        + `<button class="small" data-deathtp="${esc(p.name)}" title="Перенести к месту последней смерти"${dis ? " disabled" : ""}>☠</button></div>`);
    }).join("") : nobody);
    setHtml("events", s.events.slice().reverse().slice(0, 3).map(e =>
      `<div><span class="t">${hm(e.ts)}</span><span class="${e.kind}">${e.kind === "join" ? "→ зашёл" : "← вышел"}</span> ${esc(e.name)}</div>`).join(""));
    CAL.render();

    renderOverview();
  },
});
