// Раздел «Сервер»: консоль, настройки мира и сервера, аккаунт Claude, моды.
// Разнесено из panel.html 28.11 (обзор панели № 15); порядок кусков прежний.
// ---------- консоль ----------
function lineClass(l) {
  if (l.src === "cmd") return "cmd";
  if (l.src === "panel") return "panel";
  if (/\[(Error|Fatal)\]|Exception/.test(l.text)) return "err";
  if (/^\s+at\s|^\s*--- End of/.test(l.text)) return "err";     // продолжение ошибки: строки «   at …» стека вызовов
  if (/\[Warning\]/.test(l.text)) return "warn";
  if (/ joins\.| disconnected/.test(l.text)) return "ev";
  if (/\[(VerboseDebug|Debug)\]/.test(l.text)) return "dim";
  return "";
}
function renderConsole(fresh) {
  const box = $("console"), stick = box.scrollTop + box.clientHeight >= box.scrollHeight - 30;
  const hide = $("hideNoise").checked;
  const add = (fresh ? fresh : lines).filter(l => !(hide && NOISE.test(l.text)));
  const html = add.map(l => `<div class="${lineClass(l)}">${esc(l.text)}</div>`).join("");
  if (fresh) box.insertAdjacentHTML("beforeend", html); else box.innerHTML = html;
  while (box.childElementCount > 1500) box.firstChild.remove();
  if (stick || !fresh) box.scrollTop = box.scrollHeight;
}

const lockedAttr = a => a.createOnly || a.code === "worldWidth" || a.code === "worldLength";
function worldRow(a, grouped) {     // grouped === true — строка под заголовком «Только при создании мира», своя метка не нужна
  const v = wcValue(a), locked = lockedAttr(a);
  const editable = !locked && SET.mode;
  const tags = [];
  if (locked && grouped !== true) tags.push(`<span class="tag lock">только при создании мира</span>`);
  else if (pendingOf("world", a.code) !== undefined) tags.push(`<span class="tag wait">при запуске</span>`);
  else if (SET.mode === "live" && v !== wcActive(a)) tags.push(`<span class="tag wait">после перезапуска</span>`);
  if (!locked && v !== norm(a.def)) tags.push(`<span class="tag chg">изменено</span>`);
  let ctl;
  if (a.type === "Bool") {
    ctl = `<label class="switch"><input type="checkbox" data-wc="${esc(a.code)}" ${v === "true" ? "checked" : ""} ${editable ? "" : "disabled"}><i></i>${v === "true" ? "Вкл." : "Выкл."}</label>`;
  } else {
    const vals = [...(a.values || [])], names = [...(a.names || [])];
    if (!vals.includes(v)) { vals.push(v); names.push(v + " (своё значение)"); }
    const curName = names[vals.indexOf(v)] || v;     // длинные варианты (темпоральные штормы) не влезают в поле — целиком в подсказке
    ctl = `<select data-wc="${esc(a.code)}" title="${esc(curName)}" ${editable ? "" : "disabled"}>${vals.map((x, i) =>
      `<option value="${esc(x)}" ${x === v ? "selected" : ""}>${esc(names[i])}</option>`).join("")}</select>`;
  }
  const back = editable && v !== norm(a.def) ? `<button class="small" data-wcdef="${esc(a.code)}" title="Вернуть значение по умолчанию">↺</button>` : "";
  return `<div class="setrow ${locked ? "locked" : ""}"><div><div class="nm">${esc(a.name)} ${tags.join("")}</div>
    ${a.desc ? `<div class="ds">${esc(plain(a.desc))}</div>` : ""}</div>
    <div class="ctl">${ctl}${back}<div class="def">по умолчанию: ${esc(optName(a, norm(a.def)))}</div></div></div>`;
}

function serverRow([key, name, kind, desc]) {
  const sv = SET.server || {}, live = SET.mode === "live", editable = !!SET.mode;
  const dis = editable ? "" : "disabled";
  const q = pendingOf("server", key);
  const val = q !== undefined ? q : norm(key === "Password" ? sv.HasPassword : sv[key]);
  const tags = [live ? `<span class="tag now">сразу</span>` : ""];
  if (q !== undefined) tags.push(`<span class="tag wait">при запуске</span>`);
  let ctl;
  if (kind === "bool") {
    ctl = `<label class="switch"><input type="checkbox" data-sc="${key}" ${val === "true" ? "checked" : ""} ${dis}><i></i>${val === "true" ? "Да" : "Нет"}</label>`;
  } else if (kind === "text" || kind === "int") {
    ctl = `<input type="${kind === "int" ? "number" : "text"}" id="sc-${key}" value="${esc(val)}" ${kind === "int" ? 'min="1" max="1000"' : 'maxlength="200"'} ${dis}>
      <button class="small" data-scsave="${key}" ${dis}>Сохранить</button>`;
  } else if (kind === "password") {
    ctl = `<span class="muted">${val === "true" ? "задан" : "не задан"}</span>
      <input type="password" id="sc-Password" placeholder="новый пароль" maxlength="64" autocomplete="new-password" ${dis}>
      <button class="small" data-scsave="Password" ${dis}>Задать</button>
      ${val === "true" ? `<button class="small warn" data-scclear="Password" ${dis}>Убрать</button>` : ""}`;
  } else if (kind === "whitelist") {
    const cur = (val || "default").toLowerCase();
    ctl = `<select data-sc="${key}" ${dis}>${WL.map(([v, n]) => `<option value="${v}" ${v === cur ? "selected" : ""}>${n}</option>`).join("")}</select>`;
  } else {
    const opts = kind === "afk" ? AFK.map(([v, n]) => [String(v), n]) : RADIUS.map(r => [String(r), `${r} чанков (≈ ${r * 32} блоков)`]);
    if (!opts.some(o => o[0] === val)) opts.push([val, val + (kind === "afk" ? " сек" : " чанков")]);
    ctl = `<select data-sc="${key}" ${dis}>${opts.map(([v, n]) => `<option value="${esc(v)}" ${v === val ? "selected" : ""}>${esc(n)}</option>`).join("")}</select>`;
  }
  return `<div class="setrow"><div><div class="nm">${esc(name)} ${tags.join("")}</div><div class="ds">${esc(desc)}</div></div>
    <div class="ctl">${ctl}</div></div>`;
}

