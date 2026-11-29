// Раздел «Чат»: переписка игроков и жителей. Грузится сразу после ядра (значок новых сообщений в меню).
// Разнесено из panel.html 28.11 (обзор панели № 15); порядок кусков прежний.
// ---------- чат: сообщения как в мессенджере ----------
// Панель склеивает общий чат игры, личные вкладки ботов, строки из уголка и события ботов в одну ленту (admin/chatfeed.py)
// и отдаёт её порциями по возрастающему id: страница держит сообщения у себя и догружает только новое и изменённое.
const CHAT = (() => {
  const PAGE = 250;               // столько сообщений рисуется сразу; «Показать раньше» добавляет ещё столько же
  const C = { epoch: "", since: 0, items: new Map(), list: [], bots: [], people: [], loaded: false, busy: false, again: false,
              f: "all", who: "", q: "", sys: true, shown: PAGE, unseen: 0, seen: 0, html: null, stick: true, sending: false };
  const nz = s => String(s ?? "").toLowerCase().replace(/ё/g, "е");
  const escRe = s => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&").replace(/е/g, "[её]");
  try {
    const v = JSON.parse(localStorage.getItem("chatView") || "{}");
    if (["all", "bots", "tabs"].includes(v.f)) C.f = v.f;
    if (typeof v.who === "string") C.who = v.who;
    if (v.sys === false) C.sys = false;
    C.seen = +localStorage.getItem("chatSeen") || 0;
  } catch (e) {}
  const save = () => { try { localStorage.setItem("chatView", JSON.stringify({ f: C.f, who: C.who, sys: C.sys })); } catch (e) {} };

  const botById = id => C.bots.find(b => b.id === id) || (S && (S.bots || []).find(b => b.id === id)) || null;
  const botByName = n => C.bots.find(b => nz(b.name) === nz(n)) || null;
  const shownName = m => m.a === "Console Admin" ? "Админ" : m.own && m.ann ? "Объявление" : m.a || "?";
  function tint(hex, a) {
    const m = /^#?([0-9a-f]{6})$/i.exec(hex || "");
    const v = m ? parseInt(m[1], 16) : 0x7aa2d6;
    return `rgba(${v >> 16},${v >> 8 & 255},${v & 255},${a})`;
  }
  const dayKey = t => new Date(t * 1000).toDateString();
  function dayLabel(t) {
    const d = new Date(t * 1000), now = new Date();
    const days = Math.round((new Date(now.toDateString()) - new Date(d.toDateString())) / 864e5);
    if (days === 0) return "Сегодня";
    if (days === 1) return "Вчера";
    return d.toLocaleDateString("ru", { day: "numeric", month: "long", ...(d.getFullYear() === now.getFullYear() ? {} : { year: "numeric" }) });
  }
  const fullTime = t => new Date(t * 1000).toLocaleString("ru", { day: "numeric", month: "long", hour: "2-digit", minute: "2-digit", second: "2-digit" });

  // Имена в тексте — жирным (ботов — их цветом), найденное поиском — подсветкой. Одним проходом, чтобы не задеть разметку.
  let re = { key: null, rx: null, stems: [] };
  function textRe() {
    const stems = C.bots.map(b => {
      const n = nz(b.name);
      return [n.length > 2 && "аяйьоеиы".includes(n.slice(-1)) ? n.slice(0, -1) : n, b.color || "#7aa2d6"];
    });
    const names = stems.map(([s]) => escRe(s) + "(?:а|у|е|ом|ой|ою|ей|ю|я|и|ы|ем|ям)?")
      .concat(C.people.filter(p => !p.b && p.n.length > 1).map(p => escRe(nz(p.n))));
    const key = C.q + "\u0001" + names.join("|");
    if (key !== re.key) {
      const parts = [];
      if (C.q) parts.push(`(${escRe(C.q)})`);
      if (names.length) parts.push(`(?<![\\p{L}\\p{N}_])(?:${names.join("|")})(?![\\p{L}\\p{N}_])`);
      re = { key, rx: parts.length ? new RegExp(parts.join("|"), "giu") : null, stems };
    }
    return re.rx;
  }
  function fmt(text) {
    text = String(text ?? "");
    const rx = textRe();
    if (!rx) return esc(text);
    let out = "", last = 0;
    for (const mt of text.matchAll(rx)) {
      const s = mt[0], i = mt.index;
      if (!s) continue;
      out += esc(text.slice(last, i));
      if (mt[1] !== undefined) out += `<mark>${esc(s)}</mark>`;
      else {
        const st = re.stems.find(([x]) => nz(s).startsWith(x)), h = C.q && nz(s).includes(C.q) ? `<mark>${esc(s)}</mark>` : esc(s);
        out += `<span class="nm"${st ? ` style="color:${st[1]}"` : ""}>${h}</span>`;
      }
      last = i + s.length;
    }
    return out + esc(text.slice(last));
  }

  // Кому: «→ Клод» — по имени; «→ Аве?» — имени нет, мод сам решил; «↩» — похоже на ответ; «🔒 лично» — вкладка бота.
  function chip(x, m) {
    const b = x.b ? botById(x.b) : botByName(x.n), n = esc(x.n);
    const dot = `<i style="background:${b ? b.color || "#7aa2d6" : color(x.n || "?")}"></i>`, pick = `data-who="${esc(x.n)}"`;
    const tabBot = m.tab ? (botById(m.tab) || {}).name || "" : "";
    switch (x.how) {
      case "guess": return `<span class="to near pick" ${pick} title="Имя не названо: строку слышал и ${n} (до 64 м) — житель сам решает по смыслу, ему ли она; в строках до 10.10 — догадка панели">${dot}→ ${n}?</span>`;
      case "near": return `<span class="to pick" ${pick} title="Имя не названо: строку получил ${n} — житель рядом с игроком (до 32 м)">${dot}→ ${n} <small>· рядом</small></span>`;
      case "talk": return `<span class="to pick" ${pick} title="Имя не названо: строку получил ${n} — с ним игрок говорил последним">${dot}→ ${n} <small>· собеседник</small></span>`;
      case "nearest": return `<span class="to pick" ${pick} title="Имя не названо, рядом жителей нет: строку получил ближайший житель — ${n}">${dot}→ ${n} <small>· ближайший</small></span>`;
      case "only": return `<span class="to pick" ${pick} title="Имя не названо: ${n} — единственный житель в мире, строка для него">${dot}→ ${n} <small>· один в мире</small></span>`;
      case "reply": return `<span class="to reply pick" ${pick} title="Имени нет, но похоже на ответ: перед этим ${esc(shownName(m))} говорил с ${n}">↩ ${n}</span>`;
      case "mention": return `<span class="to mention pick" ${pick} title="${n} назван в строке, но мод отдал её другому жителю">${b && b.female ? "упомянута" : "упомянут"} ${n}</span>`;
      case "tab": return `<span class="to priv pick" ${pick} title="Личная вкладка жителя ${esc(tabBot)}: эту строку видят только двое">🔒 лично → ${n}</span>`;
      case "letter": return `<span class="to priv pick" ${pick} title="${n} нет в игре: строка ждёт его как письмо, житель отдаст её во вкладке при входе (с пометкой «пока тебя не было»)">✉ письмо → ${n} <small>· ещё не доставлено</small></span>`;
      case "given": return `<span class="to priv pick" ${pick} title="${n} вошёл в игру: житель отдал письмо, написанное, пока его не было (та же строка выше — «письмо, ещё не доставлено»)">✉ письмо → ${n} <small>· отдано при входе</small></span>`;
      case "panel": return `<span class="to pick" ${pick} title="Из уголка админа, как слова игрока ${esc(m.a)} жителю. С обновлённым модом (10.10) в игре её видит только он сам, во вкладке жителя; со старым — все в общем чате">${dot}→ ${n}</span>`;
      default: return `<span class="to pick" ${pick} title="Обращение по имени">${dot}→ ${n}</span>`;
    }
  }
  function chips(m) {
    let h;
    if (m.ann) h = `<span class="to all" title="Объявление: его видят все игроки, оранжевым">📢 всем</span>`;
    else if (m.room != null) {             // чат посёлка (12.10): видят игроки в нём, читают все жители места
      const R = (S && S.chats || {})[m.room] || {}, rn = R.name || m.room;
      h = `<span class="to all" title="Чат посёлка «${esc(rn)}»: строку видят игроки в этом чате и читают все его жители${(m.to || []).length ? ": " + esc(m.to.map(x => x.n).join(", ")) : ""}; другие посёлки — нет">💬 ${esc(rn)}</span>`;
    }
    else if (m.grp) h = `<span class="to all" title="Строка в группе игроков №${m.grp}: её видят только участники группы">в группе №${m.grp}</span>`;
    else if (!(m.to || []).length && m.aloud) h = `<span class="to all" title="Житель сказал вслух, ни к кому не обращаясь: строку видят только игроки в 16 м от него и слышат только жители там">вслух</span>`;
    else if (!(m.to || []).length) h = `<span class="to all" title="Ни к кому по имени: строку видят все">всем</span>`;
    else {
      // «Деревенские, …», «Всем …»: строку приняли все боты в мире — одна пометка с их цветами
      const grp = m.to.filter(x => x.how === "group"), rest = m.to.filter(x => x.how !== "group");
      h = (grp.length ? `<span class="to" title="Обращение ко всем жителям («Деревенские», «Всем», «Ребята»…): строку приняли ${esc(grp.map(x => x.n).join(", "))}">→ ${
        grp.map(x => { const gb = x.b ? botById(x.b) : botByName(x.n); return `<i style="background:${gb ? gb.color || "#7aa2d6" : color(x.n || "?")}"></i>`; }).join("")
      }всем жителям</span>` : "") + rest.map(x => chip(x, m)).join("");
    }
    return h + (m.own ? `<span class="to panel" title="Отправлено из уголка админа">из уголка</span>` : "");
  }
  const toSig = m => (m.ann ? "ann" : "") + (m.aloud ? "aloud" : "") + (m.grp || "") + (m.own ? "own" : "") + (m.to || []).map(x => x.n + ":" + x.how).join(",");
  const SRC = { log: "лог чата", main: "лог сервера" };
  function tip(m) {
    const src = (m.src || "").split("+").filter(Boolean)
      .map(s => SRC[s] || (s[0] === "e" ? "события жителя " + ((botById(+s.slice(1)) || {}).name || s.slice(1)) : s));
    return fullTime(m.t) + (src.length ? "\nоткуда: " + src.join(", ") : "");
  }
  function doneNote(m) {
    if (!m.done) return "";
    return `<div class="mnote">⚡ ${m.done.map(d => `<b>${esc((botById(d.b) || {}).name || "житель")}</b> сразу: ${esc(d.say)}`).join(" · ")}</div>`;
  }
  function msgRow(m, first, chipsChanged, mini) {
    const b = m.ab ? botById(m.ab) : null, own = !!m.own, name = shownName(m), col = b ? b.color || "#7aa2d6" : null;
    let head = "";
    if (first) head = `<div class="mhead"><span class="who"${col ? ` style="color:${col}"` : ""}>${esc(name)}</span>`
      + (b ? `<span class="tag npc">житель</span>` : "") + chips(m) + (mini ? `<span class="muted">${hm(m.t)}</span>` : "") + `</div>`;
    else if (chipsChanged) head = `<div class="mhead">${chips(m)}</div>`;
    const ava = !own && first ? avatar(name, false, !!b, col || undefined) : "";
    const style = b && !own ? ` style="background:${tint(col, .12)};border-color:${tint(col, .42)}"` : "";
    const rep = b && !own ? `<button type="button" class="rep" data-reply="${esc(m.k)}" title="Ответить лично: ${esc(b.name)} — без имени в тексте">↩</button>` : "";
    return `<div class="mrow${first ? " first" : ""}${own ? " own" : ""}" data-k="${m.k}"><div class="ava">${ava}</div><div class="mcol">${head}`
      + `<div class="bline"><div class="bub${m.tab ? " priv" : ""}"${style} title="${esc(tip(m))}">${fmt(m.text)}<span class="tm">${hm(m.t)}</span></div>${rep}</div>${doneNote(m)}</div></div>`;
  }
  const SYS_ICON = { join: "→", leave: "←", tab: "💬", deal: "🤝", gift: "🎁", rep: "★", bcast: "📢", server: "⏻" };
  const sysRow = m => `<div class="sysl s-${m.sys}" data-k="${m.k}" title="${esc(fullTime(m.t))}"><span class="ic">${SYS_ICON[m.sys] || "·"}</span> `
    + `${fmt(m.text)}<span class="t">${hm(m.t)}</span></div>`;
  // Подряд идущие сообщения одного автора — одной группой: имя и аватар один раз, пометка «кому» — когда меняется.
  function rows(list, mini) {
    let h = "", prev = null, sig = null, day = null;
    for (const m of list) {
      if (!mini && dayKey(m.t) !== day) { day = dayKey(m.t); h += `<div class="day" data-k="d${m.k}"><span>${dayLabel(m.t)}</span></div>`; prev = null; }
      if (m.kind === "sys") { h += sysRow(m); prev = null; continue; }
      const first = !prev || prev.a !== m.a || !!prev.own !== !!m.own || (prev.tab || 0) !== (m.tab || 0) || m.t - prev.t > 300;
      const s = toSig(m);
      h += msgRow(m, first, !first && s !== sig, mini);
      prev = m; sig = s;
    }
    return h;
  }

  // ---------- фильтры и участники ----------
  const botRelated = m => m.kind === "sys" ? !!m.b : !!(m.ab || m.tab || (m.to || []).some(x => (x.b || botByName(x.n)) && x.how !== "mention"));
  function involves(m, who) {
    if (m.kind === "sys") return (m.who || []).some(n => nz(n) === who);
    return nz(shownName(m)) === who || (m.to || []).some(x => nz(x.n) === who && x.how !== "mention");
  }
  function pass(m) {
    if (m.kind === "sys" && !C.sys) return false;
    if (C.f === "bots" && !botRelated(m)) return false;
    if (C.f === "tabs" && !(m.tab || m.sys === "tab")) return false;
    if (C.f.startsWith("room:") && String(m.room) !== C.f.slice(5)) return false;
    if (C.who && !involves(m, C.who)) return false;
    if (C.q && !nz(m.text).includes(C.q) && !(m.kind === "msg" && nz(shownName(m)).includes(C.q))) return false;
    return true;
  }
  function people() {
    const P = new Map();
    for (const m of C.list) {
      if (m.kind !== "msg") continue;
      const seen = new Set();
      const add = (n, b) => {
        const k = nz(n);
        if (!n || n === "?" || seen.has(k)) return;
        seen.add(k);
        let p = P.get(k);
        if (!p) P.set(k, p = { k, n, b: null, c: 0 });
        if (b) p.b = b;
        p.c++;
      };
      if (!(m.own && m.ann)) add(shownName(m), m.ab || (botByName(m.a) || {}).id);
      for (const x of m.to || []) if (x.how !== "mention") add(x.n, x.b || (botByName(x.n) || {}).id);
    }
    return [...P.values()].sort((a, b) => b.c - a.c || a.n.localeCompare(b.n));
  }

  // ---------- отрисовка ----------
  const atBottom = box => box.scrollHeight - box.scrollTop - box.clientHeight < 40;
  function anchorOf(box) {           // что видно вверху: после перерисовки оно останется на том же месте
    const top = box.getBoundingClientRect().top;
    for (const el of box.children) {
      if (!el.dataset.k || el.classList.contains("day")) continue;      // разделитель дня при перерисовке может смениться
      const r = el.getBoundingClientRect();
      if (r.bottom > top + 1) return { k: el.dataset.k, off: r.top - top };
    }
    return null;
  }
  function restore(box, a) {
    const el = a && box.querySelector(`[data-k="${a.k}"]`);
    if (el) box.scrollTop += el.getBoundingClientRect().top - box.getBoundingClientRect().top - a.off;
  }
  const lastS = () => C.list.length ? C.list[C.list.length - 1].s : 0;
  function markSeen() {
    C.unseen = 0;
    if (lastS() > C.seen) { C.seen = lastS(); try { localStorage.setItem("chatSeen", String(C.seen)); } catch (e) {} }
    badge();
  }
  function badge() {
    let n = 0;
    if (tab !== "chat") for (let i = C.list.length - 1; i >= 0 && C.list[i].s > C.seen; i--) if (C.list[i].kind === "msg" && !C.list[i].own) n++;
    $("navChat").textContent = n > 99 ? "99+" : n;
    $("navChat").classList.toggle("hide", !n);
  }
  function pill() {
    const box = $("chatMsgs"), show = C.unseen > 0 && !atBottom(box);
    $("chatNew").classList.toggle("hide", !show);
    if (show) $("chatNew").textContent = `Новые сообщения: ${C.unseen} ↓`;
  }
  function render() {
    if (tab !== "chat") return;
    if (C.old) {
      const h = `<div class="empty" style="text-align:center;margin-top:40px">Новый чат заработает после перезапуска уголка админа:
        сейчас работает его прежняя версия. Пока последние строки чата видны на вкладке «Обзор».</div>`;
      if (h !== C.html) { $("chatMsgs").innerHTML = h; C.html = h; }
      $("chatSend").disabled = true;
      return;
    }
    renderBar(); renderSide(); renderSend();
    const box = $("chatMsgs"), list = C.list.filter(pass);
    $("chatCount").textContent = list.filter(m => m.kind === "msg").length;
    const start = Math.max(0, list.length - C.shown);
    const h = list.length ? (start ? `<button class="small more" data-chatmore>Показать раньше · ещё ${start}</button>` : "") + rows(list.slice(start), false)
      : `<div class="empty" style="text-align:center;margin-top:40px">${!C.loaded ? "Загрузка…" : C.items.size ? "Ничего не найдено: измените фильтр или поиск" : "Сообщений пока нет"}</div>`;
    if (h !== C.html) {
      const stick = C.stick || atBottom(box), a = stick ? null : anchorOf(box);
      box.innerHTML = h;
      C.html = h;
      if (stick) box.scrollTop = box.scrollHeight; else restore(box, a);
      C.bottom = atBottom(box);
    } else if (C.stick) {
      box.scrollTop = box.scrollHeight;
      C.bottom = true;
    }
    C.stick = false;
    if (atBottom(box)) markSeen();
    pill();
  }
  function renderBar() {
    const rooms = Object.entries((S && S.chats) || {}).filter(([k, r]) => r && r.group);
    const rsig = rooms.map(([k, r]) => k + ":" + r.name).join("|");
    if (rsig !== C.roomSig) {               // кнопки чатов посёлков — после «Личные вкладки»
      C.roomSig = rsig;
      for (const b of [...$("chatSeg").querySelectorAll("[data-room]")]) b.remove();
      for (const [k, r] of rooms)
        $("chatSeg").insertAdjacentHTML("beforeend", `<button data-f="room:${esc(k)}" data-room="${esc(k)}" title="Чат посёлка «${esc(r.name)}»: его видят игроки в нём и читают все жители места">${k === "base" ? "🏠" : "🏘"} ${esc(r.name)}</button>`);
      if (C.f.startsWith("room:") && !rooms.some(([k]) => "room:" + k === C.f)) C.f = "all";
    }
    for (const b of $("chatSeg").children) b.classList.toggle("on", b.dataset.f === C.f);
    $("chatSys").checked = C.sys;
    const opts = `<option value="">все участники</option>` + C.people.map(p => `<option value="${esc(p.k)}">${esc(p.n)} · ${p.c}</option>`).join("");
    if (opts !== C.whoOpts) { C.whoOpts = opts; $("chatWho").innerHTML = opts; }
    $("chatWho").value = C.people.some(p => p.k === C.who) ? C.who : "";
    const w = C.people.find(p => p.k === C.who);
    setHtml("chatWhoChip", C.who ? `<span class="to panel pick" data-who="" title="Показать всех участников">только ${esc(w ? w.n : C.who)} ✕</span>` : "");
  }
  function renderSide() {
    $("chatPeopleCount").textContent = C.people.length;
    setHtml("chatPeople", `<div class="wrow ${C.who ? "" : "sel"}" data-who=""><div class="grow" style="font-weight:400">Все участники</div></div>`
      + C.people.map(p => {
        const b = p.b ? botById(p.b) : null;
        return `<div class="wrow ${p.k === C.who ? "sel" : ""}" data-who="${esc(p.k)}" title="Сообщения ${esc(p.n)} и обращённые к ${b ? "этому жителю" : "этому игроку"}">`
          + `${avatar(p.n, false, !!b, b ? b.color || "#7aa2d6" : undefined)}<div class="grow">${esc(p.n)}</div>${b ? `<span class="tag npc">житель</span>` : ""}`
          + `<span class="ct" title="сообщений">${p.c}</span></div>`;
      }).join("") || `<div class="empty">Пока никого</div>`);
    const b1 = C.bots[0], b2 = C.bots[1] || b1, n1 = esc(b1 ? b1.name : "Клод"), n2 = esc(b2 ? b2.name : "Аве");
    const dot = b => `<i style="background:${b ? b.color || "#7aa2d6" : "#7aa2d6"}"></i>`;
    setHtml("chatLegend", `<div><span class="to">${dot(b1)}→ ${n1}</span> обращение по имени</div>
      <div><span class="to">${dot(b2)}→ ${n2} <small>· рядом</small></span> имени нет: мод отдал строку жителю рядом с игроком; бывает ещё «· собеседник» (с ним говорили последним) и «· ближайший»</div>
      <div><span class="to">→ ${dot(b1)}${dot(b2)}всем жителям</span> «Деревенские», «Всем», «Ребята»…: строка для всех жителей в мире</div>
      <div><span class="to near">${dot(b2)}→ ${n2}?</span> имени нет: строку слышал и этот житель (до 64 м) — сам решит по смыслу, ему ли; в строках до 10.10 — догадка</div>
      <div><span class="to reply">↩ игрок</span> житель отвечает тому, с кем только что говорил</div>
      <div><span class="to mention">упомянут ${n1}</span> назван в строке, но мод отдал её другому жителю</div>
      <div><span class="to priv">🔒 лично</span> во вкладке жителя или от жителя жителю: строки видят только двое</div>
      <div><span class="to all">вслух</span> житель сказал, ни к кому не обращаясь: слышно в 16 м от него</div>
      <div><span class="to panel">из уголка</span> отправлено отсюда; свои сообщения — справа</div>
      <div><span class="to all">всем</span> ни к кому по имени</div>
      <div>⚡ житель сразу выполнил короткую просьбу: «стоп», «за мной», «иди сюда», «жди»</div>
      <div class="hint">Щелчок по пометке «→ имя» или по участнику оставит переписку только с ним. Наведите мышь на сообщение — точное время и откуда оно взято.</div>`);
  }
  function defaultFrom() {
    try { const v = localStorage.getItem("chatFrom"); if (v) return v; } catch (e) {}
    // по умолчанию — сам админ (игрок с ролью админа, кто был в игре последним), иначе последний бывший в игре
    const human = p => p && !botByName(p.name), known = (S && S.known || []).filter(human);
    const p = known.find(p => p.role === "admin") || known[0];
    return p ? p.name : "";
  }
  function renderSend() {
    // 12.10 (просьба пользователя): «Кому» — боты по посёлкам, и каждый посёлок целиком: лично каждому его жителю.
    const V = S && S.village, places = vilPlaces(V), home = id => { const v = placeOf(V, id); return v == null ? "base" : String(v); };
    const sel = $("chatTo"), sig = C.bots.map(b => `${b.id}:${b.name}:${b.color}:${home(b.id)}`).join("|") + "|" + places.map(p => p.name).join(",")
      + "|" + Object.entries((S && S.chats) || {}).map(([k, r]) => k + ":" + (r && r.group)).join(",");
    if (sig !== C.toSig) {
      let cur = C.toSig === undefined ? null : sel.value;
      if (cur === null) { cur = ""; try { cur = localStorage.getItem("chatTo") || ""; } catch (e) {} }
      C.toSig = sig;
      const one = b => `<option value="${b.id}" style="color:${b.color || "#7aa2d6"}">${esc(b.name)} — лично</option>`;
      const groups = places.map(p => {
        const key = p.id == null ? "base" : String(p.id), bs = C.bots.filter(b => home(b.id) === key);
        if (!bs.length) return "";
        const title = p.id == null ? "🌲 Без деревни" : "🏘 " + p.name;
        const room = ((S && S.chats) || {})[key];
        const chatOpt = room && room.group ? `<option value="chat:${key}">💬 В чат «${esc(room.name || p.name)}» — ответят там же</option>` : "";
        return `<optgroup label="${esc(title)}">${chatOpt}<option value="place:${key}">✉ Лично каждому ${p.id == null ? "на базе" : `в «${esc(p.name)}»`} (${bs.length}) — не в чат</option>${bs.map(one).join("")}</optgroup>`;
      }).join("");
      const placed = new Set(places.map(p => p.id == null ? "base" : String(p.id)));
      const loose = C.bots.filter(b => !placed.has(home(b.id)));
      sel.innerHTML = `<option value="">Всем в чат</option>` + groups + loose.map(one).join("")
        + `<option value="announce">Объявление сервера</option>`;
      const okVal = v => v === "announce" || C.bots.some(b => String(b.id) === v) || ((v.startsWith("place:") || v.startsWith("chat:")) && !!sel.querySelector(`option[value="${v}"]`));
      sel.value = cur && okVal(cur) ? cur : "";
    }
    const roomKey = sel.value.startsWith("chat:") ? sel.value.slice(5) : null, roomR = roomKey != null ? ((S && S.chats) || {})[roomKey] || {} : null;
    const ann = sel.value === "announce", plKey = sel.value.startsWith("place:") ? sel.value.slice(6) : null;
    const pl = plKey == null ? null : places.find(p => (p.id == null ? "base" : String(p.id)) === plKey) || null;
    const plBots = plKey == null ? [] : C.bots.filter(b => home(b.id) === plKey);
    const b = sel.value && !ann && plKey == null && roomKey == null ? botById(+sel.value) : null, from = $("chatFrom");
    $("chatToDot").style.background = b ? b.color || "#7aa2d6" : ann ? "var(--orange, #e8a33d)" : plKey != null ? "var(--green)" : "var(--accent)";
    if (!from.value && document.activeElement !== from) from.value = defaultFrom();
    from.disabled = ann;
    $("chatFromBox").classList.toggle("off", ann);
    let why = "";
    if (!S) why = "Панель ещё загружается";
    else if (ann && !S.canCmd) why = "Объявление можно отправить, только когда сервер запущен и принимает команды.";
    else if (!ann && !S.npcMod) why = b ? "Мод claudebot не отвечает (сервер выключен?) — житель не услышит."
      : "Мод claudebot не отвечает (сервер выключен?) — строка не дойдёт. Объявление сервера можно отправить и так.";
    $("chatSend").disabled = !!why || C.sending;
    const plName = pl ? (pl.id == null ? "без деревни" : `«${pl.name}»`) : "";
    $("chatText").placeholder = roomKey != null ? `В чат «${roomR.name || roomKey}» · Enter — отправить`
      : plKey != null ? `Сообщение жителям ${plName} · Enter — отправить` : b ? `Сообщение жителю ${b.name} · Enter — отправить`
      : ann ? "Объявление всем игрокам · Enter — отправить" : "Сообщение в общий чат · Enter — отправить";
    const fn = esc(from.value.trim() || "…");
    setHtml("chatHint", why ? `<span style="color:var(--red)">${esc(why)}</span>`
      : roomKey != null ? `В чат посёлка «${esc(roomR.name || roomKey)}»: в игре строку «${fn}: …» увидят игроки в этом чате (вкладка «${esc(roomR.name || roomKey)}»), её прочтут все жители места${(roomR.bots || []).length ? " (" + esc((roomR.bots || []).map(id => (botById(id) || {}).name || id).join(", ")) + ")" : ""}; другие посёлки её не получат.`
      : plKey != null ? `Лично каждому жителю ${esc(plName)} (${esc(plBots.map(x => x.name).join(", ") || "никого")}): остальные жители строку не увидят и не услышат; в игре её увидит только ${fn} — во вкладках этих жителей. Ответы придут сюда.`
      : b ? `Лично жителю ${esc(b.name)}: в игре строку увидит только ${fn} — во вкладке «${esc(b.name)}»; ответ придёт сюда.`
      : ann ? "Объявление увидят все игроки — оранжевым, без имени. Жители его не слышат."
      : `Все игроки увидят «${fn}: …». Ответит житель, которого назвали; на «Деревенские», «Всем» — все жители.`);
    renderReply();
  }

  // ---------- загрузка ----------
  async function poll() {
    if (C.busy) { C.again = true; return; }
    C.busy = true;
    let changed = false;
    const fresh = [];
    try {
      for (let i = 0; i < 10; i++) {
        const resp = await fetch(`/api/chat?since=${C.since}&epoch=${encodeURIComponent(C.epoch)}`);
        if (resp.status === 404) { C.old = changed = C.loaded = true; break; }      // панель запущена старой версией
        const r = await resp.json();
        if (C.old) { C.old = false; C.html = null; changed = true; }
        if (r.reset) { C.items.clear(); C.html = null; changed = true; fresh.skip = true; }     // панель перезапущена: история — не новое
        C.epoch = r.epoch;
        const sig = JSON.stringify(r.bots || []);
        if (sig !== C.botsSig) { C.botsSig = sig; C.bots = r.bots || []; changed = true; }
        for (const m of r.msgs) {
          if (C.loaded && !C.items.has(m.k) && m.kind === "msg" && !m.own) fresh.push(m);
          C.items.set(m.k, m);
        }
        if (r.msgs.length) changed = true;
        C.since = r.upto;
        if (!r.more) break;
      }
      if (!C.loaded) {
        C.loaded = changed = true;
        if (!C.seen) { C.list = [...C.items.values()]; C.seen = Math.max(0, ...C.list.map(m => m.s)); }    // в первый раз старое — не новое
      }
    } catch (e) {
      // панель не ответила — попробуем при следующем опросе
    } finally {
      C.busy = false;
    }
    if (changed) {
      C.list = [...C.items.values()].sort((a, b) => a.s - b.s || a.o - b.o);
      C.people = people();
      const n = fresh.skip ? 0 : fresh.filter(pass).length;
      if (n && (tab !== "chat" || !atBottom($("chatMsgs")))) C.unseen += n;
      render();
      card();
    } else if (tab === "chat") renderSend();
    badge();
    if (C.again) { C.again = false; poll(); }
  }
  function card(force) {            // карточка на «Обзоре»: последние сообщения в том же виде (17.10 убрана — пока её нет, ничего)
    if (!$("chat")) return;
    if (C.old) {                    // старая панель: строки лога как раньше, пока её не перезапустят
      setHtml("chat", (S && S.chat || []).slice(-30).reverse().map(c => `<div style="padding:3px 0"><span class="muted" style="font-size:var(--fs-s);margin-right:6px">${hm(c.ts)}</span>${esc(c.text)}</div>`).join("")
        || `<div class="empty">Сообщений нет</div>`);
      return;
    }
    const list = C.list.filter(m => m.kind === "msg").slice(-7), before = htmlCache.chat;
    setHtml("chat", list.length ? rows(list, true) : `<div class="empty">${C.loaded ? "Сообщений пока нет" : "Загрузка…"}</div>`);
    const box = $("chat");
    if (htmlCache.chat !== before || force) box.scrollTop = box.scrollHeight;     // к последнему — когда пришло новое или карточку открыли
  }
  function onTab() {
    C.stick = true;
    render();
    badge();
  }
  function setWho(k, toggle) {      // toggle: повторный щелчок по тому же участнику снимает выбор
    k = nz(k);
    C.who = toggle && k === C.who ? "" : k;
    C.shown = PAGE; C.stick = true;
    save(); render();
  }

  // Вкладка ленты и «Кому» — заодно (12.10: «выбираю чат деревни, пишу — а уходит в общий»): открыл чат посёлка —
  // пишешь в него; ушёл из него — снова «Всем в чат». И наоборот: выбрал в «Кому» чат посёлка — лента показывает его.
  function setTo(v) {
    const sel = $("chatTo");
    if (sel.value === v || ![...sel.options].some(o => o.value === v)) return;
    sel.value = v;
    try { localStorage.setItem("chatTo", v); } catch (e) {}
    renderSend();
  }

  // Ответ на строку бота (13.10: «маленькая кнопочка ответить на сообщение, чтобы не вводить имя нпс каждый раз»):
  // ↩ у сообщения бота ставит «Кому» на него лично (приказ hear), после отправки или ✕/Esc «Кому» становится прежним.
  // Строка не последняя у этого бота — спереди уходит короткая цитата, иначе он не поймёт, на что ответ.
  function replyQuote(r) {
    const i = C.list.findIndex(x => x.k === r.k);
    if (i < 0 || !C.list.slice(i + 1).some(x => x.kind === "msg" && x.ab === r.b && !x.own)) return "";
    const t = String((C.items.get(r.k) || {}).text || "").replace(/\s+/g, " ").trim();
    return t ? `В ответ на «${t.length > 70 ? t.slice(0, 70).trimEnd() + "…" : t}»: ` : "";
  }
  function renderReply() {
    if (C.reply && $("chatTo").value !== String(C.reply.b)) C.reply = null;      // «Кому» сменили — уже не ответ
    const r = C.reply, m = r && C.items.get(r.k), b = m && botById(r.b);
    if (!b) C.reply = null;
    $("chatReply").classList.toggle("hide", !b);
    if (!b) { setHtml("chatReply", ""); return; }
    const col = b.color || "#7aa2d6", q = replyQuote(r);
    $("chatReply").style.borderLeftColor = col;
    setHtml("chatReply", `<span class="ri" style="color:${col}">↩</span><div class="rbody">`
      + `<div class="rwho">Ответ лично: <span style="color:${col}">${esc(b.name)}</span></div><div class="rq">${esc(m.text)}</div>`
      + (q ? `<div class="rnote">После этой строки ${esc(b.name)} говорил${b.female ? "а" : ""} ещё — в начало уйдёт короткая цитата, чтобы было ясно, на что ответ</div>` : "")
      + `</div><button type="button" class="rx" data-unreply title="Не отвечать (Esc) — «Кому» станет прежним">✕</button>`);
  }
  function startReply(k) {
    const m = C.items.get(k), b = m && m.ab ? botById(m.ab) : null;
    if (!b) return;
    if (tab !== "chat") showTab("chat");
    const sel = $("chatTo"), v = String(b.id);
    if (![...sel.options].some(o => o.value === v)) { toast(`${b.name} нет в списке «Кому» — жителя убрали?`); return; }
    C.reply = { k, b: b.id, prev: C.reply ? C.reply.prev : sel.value };
    if (sel.value === v) renderSend(); else setTo(v);
    $("chatText").focus();
  }
  function stopReply(revert) {
    const r = C.reply;
    C.reply = null;
    if (r && revert && $("chatTo").value === String(r.b)) {
      let v = r.prev || "";
      if (v.startsWith("chat:") && C.f !== "room:" + v.slice(5)) v = "";      // лента ушла из чата посёлка — и «Кому» не туда
      setTo(v);
    }
    renderReply();
  }
  $("chatReply").onclick = e => { if (e.target.closest("[data-unreply]")) { stopReply(true); $("chatText").focus(); } };
  $("chatText").addEventListener("keydown", e => { if (e.key === "Escape" && C.reply) { e.preventDefault(); stopReply(true); } });
  $("chatSeg").onclick = e => {
    const b = e.target.closest("[data-f]");
    if (!b) return;
    C.f = b.dataset.f; C.shown = PAGE; C.stick = true; save(); render();
    if (C.f.startsWith("room:")) setTo("chat:" + C.f.slice(5));
    else if ($("chatTo").value.startsWith("chat:")) setTo("");
    $("chatText").focus();
  };
  $("chatWho").onchange = e => setWho(e.target.value, false);
  $("chatQ").oninput = e => { C.q = nz(e.target.value.trim()); C.shown = PAGE; C.stick = true; render(); };
  $("chatSys").onchange = e => { C.sys = e.target.checked; C.stick = true; save(); render(); };
  $("tab-chat").addEventListener("click", e => {
    const rp = e.target.closest("[data-reply]");
    if (rp) { startReply(rp.dataset.reply); return; }
    const w = e.target.closest("[data-who]");
    if (w) { setWho(w.dataset.who, true); return; }
    if (e.target.closest("[data-chatmore]")) { C.shown += PAGE; render(); }
  });
  $("chatMsgs").addEventListener("scroll", () => { C.bottom = atBottom($("chatMsgs")); if (C.bottom) markSeen(); pill(); });
  // окно сообщений меняет высоту (баннер сверху, размер окна): кто был внизу, остаётся внизу
  if (window.ResizeObserver) new ResizeObserver(() => { const box = $("chatMsgs"); if (C.bottom !== false) box.scrollTop = box.scrollHeight; }).observe($("chatMsgs"));
  $("chatNew").onclick = () => { const box = $("chatMsgs"); box.scrollTop = box.scrollHeight; markSeen(); pill(); };
  $("chatTo").onchange = () => {
    C.reply = null;                 // «Кому» выбрали сами — ответ на строку снят
    const v = $("chatTo").value;
    try { localStorage.setItem("chatTo", v); } catch (e) {}
    const f = v.startsWith("chat:") ? "room:" + v.slice(5) : C.f.startsWith("room:") ? "all" : C.f;
    if (f !== C.f) { C.f = f; C.shown = PAGE; C.stick = true; save(); render(); }
    renderSend(); $("chatText").focus();
  };
  $("chatFrom").oninput = () => renderSend();
  $("chatFrom").onchange = () => { try { localStorage.setItem("chatFrom", $("chatFrom").value.trim()); } catch (e) {} };
  $("chatForm").onsubmit = async e => {
    e.preventDefault();
    const text = $("chatText").value.trim(), to = $("chatTo").value, from = $("chatFrom").value.trim();
    if (!text || C.sending) return;
    const ann = to === "announce";
    if (!ann && from.length < 2) { toast("Укажите, от чьего имени написать"); $("chatFrom").focus(); return; }
    try { localStorage.setItem("chatTo", to); if (!ann) localStorage.setItem("chatFrom", from); } catch (err) {}
    C.sending = true;
    $("chatSend").textContent = "Отправляю…";
    renderSend();
    const place = to.startsWith("place:"), room = to.startsWith("chat:");
    const rp = C.reply && to === String(C.reply.b) ? C.reply : null, q = rp ? replyQuote(rp) : "";
    const said = q && q.length + text.length <= 500 ? q + text : text;
    const ok = await act("chatsay", { to: ann ? "announce" : place || room ? to : to ? +to : null, from, text: said });
    C.sending = false;
    $("chatSend").textContent = "Отправить";
    if (ok) {
      $("chatText").value = "";
      if (rp && C.reply === rp) stopReply(true);
      C.stick = true;
      // своё отправленное должно быть видно: фильтры, которые его скрыли бы, сбрасываются
      const b = to && !ann && !place && !room ? botById(+to) : null;
      const V2 = S && S.village, key = place ? to.slice(6) : null;
      const group = place ? C.bots.filter(x => { const v = placeOf(V2, x.id); return (v == null ? "base" : String(v)) === key; }) : [];
      // (в чат посёлка — своё сообщение в его же ленте: фильтр не сбрасывается на «Все», 12.10)
      const mine = { kind: "msg", own: 1, a: ann ? "Объявление" : from, ann: ann ? 1 : 0, text, ab: null, room: room ? to.slice(5) : undefined,
                     to: b ? [{ n: b.name, b: b.id, how: "panel" }] : group.map(x => ({ n: x.name, b: x.id, how: "panel" })) };
      if (!pass(mine)) { C.f = "all"; C.who = ""; C.q = ""; $("chatQ").value = ""; C.shown = PAGE; save(); }
    }
    renderSend();
    poll();
    $("chatText").focus();
  };
  if ($("chat")) $("chat").addEventListener("click", e => {          // карточка на «Обзоре»: ↩ у строки бота — ответ ему прямо из ленты чата
    const rp = e.target.closest("[data-reply]");
    if (rp) startReply(rp.dataset.reply); else showTab("chat");
  });
  document.addEventListener("click", e => { const g = e.target.closest("[data-gotab]"); if (g) showTab(g.dataset.gotab); });
  return { poll, card, onTab };
})();

// часть общей отрисовки (render() ядра) и запуск раздела
SEC.ready("chat", {
  init() { if (S) CHAT.poll(); },
});