function presetsView() {
  const cur = SET.defs.presets.find(p => p.code === SET.playStyle);
  const list = SET.defs.presets.filter(p => p.list === (cur ? cur.list : "survival"));
  return `<div class="sethint">Набор меняет сразу много настроек — перед применением покажу, что изменится. Генерацию мира наборы не трогают.</div>
    <div class="presets">${list.map(p => `<div class="preset ${p.code === SET.playStyle ? "cur" : ""}"><b>${esc(p.name)}</b>
      <div class="ds">${esc(plain(p.desc))}</div>
      ${p.code === SET.playStyle ? `<div class="muted" style="font-size:var(--fs-s)">с этим набором мир создавали</div>` : ""}
      <button data-preset="${esc(p.code)}" ${SET.mode ? "" : "disabled"}>Применить…</button></div>`).join("")}</div>`;
}

function renderSettings() {
  if (!SET) return;
  settingsBadge();
  const wait = waitingRestart(), pend = SET.pending.length;
  if (tab !== "settings") return;
  let bar, cls = "";
  if (!SET.available) {
    bar = "Панель ещё не знает настроек этого мира: запустите сервер — их сообщит мод claudebot.";
    cls = "warn";
  } else if (SET.mode === "live") {
    bar = wait.length ? `Изменено настроек мира: ${wait.length} (${esc(wait.map(a => a.name).join(", "))}). Они вступят в силу после перезапуска сервера.`
                      : "Сервер работает. Настройки мира вступают в силу после перезапуска, настройки сервера — сразу.";
    cls = wait.length ? "warn" : "";
  } else if (SET.mode === "queued") {
    bar = pend ? `Сервер выключен. Отложено изменений: ${pend} — мод применит их при запуске.`
               : "Сервер выключен. Изменения настроек мира применятся при запуске, настройки сервера пишутся в serverconfig.json.";
    cls = pend ? "warn" : "";
  } else {
    bar = SET.status === "starting" || SET.status === "stopping" ? "Сервер запускается или выключается — подождите."
        : "Настройки сейчас можно только смотреть: мод claudebot не отвечает. Он заработает после перезапуска сервера.";
    cls = "bad";
  }
  const canRestart = SET.mode === "live" && wait.length && S && S.canCmd;
  const delayText = $("delay").selectedOptions[0] ? $("delay").selectedOptions[0].text : "";
  setHtml("setBar", `<span>${bar}</span><span class="spacer"></span>${canRestart
    ? `<button class="go" id="setRestart" title="Задержку можно поменять в «Сервер → Управление»">Перезапустить сервер${delayText ? ` (${esc(delayText)})` : ""}</button>` : ""}`);

  const attrs = SET.defs.attrs.filter(a => !a.hidden);
  const cats = [];
  for (const a of attrs) if (!cats.some(c => c[0] === a.cat)) cats.push([a.cat, a.catName]);
  // пока настроек мира нет, запомненный раздел игры не сбрасывать — откроется, когда они придут
  if (SET.available && !["main", "server", "presets"].includes(setCat) && !cats.some(c => c[0] === setCat)) setCat = "main";
  const waitIn = cat => attrs.filter(a => a.cat === cat && (pendingOf("world", a.code) !== undefined || wait.includes(a))).length;
  const navBtn = (code, name, n) => `<button data-setcat="${esc(code)}" class="${setCat === code && !setQuery ? "on" : ""}" title="${esc(name)}${n ? ` — ещё не действует: ${n}` : ""}">`
    + `<span class="sn">${esc(name)}</span>${n ? `<span class="badge">${n}</span>` : ""}</button>`;
  // сверху то, что меняют чаще всего: подборка, сервер (название, пароль, белый список), наборы; под чертой — разделы игры
  const nav = [`<input type="text" id="setSearch" placeholder="Поиск настройки…" value="${esc(setQuery)}">`,
               navBtn("main", "★ Главное", 0), navBtn("server", "Сервер", SET.pending.filter(p => p.kind === "server").length),
               navBtn("presets", "Готовые наборы", 0), "<hr>",
               ...cats.map(([c, n]) => navBtn(c, n, waitIn(c)))];
  if (!document.activeElement || document.activeElement.id !== "setSearch") setHtml("setNav", nav.join(""));

  let h = "";
  if (!SET.available) {
    h = `<div class="empty">Нет данных о настройках.</div>`;
  } else if (setQuery) {
    const q = setQuery.toLowerCase();
    const found = attrs.filter(a => (a.name + " " + a.desc + " " + a.code).toLowerCase().includes(q));
    const srv = SERVER_ROWS.filter(r => (r[1] + " " + r[3]).toLowerCase().includes(q));
    h = found.map(worldRow).join("") + srv.map(serverRow).join("") || `<div class="empty">Ничего не нашлось</div>`;
  } else if (setCat === "main") {
    h = `<div class="sethint">Самое ходовое. <b>Хардкор</b> — «Жизни игрока» = 1; вещи после смерти — «Наказание за смерть».</div>`
      + MAIN_WORLD.map(attr).filter(Boolean).map(worldRow).join("") + serverRow(SERVER_ROWS.find(r => r[0] === "AllowPvP"));
  } else if (setCat === "presets") {
    h = presetsView();
  } else if (setCat === "server") {
    h = (SET.mode === "queued" ? `<div class="sethint">Сервер выключен: значения пишутся прямо в serverconfig.json и действуют с запуска.</div>` : "")
      + SERVER_ROWS.map(serverRow).join("");
  } else {
    // то, что можно менять, — сверху; заданное при создании мира — коротким списком под своим заголовком
    const list = attrs.filter(a => a.cat === setCat), fixed = list.filter(lockedAttr);
    h = list.filter(a => !lockedAttr(a)).map(worldRow).join("")
      + (fixed.length ? `<h3>Только при создании мира<span class="plain">— на готовом мире не меняются</span></h3>` + fixed.map(a => worldRow(a, true)).join("") : "");
  }
  setHtml("setList", h);
}

async function setWorld(values) {
  const ok = await act("settings", { kind: "world", values });
  await loadSettings();
  return ok;
}
async function setServer(values) {
  const ok = await act("settings", { kind: "server", values });
  await loadSettings();
  return ok;
}
function askPreset(code) {
  const p = SET.defs.presets.find(x => x.code === code);
  const changes = [];
  for (const [k, raw] of Object.entries(p.config || {})) {
    const a = attr(k);
    if (!a || a.createOnly || k === "worldWidth" || k === "worldLength") continue;
    const nv = norm(raw);
    if (nv !== wcValue(a)) changes.push([a, wcValue(a), nv]);
  }
  $("mTitle").textContent = `Набор «${p.name}»`;
  $("mBody").innerHTML = changes.length
    ? changes.map(([a, o, n]) => `<div><b>${esc(a.name)}</b>: ${esc(optName(a, o))} → <span style="color:var(--accent)">${esc(optName(a, n))}</span></div>`).join("")
    : `<div class="empty">Все настройки этого набора уже такие.</div>`;
  $("mOk").textContent = changes.length ? `Применить (${changes.length})` : "Закрыть";
  $("modal").classList.remove("hide");
  $("mOk").onclick = async () => {
    $("modal").classList.add("hide");
    if (changes.length) await setWorld(Object.fromEntries(changes.map(([a, , n]) => [a.code, n])));
  };
}

const setTab = $("tab-settings");
setTab.addEventListener("change", e => {
  const el = e.target;
  if (el.dataset.wc) setWorld({ [el.dataset.wc]: el.type === "checkbox" ? String(el.checked) : el.value });
  else if (el.dataset.sc) setServer({ [el.dataset.sc]: el.type === "checkbox" ? String(el.checked) : el.value });
});
setTab.addEventListener("input", e => {
  if (e.target.id === "setSearch") { setQuery = e.target.value.trim(); renderSettings(); }
});
setTab.addEventListener("keydown", e => {
  if (e.key === "Enter" && e.target.id && e.target.id.startsWith("sc-")) setTab.querySelector(`[data-scsave="${e.target.id.slice(3)}"]`)?.click();
});
setTab.addEventListener("click", async e => {
  const b = e.target.closest("button");
  if (!b) return;
  if (b.dataset.setcat) {
    setCat = b.dataset.setcat; setQuery = ""; htmlCache.setNav = null;     // и поле поиска очистится, даже если раздел тот же
    try { localStorage.setItem("setCat", setCat); } catch (err) {}
    renderSettings(); $("setList").scrollTop = 0;
  }
  if (b.dataset.wcdef) { const a = attr(b.dataset.wcdef); setWorld({ [a.code]: norm(a.def) }); }
  if (b.dataset.scsave) {
    const key = b.dataset.scsave, input = $("sc-" + key), v = input ? input.value.trim() : "";
    if (key === "Password" && !v) { toast("Введите новый пароль"); return; }
    setServer({ [key]: v }).then(ok => { if (ok && key === "Password") input.value = ""; });
  }
  if (b.dataset.scclear && await ask("Убрать пароль? На сервер сможет зайти любой, кто знает адрес.", { danger: true, yes: "Убрать пароль" })) setServer({ Password: "" });
  if (b.dataset.preset) askPreset(b.dataset.preset);
  if (b.id === "setRestart") {
    const d = +$("delay").value;
    if (await ask(`Перезапустить сервер${d ? " через " + dur(d) + " (игроки получат предупреждение)" : " сейчас"}?`, { danger: true, yes: "Перезапустить" })) act("restart", { delay: d });
  }
});
$("hideNoise").onchange = () => renderConsole();
$("errOnly").onchange = e => { const box = $("console"); box.classList.toggle("errs", e.target.checked); box.scrollTop = box.scrollHeight; };
$("fCmd").onsubmit = async e => {
  e.preventDefault();
  const t = $("cmdText").value.trim(); if (!t) return;
  if (/^\/?stop\b/.test(t) && !await ask("Выключить сервер?", { danger: true, yes: "Выключить" })) return;
  hist.unshift(t); hi = -1; $("cmdText").value = "";
  act("cmd", {text: t});
};
$("cmdText").onkeydown = e => {
  if (e.key === "ArrowUp" && hi < hist.length - 1) { $("cmdText").value = hist[++hi]; e.preventDefault(); }
  if (e.key === "ArrowDown") { hi = Math.max(-1, hi - 1); $("cmdText").value = hi < 0 ? "" : hist[hi]; e.preventDefault(); }
};

// ---------- «Аккаунт Claude»: вход и выход, главный аккаунт (/api/claude ← claudelogin.py) ----------
// Аккаунты одни на все серверы; запрос всегда отвечает главная панель. Состояние входа читается в фоне (checking) —
// пока читается, страница спрашивает снова; пока идёт вход (waiting) — раз в 2 секунды.
window.CLAUDEACC = {
  d: null, timer: null, typing: "",
  async load(refresh) {
    try { this.d = await fetch("/api/claude" + (refresh ? "?refresh=1" : "")).then(r => r.json()); } catch (e) { return; }
    this.render();
    this.again();
  },
  again() {
    clearTimeout(this.timer);
    const d = this.d || {};
    const waiting = (d.profiles || []).some(p => p.login && p.login.state === "waiting");
    if (waiting || d.checking) this.timer = setTimeout(() => this.load(), waiting ? 2000 : 1500);
  },
  async op(args) {
    try {
      const r = await fetch("/api/claude", { method: "POST", headers: { "Content-Type": "application/json", "X-Panel": "1" },
                                             body: JSON.stringify(args) }).then(r => r.json());
      if (r.error) toast(r.error); else if (r.info) toast(r.info, true);
      await this.load(true);
      return r;
    } catch (e) { toast("Панель не отвечает"); return { ok: false }; }
  },
  date(v) {
    if (v == null || v === "") return "";
    let t = typeof v === "number" ? (v < 1e11 ? v * 1000 : v) : Date.parse(v);
    if (!t || isNaN(t)) return "";
    return new Date(t).toLocaleDateString("ru-RU", { day: "numeric", month: "long" });
  },
  render() {
    const d = this.d;
    if (!d || !d.ok) return;
    const box = $("claudeList");
    const keep = box.querySelector("[data-clcode]");                // недописанный код не стираем перерисовкой
    if (keep) this.typing = keep.value;
    const hm = t => new Date(t * 1000).toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" });
    const rows = d.profiles.map(p => {
      const lg = p.login, waiting = lg && lg.state === "waiting";
      const bits = [];
      if (p.system) bits.push("системный вход этого ПК");
      if (p.loggedIn) {
        if (p.email) bits.push(esc(p.email));
        if (p.plan) bits.push(esc(p.plan));
        const ex = this.date(p.expires);
        if (ex) bits.push("вход до " + ex);
      } else bits.push(p.known ? "не вошли" : "читаю…");
      if (p.limitedUntil) bits.push("лимит до " + hm(p.limitedUntil));
      const n = esc(p.name);
      const btns = [];
      if (!p.loggedIn && p.known && !waiting) btns.push(`<button class="small go" data-cl="login" data-n="${n}">Войти</button>`);
      if (p.loggedIn && !p.system) btns.push(`<button class="small" data-cl="logout" data-n="${n}" title="Выйти из аккаунта в этой папке входа">Выйти</button>`);
      if (p.loggedIn && !p.active) btns.push(`<button class="small go" data-cl="use" data-n="${n}">Сделать главным</button>`);
      if (!p.active && !p.system) btns.push(`<button class="small" data-cl="remove" data-n="${n}" title="Убрать из списка; папка входа остаётся на диске">Убрать</button>`);
      let wait = "";
      if (waiting) {
        const link = lg.url ? `<a href="${esc(lg.url)}" target="_blank" rel="noopener">открыть страницу</a>` : "ссылка ещё не пришла";
        wait = `<div class="wait">В браузере открылась страница входа claude.ai — войдите в нужный аккаунт. Не открылась — ${link}.
          <div class="codebox"><input type="text" data-clcode="${n}" placeholder="Если сайт показал код — вставьте сюда" value="${esc(this.typing)}">
            <button class="small go" data-cl="code" data-n="${n}">Отправить</button>
            <button class="small warn" data-cl="cancel" data-n="${n}">Отмена</button></div></div>`;
      } else if (lg && lg.state === "failed") {
        wait = `<div class="wait muted">Вход не удался: ${esc((lg.lines || []).slice(-2).join(" · "))}</div>`;
      }
      return `<div class="clrow"><div class="top"><div class="who"><b>${n}</b>
          ${p.active ? `<span class="tag now">главный</span>` : ""}
          <div class="sub">${bits.join(" · ")}</div></div>${btns.join("")}</div>${wait}</div>`;
    }).join("");
    const nocli = d.cli === false ? `<div class="clrow"><div class="wait">Не найдена программа Claude Code (claude). Установите Claude Code или приложение Claude для компьютера и нажмите ⟳.</div></div>` : "";
    const html = nocli + rows;
    if (box.dataset.html !== html) {
      box.dataset.html = html;
      box.innerHTML = html;
    }
  },
};
$("bClaudeRef").onclick = () => CLAUDEACC.load(true);
$("bClaudeNew").onclick = async () => {
  const name = (await askText("Короткое имя нового аккаунта (латиницей: буквы a–z, цифры, дефис):", "second") || "").trim().toLowerCase();
  if (!name) return;
  const r = await CLAUDEACC.op({ op: "add", name });
  if (r && r.ok) CLAUDEACC.op({ op: "login", name });
};
$("claudeList").addEventListener("click", async e => {
  const b = e.target.closest("[data-cl]");
  if (!b) return;
  const op = b.dataset.cl, name = b.dataset.n;
  if (op === "logout" && !await ask(`Выйти из аккаунта «${name}»? Агенты перестанут работать на его подписке.`, { danger: true, yes: "Выйти" })) return;
  if (op === "remove" && !await ask(`Убрать аккаунт «${name}» из списка? Папка входа останется на диске.`)) return;
  if (op === "code") {
    const inp = $("claudeList").querySelector(`[data-clcode="${name}"]`);
    const code = inp ? inp.value.trim() : "";
    if (!code) return toast("Впишите код со страницы входа");
    CLAUDEACC.typing = "";
    return CLAUDEACC.op({ op, name, code });
  }
  if (op === "login" || op === "cancel") CLAUDEACC.typing = "";
  CLAUDEACC.op({ op, name });
});
CLAUDEACC.load();

// ---------- «Сервер → Моды» (10.11): моды выбранного сервера (/api/mods ← servermods.py) ----------
// Выключить — мод уходит в <данные>\Mods-off (сервер её не видит), убрать — в Mods-archive (не удаляется). Наш claudebot
// не выключается и не убирается. Сервер видит изменения только после перезапуска — панель сама его не перезапускает.
window.MODS = {
  d: null,
  async load() {
    try { this.d = await fetch("/api/mods").then(r => r.json()); } catch (e) { return; }
    this.render();
  },
  async op(args) {
    try {
      const r = await fetch("/api/mods", { method: "POST", headers: { "Content-Type": "application/json", "X-Panel": "1" },
                                           body: JSON.stringify(args) }).then(r => r.json());
      if (r.error) toast(r.error); else if (r.info) toast(r.info, true);
      await this.load();
      return r;
    } catch (e) { toast("Панель не отвечает"); return { error: "нет ответа" }; }
  },
  row(m, off) {
    const tags = [m.ours ? `<span class="tag ours">наш мод</span>` : "", m.sideWord ? `<span class="tag">${m.sideWord}</span>` : "",
                  m.kind === "folder" ? `<span class="tag">папка</span>` : "", m.error ? `<span class="tag bad">${esc(m.error)}</span>` : ""].join(" ");
    const btns = m.ours ? `<span class="muted" title="Без него не будет жителей; обновляется выкатом мода">всегда включён</span>`
      : (off ? `<button class="small go" data-modop="on" data-file="${esc(m.file)}">Включить</button>`
             : `<button class="small" data-modop="off" data-file="${esc(m.file)}" title="Перенести в Mods-off — сервер его не загрузит">Выключить</button>`)
        + `<button class="small warn" data-modop="remove" data-file="${esc(m.file)}" title="Перенести в Mods-archive — не удаляется">В архив</button>`;
    return `<div class="modrow ${off ? "off" : ""}"><div class="who"><b>${esc(m.name)}</b> ${m.version ? `<span class="muted">${esc(m.version)}</span>` : ""} ${tags}
      <div class="sub">${esc(m.file)}${m.modid && m.modid !== m.name ? " · " + esc(m.modid) : ""}</div></div>${btns}</div>`;
  },
  render() {
    const d = this.d;
    if (!d || !d.ok) return;
    $("modsCount").textContent = d.mods.length;
    const run = d.status && d.status !== "stopped";
    const notes = [];
    if (run) notes.push("Сервер работает: включение, выключение и новые моды он увидит только после перезапуска. Панель сама его не перезапускает.");
    if (!d.ownInPaths) notes.push("Внимание: папки модов этого сервера нет в ModPaths его serverconfig.json — моды отсюда он не загрузит.");
    if (d.otherPaths.length) notes.push("Сервер берёт моды ещё и из: " + d.otherPaths.map(esc).join(", "));
    $("modsNote").className = "modsnote" + (notes.length ? " warn" : "");
    $("modsNote").innerHTML = notes.length ? notes.join("<br>") : "Папка модов сервера: " + esc(d.folder);
    let h = d.mods.map(m => this.row(m, false)).join("") || `<div class="empty">Модов нет</div>`;
    if (d.off.length) h += `<h3>Выключены (Mods-off)</h3>` + d.off.map(m => this.row(m, true)).join("");
    if ($("modsList").innerHTML !== h) $("modsList").innerHTML = h;
    $("modsPlayer").innerHTML = d.player.length ? d.player.map(m => `<div class="modrow"><div class="who"><b>${esc(m.name)}</b> <span class="muted">${esc(m.version)}</span>
        ${m.sideWord ? `<span class="tag">${m.sideWord}</span>` : ""}<div class="sub">${esc(m.file)}</div></div>
        <button class="small" data-modop="player" data-file="${esc(m.file)}" title="Скопировать на этот сервер">Добавить</button></div>`).join("")
      : `<div class="empty">Все моды оттуда уже здесь, или там пусто</div>`;
    $("modsGame").textContent = d.game.join(", ") || "—";
  },
};
$("bModsRefresh").onclick = () => MODS.load();
$("tab-mods").addEventListener("click", async e => {
  const b = e.target.closest("[data-modop]");
  if (!b) return;
  const op = b.dataset.modop, file = b.dataset.file;
  if (op === "remove" && !await ask(`Убрать мод ${file} в архив (папка Mods-archive сервера)?`, { danger: true, yes: "Убрать" })) return;
  b.disabled = true;
  MODS.op({ op, file });
});
$("bModsUpload").onclick = () => {
  const f = $("modsFile").files[0];
  if (!f) return toast("Выберите zip-файл мода");
  const rd = new FileReader();
  rd.onload = async () => {
    const b64 = String(rd.result).split(",")[1] || "";
    const r = await MODS.op({ op: "upload", name: f.name, b64 });
    if (r && r.ok) $("modsFile").value = "";
  };
  rd.readAsDataURL(f);
};
if (tab === "mods") MODS.load();

// часть общей отрисовки (render() ядра) и запуск раздела
SEC.ready("srv", {
  init() { renderConsole(); renderSettings(); },
  render({ s, st, owned, canCmd, nobody, dis }) {
    // Сервер
    const memText = s.mem ? (s.mem > 1024 ? (s.mem / 1024).toFixed(1) + " ГБ" : s.mem + " МБ") : "";
    const how = st === "stopped" || st === "starting" || st === "stopping" ? ""
      : owned ? "запущен из панели" : canCmd ? "через мод claudebot" : "запущен не из панели · только смотрю";
    const up = st !== "stopped" && s.started ? "аптайм " + dur(s.now - s.started) : "";
    const parts = [how, up, st !== "stopped" && memText ? "память " + memText : ""].filter(Boolean);
    setHtml("srvState", `<div class="statline srvstate ${st === "external" && canCmd ? "running" : esc(st)}"><span class="dot"></span>`
      + `<b>${esc(st === "external" ? "Работает" : ST[st] || st)}</b>${parts.length ? `<span>· ${esc(parts.join(" · "))}</span>` : ""}</div>`);
    // панель присылает только 15 последних копий — столько и пишем, а не «всего 15»
    const bkMax = s.backups.length >= 15;
    $("bkCount").textContent = bkMax ? s.backups.length + " последних" : s.backups.length;
    $("bkCount").title = bkMax ? `Показаны ${s.backups.length} последних копий, все — в папке «копии»` : "";
    // кто сделал копию — по имени файла: игра (/genbackup) пишет «мир-2026-10-08_10-35-29», панель при выключенном сервере — «мир - panel 2026-10-10 20-50»
    const BK = {
      panel: ["панель", "now", "Файл мира, скопированный панелью при выключенном сервере"],
      game: ["игровая", "chg", "Сделана игрой: кнопкой «Сделать копию» на работающем сервере или командой /genbackup"],
      hand: ["вручную", "lock", "Сделана вручную или скриптом, например перед обновлением мода"],
    };
    const bkOf = b => {
      const n = b.name.replace(/\.vcdbs$/i, "");
      let m = n.match(/^(.*) - panel \d{4}-\d\d-\d\d \d\d-\d\d$/);
      if (m) return { w: m[1], rest: "", k: "panel" };
      m = n.match(/^(.*?)-\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d$/);
      if (m || b.kind === "игровая") return { w: m ? m[1] : "", rest: m ? "" : n, k: "game" };
      m = n.match(/^(.*?) - (.+)$/);
      const stampless = t => t.replace(/ \d{4}-\d\d-\d\d \d\d-\d\d(-\d\d)?$/, "");     // время и так в первой колонке
      return m ? { w: m[1], rest: stampless(m[2]), k: "hand" } : { w: "", rest: n, k: "hand" };
    };
    // Подписи копий, вписанные при выкате по-английски, — по-русски: известные подписи целиком, остальное — по словам
    // (полное имя файла — в подсказке строки). Новые выкаты подписывают копию по-русски (dev/deploy_mod.py --label).
    const BK_PHRASES = {
      "autopilot 4b2fb5d7": "автопилот 4b2fb5d7", "b2 bot1 layout and as-player default plus b1 dead code": "раскладка жителя 1, «житель как игрок» по умолчанию, чистка мёртвого кода",
      "sights": "прицелы", "a gate two high opened whole e435": "ворота в две клетки открываются целиком (e435)", "anvil": "наковальня",
      "attack players livestock, hostile mobs switch": "нападение на игроков и скот, переключатель враждебных мобов", "ave farming+feeding": "земледелие и кормление",
      "bags unwear swap give e458 + goto e451 e454 + smelt e448": "сумки: снять и обменять, передача (e458), ходьба (e451 e454), плавка (e448)",
      "before church": "перед церковью", "before church removal": "перед сносом церкви", "before cliff village": "перед деревней на скале", "before smooth road": "перед ровной дорогой",
      "before storm-massacre": "перед бойней в бурю", "bots on the map as the player figure (strelki)": "жители на карте фигурой игрока (стрелки)",
      "charcoal pits up to 11x11x11": "угольные ямы до 11×11×11", "cleanup- no nicks or other projects in comments": "чистка: без ников и чужих проектов в комментариях",
      "dark village lands before r3 storehouse fire": "перед пожаром склада (r3)", "durable tree felling, optional leaf pruning and bounded collection": "прочная валка деревьев, обрезка листвы по желанию, ограниченный сбор",
      "e289 low ceiling step and pickup reach": "низкий потолок, ступень, дальность подбора (e289)", "e349 apiary eyes": "глаза у пасеки (e349)", "e405 fisher faces the bobber": "рыбак смотрит на поплавок (e405)",
      "e425 e426 animals look, slaughter with the cleaver": "осмотр животных, забой тесаком (e425 e426)", "e427 stone path steps + berry bushes": "каменная тропа со ступенями и ягодные кусты (e427)",
      "e430 черты черенков в сумке, drop slot= trait=": "черты черенков в сумке, бросок из ячейки (e430)", "e439 descend cave": "спуск в пещеру (e439)",
      "e441 e442 e443 rope, elk way, ground": "верёвка, путь лося, земля (e441 e442 e443)", "e444 e445 плавка как у игрока, остаток руды в craft (eng-plavka)": "плавка как у игрока, остаток руды в ремесле (e444 e445)",
      "e446 goto steps + smelt": "ходьба по ступеням и плавка (e446)", "e455 seq no-path stop, dig equipfor": "остановка цепочки без пути, копание с нужным инструментом (e455)",
      "e464 bloomery sites in grass": "места сыродутных печей в траве (e464)", "e469 hammer from store": "молот со склада (e469)", "e469 hand beside helve": "рука у рукояти молота (e469)", "e471 vein": "жила (e471)",
      "e472-e479 shchup i stanciya": "щуп и станция (e472–e479)", "edge guard": "охрана края", "eng-luk bow sling spear + eng-olen ride": "лук, праща, копьё и верховая езда на олене",
      "eng-voda swimming": "плавание в воде", "fish": "рыба", "fishing by the water's size and worms for bait (e347)": "рыбалка по размеру воды и черви на наживку (e347)",
      "fishing open water around e461": "рыбалка на открытой воде (e461)", "fishing winter e461 e462 e463": "зимняя рыбалка (e461 e462 e463)", "give": "передача вещей", "give no path": "передача: нет пути",
      "glina eyes load": "глина: глаза и загрузка", "goto e454 far goal under land": "ходьба к дальней цели под землёй (e454)", "ironworks mikhail": "железоделательная мастерская",
      "items in the panel as in the game, bot items by mouse": "вещи в панели как в игре, вещи жителей — мышью", "keep things": "хранить вещи",
      "kitchen fire under tree crowns + no trees by fires": "костёр кухни под кронами, без деревьев у костров", "main 10.11": "ветка main от 10.11", "map marks": "метки на карте", "map marks instant": "метки на карте сразу",
      "miner in a narrow gallery": "шахтёр в узком штреке", "orchards": "сады", "out of a pocket e391": "из кармана (e391)", "pachka 25.10": "пачка 25.10",
      "pen gate first when the goal is in a pen e435": "сначала ворота загона, когда цель в загоне (e435)", "pen gates and the rope e435": "ворота загона и верёвка (e435)", "permadeath switch": "переключатель пермасмерти",
      "probe station": "станция проб", "probe station stone": "станция проб: камень", "resident combat": "бой жителей", "riding gear by places, saddlebags": "упряжь по местам, седельные сумки",
      "road": "дорога", "road cut": "дорожная выемка", "road cuts": "дорожные выемки", "road face": "торец дороги", "road passage": "проход дороги", "road survey and fill": "разметка и засыпка дороги", "routes": "маршруты",
      "signpost path obstacle": "указатель, тропа, препятствие", "smelt": "плавка", "snow is no box for the path search, the body steps 1.35": "снег — не ящик для поиска пути, тело шагает на 1,35",
      "soul 21.10": "душа 21.10", "soul body 2": "душа и тело 2", "soul senses eyes notices": "душа: чувства, глаза, замечания", "spusk descend doors mine": "спуск: шахта и двери",
      "spusk2 descend ledovaya unstuck tp portal": "спуск 2: ледовая, вывод из застревания, перенос, портал", "spusk3 unstuck toward descend tool": "спуск 3: вывод из застревания к спуску, инструмент",
      "starosta derevnya": "староста деревни", "takedown": "снос", "through a flock at the pen gate e435": "через стадо у ворот загона (e435)", "trees n and e191": "деревья (n и e191)",
      "trunks of two cells (e366 e385)": "стволы в две клетки (e366 e385)", "vector road": "векторная дорога", "vein": "жила", "walk progress along the way + goto next to a solid goal": "ход по пути и ходьба к цели рядом с твёрдым блоком",
      "walking pack r3": "пакет ходьбы r3", "whole tools and power quenching": "целые инструменты и закалка", "zashchita oborona": "защита, оборона", "zima drifts crowns": "зима: сугробы и кроны",
      "zima loose snow": "зима: рыхлый снег", "zone survey loads its place": "обзор зоны подгружает своё место", "2026-11-28-b2-bot1": "раскладка жителя 1 (28.11)", "2026-11-28-no-roles": "без ролей (28.11)",
      "old-proba-2026-11-11": "старая «Проба» (11.11)", "village.json.before-roles-removal-2026-11-17": "деревни перед удалением ролей (17.11)", "mod-2026-11-17-deals-gift": "мод 17.11: подарки в сделках", "mod-2026-11-17-easy-pack": "мод 17.11: лёгкий пакет",
      "before-port-village-2026-11-17": "перед портовой деревней (17.11)", "island-move-2026-11-26": "перенос на остров (26.11)",
    };
    const BK_WORDS = { road: "дорога", path: "тропа", descend: "спуск", pen: "загон", gate: "ворота", gates: "ворота", goto: "ходьба", smelt: "плавка", steps: "ступени", give: "передача", goal: "цель", map: "карта", soul: "душа",
      fishing: "рыбалка", fish: "рыба", stone: "камень", rope: "верёвка", snow: "снег", switch: "переключатель", body: "тело", unstuck: "вывод из застревания", vein: "жила", marks: "отметки", tree: "дерево", trees: "деревья",
      probe: "проба", station: "станция", items: "вещи", player: "игрок", players: "игроки", bushes: "кусты", cave: "пещера", animals: "животные", store: "склад", bags: "сумки", fire: "огонь", water: "вода",
      bow: "лук", spear: "копьё", orchards: "сады", and: "и", in: "в", no: "без", by: "по", as: "как", to: "к", for: "для", plus: "плюс", default: "по умолчанию", code: "код", build: "стройка", tests: "тесты",
      mod: "мод", update: "обновление", takedown: "снос", combat: "бой", resident: "жителей", with: "с", from: "из" };
    const BK_DROP = new Set(["the", "a", "of"]);
    const ruBackup = t => {
      if (!/[A-Za-z]{3}/.test(t)) return t;                       // уже по-русски
      const m = t.match(/^before claudebot (.*)$/i), body = (m ? m[1] : t).trim(), key = body.toLowerCase();
      let ru = BK_PHRASES[key];
      let d = !ru && key.match(/^(deploy|mod|hang)-(\d{4})-(\d\d)-(\d\d)-(\d\d)(\d\d)$/);
      if (d) ru = `${{ deploy: "выкат", mod: "мод", hang: "зависание" }[d[1]]} ${d[4]}.${d[3]} ${d[5]}:${d[6]}`;
      if (!ru && (d = key.match(/^hang-(\d\d)(\d\d)-(\d\d)(\d\d)\d\d$/))) ru = `зависание ${d[2]}.${d[1]} ${d[3]}:${d[4]}`;
      if (!ru && (d = key.match(/^(yakushi-install|before-yakushi)-(\d{4})(\d\d)(\d\d)-(\d\d)(\d\d)/))) ru = `${d[1] === "before-yakushi" ? "перед установкой" : "установка"} новой версии игры ${d[4]}.${d[3]} ${d[5]}:${d[6]}`;
      if (!ru && (d = key.match(/^bloom-hand-(\d{4})-(\d\d)-(\d\d)-(\d\d)(\d\d)$/))) ru = `крица в руке ${d[3]}.${d[2]} ${d[4]}:${d[5]}`;
      if (!ru) ru = body.split(/(\s+)/).map(w => { const k = w.toLowerCase(); return BK_DROP.has(k) ? "" : Object.prototype.hasOwnProperty.call(BK_WORDS, k) ? BK_WORDS[k] : w; }).join("").replace(/\s{2,}/g, " ").trim();
      return m ? "перед выкатом: " + ru : ru;
    };
    const bks = s.backups.map(b => [b, bkOf(b)]), wn = {};
    for (const [, x] of bks) if (x.w) wn[x.w] = (wn[x.w] || 0) + 1;
    const world = Object.keys(wn).sort((a, b) => wn[b] - wn[a])[0];        // имя мира в начале копий — не повторять
    setHtml("backups", bks.length ? bks.map(([b, x]) => {
      const k = BK[x.k], nm = x.w && x.w !== world ? x.w + (x.rest ? " - " + x.rest : "") : x.rest;
      return `<div class="bk" title="${esc(b.name)}"><span class="t">${when(b.ts)}</span><span class="nm">${esc(ruBackup(nm))}</span>`
        + `<span class="rt"><span class="tag ${k[1]}" title="${esc(k[2])}">${esc(k[0])}</span>${size(b.size)}</span></div>`;
    }).join("") : `<div class="empty">Копий нет</div>`);
    setHtml("info", [
      ["Игровой порт", s.port], ["PID процесса", s.pid ?? "—"], ["Запущен", s.started ? when(s.started) : "—"],
      ["Папка сервера", s.data],
      ["Мод claudebot", st === "stopped" ? "сервер выключен" : s.live && s.npcMod ? "работает" + (s.mod.ver ? ", версия моста " + s.mod.ver : "")
        : s.live ? "работает, жители не отвечают" : s.npcMod ? "жители отвечают, мост панели — нет" : "не отвечает"],
      ["Перенос предметов", s.mod.ok ? "доступен" : s.live ? "нужен мод claudebot поновее" : "—"],
      ["Карта мира", s.map.ok ? "обновлена " + when(s.map.updated) : "не найдена"],
    ].map(([k, v]) => `<span>${k}</span><span>${esc(v)}</span>`).join(""));
  },
});
