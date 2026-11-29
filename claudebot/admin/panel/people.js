// Раздел «Жители»: карточки, сводка, поселения, смотритель, расход, окно «Новый житель», библиотека построек.
// Разнесено из panel.html 28.11 (обзор панели № 15); порядок кусков прежний.
function npcRow(n, ctx) {
  return `<div class="player ${M.sel === n.sel ? "sel" : ""}" data-sel="${esc(n.sel)}">${avatar(n.name, false, true, botColor(n.botId))}
    <div class="grow"><div class="name">${esc(n.name)} <span class="tag npc">житель</span></div>
    <div class="meta">${ctx === "map" ? coords(n) : esc(npcDoing(n))}</div></div></div>`;
}
function botAwayRow(b) {
  return `<div class="player off ${M.sel === b.sel ? "sel" : ""}" data-sel="${esc(b.sel)}">${avatar(b.name || "?", false, true, b.color)}
    <div class="grow"><div class="name">${esc(b.name)} <span class="tag npc">житель</span></div>
    <div class="meta">${b.removing ? "удаляется" : b.dead ? `💀 ${b.female ? "погибла" : "погиб"} · ${esc(deadWords(b).cause)}` : "не в мире"}</div></div></div>`;
}
// Общие переключатели: подпись — состояние («🧠 Агенты: выключены»), щелчок меняет его (включение — с вопросом).
// label — своя подпись кнопки, когда переключатель стоит внутри строки текста.
function brainsSwitch(label) {
  const on = !!(S.brains && S.brains.on), asleep = on && !!S.brains.asleep;
  // asleep: сервер выключен — служба держит агентов спящими и будит их вместе с сервером (10.11)
  return `<button class="small bsw ${on ? "on" : ""}" data-brains="${on ? 0 : 1}" title="Агенты — маленькие Claude, которые думают за жителей с мозгом «свой агент» и тратят лимиты подписки Claude.${asleep ? " Сейчас сервер выключен: агенты спят и не тратят подписку, проснутся вместе с сервером." : ""} Щёлкните, чтобы ${on ? "выключить" : "включить"}">${label || `🧠 Агенты: ${asleep ? "спят (сервер выключен)" : on ? "включены" : "выключены"}`}</button>`;
}
function mindsSwitch(label) {     // характер жителей (claudebot/mind.py): нужды, мысли, настроение, отношения
  const on = !!S.mindsOn;
  return `<button class="small bsw ${on ? "on" : ""}" data-minds="${on ? 0 : 1}" title="Характер жителей: нужды, мысли, настроение и отношения к соседям. Нейросеть не тратится. Щёлкните, чтобы ${on ? "выключить" : "включить"}">${label || `❤ Характер: ${on ? "включён" : "выключен"}`}</button>`;
}
// Правило, заданное при выключенном сервере (claudebots/panel-rules.json): панель отдаст его моду при запуске
function rulePend(key) {
  return (S.npcRulesPending || []).includes(key) ? `<span class="pend" title="Задано при выключенном сервере — применится при его запуске">⏳</span>` : "";
}
function rulePendTip(key) { return (S.npcRulesPending || []).includes(key) ? "Задано при выключенном сервере — применится при его запуске. " : ""; }
function hungerSwitch() {        // 25.10: расход еды всех жителей разом (мод: bots.json «hungerScale»; у игроков свой, мировой)
  const v = S.npcHunger || 1, t = String(Math.round(v * 100) / 100).replace(".", ",");
  return `<button class="small bsw ${v !== 1 ? "on" : ""}" data-npchunger="${v}" title="${rulePendTip("hungerScale")}Как быстро голодают все жители: 1 — как игрок, 0,25 — в 4 раза медленнее. Игроков не касается. Щёлкните, чтобы изменить">🍖 Еда жителей: ×${t}${rulePend("hungerScale")}</button>`;
}
function warySwitch() {    // 26.11: жители «настороже» (claudebots/wary.json: wary.py, мод Wary.cs)
  const on = !!S.npcWary;
  return `<button class="small bsw ${on ? "on" : ""}" data-wary="${on ? 0 : 1}" title="${on
    ? "Жители настороже: с чужими сдержанны, просьбу игрока взвешивают (могут отказать, поторговаться, отложить); вора, драчуна и того, кого не терпят, гонят кулаками, соседи помогают; не у места появления мира. Щёлкните, чтобы выключить"
    : "Жители открытые, как прежде. Щёлкните, чтобы включить настороженность: сдержанность с чужими, отказы, вражда к обидчикам"}">🛡 Настороже: ${on ? "вкл" : "выкл"}</button>`;
}
function permadeathSwitch() {    // 21.11: смерть жителя насовсем (мод Permadeath.cs: bots.json «permadeath»)
  const on = !!S.npcPermadeath;
  return `<button class="small bsw ${on ? "on" : ""}" data-permadeath="${on ? 0 : 1}" title="${rulePendTip("permadeath")}${on
    ? "Пермасмерть включена: погибший житель не возрождается, его запись о смерти — в карточке. Щёлкните, чтобы выключить (уже погибшие останутся погибшими, их можно оживить в карточке)"
    : "Пермасмерть выключена: погибший житель возрождается через 10 секунд, как сейчас. Щёлкните, чтобы включить"}">☠ Пермасмерть: ${on ? "вкл" : "выкл"}${rulePend("permadeath")}</button>`;
}
function hostileSwitch() {       // 22.11: жители для мира — игроки: звери, спавн, подгрузка (мод: AsPlayer.cs)
  const on = !!S.npcHostile, why = S.npcHostileWhy || "";
  return `<button class="small bsw ${on ? "on" : ""}" data-npchostile="${on ? 0 : 1}" title="${rulePendTip("hostileToBots")}${why ? "Сейчас не работает: " + esc(why) + ". " : ""}Жители для мира — игроки: хищники и чудища идут на них сами, кабан и баран кидаются на подошедшего, дичь убегает; вокруг деревень, как вокруг игрока, появляются новые звери, чудища и разломы, в бурю тоже. Мест на сервере жители не занимают. Включено по умолчанию. Выключено — звери бьют жителей только в ответ и вокруг них не появляются. Щёлкните, чтобы ${on ? "выключить" : "включить"}">⚔ Мобы на жителей: ${on ? "да" : "нет"}${why ? " (не работает)" : ""}${rulePend("hostileToBots")}</button>`;
}
function npcList() {
  if (!S.npcMod) return "";
  const rows = (S.bots || []).map(b => { const n = npcOf(b.id); return n ? npcRow(n, "players") : botAwayRow(b); }).join("");
  return `<div class="listhead">Жители</div>` + rows + `<div class="npcadd"><button class="small" data-botnew>＋ Новый житель</button>${brainsSwitch()}${mindsSwitch()}${hungerSwitch()}${hostileSwitch()}${permadeathSwitch()}${warySwitch()}</div>`;
}

// Кто думает за бота: свой маленький агент, Claude в окне приложения или никто.
function brainModelLabel(model) {
  return ({ haiku: "Haiku", sonnet: "Sonnet", opus: "Opus" })[model] || model || "Haiku";
}
function brainLine(b) {
  if (!b) return "";
  if (b.brain === "agent") return `им управляет свой агент (${esc(brainModelLabel(b.model))})`;
  if (b.brain === "session") return "им управляет оператор в отдельном чате";
  return "им никто не управляет";
}
const BRAIN_ST = { idle: "ждёт, когда к нему обратятся", thinking: "думает…", error: "последний ход не удался",
  limit: "сделал много ходов за час и отдыхает", login: "консольный Claude не вошёл в аккаунт", "no-cli": "консольный Claude не найден",
  budget: "агенты дошли до потолка расхода — отвечает только игрокам", memory: "сжимает свою память" };
// Память агента (brains.py, 12.10): насколько заполнена его сессия и сколько раз он её сжимал.
function brainMemory(st) {
  const m = st && st.memory;
  if (!m || !m.on) return "";
  const k = v => Math.round((v || 0) / 1000) + " тыс.";
  return `память ${k(m.ctx)} из ${k(m.limit)}` + (m.squeezes ? `, сжата ${m.squeezes} раз` : "");
}
// Строка «Управления» в карточке бота: значок · текст (длинное — в подсказке) · кнопки справа.
function npcLine(icon, body, tools = "", tip = "", cls = "") {
  return `<div class="nline ${cls}"${tip ? ` title="${esc(tip)}"` : ""}><span class="ic">${icon}</span><div class="nt">${body}</div>${tools ? `<div class="nb">${tools}</div>` : ""}</div>`;
}
function brainBox(b) {        // кто думает за бота — одной строкой, подробности в подсказке
  const SELF = "«стоп», «за мной», «иди сюда», «жди»";
  if (b.brain === "session") return npcLine("🧠", `Оператор в отдельном чате <span class="muted">— маленький агент не вызывается</span>`, "",
    "Решения принимает назначенный оператор (Claude или Codex). Эта настройка сама не запускает и не передаёт чат. У жителя деревни распорядок может продолжать работать без нейросети, пока включён его исполнитель.");
  if (b.brain !== "agent") return npcLine("🧠", `Без мозга <span class="muted">— только ${SELF}</span>`, "",
    `У жителя нет «мозга»: он выполняет только короткие просьбы в чате — ${SELF}. Сменить — «⚙ Настроить».`);
  const B = S.brains || {}, who = `Свой агент (${esc(brainModelLabel(b.model))})`;
  if (!B.on) return npcLine("🧠", `${who}: <b>агенты выключены</b> <span class="muted">— пока только ${SELF}</span>`, brainsSwitch("Включить агентов"),
    `Агенты выключены, поэтому житель делает только то, что умеет сам: ${SELF}. Переключатель «🧠 Агенты» — в «Правилах жителей» слева, под списком.`);
  if (B.asleep) return npcLine("🧠", `${who}: <span class="muted">спит — сервер выключен</span>`, "",
    "Сервер выключен: агенты спят и проснутся, когда он заработает.");
  if (!B.cli) return npcLine("🧠", `${who}: консольный Claude не найден — агентам нечем думать`, "", "На этом компьютере не нашёлся консольный Claude.", "err");
  if (B.loggedIn === false) return npcLine("🧠", `${who}: консольный Claude не вошёл в аккаунт`, "",
    "Войдите один раз (команда входа есть в чате с Claude), и агенты заработают.", "err");
  const st = (B.bots || {})[b.id];
  if (!st) return npcLine("🧠", `${who}: запускается…`);
  const last = st.last, bad = st.error && st.state === "error";
  const sub = last ? `${hm(last.t)} — ${esc(last.result || "")}` : "Ходов ещё не было: агента будит обращение в чате по имени.";
  const mem = brainMemory(st);
  return npcLine("🧠", `${who}: <b>${esc(BRAIN_ST[st.state] || st.state)}</b> <span class="muted">· ходов за час ${st.turnsHour}, всего ${st.turns}${mem ? " · " + esc(mem) : ""}</span>
    <div class="meta one">${sub}</div>${bad ? `<div class="meta one err">${esc(st.error)}</div>` : ""}`, "",
    (last ? `Последний ход, ${hm(last.t)}: ${last.result || ""}` : "") + (bad ? `\nОшибка: ${st.error}` : ""), bad ? "err" : "");
}

// Read-only diagnostics: only figures actually reported by the runner, never an account balance.
// inCard: под «Управлением» во вкладке «Главное» — строки мозга и распорядка там уже есть, второй раз их не рисуем
function brainMonitor(b, inCard) {
  const B = S.brains || {}, st = (B.bots || {})[b.id] || {}, last = st.last;
  const number = v => typeof v === "number" && Number.isFinite(v) && v >= 0 ? v.toLocaleString("ru-RU") : "—";
  const stat = (name, value, tip = "") => `<div class="brainstat"${tip ? ` title="${esc(tip)}"` : ""}><span class="muted">${esc(name)}</span><b>${esc(value)}</b></div>`;
  let h = inCard ? "" : `<div class="nctl">${brainBox(b)}</div>`;
  if (st.routine && !inCard) h += `<h4>Работа без нейросети</h4><div class="braintrace">${routineLine(b.id) || "Распорядок подключён"}</div>`;
  h += `<p class="muted">Ходьбу и игровые действия выполняет мод. Распорядок и характер ведутся кодом; нейросеть нужна для разговоров и отдельных решений.</p>`;
  if (b.brain === "agent") h += `<div class="brainstats">`
    + stat("Ходов за последний час", number(st.turnsHour), "Счётчик текущего запуска исполнителя; после перезапуска начинает считать заново.")
    + stat("Ходов в сохранённой памяти", number(st.turns))
    + stat("Событий ждут решения", number(st.waiting))
    + (st.memory && st.memory.on ? stat("Память агента", brainMemory(st), "Свои прошлые ходы житель помнит, пока память меньше предела; "
      + "почти полную он сам сжимает: давнее уходит, главное остаётся (memory.md в его папке).")
      + stat("Ходов в этой памяти", number(st.memory.turns)) : "") + `</div>`;
  if (st.pollError) h += `<h4>Ошибка исполнителя</h4><div class="braintrace bad">${esc(st.pollError)}</div>`;
  if (!last) return h + `<div class="empty">${b.brain === "agent" ? "В этом запуске ещё нет отчёта о ходе. Расход появится после ответа агента." : "Отчёта маленького агента нет. Переписку оператора панель не измеряет."}</div>`;
  const cost = typeof last.cost === "number" && Number.isFinite(last.cost) && last.cost >= 0
    ? "$" + last.cost.toLocaleString("en-US", { minimumFractionDigits: 4, maximumFractionDigits: 6 }) : "—";
  const timeLabel = last.t ? new Date(last.t * 1000).toLocaleString("ru-RU") : "время не указано";
  h += `<h4>Последний завершённый ход · ${esc(timeLabel)}</h4>`;
  h += `<div class="brainstats">` + stat("Модель этого хода", last.model ? brainModelLabel(last.model) : "—")
    + stat("Результат", last.ok === true ? "Завершён" : last.ok === false ? "Ошибка" : "Не указан")
    + stat("Время, секунд", number(last.sec)) + stat("Шагов в ходе", number(last.steps))
    + stat("Оценка по ценам API", cost) + `</div>`;
  h += `<p class="muted">Сумма — оценка этого хода, которую вернул Claude CLI по ценам API. Она не показывает списание денег с подписки или остаток пятичасового лимита. «—» означает, что данных нет.</p>`;
  const tokens = last.tokens || {};
  if (Object.values(tokens).some(v => typeof v === "number" && Number.isFinite(v))) h += `<h4>Токены последнего хода</h4><div class="brainstats">`
    + stat("Вход", number(tokens.input_tokens)) + stat("Ответ", number(tokens.output_tokens))
    + stat("Прочитано из кэша", number(tokens.cache_read_input_tokens))
    + stat("Записано в кэш", number(tokens.cache_creation_input_tokens)) + `</div>`;
  if (Array.isArray(last.trigger) && last.trigger.length) h += `<h4>Что разбудило агента</h4><div class="braintrace">${esc(last.trigger.join("\n"))}</div>`;
  if (last.result) h += `<h4>Отчёт агента</h4><div class="braintrace">${esc(String(last.result))}</div>`;
  if (last.retryAt && last.ok === false) h += `<p class="bad">В последнем отчёте повтор назначен на ${esc(last.retryAt)}. Это план на момент ошибки.</p>`;
  if (Array.isArray(last.denied) && last.denied.length) h += `<h4>Команды, отклонённые исполнителем</h4><div class="braintrace">${esc(last.denied.join("\n"))}</div>`;
  return h;
}

// Жизнь без дела: прогулки по своей зоне (её рисуют на карте двумя щелчками) и цвет строк в чате.
function swatches(cur, attrs) {
  return BOT_COLORS.map(c => `<button class="sw ${c === cur ? "on" : ""}" style="background:${c}" ${attrs(c)} title="${c}"></button>`).join("");
}
function lifeBox(b) {         // две строки «Управления»: прогулки (зона, вкл/выкл) и цвет в чате
  const z = b.zone, off = b.wander === false, dis = S.npcMod ? "" : "disabled";
  const text = off ? `Без дела стоит на месте <span class="muted">— прогулки выключены</span>`
    : z ? `Гуляет в своей зоне ${z[2] - z[0] + 1}×${z[3] - z[1] + 1} м <span class="muted">— когда рядом игроки</span>`
    : `Гуляет у места последней работы <span class="muted">— зона не задана</span>`;
  const tools = `<button class="small" data-botzone="${b.id}" ${dis} title="${z ? "Задать зону заново" : "Задать зону"}: два щелчка по карте — два угла">Зона на карте</button>`
    + (z ? `<button class="small" data-botzoneclear="${b.id}" ${dis} title="Убрать зону: гулять у места последней работы">✕ зона</button>` : "")
    + `<button class="small" data-botwander="${b.id}" data-on="${off ? 1 : 0}" ${dis}>${off ? "Включить прогулки" : "Выключить прогулки"}</button>`;
  return npcLine(off ? "🧍" : "🚶", text, tools, "Без дела житель гуляет, только когда рядом есть игроки; любое обращение или приказ прогулку прерывают.")
    + npcLine("🎨", `Цвет в чате <span class="swrow">${swatches(b.color, c => `data-botcolor="${b.id}" data-col="${c}" ${dis}`)}<input type="color" value="${b.color || "#7aa2d6"}" data-botcolorpick="${b.id}" ${dis} title="Свой цвет"></span>`,
      "", "Этим цветом строки жителя видны в чате игры и в панели");
}
// Шапка карточки бота: в мире — карта, переставить, стоп (если занят), написать, настроить; не в мире — поставить на карте.
function npcHeadButtons(b, n) {
  const talk = `<button data-talkto="${b.id}" title="Чат с этим жителем: строка уйдёт лично ему">💬 Написать</button>`;
  const edit = `<button data-botedit="${b.id}" title="Имя, характер, кем себя считает, где живёт, кто управляет, цвет, внешность">⚙ Настроить</button>`;
  if (!S.npcMod) return talk + edit;
  if (b.dead) return S.npcMod ? `<button class="go" data-botrevive="${b.id}" title="Оживить: житель встанет там, где возрождается игрок; запись о смерти сохранится">↺ Оживить</button>` : "";
  if (!n) return (b.removing ? "" : `<button class="go" data-npcplace="${b.id}" title="Щёлкните потом по карте, где ему появиться">▶ Поставить на карте</button>`) + talk + edit;
  return `<button data-onmap="${esc(n.sel)}" title="Карта мира: следить за жителем">🗺 На карте</button>`
    + `<button data-npcplace="${b.id}" title="Щёлкните потом по карте, куда его перенести">⤳ Переставить</button>`
    + (n.task ? `<button data-npcstop="${b.id}" title="Остановить текущее дело">■ Стоп</button>` : "") + talk + edit;
}
// «Управление» в карточке бота: мозг, распорядок, прогулки, цвет, где он сейчас; внизу отдельно — убрать из мира и удалить.
// «Деревня живёт» в «Управлении» бота: участвует ли, модель агента, распорядок; что Life сделает дальше и почему ждёт.
function lifeLine(b) {
  const L = S.life, x = L && L.available ? (L.bots || {})[String(b.id)] : null;
  if (!x) return "";
  const w = x.want || {}, her = b.female ? "её" : "его", set = v => esc(JSON.stringify(v));
  const P = (L.places || {})[x.place] || {}, pn = `«${P.name === "база игрока" ? "без деревни" : P.name || "деревня"}»`;     // одно имя месту (обзор № 8)
  const mode = P.on === true ? `${pn} живёт` : P.on === false ? `${pn} выключена` : `${pn}: ручной режим — Life пока ничего не делает`;
  if (!w.on) return npcLine("🌿", `Не участвует <span class="muted">— при включении ${esc(pn)} Life ${her} не трогает (агент, распорядок и место — как настроите сами); при выключении ${b.female ? "она уходит" : "он уходит"} из мира со всеми</span>`,
    `<button class="small" data-lifebot="${b.id}" data-lifeset="${set({ on: true })}" title="Пусть «Деревня живёт» ведёт ${her}: выводит в мир, держит агента и распорядок">Участвует</button>`,
    `Исключён(а) из жизни места: при включении ${pn} панель не ставит и не перенастраивает этого жителя; выключение уводит из мира всех жителей места`);
  if (x.hand) return npcLine("🌿", `Оставлен${b.female ? "а" : ""} вручную <span class="muted">— ${esc(x.hand)}; Life ${her} не трогает до следующего включения ${esc(pn)}</span>`,
    `<button class="small" data-lifebot="${b.id}" data-lifeset="${set({ on: true })}" title="Вернуть в жизнь места сейчас: в мир у центра, агент и распорядок">Вернуть</button>`,
    `После включения ${pn} ${b.female ? "её" : "его"} поменяли вручную (кнопкой или командой) — панель не спорит. Следующее включение места или «Вернуть» снова ведёт ${her}.`);
  const model = m => `<button data-lifebot="${b.id}" data-lifeset="${set({ model: m })}" class="${w.model === m ? "on" : ""}" title="Модель агента">${brainModelLabel(m)}</button>`;
  const now = x.next ? `дальше: ${esc(x.next)}` : x.wait ? `ждёт: ${esc(x.wait)}` : P.on === true ? "всё как велено" : P.on === false ? "выключен" + (b.female ? "а" : "") : "";
  const sub = [now, x.fail ? `<span class="err">не вышло: ${esc(x.fail)}</span>` : ""].filter(Boolean).join(" · ");
  const rtNow = x.routine !== false;        // как есть сейчас (routine.json), а не как велено: 12.10 у Клода было «вкл», а он стоял
  return npcLine("🌿", `Участвует в жизни места <span class="muted">(${esc(mode)})</span>${sub ? `<div class="meta one">${sub}</div>` : ""}`,
    (P.on === true ? `<span class="segs">${model("haiku")}${model("sonnet")}</span>` : "")
    + `<button class="small ${rtNow ? "on" : ""}" data-lifebot="${b.id}" data-lifeset="${set({ routine: !rtNow, apply: true })}" title="Распорядок — обычная работа без нейросети. Сейчас ${rtNow ? "включён" : "выключен"}; щёлкните — ${rtNow ? "выключить" : "включить"} сразу">распорядок: ${rtNow ? "вкл" : "выкл"}</button>`
    + `<button class="small" data-lifebot="${b.id}" data-lifeset="${set({ on: false })}" title="«Деревня живёт» больше не будет трогать ${her}: всё останется как есть">Не участвует</button>`,
    `Пока ${pn} живёт, панель держит жителя в мире с агентом (выбранной моделью) и распорядком; выпал из мира — вернёт к центру. Выключатель места — в «Жители → Поселения».`);
}
function agoWord(t) {            // «5 мин», «3 ч», «2 д» назад — по часам страницы (S.now)
  const s = Math.max(0, (S.now || Date.now() / 1000) - (+t || 0));
  return s < 3600 ? Math.max(1, Math.round(s / 60)) + " мин" : s < 86400 ? Math.round(s / 3600) + " ч" : Math.round(s / 86400) + " д";
}
// Что бот поставил себе сам: дела агента (todo add — claudebots/N/brain/todo.json), «занят» с доски, его нужды и просьбы.
function errandsOf(id) {
  const V = S.village, out = [];
  if (!V) return out;
  id = String(id);
  for (const i of (V.todo || {})[id] || [])
    out.push({ kind: "todo", text: `№${i.id} ${i.text}`, who: i.for || "", t: i.t, del: { kind: "todo", id: i.id },
               tip: "дело, которое агент записал себе (todo add)" });
  const m = (V.members || {})[id] || {};
  if (m.doing) out.push({ kind: "doing", text: m.doing, t: m.doingAt, del: { kind: "doing" }, tip: "чем занят по своим словам (village doing)" });
  for (const p of vilPlaces(V)) {
    for (const n of p.needs || []) if (String(n.bot) === id && !n.done)
      out.push({ kind: "need", text: `нужда №${n.id}: ${n.what || n.text || ""}`, t: n.at, del: { kind: "need", id: n.id },
                 tip: "нужда, которую житель записал на доску места" });
    for (const w of p.wants || []) if (String(w.for) === id && !w.done)
      out.push({ kind: "want", text: `просит у соседей: ${itemRu(w.item)} ×${w.n}${w.why ? " (" + ruText(w.why) + ")" : ""}`, t: w.at,
                 del: { kind: "want", item: w.item }, tip: "просьба к соседям (распорядок или агент)" });
  }
  return out;
}
const ERRAND_ICON = { todo: "📝", doing: "⏳", need: "📌", want: "🤝" };
function errandsLine(b) {
  const E = errandsOf(b.id);
  if (!S.village) return "";
  if (!E.length) return npcLine("📝", `<span class="muted">Своих дел сейчас нет</span>`, "",
    "Здесь — дела, которые житель поставил себе сам: записанные агентом (todo add), «занят…» с доски, его нужды и просьбы к соседям. Дела старше 4 ч снимаются сами.");
  return npcLine("📝", `Свои дела <span class="muted">(${E.length})</span><div class="errands">${E.map(e =>
    `<div title="${esc(e.tip)}"><button class="small plain errdel" data-errdel="${esc(JSON.stringify(Object.assign({ bot: b.id }, e.del)))}" data-errtext="${esc(e.text)}" title="Снять это дело: житель увидит в дневнике, что его снял админ">✕</button>`
    + `${ERRAND_ICON[e.kind]} ${ruLogHtml(e.text)}${e.who ? ` <span class="muted">— для ${esc(e.who)}</span>` : ""}${e.t ? ` <span class="muted">· ${agoWord(e.t)} назад</span>` : ""}</div>`).join("")}</div>`,
    "", "Дела, которые житель поставил себе сам: 📝 записанные агентом (todo add; старше 4 ч снимаются сами), ⏳ «занят…» с доски, 📌 его нужды на доске, 🤝 просьбы к соседям. ✕ — снять (житель увидит это в дневнике).");
}
function deadControls(b) {      // карточка погибшего насовсем (пермасмерть, 21.11): запись о смерти, оживить, удалить
  const w = deadWords(b), x = b.dead || {}, k = x.killer || {};
  let h = npcLine("💀", `<b>${b.female ? "Погибла" : "Погиб"}</b> — ${esc(w.cause)}<div class="meta one">${esc(w.when)}${w.date ? " · в игре: " + esc(w.date) : ""} · ${esc(w.where)}${w.village ? " · деревня «" + esc(w.village) + "»" : ""}</div>`
    + (k.player || k.name ? `<div class="meta one">${k.player ? "убил игрок " + esc(k.player) : "убил: " + esc(k.name)}${x.weapon ? " (" + esc(x.weapon) + ")" : ""}</div>` : ""),
    "", "Пермасмерть: житель не возрождается. Вещи остались на земле там, где он погиб, — их подберёт тот, кто наткнётся. Соседям никто не сообщал. Запись — claudebots/" + b.id + "/dead.json");
  h += npcLine("ℹ", `<span class="muted">Агент ${b.female ? "её" : "его"} больше не просыпается, в деревне ${b.female ? "её" : "его"} нет среди живых, брони и просьбы сняты. Новый житель — «＋ Новый житель».</span>`);
  const danger = S.npcMod || S.status === "stopped" ? `<div class="danger">${S.npcMod ? `<button data-botrevive="${b.id}" title="Оживить (решение админа): житель встанет там, где возрождается игрок, вернётся в свою деревню; запись о смерти сохранится как dead-время.json">↺ Оживить</button>` : ""}
    <span class="spacer"></span><button class="warn" data-botdel="${b.id}" title="Убрать из списка жителей насовсем; тело исчезнет, запись dead.json в его папке останется">🗑 Удалить из списка</button></div>` : "";
  return `<div class="nctl">${h}</div>${danger}`;
}
function npcControls(b) {
  if (b.dead) return deadControls(b);
  const n = npcOf(b.id), rl = routineLine(b.id), r1 = v => Math.round((v || 0) * 10) / 10;
  let h = brainBox(b) + lifeLine(b) + (rl ? npcLine("📋", rl, "", "Распорядок: обычная работа жителя по его линии работы и этапу деревни, без нейросети (ролей нет)") : "") + errandsLine(b) + lifeBox(b);
  const srvOff = S.status === "stopped";     // (11.11: без сервера бота видно, его можно переселить и удалить)
  if (!S.npcMod && srvOff) h += npcLine(b.removing ? "⌛" : "⏻", `<span class="muted">${b.removing ? "Будет удалён при запуске сервера."
    : "Сервер выключен: поставить, двигать и настраивать жителя нельзя. Переселить в другую деревню — «где живёт» в «Поселениях», удалить — кнопкой ниже (закончится при запуске сервера)."}</span>`);
  else if (!S.npcMod) h += npcLine("⚠", `<span class="muted">Мод жителей не отвечает — ставить, двигать и настраивать жителя сейчас нельзя.</span>`, "", "", "err");
  else if (n) h += npcLine("📍", `<span class="muted">${coords(n)} · ❤ ${r1(n.hp)} из ${r1(n.hpMax)}${n.satMax ? ` · 🍖 ${Math.round(100 * (n.sat || 0) / n.satMax)}%` : ""}${n.alone ? " · рядом нет игроков" : ""}</span>`,
    "", n.alone ? "Рядом нет игроков, но житель всё равно ходит и работает" : "");
  else h += npcLine(b.removing ? "⌛" : "📍", `<span class="muted">${b.removing ? "Удаляется — исчезнет, когда загрузится его участок."
    : b.female ? "Сейчас не в мире, вещи при ней. Поставьте её кнопкой «▶ Поставить на карте» вверху."
    : "Сейчас не в мире, вещи при нём. Поставьте его кнопкой «▶ Поставить на карте» вверху."}</span>`);
  const danger = S.npcMod || (srvOff && !b.removing) ? `<div class="danger">${n && S.npcMod ? `<button data-npcremove="${b.id}" title="Житель уйдёт из мира вместе со своими вещами, как игрок, который вышел из игры; когда его поставят снова, всё будет при нём">⏏ Убрать из мира</button>` : ""}
    <span class="spacer"></span><button class="warn" data-botdel="${b.id}" title="Насовсем: житель исчезнет из мира и из списка, его вещи останутся на земле">🗑 Удалить жителя</button></div>` : "";
  return `<div class="nctl">${h}</div>${danger}`;
}
// ---------- НПС → Боты: инструменты под списком ботов (пакет 2) ----------
function renderBotTools() {       // число жителей, «＋ Новый» (только с модом), «Правила жителей» — всегда (обзор № 7)
  const all = S.bots || [], inWorld = all.filter(b => npcOf(b.id)).length, gone = all.filter(b => b.removing).length;
  $("botCount").textContent = all.length;
  $("botCount").title = `в мире ${inWorld} из ${all.length}` + (gone ? `, удаляется ${gone}` : "");
  $("botNew").classList.toggle("hide", !S.npcMod);
  const pend = (S.npcRulesPending || []).length;
  $("rulesNote").textContent = pend ? `· ⏳ ${pend} — при запуске` : S.npcMod ? "" : "· применятся при запуске";
  $("rulesNote").title = S.npcMod ? "" : "Сервер выключен: голод, мобы и пермасмерть мод получит при запуске; агенты, характер и «настороже» — сразу (это файлы)";
  setHtml("botTools", brainsSwitch() + mindsSwitch() + hungerSwitch() + hostileSwitch() + permadeathSwitch() + warySwitch());
}
// этапы деревни (claudebot/routine.py) и строка распорядка жителя: что он делает сам, без нейросети
const VSTAGES = { 1: "каменные инструменты", 2: "запасы и огонь", 3: "хижины", 4: "порядок и ремёсла", 5: "обжитая деревня" };
function routineLine(id) {
  const r = (((S.brains || {}).bots || {})[String(id)] || {}).routine;
  if (!r) return "";
  if (r.paused) return `<div class="meta muted">${r.on === false ? "распорядок выключен" : "распорядок на паузе"}</div>`;
  const now = r.job || r.current;
  return `<div class="meta">распорядок: ${now ? esc(ruText(ruCoords(now))) : "ждёт"}${r.aside && r.aside.length ? ` <span class="muted">· отложено: ${esc(r.aside.map(ruDeed).join(", "))}</span>` : ""}${r.last ? ` <span class="muted">· ${ruLogHtml(r.last, 90)}</span>` : ""}</div>`;
}
// характер жителя (claudebot/mind.py): строка — настроение и нужды; по щелчку открывается карточка бота (НПС → Боты)
const SLOTRU = { sleep: "сон", work: "работа", joy: "досуг", any: "любое" };
function moodColor(v) { return v < 20 ? "var(--red)" : v < 35 ? "#d08a4a" : v < 65 ? "var(--accent)" : "var(--green)"; }
function needColor(v) { return v < 0.1 ? "var(--red)" : v < 0.3 ? "#d08a4a" : "var(--green)"; }
function mindBlock(id) {
  const m = (S.minds || {})[String(id)];
  if (!m || m.mood == null) return "";
  const needs = m.needs.filter(n => n.v != null).map(n =>
    `<span>${esc(n.label.toLowerCase())} ${Math.round(n.v * 100)}%<span class="bar"><i style="width:${Math.round(n.v * 100)}%;background:${needColor(n.v)}"></i></span></span>`).join("");
  return `<div class="mind"><div class="msum" data-mindopen="${id}" title="Нужды, мысли, работы и расписание — в карточке жителя (щёлкните)">
    <span>▸</span><span class="mood" style="color:${moodColor(m.mood)}">настроение ${Math.round(m.mood)}</span><span>${esc(m.word || "")}</span>${needs}</div></div>`;
}
function portrait(id) {
  const b = botOf(+id), n = npcOf(+id);
  const img = n && n.look ? `<img src="/api/figure?uid=${encodeURIComponent(n.uid)}&k=${n.look}" alt="" draggable="false" onerror="this.remove()">` : "";
  return `<div class="cport">${img || avatar((b && b.name) || "?", true, true, b && b.color)}</div>`;
}
// Окно персонажа и сумка бота (как у игроков): вкладка «Игроки» и «Снаряжение» во «Жителях».
function npcGear(p) {
  if (!p.inv) return `<div class="empty">Вещи жителя ещё не пришли от мода.</div>`;
  const range = (a, b) => Array.from({ length: Math.max(0, b - a) }, (_, i) => a + i);
  const slots = (inv, idx, cols, optOf = () => ({})) =>
    `<div class="inv" style="--cols:${cols}">${idx.map(i => slotHtml(p, inv, i, optOf(i))).join("")}</div>`;
  const figure = p.look ? `<img src="/api/figure?uid=${encodeURIComponent(p.uid)}&k=${p.look}" alt="" draggable="false" onerror="this.remove()">` : "";
  const charWin = p.inv.character ? `<div class="gw"><h3>${esc(p.name)}</h3>
    <div class="charwin">
      <div class="ccol">${ARMOR.map(([i, ph, row]) => slotHtml(p, "character", i, { ph, row })).join("")}</div>
      <div class="ccol">${LEFT.map(([i, ph]) => slotHtml(p, "character", i, { ph })).join("")}</div>
      <div class="figure">${figure}</div>
      <div class="ccol">${RIGHT.map(([i, ph]) => slotHtml(p, "character", i, { ph })).join("")}</div>
    </div></div>` : "";
  const bag = p.inv.backpack || { size: 0, slots: [] }, cells = range(BAGS, bag.size);
  const used = bag.slots.filter(x => x.i >= BAGS).length;
  // Надетые сумки (14.10): места 0–3 «рюкзака» мода — 4 места под сумки, как у игрока; сколько мест даёт
  // каждая и сумка целиком — p.bags (admin_panel.py ← claudebot/efficiency.capacity, тот же счёт видят агенты в status).
  const B = p.bags, worn = B && B.worn ? B.worn : [];
  const wornAt = i => worn.find(w => w.i === i);
  const plc = n => n + " " + (n % 10 === 1 && n % 100 !== 11 ? "место" : n % 10 >= 2 && n % 10 <= 4 && !(n % 100 >= 12 && n % 100 <= 14) ? "места" : "мест");
  const holders = slots("backpack", range(0, BAGS), BAGS, i => {
    const w = wornAt(i);
    return { ph: "basket", plus: w && w.places ? "+" + w.places : "",
             tip: w ? (w.places ? `даёт ${plc(w.places)} в сумке` : "сколько мест даёт — неизвестно") + (w.only ? ` (${w.only}; у жителя — обычные места)` : "") : "" };
  });
  const kinds = [];                     // одинаковые вместе: «Ручная корзина из рогоза ×3 по +3»
  worn.forEach(w => { const k = kinds.find(x => x.code === w.code); k ? k.n++ : kinds.push({ code: w.code, name: w.game || w.name, places: w.places, n: 1 }); });
  const sum = B ? `<div class="bagsum">надето сумок: <b>${worn.length} из ${BAGS}</b>${kinds.length
      ? " — " + kinds.map(k => `${esc(k.name)}${k.n > 1 ? " ×" + k.n + " по" : ""} <b>+${k.places || "?"}</b>`).join(", ") : " — ни одной"}<br>
    в сумке <b>${plc(B.cap)}</b> = ${B.base} своих${worn.map(w => " + " + (w.places || "?")).join("")}${B.holders
      ? ` · свободно мест под сумки: ${B.holders}` : " · все места под сумки заняты"}</div>` : "";
  const invWin = `<div class="gw grow"><h3>Сумка <span>занято ${used} из ${cells.length}</span></h3>
    <div class="hud bags">
      <div><div class="invname">Надетые сумки и рюкзаки</div>${holders}</div>${sum}
    </div>
    ${slots("backpack", cells, 8)}
    <div class="hud">
      <div><div class="invname">Левая рука</div>${slots("hotbar", [OFFHAND], 1, () => ({ ph: "offhand" }))}</div>
      <div><div class="invname">Правая рука</div>${slots("hotbar", [0], 1)}</div>
    </div>
    <div class="hint" title="Мод переложит предмет или поменяет местами, если слот принимает такой предмет; рюкзак снимется, только если без него вещи поместятся в сумке.">Перетаскивайте предметы мышью — как в инвентаре игрока.</div>
  </div>`;
  return `<div class="gwrow">${charWin}${invWin}</div>`;
}
// var, а не const: showTab может вызвать render до этой строки (вкладка, запомненная с прошлого раза)
var PPL = (() => {
  // view — вид «Сводки» (про всех жителей), tab — вкладка карточки жителя (28.11, обзор № 9: шесть вместо десяти)
  const st = { sel: null, view: "help", tab: "main", brush: "work", paint: null, pending: {}, wpend: {}, npend: {} };
  const OLDTAB = { ctl: "main", brain: "main", soul: "soul", life: "deeds", rt: "deeds", needs: "feel", char: "feel", social: "feel", gear: "gear", log: "log" };
  try {       // v:3 — шесть вкладок; сохранённое прежде (v:2) переводится на новые
    const s = JSON.parse(localStorage.getItem("ppl") || "{}");
    if ((s.v === 2 || s.v === 3) && s.view && s.view !== "inspect") st.view = s.view;
    if (s.v === 3 && s.tab) st.tab = s.tab; else if (s.v === 2 && s.tab) st.tab = OLDTAB[s.tab] || "main";
    if (s.sel != null) st.sel = s.sel;
  } catch (e) {}
  const save = () => { try { localStorage.setItem("ppl", JSON.stringify({ v: 3, view: st.view, tab: st.tab, sel: st.sel })); } catch (e) {} };
  const mindOf = id => (S.minds || {})[String(id)];
  const bots = () => S.bots || [];                                   // список и карточка — все, и те, что удаляются
  const working = () => bots().filter(b => !b.removing && !b.dead);            // «Работы» и «Расписание» — без них
  const actOf = b => b.removing ? { icon: "⌛", text: "удаляется", who: "" }
    : b.dead ? { icon: "💀", text: (b.female ? "погибла" : "погиб") + " — " + deadWords(b).cause, who: "" } : activityOf(b.id);
  const memberOf = id => ((S.village || {}).members || {})[String(id)] || {};
  // ролей нет (28.11): «кем себя считает» — слова жителя, ролевая игра; ничего не ограничивают
  const callingOf = id => String(memberOf(id).calling || "").trim();
  const villager = id => memberOf(id).village != null;
  const pct = v => Math.round((v || 0) * 100);
  const num = v => String(v).replace(".", ",");      // 5.5 → «5,5»
  const offNote = id => !S.mindsOn
    ? `<div class="empty offnote">Характер жителей выключен. ${mindsSwitch("Включить характер")} — и здесь будут нужды, мысли и часы работы.</div>`
    : id != null && !npcOf(+id) ? `<div class="empty">Житель сейчас не в мире: нужды и мысли идут, пока он стоит в игре.</div>`
    : `<div class="empty">Характер ещё считается — подождите 10 секунд.</div>`;

  // беды жителей (attentionRows): все строки про жителей и по боту — для метки в списке и полосы в карточке
  let help = [];
  const helpOf = id => help.filter(r => r.bot === id && r.tone !== "grey");
  function colon(b) {
    const m = mindOf(b.id), a = actOf(b), n = npcOf(b.id), mood = m && m.mood != null, hp = helpOf(b.id);
    const tip = `${b.name}: ${a.text}${a.who ? " (" + a.who + ")" : ""}${mood ? "\nнастроение " + Math.round(m.mood) + " — " + m.word : ""}`
      + (hp.length ? "\n⚠ " + hp.map(r => r.text).join("\n⚠ ") : "");
    return `<div class="colon ${st.sel === b.id ? "on" : ""} ${n ? "" : "away"}" data-pplsel="${b.id}" title="${esc(tip)}">
      ${portrait(b.id)}<div class="cname" style="color:${b.color || "inherit"}">${esc(b.name)}${hp.length ? `<span class="cwarn">⚠${hp.length > 1 ? hp.length : ""}</span>` : ""}</div>
      ${mood ? `<div class="cmood"><i style="width:${Math.round(m.mood)}%;background:${moodColor(m.mood)}"></i></div>` : ""}
      <div class="cact">${a.icon} ${esc(a.text)}</div></div>`;
  }

  const restGone = m => !!m && (m.needsGone || []).includes("rest") && (m.needsGone || []).includes("joy");     // 12.11: сна и досуга нет
  function head(b, m) {
    const a = actOf(b), n = npcOf(b.id), cl = callingOf(b.id), V = S.village, place = V ? placeOf(V, b.id) : null;
    const where = V ? (place == null ? baseName(V) : "деревня «" + ((vilPlaces(V).find(p => p.id === place) || {}).name || "?") + "»") : "";
    const want = m && m.wants ? (m.wants === "sleep" ? "тянет поспать" : "тянет отдохнуть") : "";
    return `<div class="ihead">${portrait(b.id)}
      <div><div class="who">${esc(b.name)} ${cl ? `<span class="tag" title="Кем себя считает — его слова, не ограничение">${esc(cl.length > 40 ? cl.slice(0, 39) + "…" : cl)}</span>` : ""}</div>
        <div class="muted">${esc(brainLine(b))}${where ? " · живёт: " + esc(where) : ""}</div>
        <div class="now">${a.icon} Сейчас: <b>${esc(a.text)}</b>${a.who ? ` <span class="muted">(${a.who})</span>` : ""}</div>
        ${m && m.mood != null ? `<div class="muted">настроение <b style="color:${moodColor(m.mood)}">${Math.round(m.mood)}</b> — ${esc(m.word)}${restGone(m) || !m.slot ? "" : ` · час «${esc(SLOTRU[m.slot] || "")}»`}${want ? " · " + want : ""}</div>` : ""}
      </div><div class="spacer"></div>
      <div class="hbtns">${npcHeadButtons(b, n)}</div></div>`;
  }

  // Нужда, только что изменённая щелчком: шкала меняется сразу (13.10: «мгновенно по клику»), а не когда характер
  // и игра пришлют новое значение (1–3 с); следующий щелчок считается от уже показанного. Держится, пока сервер не догонит, ≤ 6 с.
  function needView(id, x) {
    const key = id + "|" + x.k, p = st.npend[key];
    if (p) {
      const caught = !!x.off === p.off && (p.off || Math.abs((x.v ?? 0) - p.v) < 0.015);
      if (Date.now() - p.at < 6000 && !caught) return { ...x, v: p.v, off: p.off };
      delete st.npend[key];
    }
    return x;
  }

  // Здоровье тела (13.10: «восстанови хп… и добавь возможность через уголок админа, как с нуждами»): hp из hpMax
  // по снимку мода. −/+ — на 10 % от максимума (не ниже 1), ❤ — вылечить полностью, ⏸ — держать полным (панель лечит раз в 15 с).
  function healthOf(id) {
    const n = npcOf(id), bo = (S.bots || []).find(b => b.id === id) || {};
    if (!n || !n.hpMax) return null;
    return { k: "health", v: n.alive === false ? 0 : Math.max(0, Math.min(1, (n.hp || 0) / n.hpMax)), off: !!bo.hpHold, n };
  }
  function healthRow(id) {
    const x0 = healthOf(id);
    if (!x0) return "";
    const x = needView(id, x0), n = x0.n, hold = !!x.off, dead = n.alive === false, v = hold ? 1 : x.v;
    const hp = Math.round(v * n.hpMax * 10) / 10, mx = Math.round(n.hpMax * 10) / 10;
    const dis = hold || dead ? " disabled" : "", why = dead ? "Житель погиб — возродится сам" : "Здоровье держится полным — сначала отпустите ▶";
    return `<div class="nrow nctlrow${hold ? " noff" : ""}"><span>Здоровье</span>
      <div class="nbar" title="${dead ? "погиб" : `❤ ${hp} из ${mx}`}"><i style="width:${pct(v)}%;background:${hold ? "#7aa2d6" : v < 0.3 ? "var(--red)" : v < 0.6 ? "#d08a4a" : "var(--green)"}"></i><u style="left:50%"></u></div>
      <b title="${dead ? "погиб" : `❤ ${hp} из ${mx}`}">${dead ? "погиб" : hold ? "держ." : pct(v) + "%"}</b>
      <span class="needbtns"><button class="small" data-need="health" data-nop="sub"${dis} title="${dis ? why : "Убавить на 10 % (не ниже 1)"}">−</button><button
        class="small" data-need="health" data-nop="add"${dis} title="${dis ? why : "Прибавить 10 %"}">+</button><button
        class="small" data-need="health" data-nop="full"${dis} title="${dis ? why : `Вылечить полностью: ${mx} из ${mx}`}">❤</button><button
        class="small${hold ? " on" : ""}" data-need="health" data-nop="${hold ? "on" : "off"}"${dead && !hold ? " disabled" : ""}
        title="${hold ? "Отпустить: здоровье снова убывает от ран и лечится само" : "Держать полным: панель раз в 15 с лечит до максимума"}">${hold ? "▶" : "⏸"}</button></span></div>`;
  }

  function needsTab(m, id) {
    if (!m || m.mood == null) return healthRow(id) + offNote(id);
    const tgt = m.target != null ? Math.max(0, Math.min(100, m.target)) : null;
    const moodRow = `<div class="nrow"><span><b>Настроение</b></span><div class="nbar big"><i style="width:${Math.round(m.mood)}%;background:${moodColor(m.mood)}"></i>
        <u style="left:35%"></u><u style="left:65%"></u>${tgt != null ? `<em style="left:calc(${tgt}% - 1px)" title="к этому идёт: ${Math.round(tgt)}"></em>` : ""}</div>
      <b>${Math.round(m.mood)} — ${esc(m.word)}</b></div>`;
    // −/+ — на 10 %, ⏸ — выключить нужду: встаёт на максимум и не убывает, ▶ — включить снова (админ, 13.10)
    const rows = m.needs.filter(x => x.v != null || x.off).map(x0 => {
      const x = needView(id, x0), off = !!x.off, v = off ? 1 : x.v, dis = off ? " disabled" : "";
      return `<div class="nrow nctlrow${off ? " noff" : ""}"><span>${esc(x.label)}</span>
      <div class="nbar"><i style="width:${pct(v)}%;background:${off ? "#7aa2d6" : needColor(v)}"></i><u style="left:30%"></u><u style="left:10%"></u></div>
      <b>${off ? "выкл" : pct(v) + "%"}</b>
      <span class="needbtns"><button class="small" data-need="${x.k}" data-nop="sub"${dis} title="${off ? "Нужда выключена — сначала включите" : "Убавить на 10 %"}">−</button><button
        class="small" data-need="${x.k}" data-nop="add"${dis} title="${off ? "Нужда выключена — сначала включите" : "Прибавить 10 %"}">+</button><button
        class="small${off ? " on" : ""}" data-need="${x.k}" data-nop="${off ? "on" : "off"}"
        title="${off ? "Включить нужду снова: она снова будет убывать" : "Выключить нужду: встанет на максимум и не будет убывать"}">${off ? "▶" : "⏸"}</button>${x0.k === "rest" || x0.k === "joy" ? `<button
        class="small${x0.rate && x0.rate !== 1 ? " on" : ""}" data-nrate="${x0.k}" data-nbot="${id}" data-nval="${x0.rate || 1}"
        title="Как быстро убывает у этого жителя: 1 — как у всех, 0,25 — вчетверо медленнее">×${String(x0.rate || 1).replace(".", ",")}</button>` : ""}</span></div>`;
    }).join("");
    const p = m.pri || {};
    // 12.11: досуг и отдых пока убраны у всех (mind.NEEDS_OFF) — их полосок нет, сон и досуг не перевешивают работу
    const gone = (m.needsGone || []).includes("rest") && (m.needsGone || []).includes("joy");
    const pri = gone ? `<div class="pplhint">Бодрость и досуг пока убраны у всех жителей: не спят, не отдыхают и не сидят у костра без дела.</div>`
      : p.slot ? `<div class="pplhint" title="Что сейчас важнее: работа ${num(p.work)}, сон ${num(p.sleep)}, досуг ${num(p.joy)}">Сейчас час «${esc(SLOTRU[p.slot])}»:
      ${m.wants === "sleep" ? "сон обгоняет работу" : m.wants === "joy" ? "досуг обгоняет работу" : "работает"}.</div>` : "";
    const th = m.thoughts.length ? m.thoughts.map(t => `<div class="thr"><span>${esc(t.label)}</span>
      <span class="left">${t.left != null ? "ещё " + Math.max(1, Math.round(t.left)) + " ч" : ""}</span>
      <span class="v ${t.mood > 0 ? "good" : t.mood < 0 ? "bad" : ""}">${t.mood > 0 ? "+" : ""}${Math.round(t.mood * 10) / 10}</span></div>`).join("")
      : `<div class="empty">Мыслей нет — ровное настроение.</div>`;
    return moodRow + healthRow(id) + rows + pri + `<h4>Мысли</h4>` + th;
  }

  function schedText(cells) {        // 24 клетки → «сон 21–6; досуг 18–21; остальное — любое»
    const out = [];
    for (const kind of ["sleep", "joy", "work"]) {
      const runs = [];
      if (cells.every(c => c === kind)) runs.push("весь день");
      else for (let s = 0; s < 24; s++) {
        if (cells[s] !== kind || cells[(s + 23) % 24] === kind) continue;
        let n = 0;
        while (n < 24 && cells[(s + n) % 24] === kind) n++;
        runs.push(`${s}–${(s + n) % 24}`);
      }
      if (runs.length) out.push(`${SLOTRU[kind]} ${runs.join(", ")}`);
    }
    return out.length ? out.join("; ") + "; остальное — любое" : "весь день «любое»";
  }

  function charTab(b, m) {
    const cl = callingOf(b.id), mem = memberOf(b.id);
    let h = b.persona ? `<div class="persona">${esc(b.persona)}</div>` : `<div class="muted">Описание характера не задано — кнопка «Настроить».</div>`;
    h += `<h4>Кем себя считает</h4>` + (cl ? `<div>${esc(cl)}</div>` : `<div class="muted">не записано</div>`)
      + `<div class="muted">Это слова для отыгрыша: ролей нет, любое дело доступно любому жителю.</div>`;
    if (mem.doing) h += `<div class="muted" style="margin-top:4px">сам о себе: ${esc(mem.doing)}</div>`;
    if (m && m.mood != null) {
      h += `<h4>Черты${m.traitsAuto ? ` <span class="muted" style="text-transform:none">— подобраны по описанию, меняет админ</span>` : ""}</h4>`
        + (m.traits.length ? `<div class="traits">${m.traits.map(t => `<div><b>${esc(t.name)}</b> — ${esc(t.desc)}</div>`).join("")}</div>` : `<div class="muted">нет</div>`);
    }
    return h;
  }

  function gearTab(b) {
    const n = npcOf(b.id);
    if (!n) return `<div class="empty">Житель сейчас не в мире — его вещи видны, когда он стоит в игре.</div>`;
    return `<div class="vitals"><span>❤ <b>${(n.hp ?? 0).toFixed(1)}</b> / ${(n.hpMax ?? 0).toFixed(1)}${bar(n.hp, n.hpMax, "var(--red)")}</span>
      ${n.satMax ? `<span>🍖 <b>${Math.round(n.sat ?? 0)}</b> / ${Math.round(n.satMax)}${bar(n.sat, n.satMax, "var(--accent)")}</span>` : ""}
      <span class="muted">${coords(n)}</span></div>` + npcGear(n);
  }

  function opRow(name, v, note) {   // мнение −100…100: полоса от середины вправо (хорошее) или влево (плохое)
    const w = Math.min(50, Math.abs(v) / 2), left = v >= 0 ? 50 : 50 - w;
    return `<div><span style="display:inline-block;width:120px">${esc(name)}</span><span class="opbar"><i style="left:${left}%;width:${w}%;background:${v >= 0 ? "var(--green)" : "var(--red)"}"></i></span>
      <b class="${v > 0 ? "good" : v < 0 ? "bad" : ""}">${v > 0 ? "+" : ""}${Math.round(v)}</b>${note ? ` <span class="muted">${esc(note)}</span>` : ""}</div>`;
  }

  function repWhy(b, p) {   // за что менялось отношение к игроку: последние причины с датой (brain/opinions.json жителя)
    const w = ((b.repWhy || {})[p] || []).slice(-4);
    if (!w.length) return "";
    return `<div class="muted" style="margin:0 0 4px 124px;font-size:var(--fs-s)">${w.map(x => {
      const d = x.t ? new Date(x.t * 1000).toLocaleString("ru-RU", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" }) : "";
      return `${x.d > 0 ? "+" : x.d < 0 ? "−" : ""}${Math.abs(Math.round(x.d || 0))} ${esc(x.text)}${d ? ` <span style="opacity:.7">(${d})</span>` : ""}`;
    }).join(" · ")}</div>`;
  }

  function socialTab(b, m) {
    const ops = Object.entries((m && m.opinions) || {}).sort((x, y) => Math.abs(y[1]) - Math.abs(x[1]));
    const rep = Object.entries((b.trade && b.trade.rep) || {});
    const wary = (b.trade && b.trade.wary) || null;     // сервер «настороже» (src/Wary.cs): {игрок: {rep, village, level}}
    const pr = (m && m.partner) || null;     // пара (mind.py §14): [имя, couple|married]
    const note = k => [((m && m.levels) || {})[k], pr && pr[0] === k ? (pr[1] === "married" ? "♥ в браке" : "♥ пара") : ""].filter(Boolean).join(" · ");
    return `<h4>Соседи</h4>` + (ops.length ? ops.map(([k, v]) => opRow(k, v, note(k))).join("")
        : `<div class="muted">${m ? "мнений пока нет: появятся от помощи, болтовни и слов агента" : "нужен характер — переключатель «❤ Характер» в «Правилах жителей» слева"}</div>`)
      + `<h4>Игроки</h4>` + (wary ? `<div class="muted" style="font-size:var(--fs-s)">сервер «настороже»: житель судит по худшему из своего и деревенского; ниже −50 гонит, если подходит близко</div>` : "")
      + (rep.length ? rep.map(([p, v]) => opRow(p, v.rep, [v.level, wary && wary[p] ? `деревня: ${wary[p].village > 0 ? "+" : ""}${wary[p].village} (${wary[p].level})` : ""].filter(Boolean).join(" · ")) + repWhy(b, p)).join("")
        : `<div class="muted">отношения к игрокам пока нет: оно меняется от сделок, подарков, ударов и слов самого жителя</div>`);
  }

  function logTab(b, m) {
    const rows = [];
    for (const [t, text] of (m && m.log) || []) rows.push([t, "характер", text]);
    for (const [t, text] of (m && m.routineLog) || []) rows.push([t, "распорядок", text]);
    const ag = (((S.brains || {}).bots || {})[String(b.id)] || {}).last;
    if (ag && ag.t) rows.push([ag.t, "агент", ag.result || ""]);
    rows.sort((x, y) => y[0] - x[0]);
    return rows.length ? `<div class="plog">${rows.slice(0, 60).map(([t, src, text]) =>
      `<div><span class="t">${hm(t)}</span><span class="src">${src}</span>${ruLogHtml(text, 300)}</div>`).join("")}</div>`
      : `<div class="empty">${m ? "Журнал пуст." : "Журнал ведёт характер — переключатель «❤ Характер» в «Правилах жителей» слева."}</div>`;
  }

  // «Распорядок» списком: /api/routine?bot= (routine.plan_list) раз в 15 с, пока вкладка открыта; правки — /api/routineedit
  const RT = {}, root0 = () => $("tab-people");
  function rtLoad(id, force) {
    const c = RT[id] || (RT[id] = { at: 0, data: null, busy: false });
    if (c.busy || (!force && Date.now() - c.at < 15000)) return;
    c.busy = true;
    fetch(`/api/routine?bot=${id}`).then(r => r.json()).then(d => { c.data = d; c.at = Date.now(); })
      .catch(() => {}).finally(() => { c.busy = false; render(); });
  }
  function rtTab(b) {
    rtLoad(b.id);
    const d = (RT[b.id] || {}).data;
    if (!d) return `<div class="empty">Читаю распорядок…</div>`;
    if (d.error) return `<div class="empty" title="${esc(d.error)}">Распорядок не прочитан: ошибка панели (подробности — в подсказке)</div>`;
    const state = d.on === false ? "выключен" : d.paused ? "на паузе" : "работает";
    const btn = (op, key, label, tip) => `<button class="small" data-rtop="${op}" data-rtkey="${esc(key)}" data-rtbot="${b.id}" title="${esc(tip)}">${label}</button>`;
    let h = `<div class="rthead">Распорядок <b>${state}</b>${d.stage && d.stage[1] ? ` · этап деревни: ${esc(d.stage[1])}` : ""}${d.job ? ` · сейчас: <b>${esc(ruText(ruCoords(d.job)))}</b>` : ""}</div>
      <div class="pplhint">Дела по порядку: житель берёт первое, которое сейчас нужно и возможно. «Выкл» — распорядок это дело пропускает,
      пока его не вернут. Свои пункты агент жителя видит в каждом ходе и выполняет своими приказами. Что важнее — решает он сам.</div>`;
    if (d.note) h += `<div class="muted">${esc(d.note)}</div>`;
    if (d.line) h += `<div class="muted">Линия работы: <b>${d.line.word ? esc(d.line.word) : "нет"}</b>${d.line.what ? " (" + esc(d.line.what) + ")" : ""} — ${esc(d.line.why)}. Ролей нет: житель может взяться за любое дело.</div>`;
    // последние дела с проверкой по миру (claudebot/effects.py): сработало ли — по сумке и месту жителя, не по словам мода
    const EFM = { "да": "✓", "без толку": "✗", "по кругу": "↻", "не вышло": "✗", "прервано": "…", "пусто": "·", "?": "·" };
    const efs = (d.effects || []).slice().reverse();
    if (efs.length) h += `<h4>Последние дела — сработало ли</h4><div class="rtlist">` + efs.map(r => `<div class="rtrow ${r.how === "да" ? "" : r.how === "без толку" || r.how === "по кругу" || r.how === "не вышло" ? "off" : ""}">
        <span class="n">${EFM[r.how] || "·"}</span><span class="tx" title="${esc(r.key || "")}"><span class="muted">${hm(r.t)}</span> ${esc(ruText(r.label || ruDeed(r.key)))} — <b>${esc(r.how === "да" ? "сработало" : r.how)}</b>${r.why ? ` <span class="muted">· ${ruLogHtml(r.why, 160)}</span>` : ""}</span></div>`).join("") + `</div>`;
    if ((d.held || []).length) h += `<div class="muted">По кругу — не берётся, пока у жителя всё так же (сумка, место): ${d.held.map(x => "«" + esc(ruText(x.label)) + "»").join(", ")}</div>`;
    const items = d.items || [], shown = new Set(items.map(it => it.key));
    h += `<h4>Дела распорядка${items.length ? ` <span class="muted" style="text-transform:none">— ${items.length}</span>` : ""}</h4>`
      + (items.length ? `<div class="rtlist">` + items.map((it, i) => `<div class="rtrow ${it.off ? "off" : ""} ${d.job && d.job === it.label ? "now" : ""}">
          <span class="n">${i + 1}</span><span class="tx" title="${esc(it.key + (it.argv ? " → " + it.argv : ""))}">${esc(ruText(it.label || ruDeed(it.key)))}${it.night ? " 🌙" : ""}`
          + `${it.aside ? ` <span class="muted">· отложено до ${hm(it.aside)}</span>` : ""}</span>`
          + (it.off ? btn("on", it.key, "вернуть", "Распорядок снова будет делать это дело") : btn("off", it.key, "выкл", "Распорядок будет пропускать это дело")) + `</div>`).join("") + `</div>`
        : `<div class="muted">${d.note ? "" : "сейчас делать нечего"}</div>`);
    const gone = (d.off || []).filter(k => !shown.has(k));
    if (gone.length) h += `<h4>Выключено вручную</h4><div class="rtlist">` + gone.map(k => `<div class="rtrow off"><span class="n">✕</span><span class="tx" title="${esc(k)}">${esc(ruDeed(k))}</span>`
      + btn("on", k, "вернуть", "Распорядок снова будет делать это дело") + `</div>`).join("") + `</div>`;
    h += `<h4>Свои пункты админа</h4>` + ((d.extra || []).length ? `<div class="rtlist">` + d.extra.map(e => `<div class="rtrow mine"><span class="n">✦</span>
        <span class="tx" title="${esc(e.text)}">${esc(e.text)}</span>${btn("edit", e.id, "✎", "Изменить")}${btn("remove", e.id, "✕", "Убрать пункт")}</div>`).join("") + `</div>`
        : `<div class="muted">нет — добавьте, что жителю сделать (агент выполнит своими приказами)</div>`)
      + `<form class="rtadd" data-rtadd="${b.id}" autocomplete="off"><input type="text" maxlength="300" placeholder="Например: отнести 20 досок соседу; поставить сундук у кузни">`
      + `<button class="go">Добавить</button></form>`;
    // правки самого жителя (11.11: ИИ выше распорядка — routine off <дело>, routine add '…')
    const oo = d.ownOff || [], oi = d.ownItems || [];
    if (oo.length || oi.length) h += `<h4>Правки самого жителя</h4><div class="rtlist">`
      + oo.map(k => `<div class="rtrow off"><span class="n">✕</span><span class="tx" title="${esc(k)}">выключил: ${esc(ruDeed(k))}</span></div>`).join("")
      + oi.map(i => `<div class="rtrow mine"><span class="n">${esc(i.n)}</span><span class="tx">${esc(i.text)}</span></div>`).join("") + `</div>`;
    return h;
  }
  // «Почему» (Д5, шаг 1 «Тень»): последние 50 решений о теле жителя — что начато, кем, в каком слое и что сказало бы правило слоёв.
  // /api/why?bot= раз в 10 с, пока вкладка открыта; только читает (claudebot/chooser.py, brain/why.jsonl)
  const WHY = {};
  function whyLoad(id, force) {
    const c = WHY[id] || (WHY[id] = { at: 0, data: null, busy: false });
    if (c.busy || (!force && Date.now() - c.at < 10000)) return;
    c.busy = true;
    fetch(`/api/why?bot=${id}`).then(r => r.json()).then(d => { c.data = d; })
      .catch(() => {}).finally(() => { c.at = Date.now(); c.busy = false; render(); });   // a failed fetch waits too (no tight retry)
  }
  function whyTab(b) {
    whyLoad(b.id);
    const d = (WHY[b.id] || {}).data;
    if (!d) return `<div class="empty">Читаю журнал решений…</div>`;
    if (d.error) return `<div class="empty" title="${esc(d.error)}">Журнал решений не прочитан: ошибка панели (подробности — в подсказке)</div>`;
    const LW = { 1: "беда", 2: "тело", 3: "слово", 4: "обязанности", 5: "своё", 6: "руки" }, s = d.summary || {};
    const cnt = o => Object.entries(o || {}).map(([k, v]) => `${esc(k)} ${v}`).join(" · ") || "—";
    const wv = Object.entries(s.byVerdict || {}).filter(([k]) => k !== "ok" && k !== "waited").reduce((a, [, v]) => a + v, 0);
    const VK = { "would-wait": "ждало бы", "waited": "ждёт конца занятия" };
    let h = `<div class="pplhint">Единый распорядитель: каждое решение о теле записано с тем, что сказало бы правило слоёв («ждало бы», «выбрал бы другое»). «Ждёт конца занятия» — правило уже действует: дело не встряло посреди занятия.</div>
      <h4>За ${s.hours || 2} ч · решений: ${s.total || 0}${wv ? ` · <span class="whywarn">разошлось: ${wv}</span>` : ""}</h4>
      <div class="muted">по слоям: ${cnt(s.byLayer)}</div><div class="muted">по источникам: ${(Object.entries(s.bySourceRu || {}).map(([k, v]) => `${esc(k)} ${v}`).join(" · ")) || "—"}</div>`;
    if ((s.top || []).length) h += `<div class="muted">чаще всего: ${s.top.map(t => `<span class="whywarn">${esc(t.sourceRu)} → ${VK[t.kind] || "выбрал бы другое"}${t.other ? ` (${esc(t.other)})` : ""} ×${t.n}</span>`).join("; ")}</div>`;
    const rows = (d.rows || []).slice().reverse();
    return h + `<h4>Последние решения</h4>` + (rows.length ? `<div class="rtlist whylist">` + rows.map(r => {
      const v = String(r.verdict || "ok"), warn = v !== "ok";
      const vt = VK[v] ? VK[v] : v.startsWith("would-pick") ? "выбрал бы другое: " + esc(v.split(":").slice(1).join(":")) : "";
      const cur = r.current && r.current.what ? ` · тогда: ${esc(r.current.what)}` : "";
      return `<div class="rtrow ${warn ? "whyflag" : ""}"><span class="tx" title="${esc(r.source)}${cur ? esc(cur) : ""}"><span class="muted">${hm(r.at)}</span> ${esc(ruText(r.what || ""))}
        <span class="muted">· ${esc(r.sourceRu || r.source)} · ${esc(LW[r.layer] || "?")}${cur}</span>${warn ? ` <b class="whywarn">${vt}</b>` : ""}</span></div>`;
    }).join("") + `</div>` : `<div class="muted">пока решений нет: запись начинается после выката этого шага</div>`);
  }
  root0().addEventListener("click", async e => {
    const t = e.target.closest("[data-rtop]");
    if (!t) return;
    const d = t.dataset, bot = +d.rtbot, a = { bot, op: d.rtop, key: d.rtkey };
    if (d.rtop === "remove" && !await ask("Убрать этот пункт?")) return;
    if (d.rtop === "edit") {
      const e0 = (((RT[bot] || {}).data || {}).extra || []).find(x => x.id === d.rtkey), nt = await askText("Пункт распорядка:", e0 ? e0.text : "");
      if (!nt || !nt.trim()) return;
      a.text = nt.trim();
    }
    act("routineedit", a).then(ok => ok && rtLoad(bot, true));
  });
  root0().addEventListener("submit", e => {
    const f = e.target.closest("[data-rtadd]");
    if (!f) return;
    e.preventDefault();
    const inp = f.querySelector("input"), text = inp.value.trim(), bot = +f.dataset.rtadd;
    if (!text) return;
    act("routineedit", { bot, op: "add", text }).then(ok => { if (ok) { inp.value = ""; inp.blur(); rtLoad(bot, true); } });
  });

  // «Душа» (20.10, docs/soul.md): сам житель — его «Я», черты, что видит и чувствует, занятие, память, впечатления, ходы.
  // /api/soul?bot=&q= раз в 15 с, пока вкладка открыта; кнопки — /api/soul (switch, occstop, forget). Остальное только видно.
  const SOUL = {}, SOULF = new Set();      // SOULF — раскрытые «складки»: при перерисовке каждые 2 с не захлопываются
  const soulOf = id => SOUL[id] || (SOUL[id] = { at: 0, data: null, busy: false, again: false, q: "" });
  function soulLoad(id, force) {
    const c = soulOf(id);
    if (c.busy) { if (force) c.again = true; return; }
    if (!force && Date.now() - c.at < 15000) return;
    c.busy = true;
    fetch(`/api/soul?bot=${id}&q=${encodeURIComponent(c.q || "")}`).then(r => r.json()).then(d => { c.data = d; c.at = Date.now(); })
      .catch(() => {}).finally(() => { c.busy = false; if (c.again) { c.again = false; soulLoad(id, true); } else render(); });
  }
  const sfold = (key, title, body) => `<details class="fold" data-soulfold="${esc(key)}"${SOULF.has(key) ? " open" : ""}><summary>${title}</summary>${body}</details>`;
  const ago = t => t ? agoWord(t) + " назад" : "";
  const sub = t => ` <span class="muted" style="text-transform:none;letter-spacing:0">— ${t}</span>`;
  const many = (n, one, few, lots) => `${n} ${n % 10 === 1 && n % 100 !== 11 ? one : [2, 3, 4].includes(n % 10) && ![12, 13, 14].includes(n % 100) ? few : lots}`;
  function memRow(b, m, female) {
    const meta = [m.age, m.kindWord, `важность ${m.importance} из 5`, m.source && m.source !== "сам" ? "со слов: " + m.source : "",
      m.place, `яркость ${Math.round((m.vivid || 0) * 100)}%`, m.recalls ? `${female ? "вспоминала" : "вспоминал"} ${many(m.recalls, "раз", "раза", "раз")}` : ""].filter(Boolean);
    return `<div class="memrow${m.vague ? " vague" : ""}"><span class="n">${m.id}</span><div class="tx"><span>${esc(m.text)}</span>
      <div class="meta">${meta.map(esc).join(" · ")}</div></div>
      <button class="small warn" data-soulforget="${m.id}" data-soulbot="${b.id}" title="Забыть: житель больше не вспомнит это (в его файле останется пометка «убрал админ»)">забыть</button></div>`;
  }
  function soulTab(b) {
    soulLoad(b.id);
    const c = soulOf(b.id), d = c.data;
    if (!d) return `<div class="empty">Читаю душу…</div>`;
    if (d.error || d.ok === false) return `<div class="empty">Душа не прочитана: ${esc(d.error || "?")}</div>`;
    const s = d.soul || {}, on = !!s.on, g = (m, f) => d.female ? f : m;
    let h = `<div class="soulhead">Душа <span class="st ${on ? "on" : "off"}">${on ? "включена" : "выключена"}</span>
      <button class="small${on ? " on" : ""}" data-soulsw="${on ? 0 : 1}" data-soulbot="${b.id}" title="${on
        ? "Выключить душу: житель снова работает по распорядку; «Я», память и занятие останутся в файлах"
        : "Включить душу: житель сам решает, чем заняться, что запомнить и что сказать (агент Haiku)"}">${on ? "выключить" : "включить"}</button>
      <span class="spacer"></span><button class="small" data-soulref="${b.id}" title="Перечитать сейчас (само — раз в 15 секунд)">⟳ Обновить</button></div>`;
    const turn = s.turnBusy ? "сейчас думает — ход идёт" : s.lastTurn ? "последний ход " + ago(s.lastTurn) : "ещё ни разу не отвечала";
    const state = on ? [esc(turn), s.limited ? `<span class="soulbad">лимит подписки${s.limitedUntil ? " до " + hm(s.limitedUntil) : ""}</span>` : "",
      s.alive === false && !s.limited ? `<span class="soulbad">молчит дольше 15 минут — тело ждёт или живёт автопилотом</span>` : ""] : [];
    if (s.why) state.push(esc(s.why) + (s.switchedAt ? ` (${esc(when(s.switchedAt))})` : ""));
    h += `<div class="muted soulsec">${state.filter(Boolean).join(" · ")}</div>`;
    h += `<div class="pplhint">Душа — сам житель (агент Haiku): кто он, чего хочет, чем займётся, что запомнит и что скажет, решает он.
      Тело (мод и распорядок) видит, чувствует и умеет, но за него не решает. Здесь всё только видно; кнопки — переключатель, «снять занятие» и «забыть».</div>`;
    if (b.brain !== "agent") h += `<div class="muted soulsec">⚠ ${esc(b.name)}: мозг — не «свой агент», а душа думает только агентом. Без него включённая душа молчит,
      а тело через 10 минут тишины живёт по распорядку. Мозг меняется в «⚙ Настроить».</div>`;
    for (const [k, e] of Object.entries(d.errors || {})) h += `<div class="muted soulsec">раздел «${esc(k)}» не прочитан: ${esc(e)}</div>`;
    const me = d.self || {};
    if (!on) {
      h += `<div class="empty">Душа выключена — житель живёт как раньше: тело по распорядку${b.brain === "agent" ? ", агент — с прежней памяткой" : ""}.</div>`;
      if (me.text) h += sfold("self-" + b.id, "«Я», которое он написал", `<div class="persona soulself">${esc(me.text)}</div>`);
      return h;
    }
    // Я — пишет и переписывает сам житель
    h += `<h4>Я${sub("пишет сам" + (me.at ? ", переписано " + esc(when(me.at)) : "") + (me.versions ? ` · прежних версий: ${me.versions}` : ""))}</h4>`
      + (me.text ? `<div class="persona soulself">${esc(me.text)}</div>`
        : `<div class="muted">Ещё не ${g("написал", "написала")} о себе — напишет в первом ходе души (пробуждение).</div>`);
    // Черты (traits.json; нет — так и сказано)
    const T = d.traits;
    h += `<h4>Черты</h4>` + (!T ? `<div class="muted">Черт пока нет: файл traits.json появится, когда жителю раздадут характер.</div>`
      : `<div class="traitchips">${(T.items || []).map(t => `<span class="trait ${esc(t.tone || "")}" title="${esc([t.me, t.others ? "соседи видят: " + t.others : "",
          t.hidden ? "соседи этого сразу не замечают" : ""].filter(Boolean).join("\n"))}">${esc(t.word)}${t.hidden ? " <span class=\"muted\">(скрыто)</span>" : ""}</span>`).join("")
          || `<span class="muted">нет</span>`}</div>`
        + (T.soulText ? `<div class="soulsec">${esc(T.soulText)}</div>` : "")
        + (T.othersText ? `<div class="soulsec muted">Соседи видят: ${esc(T.othersText)}</div>` : "")
        + (!T.module && (T.past || []).length ? `<div class="soulsec muted">${T.past.map(p => esc(p.kind) + ": <b>" + esc(p.title || "") + "</b>" + (p.text ? " — " + esc(p.text) : "")).join("<br>")}</div>` : "")
        + (!T.module && ((T.good || []).length || (T.bad || []).length) ? `<div class="soulsec muted">Руки лежат к: ${esc((T.good || []).join(", ") || "—")} · не лежат к: ${esc((T.bad || []).join(", ") || "—")}</div>` : "")
        + (T.age ? `<div class="soulsec muted">возраст: ${esc(T.age)}${T.src === "admin" ? " · черты правил админ" : ""}</div>` : "")
        + (T.error ? `<div class="muted">каталог черт не прочитан: ${esc(T.error)}</div>` : ""));
    // Сейчас: сцена словами (как в его ходе), тело словами
    const N = d.sees || {};
    h += `<h4>Сейчас</h4><div class="soulnow">${N.scene ? `<div><span class="lbl">видит</span>${esc(N.scene)}</div>` : ""}
      ${N.feelings ? `<div><span class="lbl">тело</span>${esc(N.feelings)}</div>` : ""}</div>`
      + (N.last && N.last.items && N.last.items.length ? `<div class="soulsec muted" title="Номера вещей для приказов at=N — так душа видела мир в свой последний ход">В последний ход (${ago(N.last.t)}) ${g("видел", "видела")}: ${N.last.items.map(i => i.n + " — " + esc(i.label)).join("; ")}</div>` : "")
      + (N.look ? `<div class="soulsec muted">Последним к ${g("нему", "ней")} обращался ${esc(N.look.by)}${N.look.words ? " — " + esc(N.look.words) : ""} (${ago(N.look.t)})</div>` : "");
    // Занятие — выбирает сам; админ может только снять
    const O = d.occupation;
    h += `<h4>Занятие${sub("выбирает сам, с причиной")}</h4>` + (!O ? `<div class="muted">Занятия ещё не ${g("выбирал", "выбирала")} — тело ждёт приказов души.</div>`
      : `<div class="rtrow ${O.running ? "now" : ""}" style="max-width:900px"><span class="tx" style="white-space:normal"><b>${esc(O.what)}${O.arg ? " " + esc(O.arg) : ""}</b> — ${esc(O.statusWord)}${O.running
          ? `, ещё ${O.leftMin} мин из ${O.minutes}` : O.ended ? " " + ago(O.ended) : ""}${O.doing ? ` · сейчас: <b>${esc(O.doing)}</b>` : ""} <span class="muted">· сделано ${O.done || 0}, неудач ${O.fails || 0}</span></span>`
        + (O.running ? `<button class="small warn" data-soulocc="${b.id}" title="Снять занятие: тело освободится, в следующий ход ${esc(b.name)} увидит, что его снял админ, и решит сам">снять занятие</button>` : "") + `</div>`
        + (O.why ? `<div class="soulsec"><span class="muted">почему:</span> «${esc(O.why)}»${O.how === "диспетчер" ? ` <span class="tag">дал диспетчер</span>` : ""}</div>` : "")
        + `<div class="soulsec muted">начато ${esc(when(O.started))}${O.words ? " · " + esc(O.words) : ""}</div>`
        + (O.result && !O.running ? `<div class="soulsec"><span class="muted">итог:</span> ${esc(O.result)}</div>` : "")
        + ((O.failed || []).length || (O.nothing || []).length ? sfold("occ-" + b.id + "-" + O.started, "что пробовало тело",
          O.failed.map(x => `<div class="meta">✕ ${esc(x)}</div>`).join("") + O.nothing.map(x => `<div class="meta">· ${esc(x)}</div>`).join("")) : ""));
    // Память — сам решает, что запомнить; поиск не «вспоминает» за него
    const Mm = d.memories;
    const row = m => memRow(b, m, d.female);
    h += `<h4>Память${sub(Mm ? many(Mm.count, "воспоминание", "воспоминания", "воспоминаний") + (Mm.goneCount ? ", забыто " + Mm.goneCount : "") : "не прочитана")}</h4>`
      + `<form class="soulsearch" data-soulq="${b.id}" autocomplete="off"><input type="text" maxlength="80" placeholder="Найти в памяти: грибы, Вышата, медь…" value="${esc(c.q)}">`
      + `<button class="go">Найти</button>${c.q ? `<button type="button" class="small" data-soulqclear="${b.id}">сбросить</button>` : ""}</form>`;
    if (Mm && Mm.found) h += `<div class="memhd">Найдено по «${esc(Mm.q)}»: ${Mm.found.length}</div>` + (Mm.found.length ? `<div class="memlist">${Mm.found.map(row).join("")}</div>` : "");
    else if (Mm) h += (Mm.latest.length ? `<div class="memhd">Свежие</div><div class="memlist">${Mm.latest.map(row).join("")}</div>`
        : `<div class="muted">Пока ничего не ${g("запомнил", "запомнила")}: житель сам решает, что запомнить.</div>`)
      + (Mm.strongest.length ? `<div class="memhd">Самые сильные</div><div class="memlist">${Mm.strongest.map(row).join("")}</div>` : "");
    if (Mm && Mm.gone.length) h += sfold("gone-" + b.id, `забытое (${Mm.goneCount})`, Mm.gone.map(x => `<div class="meta"><span class="muted">№${x.id} · ${esc(x.by === "админ"
      ? "убрал админ" : x.by === "сам" ? "вычеркнул сам" + (x.why && x.why !== "сам вычеркнул" ? ": " + x.why : "") : x.why || "забылось")}${x.at ? " · " + ago(x.at) : ""}</span> — ${esc(x.text)}</div>`).join(""));
    // Впечатления дня — что заметил по дороге
    const I = d.impressions || { today: [] };
    h += `<h4>Впечатления сегодня${sub(`что ${g("заметил", "заметила")} по дороге` + (I.day ? " · " + esc(I.day) : ""))}</h4>`
      + (I.today.length ? (I.old ? `<div class="muted">это за прошлый игровой день — нового сегодня не было</div>` : "")
        + (() => {                 // новые сверху; больше восьми — остальное в складке
          const rows = I.today.slice().reverse().map(x => `<div><span class="t">${hm(x.t)}</span>${ruLogHtml(x.text)}</div>`);
          return `<div class="plog" style="max-width:900px">${rows.slice(0, 8).join("")}</div>`
            + (rows.length > 8 ? sfold("imp-" + b.id, `ещё ${rows.length - 8}`, `<div class="plog" style="max-width:900px">${rows.slice(8).join("")}</div>`) : "");
        })()
        + (I.pending ? `<div class="muted">ещё не рассказано душе: ${I.pending} — увидит в следующий ход</div>` : "")
        : `<div class="muted">Сегодня ничего нового не ${g("заметил", "заметила")}.</div>`);
    // Ходы души — когда, что разбудило, что вышло
    const TT = d.turns || [];
    h += `<h4>Ходы души${sub(TT.length ? "последние " + TT.length : "")}</h4>` + (TT.length ? TT.map(t => `<div class="soulturn${t.ok ? "" : " bad"}">
        <span class="t">${hm(t.t)}</span><span class="woke">${t.kind === "squeeze" ? "🗜 " : "⚡ "}${esc((t.woke || []).map(w => ({ "fight start": "драка", "fight end": "драка кончилась" })[w] || ruCmd(w)).join(", ") || "—")}</span>${t.sec ? ` <span class="muted">· ${Math.round(t.sec)} с</span>` : ""}
        <div class="res">${ruLogHtml(t.error || t.result || "")}</div>${(t.triggers || []).length ? sfold(`tr-${b.id}-${t.t}`, "что разбудило",
          t.triggers.map(x => `<div class="trig">${esc(x.at)} <b>${esc(x.tag)}</b> ${esc(x.text)}</div>`).join("")) : ""}</div>`).join("")
      : `<div class="muted">Ходов души ещё не было.</div>`);
    return h;
  }
  const soulMem = (bot, id) => { const M = (soulOf(bot).data || {}).memories || {};
    return [...(M.found || []), ...(M.latest || []), ...(M.strongest || [])].find(m => m.id === id); };
  root0().addEventListener("click", async e => {
    const t = e.target.closest("[data-soulsw],[data-soulref],[data-soulocc],[data-soulforget],[data-soulqclear]");
    if (!t) return;
    const d = t.dataset, bot = +(d.soulbot ?? d.soulref ?? d.soulocc ?? d.soulqclear), b = bots().find(x => x.id === bot), nm = b ? b.name : "житель";
    if (d.soulref !== undefined) return soulLoad(bot, true);
    if (d.soulqclear !== undefined) { soulOf(bot).q = ""; return soulLoad(bot, true); }
    if (d.soulsw !== undefined) {
      const on = d.soulsw === "1";
      if (!await ask(on ? `Включить душу у ${nm}?\n\n${nm} будет сам решать, чем заняться, что запомнить и что сказать. Распорядок роли больше не ведёт его тело, пока душа отвечает (молчит дольше 10 минут — тело живёт по распорядку).\n\nДушу ведёт агент Haiku — тратит лимиты подписки Claude.`
        : `Выключить душу у ${nm}?\n\nТело снова будет жить по распорядку, агент получит прежнюю памятку. «Я», память и занятие останутся в файлах — включите снова, и всё будет на месте.`)) return;
      act("soul", { bot, op: "switch", on }).then(ok => ok && soulLoad(bot, true));
      return;
    }
    if (d.soulocc !== undefined) {
      const O = (soulOf(bot).data || {}).occupation || {};
      if (!await ask(`${nm}: снять занятие «${O.what || "?"}»?\n\nТело освободится. В следующий ход ${nm} увидит, что занятие снял админ, и сам решит, чем заняться.`)) return;
      act("soul", { bot, op: "occstop" }).then(ok => ok && soulLoad(bot, true));
      return;
    }
    if (d.soulforget !== undefined) {
      const id = +d.soulforget, m = soulMem(bot, id);
      if (!await ask(`${nm}: забыть воспоминание №${id}?\n\n«${m ? m.text : "?"}»\n\n${nm} больше не вспомнит его. В файле останется пометка «убрал админ».`, { danger: true, yes: "Забыть" })) return;
      act("soul", { bot, op: "forget", id }).then(ok => ok && soulLoad(bot, true));
    }
  });
  root0().addEventListener("submit", e => {
    const f = e.target.closest("[data-soulq]");
    if (!f) return;
    e.preventDefault();
    const bot = +f.dataset.soulq, inp = f.querySelector("input");
    soulOf(bot).q = inp.value.trim();
    inp.blur();
    soulLoad(bot, true);
  });
  root0().addEventListener("toggle", e => {         // toggle не всплывает — ловим на погружении
    const f = e.target;
    if (!f || !f.dataset || f.dataset.soulfold === undefined) return;
    if (f.open) SOULF.add(f.dataset.soulfold); else SOULF.delete(f.dataset.soulfold);
  }, true);

  // «Умения и древо» (23.10, Пакеты Л и Д): дерево выживания (claudebot/lifetree.py) — ступень голода, срочное, узлы сейчас
  // по важности, отложенное, прерванный приказ, дни еды деревни; деревца умений (skilltree.py) — отметки и сигналы душе.
  // /api/lifetree?bot= раз в 15 с, пока вкладка открыта. Только видно.
  const LIFE = {};
  const lifeOf = id => LIFE[id] || (LIFE[id] = { at: 0, data: null, busy: false });
  function lifeLoad(id, force) {
    const c = lifeOf(id);
    if (c.busy || (!force && Date.now() - c.at < 60000)) return;     // the tree is a heavy pass: once a minute
    c.busy = true;
    fetch(`/api/lifetree?bot=${id}`).then(r => r.json()).then(d => { c.data = d; c.at = Date.now(); })
      .catch(() => {}).finally(() => { c.busy = false; render(); });
  }
  const MARKC = { "есть": "on", "можно": "on", "почти": "", "далеко": "off" };
  function lifeTab(b) {
    lifeLoad(b.id);
    const d = lifeOf(b.id).data;
    if (!d) return `<div class="empty">Читаю древо…</div>`;
    if (d.error || d.ok === false) return `<div class="empty">Не прочитано: ${esc(d.error || "?")}</div>`;
    const H = d.hunger || {}, pct = H.share != null ? Math.round(H.share * 100) + " %" : "—";
    let h = `<div class="soulhead">Древо выживания <span class="spacer"></span>
      <button class="small" data-liferef="${b.id}" title="Перечитать сейчас (само — раз в минуту)">⟳ Обновить</button></div>`;
    h += `<div class="pplhint">Выживание — кодом (claudebot/lifetree.py): голод, вещи после смерти, ранение, ночь. Здесь видно, что дерево выбрало бы сейчас
      и почему, что отложено после неудачи. Только видно.</div>`;
    h += `<div class="soulsec">сытость <b>${esc(pct)}</b> — ${esc(H.stageWord || H.stage || "")} · здоровье ${H.hp != null ? esc(Math.round(H.hp * 10) / 10 + " из " + Math.round(H.hpMax * 10) / 10) : "—"}`
      + (d.foodDays == null ? "" : d.foodDays < 0.1 ? ` · еды у деревни <b>почти нет</b> (меньше чем на 0,1 дня)`
        : ` · еды у деревни на <b>${esc(d.foodDays.toFixed(1).replace(".", ","))}</b> дня`) + `</div>`;
    h += `<div class="soulsec">${d.urgent ? `<span class="soulbad">срочное: ${esc({ loot: "вещи после смерти", last: "последний шанс", starving: "голод, еда при себе", hurt: "ранен на опасном деле" }[d.urgent] || d.urgent)}</span> — перебивает приказ души`
      : `<span class="muted">срочного нет</span>`}${H.task ? ` · тело сейчас: ${esc(H.task)}` : " · тело свободно"}${d.job ? ` · дело дерева: <b>${esc(d.job.label || d.job.key)}</b>` : ""}</div>`;
    if (d.interrupted && d.interrupted.order) h += `<div class="soulsec">прерван ради еды: «${esc(d.interrupted.cmd || d.interrupted.task || "")}» — вернётся после еды (${ago(d.interrupted.t)})</div>`;
    h += `<h4>Узлы сейчас${sub("по важности; первым идёт первое не отложенное")}</h4>`
      + ((d.nodes || []).length ? (d.nodes || []).map(n => `<div class="rtrow"><span class="n">${esc(String(n.imp))}</span><span class="tx">${esc(n.label)}
          <span class="muted">· ${esc(n.key)}${n.force ? " · перебивает" : ""}${n.aside ? " · отложено до " + hm(n.aside) : ""}</span></span></div>`).join("")
        : `<div class="muted">ничего: житель сыт, дело не нужно</div>`);
    if ((d.aside || []).length) h += sfold("lifeaside-" + b.id, `отложено после неудачи (${d.aside.length})`,
      d.aside.map(a => `<div class="meta">${esc(a.key)} — до ${hm(a.until)}</div>`).join(""));
    h += `<h4>Умения${sub("деревца: хочу <цель> — посмотреть, … да — начать")}</h4>`;
    if (d.goal) h += `<div class="soulsec">цель души: <b>${esc(String(d.goal.arg || "").replace("*", " ×").replace(/_/g, " "))}</b> — ${esc(d.goal.status || "")}${d.goal.result ? " · " + esc(d.goal.result) : ""}</div>`;
    h += (d.signals || []).length ? `<div class="soulsec">в ходе души: ${(d.signals || []).map(esc).join("<br>")}</div>` : `<div class="muted soulsec">сигналов душе сейчас нет</div>`;
    h += `<div class="traitchips">${(d.trees || []).map(t => `<span class="trait ${MARKC[t.mark] || ""}" title="${esc(t.words)}">${esc(t.id)} <span class="muted">(${esc(t.mark)})</span></span>`).join("")}</div>`;
    for (const [k, e] of Object.entries(d.errors || {})) h += `<div class="muted soulsec">раздел «${esc(k)}» не прочитан: ${esc(e)}</div>`;
    return h;
  }
  root0().addEventListener("click", e => {
    const t = e.target.closest("[data-liferef]");
    if (t) lifeLoad(+t.dataset.liferef, true);
  });

  // Карточка жителя — шесть вкладок (28.11, обзор панели № 9, эскиз Б); прежние десять — разделами внутри них
  const TABS = [["main", "Главное", "Управление жителем и его ИИ: кто думает, сколько ходов, последний ход"],
    ["soul", "Душа", "Кто он, чего хочет, чем занят, что помнит — если душа включена"],
    ["deeds", "Дела", "Распорядок, свои часы работы, умения и древо выживания"],
    ["feel", "Самочувствие", "Нужды и здоровье, характер и черты, отношения к соседям и игрокам"],
    ["gear", "Вещи", "Снаряжение и сумка — перетаскивайте, как в игре"],
    ["log", "Журнал", "Что житель делал и думал"],
    ["why", "Почему", "Последние решения о теле: что начато, кем, в каком слое и что сказало бы правило слоёв (только читает)"]];
  // «Умения и древо» внутри «Дел»: подсчёт древа тяжёлый (/api/lifetree, бывает дольше минуты) — только по кнопке
  function lifeLazy(b) {
    const c = lifeOf(b.id);
    return c.data || c.busy ? lifeTab(b)
      : `<div class="muted">Древо выживания и деревца умений считаются долго. <button class="small" data-liferef="${b.id}" title="Посчитать сейчас (потом — само раз в минуту, пока открыто)">Показать</button></div>`;
  }
  const sec = (t, tip) => `<h3 class="isec"${tip ? ` title="${esc(tip)}"` : ""}>${t}</h3>`;
  function inspect() {
    const all = bots();
    if (!all.length) return `<div class="empty">${S.npcMod ? "Жителей пока нет — кнопка «＋ Новый» слева." : "Жителей пока нет: новый появляется при работающем сервере (кнопка «＋ Новый» слева)."}</div>`;
    if (!all.some(b => b.id === st.sel)) st.sel = (all.find(b => npcOf(b.id)) || all.find(b => !b.removing && !b.dead) || all[0]).id;     // сначала тот, кто в мире
    if (!TABS.some(([k]) => k === st.tab)) st.tab = OLDTAB[st.tab] || "main";
    const b = all.find(x => x.id === st.sel), m = mindOf(b.id);
    const body = st.tab === "main" ? npcControls(b) + sec("ИИ жителя", "Кто думает за жителя и как прошёл его последний ход") + brainMonitor(b, true)
      : st.tab === "soul" ? soulTab(b)
      : st.tab === "deeds" ? sec("Распорядок") + rtTab(b) + sec("Часы работы", "Своё расписание жителя; у всех сразу — «Сводка → Расписание»") + ownSched(b)
        + sec("Умения и древо", "Древо выживания и деревца умений — тяжёлый подсчёт, по кнопке") + lifeLazy(b)
      : st.tab === "feel" ? sec("Нужды") + needsTab(m, b.id) + sec("Характер") + charTab(b, m) + sec("Отношения") + socialTab(b, m)
      : st.tab === "gear" ? gearTab(b) : st.tab === "why" ? whyTab(b) : logTab(b, m);
    const hp = helpOf(b.id);
    return `<div class="insp">${head(b, m)}${hp.length ? `<div class="ihelp">${hp.map(r => r.h.replace(/<button[^>]*data-pplopen[^>]*>.*?<\/button>/, "")).join("")}</div>` : ""}
      <div class="itabs">${TABS.map(([k, t, tip]) => `<button data-ppltab="${k}" class="${st.tab === k ? "on" : ""}" title="${esc(tip)}">${t}</button>`).join("")}</div>
      <div class="ibody">${body}</div></div>`;
  }

  function cellsOf(id, m) {           // часы жителя: только что раскрашенные, пока их не подтвердил сервер (до 30 с)
    const p = st.pending[id];
    if (p && Date.now() - p.at < 30000 && p.hours.join() !== m.sched.join()) return p.hours;
    delete st.pending[id];
    return m.sched;
  }
  // Кисти расписания. Сон и досуг убраны у всех жителей (12.11, mind.NEEDS_OFF): тогда и кистей «сон» и «досуг» нет —
  // эти часы ни на что не влияют, ночью жители работают, как днём (обзор № 10).
  const BRUSH = [["sleep", "сон", "#3d5a80"], ["work", "работа", "#a8823a"], ["joy", "досуг", "#5f8f4f"], ["any", "любое", "#4a4234"]];
  function schedTable(rows) {
    const gone = rows.some(b => restGone(mindOf(b.id)));
    const brushes = BRUSH.filter(([k]) => !gone || (k !== "sleep" && k !== "joy"));
    if (!brushes.some(([k]) => k === st.brush)) st.brush = "work";
    const seg = `<div class="seg brushes">${brushes.map(([k, t, c]) => `<button data-pbrush="${k}" class="${st.brush === k ? "on" : ""}"><i style="background:${c}"></i>${t}</button>`).join("")}</div>`;
    const hours = `<div class="phours">${Array.from({ length: 24 }, (_, i) => `<span>${i % 3 === 0 ? i : ""}</span>`).join("")}</div>`;
    const body = rows.map(b => {
      const m = mindOf(b.id), cells = cellsOf(b.id, m), now = m.hour != null ? Math.floor(m.hour) : -1;
      return `<tr><td class="nm"><b style="color:${b.color || "inherit"}">${esc(b.name)}</b> <span class="muted">${m.schedOwn ? "своё" : "обычное"}</span></td>
        <td><div class="pcells">${cells.map((c, i) => `<div class="pcell s-${c}${i === now ? " now" : ""}" data-pcell="${b.id}" data-h="${i}" title="${i}:00–${(i + 1) % 24}:00 — ${SLOTRU[c]}"></div>`).join("")}</div></td>
        <td>${m.schedOwn ? `<button class="small" data-preset="${b.id}" title="Вернуть обычное расписание (по линии работы)">обычное</button>` : ""}</td></tr>`;
    }).join("");
    const hint = gone
      ? `<div class="pplhint">Сон и досуг сейчас убраны у всех жителей: такие часы считаются «любыми», ночью жители работают, как днём.
        Остались кисти «работа» и «любое»; обведён текущий час игры.</div>`
      : `<div class="pplhint">Выберите кисть и проведите мышью по часам жителя; обведён текущий час игры. Сон — ночь в кровати, досуг — костёр
        и болтовня с соседями, работа — распорядок без отдыха (кроме срочного), любое — работа, пока житель не устал и не заскучал.</div>`;
    return `${hint}${seg}<table class="mx"><thead><tr><th></th><th>${hours}</th><th></th></tr></thead><tbody>${body}</tbody></table>`;
  }
  function schedView() {             // «Сводка → Расписание»: все жители
    const rows = working().filter(b => mindOf(b.id) && mindOf(b.id).sched);
    return rows.length ? schedTable(rows) : offNote();
  }
  function ownSched(b) {             // «Дела» в карточке: часы этого жителя
    const m = mindOf(b.id);
    if (b.dead || b.removing) return `<div class="muted">—</div>`;
    return m && m.sched ? schedTable([b]) : offNote(b.id);
  }

  function render() {
    if ((tab !== "people" && tab !== "summary") || st.paint) return;       // пока раскрашивают часы, клетки — у мыши
    if (document.body.classList.contains("dragging")) return;     // пока тащат вещь в «Вещах», слоты — у мыши
    const ae = document.activeElement;              // пока админ вписывает потолок расхода — не перерисовывать
    if (ae && ae.closest && ae.closest("#pplMain, #sumMain") && /^(INPUT|SELECT|TEXTAREA)$/.test(ae.tagName) && ae.type !== "color") return;
    if (!["help", "schedule", "busy"].includes(st.view)) st.view = "help";     // карточка — вкладка «Жители», расход — вкладка «Расход»
    help = attentionRows().filter(r => r.npc);
    const red = help.filter(r => r.tone === "red").length;
    for (const id of ["pplHelpN", "navHelp"]) { $(id).textContent = red; $(id).classList.toggle("hide", !red); }
    if (tab === "summary") {
      for (const b of document.querySelectorAll("#pplViews [data-pplview]")) b.classList.toggle("on", b.dataset.pplview === st.view);
      $("pplNote").textContent = S.mindsOn || st.view === "help" || st.view === "busy" ? "" : "характер выключен — «❤ Характер» в «Правилах жителей» (вкладка «Жители»)";
      setHtml("sumMain", st.view === "schedule" ? schedView() : st.view === "busy" ? busyView() : helpView());
      return;
    }
    const all = bots();
    // 12.10 (просьба пользователя): жители по местам — без деревни и каждая деревня своим списком с заголовком
    const V = S.village, places = vilPlaces(V), keyOf = id => { const v = V ? placeOf(V, id) : null; return v == null ? "base" : String(v); };
    const living = all.filter(b => !b.dead), fallen = all.filter(b => b.dead);     // погибшие насовсем — своей группой внизу (21.11)
    const groups = places.map(pl => ({ pl, list: living.filter(b => keyOf(b.id) === (pl.id == null ? "base" : String(pl.id))) })).filter(g => g.list.length);
    const placed = new Set(groups.flatMap(g => g.list.map(b => b.id)));
    const rest = living.filter(b => !placed.has(b.id));
    setHtml("pplBar", (groups.length > 1 || rest.length || fallen.length
      ? groups.map(g => `<div class="pgroup" title="${g.pl.id == null ? esc(baseTip(V)) : "Деревня «" + esc(g.pl.name) + "»"}">${g.pl.id == null ? "🌲 " + baseName(V) : "🏘 " + esc(g.pl.name)} <span class="count">${g.list.length}</span></div>`
          + g.list.map(colon).join("")).join("") + (rest.length ? `<div class="pgroup">без места</div>` + rest.map(colon).join("") : "")
      : living.map(colon).join(""))
      + (fallen.length ? `<div class="pgroup" title="Пермасмерть: погибли насовсем; карточка — запись о смерти, «Оживить» и «Удалить из списка»">💀 погибшие <span class="count">${fallen.length}</span></div>` + fallen.map(colon).join("") : ""));
    setHtml("pplMain", inspect());
  }
  // «Нужна помощь»: то, что прежде было «Требует внимания» на «Обзоре», — только про жителей (сервер — в «Сервере»)
  function helpView() {
    if (!help.length) return `<div class="helpv"><div class="attok">✓ Жителям сейчас помощь не нужна.</div></div>`;
    const parts = [["red", "Беда — нужна помощь"], ["amber", "Не выходит дело"], ["grey", "К сведению"]];
    return `<div class="helpv"><div class="pplhint">Красное — беда: голод, раны, смерть, распорядок на паузе, сбой агента. «Карточка» открывает жителя —
      там управление, распорядок и журнал. Красные строки считает значок у «Жители» вверху.</div>`
      + parts.map(([t, title]) => { const xs = help.filter(r => r.tone === t);
        return xs.length ? `<h4>${title} <span class="count">${xs.length}</span></h4>` + xs.map(r => r.h).join("") : ""; }).join("") + `</div>`;
  }
  function open(id) { st.sel = +id; save(); showTab("people"); }
  function openView(v) { st.view = v; save(); showTab("summary"); render(); }

  const roots = [$("tab-people"), $("tab-summary")];
  const onClick = e => {
    const t = e.target.closest("[data-pplsel],[data-pplview],[data-ppltab],[data-pwork],[data-pworkreset],[data-pbrush],[data-preset],[data-pplplayers],[data-need]");
    if (!t) return;
    const d = t.dataset;
    if (d.need) {                     // нужда вручную: −/+ 10 %, выключить (максимум, не убывает) / включить
      if (t.disabled || st.sel == null) return;
      const bot = st.sel, key = bot + "|" + d.need, m = mindOf(bot);
      const x0 = d.need === "health" ? healthOf(bot) : m && (m.needs || []).find(n => n.k === d.need);
      if (x0) {                       // сразу на шкале; сервер догонит
        const x = needView(bot, x0), cur = x.v ?? 0, lo = x0.n ? Math.min(1, 1 / x0.n.hpMax) : 0;     // здоровье — не ниже 1
        const v = d.nop === "add" ? Math.min(1, cur + 0.1) : d.nop === "sub" ? Math.max(lo, cur - 0.1) : d.nop === "off" || d.nop === "full" ? 1 : (x.off ? 1 : cur);
        st.npend[key] = { v, off: d.nop === "off" ? true : d.nop === "on" ? false : !!x.off, at: Date.now() };
        render();
      }
      act("need", { bot, need: d.need, op: d.nop }).then(ok => {
        if (!ok) { delete st.npend[key]; render(); }
        else if (d.nop === "off" && d.need !== "health") toast("Нужда выключена: на максимуме и не убывает", true);
      });
      return;
    }
    if (d.pplsel !== undefined) st.sel = +d.pplsel;
    if (d.pplview) st.view = d.pplview;
    if (d.ppltab) st.tab = d.ppltab;
    if (d.pbrush) st.brush = d.pbrush;
    if (d.preset !== undefined) { delete st.pending[d.preset]; act("npc", { op: "mindhours", bot: +d.preset, reset: true }); }
    if (d.pplplayers !== undefined) { selectPlayer("npc:" + d.pplplayers); showTab("players"); return; }
    save();
    if (d.pplview && tab !== "summary") { showTab("summary"); return; }
    render();
  };
  function paintCell(c) {
    const id = c.dataset.pcell, m = mindOf(id);
    if (!m) return;
    if (!st.paint[id]) st.paint[id] = cellsOf(id, m).slice();
    st.paint[id][+c.dataset.h] = st.brush;
    c.className = c.className.replace(/s-\w+/, "s-" + st.brush);
  }
  for (const root of roots) {
    root.addEventListener("click", onClick);
    root.addEventListener("mousedown", e => {
      const c = e.target.closest("[data-pcell]");
      if (!c || e.button !== 0) return;
      e.preventDefault();
      st.paint = {};
      paintCell(c);
    });
    root.addEventListener("mouseover", e => {
      if (!st.paint) return;
      const c = e.target.closest("[data-pcell]");
      if (c) paintCell(c);
    });
  }
  document.addEventListener("mouseup", () => {
    if (!st.paint) return;
    const done = st.paint;
    st.paint = null;
    for (const [id, hours] of Object.entries(done)) {
      st.pending[id] = { hours, at: Date.now() };
      act("npc", { op: "mindhours", bot: +id, hours });
    }
    render();
  });
  document.addEventListener("click", e => {    // «Нужды и характер» из карточки жителя на вкладке «Игроки»
    const o = e.target.closest("[data-pplopen]");
    if (o) open(+o.dataset.pplopen);
  });
  // красный значок у «Жители» вверху и у «Сводки» — сразу к списку бед (сама кнопка открывает последнюю подвкладку, как раньше)
  $("navNpc").addEventListener("click", e => { e.stopPropagation(); openView("help"); });
  $("navHelp").addEventListener("click", e => { e.stopPropagation(); openView("help"); });
  return { render, open, openView };
})();
// ---------- библиотека построек ----------
// Типы зданий из чертежей ботов (admin/buildings.py) с 3D-моделью из настоящих форм и текстур игры (те же грани, что
// идут в иконки), и здания, что уже стоят: чьи, достроены ли, куда смотрит дверь. three.js грузится при первом открытии.
const LIB = (() => {
  const L = { cat: null, at: 0, sel: null, tex: new Map(), geos: new Map(), view: null, thumbs: new Map(), thumbR: null, spin: false, edit: null,
              tab: "boxes", selBox: null, timer: 0 };
  const RB = { asked: ["перестройка заказана", "var(--accent)"], working: ["перестраивается", "var(--accent)"], done: ["перестроен", "var(--green)"], failed: ["перестройка не вышла", "var(--red)"] };
  const FACE = { center: ["дверью к центру", "var(--green)"], aside: ["дверью вбок", "var(--accent)"], away: ["дверью прочь от центра", "var(--red)"] };
  const SIDE = { north: "север", south: "юг", east: "восток", west: "запад" };
  const HAY = "game:block/hay/normal-top", HAYSIDE = "game:block/hay/normal-side";

  // Имя в родительном падеже для «дом …»: Ждана → Жданы, Добрыня → Добрыни, Тихон → Тихона (как в панели на Python).
  function gen(name) {
    const n = String(name || ""), low = n.toLowerCase(), last = low.slice(-1);
    if (!n || !/[а-яё]/.test(last)) return n;
    if (last === "а") return n.slice(0, -1) + ("гкхжшщч".includes(low.slice(-2, -1)) ? "и" : "ы");
    if (last === "я") return n.slice(0, -1) + "и";
    if (last === "ь" || last === "й") return n.slice(0, -1) + "я";
    if ("бвгджзклмнпрстфхцчшщ".includes(last)) return n + "а";
    return n;
  }
  function script(src) {
    return new Promise((ok, bad) => { const s = document.createElement("script"); s.src = src; s.onload = ok; s.onerror = () => bad(new Error(src)); document.head.appendChild(s); });
  }
  async function three() {
    if (window.THREE && THREE.OrbitControls) return true;
    try {
      if (!window.THREE) await script("https://cdnjs.cloudflare.com/ajax/libs/three.js/r128/three.min.js");
      if (!THREE.OrbitControls) await script("https://cdn.jsdelivr.net/npm/three@0.128.0/examples/js/controls/OrbitControls.js");
      return true;
    } catch (e) { return false; }
  }
  async function catalog(force) {
    if (!force && L.cat && Date.now() - L.at < 15000) return L.cat;
    try { L.cat = await etagFetch("/api/buildings").then(r => r.json()); L.at = Date.now(); } catch (e) {}
    return L.cat;
  }

  // Текстура из ассетов игры: пиксели как в игре, v сверху вниз (как uv в формах игры).
  function texture(loc) {
    if (!L.tex.has(loc)) L.tex.set(loc, new Promise(ok => {
      new THREE.TextureLoader().load("/api/tex?loc=" + encodeURIComponent(loc), t => {
        t.magFilter = THREE.NearestFilter; t.minFilter = THREE.NearestMipmapLinearFilter;
        t.flipY = false; t.encoding = THREE.sRGBEncoding; t.anisotropy = 4; t.needsUpdate = true;
        ok(t);
      }, undefined, () => ok(null));
    }));
    return L.tex.get(loc);
  }
  function material(t, tint) {
    return new THREE.MeshLambertMaterial({ map: t, color: tint ? 0x9cc46a : 0xffffff, alphaTest: 0.35, side: THREE.DoubleSide });
  }

  // Модель блока: грани (tl, tr, bl в долях блока, их uv) — одна геометрия с группой на каждую текстуру.
  function blockGeo(code) {
    if (!L.geos.has(code)) L.geos.set(code, (async () => {
      const m = await fetch("/api/blockmodel?code=" + encodeURIComponent(code)).then(r => r.ok ? r.json() : null).catch(() => null);
      if (!m || !m.q || !m.q.length) return null;
      const byKey = new Map();
      for (const q of m.q) { const k = q[15] + ":" + q[16]; if (!byKey.has(k)) byKey.set(k, []); byKey.get(k).push(q); }
      const pos = [], uv = [], geo = new THREE.BufferGeometry(), mats = [];
      for (const [k, qs] of byKey) {
        const start = pos.length / 3;
        for (const q of qs) {
          const tl = q.slice(0, 3), tr = q.slice(3, 6), bl = q.slice(6, 9), br = [tr[0] + bl[0] - tl[0], tr[1] + bl[1] - tl[1], tr[2] + bl[2] - tl[2]];
          const ua = q.slice(9, 11), ub = q.slice(11, 13), uc = q.slice(13, 15), ud = [ub[0] + uc[0] - ua[0], ub[1] + uc[1] - ua[1]];
          for (const [p, t] of [[bl, uc], [br, ud], [tr, ub], [bl, uc], [tr, ub], [tl, ua]]) { pos.push(...p); uv.push(...t); }
        }
        geo.addGroup(start, pos.length / 3 - start, mats.length);
        const [ti, tint] = k.split(":").map(Number);
        mats.push(material(await texture(m.tex[ti]), tint));
      }
      geo.setAttribute("position", new THREE.Float32BufferAttribute(pos, 3));
      geo.setAttribute("uv", new THREE.Float32BufferAttribute(uv, 2));
      geo.computeVertexNormals();
      geo.computeBoundingBox();
      return { geo, mats };
    })());
    return L.geos.get(code);
  }

  // Здание из клеток типа: блоки на своих местах, поленницы, дверь стороной к своей стене, лежанка от ног к голове.
  async function build(model) {
    const g = new THREE.Group();
    const codes = [...new Set(model.cells.map(c => c[3]).concat(model.door ? [model.door.code || "door-crude"] : []))].filter(c => !c.startsWith("bed-"));
    const geos = new Map(await Promise.all(codes.map(async c => [c, await blockGeo(c)])));
    for (const [x, y, z, code] of model.cells) {
      if (code.startsWith("bed-")) continue;
      const b = geos.get(code);
      if (!b) continue;
      if (code.startsWith("firewood")) {             // поленница: четыре полена по два в ряд
        for (const [dx, dy] of [[-0.25, -0.375], [0.25, -0.375], [-0.25, -0.125], [0.25, -0.125]]) {
          const m = new THREE.Mesh(b.geo, b.mats); m.position.set(x + dx, y + dy, z); m.userData.y = y; g.add(m);
        }
        continue;
      }
      const m = new THREE.Mesh(b.geo, b.mats); m.position.set(x, y, z); m.userData.y = y; g.add(m);
    }
    const d = model.door;
    if (d && d.at) {
      const b = geos.get(d.code || "door-crude");
      if (b) {
        const pivot = new THREE.Group(), m = new THREE.Mesh(b.geo, b.mats);
        m.position.set(-0.5, 0, -0.5); pivot.add(m);
        pivot.position.set(d.at[0] + 0.5, d.at[1], d.at[2] + 0.5);
        pivot.rotation.y = { south: 0, north: Math.PI, east: Math.PI / 2, west: -Math.PI / 2 }[d.side] || 0;
        pivot.userData.y = d.at[1]; g.add(pivot);
      }
    }
    const bed = model.bed;
    if (bed && bed.head && bed.feet) {
      const top = await texture(HAY), side = await texture(HAYSIDE);
      const x0 = Math.min(bed.head[0], bed.feet[0]), x1 = Math.max(bed.head[0], bed.feet[0]) + 1;
      const z0 = Math.min(bed.head[2], bed.feet[2]), z1 = Math.max(bed.head[2], bed.feet[2]) + 1;
      const m = new THREE.Mesh(new THREE.BoxGeometry(x1 - x0 - 0.1, 0.35, z1 - z0 - 0.1),
        [material(side), material(side), material(top), material(top), material(side), material(side)]);
      m.position.set((x0 + x1) / 2, bed.head[1] + 0.175, (z0 + z1) / 2); m.userData.y = bed.head[1]; g.add(m);
    }
    return g;
  }
  function frame(camera, controls, obj, dir) {
    const box = new THREE.Box3().setFromObject(obj), c = box.getCenter(new THREE.Vector3()), s = box.getSize(new THREE.Vector3());
    const r = Math.max(s.x, s.y, s.z) * 0.5 + 0.5, dist = r / Math.sin((camera.fov * Math.PI / 180) / 2) * 0.95;
    const v = new THREE.Vector3(...(dir || [1, 0.75, 1.15])).normalize();
    camera.position.copy(c.clone().add(v.multiplyScalar(dist)));
    camera.near = 0.1; camera.far = dist * 6; camera.updateProjectionMatrix();
    if (controls) { controls.target.copy(c); controls.update(); } else camera.lookAt(c);
  }
  function lights(scene) {
    scene.add(new THREE.HemisphereLight(0xfff4de, 0x3a3226, 0.75));
    const sun = new THREE.DirectionalLight(0xffffff, 0.75); sun.position.set(6, 12, 8); scene.add(sun);
  }

  // Картинка карточки: тот же 3D, снятый один раз в полоборота.
  async function thumb(t) { return snapshot(t.id, "/api/buildings/model?type=" + t.id); }
  const boxKey = b => "box:" + b.id + ":" + (b.hash || "");
  async function snapshot(key, url) {
    if (L.thumbs.has(key)) return L.thumbs.get(key);
    const model = await fetch(url).then(r => r.ok ? r.json() : null).catch(() => null);
    if (!model) return null;
    if (!L.thumbR) {
      L.thumbR = new THREE.WebGLRenderer({ antialias: true, alpha: true, preserveDrawingBuffer: true });
      L.thumbR.setSize(360, 220); L.thumbR.outputEncoding = THREE.sRGBEncoding;
    }
    const scene = new THREE.Scene(), cam = new THREE.PerspectiveCamera(32, 360 / 220, 0.1, 500);
    lights(scene);
    const g = await build(model); scene.add(g);
    frame(cam, null, g);
    L.thumbR.render(scene, cam);
    const img = L.thumbR.domElement.toDataURL("image/png");
    L.thumbs.set(key, img);
    return img;
  }

  // ---- окно ----
  function ago(t) {
    const s = Date.now() / 1000 - t;
    return s < 90 ? "только что" : s < 3600 ? Math.round(s / 60) + " мин назад" : s < 86400 ? Math.round(s / 3600) + " ч назад" : Math.round(s / 86400) + " дн. назад";
  }
  function boxTags(b) {
    let h = "";
    if (b.changed && b.diff && Date.now() / 1000 - b.changed < 3 * 3600)
      h += `<span class="tag" style="background:var(--accent)2e;color:var(--accent)" title="Мод осматривает рамку раз в пару минут">изменилась ${ago(b.changed)}: ${b.diff} бл.</span> `;
    if (b.spill) h += `<span class="tag" style="background:var(--red)2e;color:var(--red)" title="Рядом с рамкой снаружи стоят построенные блоки: здание выросло (в 3D — красным)">за рамкой: ${b.spill} бл.</span> `;
    return h + facing(b.facing) + (/^\d+$/.test(String(b.owner || "")) ? " " + rbTag(b.owner) : "");
  }
  function boxCards() {
    const C = L.cat, list = C.boxes || [];
    setHtml("libCards", list.length ? list.map(b => `<div class="libcard ${b.id === L.selBox ? "on" : ""}" data-libbox="${b.id}">
        ${L.thumbs.has(boxKey(b)) ? `<img src="${L.thumbs.get(boxKey(b))}" alt="">` : `<div class="ph">…</div>`}
        <div class="t">${esc(b.name || "постройка " + b.id)}</div>
        <div class="m">${b.size[0]}×${b.size[2]}, высота ${b.size[1]} · ${b.blocks} бл. · осмотрена ${b.scanned ? ago(b.scanned) : "—"}</div>
        <div class="m">${boxTags(b)}</div></div>`).join("")
      : `<div class="empty">Рамок пока нет. Панель сама ставит их раз в минуту вокруг домов жителей, построек деревни и того, что жители достроили по чертежу; мод осматривает каждую раз в пару минут.</div>`);
  }
  function cards() {
    const C = L.cat;
    for (const b of document.querySelectorAll("[data-libtab]")) b.classList.toggle("on", b.dataset.libtab === L.tab);
    if (L.tab === "boxes") { boxCards(); return; }
    setHtml("libCards", C.types.length ? C.types.map(t => `<div class="libcard ${t.id === L.sel ? "on" : ""}" data-libtype="${t.id}">
        ${L.thumbs.has(t.id) ? `<img src="${L.thumbs.get(t.id)}" alt="">` : `<div class="ph">…</div>`}
        <div class="t">${esc(t.title)}</div>
        <div class="m">${t.blocks} блоков · чертежей ${t.plans.length} · стоит ${t.built.length}${t.built.length ? ": " + esc(t.built.join(", ")) : ""}</div></div>`).join("")
      : `<div class="empty">Чертежей построек пока нет: их пишут жители, когда собираются строить (хижины плотника, дом по чертежу).</div>`);
  }
  async function thumbs() {
    for (const b of L.cat.boxes || []) {
      if (L.thumbs.has(boxKey(b))) continue;
      await snapshot(boxKey(b), "/api/buildings/box?id=" + b.id);
      cards();
    }
    for (const t of L.cat.types) {
      if (L.thumbs.has(t.id)) continue;
      await thumb(t);
      cards();
    }
  }
  function facing(f) {
    if (!f) return "";
    const [w, col] = FACE[f.kind] || ["", "var(--muted)"];
    return `<span class="tag" style="background:${col}2e;color:${col}" title="Дверь на ${SIDE[f.side] || f.side}; центр деревни «${esc(f.village || "")}» — ${f.angle}° от её направления${f.kind !== "center" ? ". К центру смотрела бы сторона «" + (SIDE[f.best] || f.best) + "»" : ""}">${w}</span>`;
  }
  // Последняя перестройка дома этого жителя: заказана, идёт, вышла или нет.
  function rebuildOf(owner) {
    const list = ((L.cat || {}).rebuilds || []).filter(r => String(r.owner) === String(owner));
    return list.length ? list[list.length - 1] : null;
  }
  function rbTag(owner) {
    const r = rebuildOf(owner);
    if (!r || (r.state === "done" && Date.now() / 1000 - (r.end || r.t) > 3600)) return "";
    const [w, col] = RB[r.state] || ["", "var(--muted)"];
    return `<span class="tag" style="background:${col}2e;color:${col}" title="${esc((r.builderName || "") + ": " + (r.msg || ""))}">${w}</span>`
      + (r.state === "failed" ? ` <button class="small" data-libretry="${esc(r.job)}" title="Тот же строитель продолжит: что уже разобрано или поставлено, пропустит">Повторить</button>` : "");
  }
  function info(t) {
    const C = L.cat, here = C.built.filter(b => b.type === t.id);
    setHtml("libInfo", `<div class="libtitle">${esc(t.title)}</div>
      <div class="meta">${t.size[0]}×${t.size[2]} клеток с крышей, высота ${t.size[1]} · ${t.blocks} блоков · чертил${t.by.length > 1 ? "и" : ""} ${esc(t.by.join(", "))}</div>
      <div class="libmats">${t.materials.map(([m, n]) => `<span>${esc(m)} <b>×${n}</b></span>`).join("")}</div>
      <div class="listhead">Где стоит</div>
      ${here.length ? here.map(b => `<div class="librow"><b>${esc(b.ownerName || "житель " + b.owner)}</b>
        <span class="muted">${b.corner ? coords({ x: b.corner[0], y: b.corner[1], z: b.corner[2] }) : ""}</span>
        ${b.complete ? "" : `<span class="tag lock" title="Не хватило: ${esc(b.lack || "")}">не достроен</span>`} ${facing(b.facing)}
        <span class="muted">строил ${esc(b.builderName || "житель " + b.builder)}</span> ${rbTag(b.owner)}
        <span class="spacer"></span>${/^\d+$/.test(String(b.owner)) ? `<button class="small" data-libedit="${esc(b.owner)}" title="Повернуть или сдвинуть дом и приказать перестроить">Повернуть / перенести</button>` : ""}</div>`).join("")
        : `<div class="empty">Нигде: только чертёж.</div>`}`);
  }
  async function show(id) {
    L.sel = id;
    L.selBox = null;
    L.edit = null;
    const t = L.cat.types.find(x => x.id === id);
    cards();
    if (!t) return;
    info(t);
    const V = L.view;
    $("libHint").textContent = "Строю модель…";
    const model = await fetch("/api/buildings/model?type=" + id).then(r => r.json()).catch(() => null);
    if (!model || L.sel !== id) return;
    const g = await build(model);
    if (L.sel !== id) return;
    if (V.obj) V.scene.remove(V.obj);
    V.obj = g; V.scene.add(g);
    $("libCut").max = model.size[1]; $("libCut").value = model.size[1]; cut();
    frame(V.camera, V.controls, g);
    $("libHint").textContent = "Мышь: левая — вращать, правая — двигать, колесо — ближе и дальше";
  }
  async function showBox(id, keepView) {
    L.selBox = id; L.sel = null; L.edit = null;
    const b = (L.cat.boxes || []).find(x => x.id === id);
    cards();
    if (!b) return;
    boxInfo(b);
    const V = L.view;
    if (!keepView) $("libHint").textContent = "Строю модель…";
    const model = await fetch("/api/buildings/box?id=" + id).then(r => r.ok ? r.json() : null).catch(() => null);
    if (!model || L.selBox !== id) return;
    const g = await build(model);
    if (L.selBox !== id) return;
    const [w, h, d] = model.size;
    const frameLines = new THREE.LineSegments(new THREE.EdgesGeometry(new THREE.BoxGeometry(w, h, d)), new THREE.LineBasicMaterial({ color: 0x6fa3c8 }));
    frameLines.position.set(w / 2, h / 2, d / 2); g.add(frameLines);
    for (const [x, y, z] of model.spilled || []) {
      const m = new THREE.LineSegments(new THREE.EdgesGeometry(new THREE.BoxGeometry(1.02, 1.02, 1.02)), new THREE.LineBasicMaterial({ color: 0xd66a4f }));
      m.position.set(x - model.box[0] + 0.5, y - model.box[1] + 0.5, z - model.box[2] + 0.5); g.add(m);
    }
    if (V.obj) V.scene.remove(V.obj);
    V.obj = g; V.scene.add(g);
    $("libCut").max = h; if (!keepView) $("libCut").value = h; cut();
    if (!keepView) frame(V.camera, V.controls, g);
    $("libHint").textContent = "Голубая рамка — что осматривает мод; красным — построенное снаружи рамки";
  }
  function boxInfo(b) {
    const plan = (L.cat.built || []).find(x => String(x.owner) === String(b.owner));
    setHtml("libInfo", `<div class="libtitle">${esc(b.name || "постройка " + b.id)}</div>
      <div class="meta">${b.ownerName && b.ownerName !== b.owner ? "хозяин " + esc(b.ownerName) + " · " : ""}${b.village ? "деревня «" + esc(b.village) + "» · " : ""}рамка ${b.size[0]}×${b.size[2]}, высота ${b.size[1]}: ${coords({ x: b.box[0], y: b.box[1], z: b.box[2] })} — ${coords({ x: b.box[3], y: b.box[4], z: b.box[5] })}</div>
      <div class="meta">осмотрена ${b.scanned ? ago(b.scanned) : "—"}${b.changed ? " · менялась " + ago(b.changed) + (b.diff ? " (" + b.diff + " бл.)" : "") : ""}${b.plan ? " · чертёж " + esc(b.plan) : ""}${b.note ? " · " + esc(b.note) : ""}</div>
      <div class="row" style="margin:6px 0;gap:6px;flex-wrap:wrap">${boxTags(b)}<span class="spacer"></span>
        ${plan && /^\d+$/.test(String(b.owner || "")) ? `<button class="small" data-libedit="${esc(b.owner)}" title="Повернуть или сдвинуть дом и приказать перестроить">Повернуть / перенести</button>` : ""}</div>
      <div class="libmats">${(b.materials || []).map(([m, n]) => `<span>${esc(m)} <b>×${n}</b></span>`).join("")}</div>
      ${b.spill ? `<div class="hint">За рамкой стоит построенное (${b.spill} бл.): здание выросло — при перестройке рамка встанет по новому чертежу.</div>` : ""}`);
  }
  // Пока окно открыто: раз в 30 с новый список; здание, что изменилось, рисуется заново.
  async function refresh() {
    if ($("lib").classList.contains("hide")) { clearInterval(L.timer); L.timer = 0; return; }
    if (L.edit) return;
    const before = new Map((L.cat.boxes || []).map(b => [b.id, b.hash]));
    await catalog(true);
    cards();
    thumbs();
    const b = L.selBox && (L.cat.boxes || []).find(x => x.id === L.selBox);
    if (b && before.get(b.id) !== b.hash) showBox(b.id, true);
    else if (b) boxInfo(b);
  }
  function cut() {
    const V = L.view, y = +$("libCut").value;
    if (!V || !V.obj) return;
    V.obj.traverse(o => { if (o.userData.y !== undefined) o.visible = o.userData.y < y; });
    $("libCutVal").textContent = y >= +$("libCut").max ? "весь" : "до " + y;
  }
  function viewer() {
    if (L.view) return L.view;
    const box = $("libCanvas"), r = new THREE.WebGLRenderer({ antialias: true });
    r.outputEncoding = THREE.sRGBEncoding; r.setPixelRatio(window.devicePixelRatio || 1);
    r.setClearColor(0x1b1711);
    box.prepend(r.domElement);
    const scene = new THREE.Scene(), camera = new THREE.PerspectiveCamera(40, 1, 0.1, 1000);
    lights(scene);
    const grid = new THREE.GridHelper(40, 40, 0x3a3124, 0x262016); grid.position.y = -0.01; scene.add(grid);
    const controls = new THREE.OrbitControls(camera, r.domElement);
    controls.enableDamping = true; controls.dampingFactor = 0.12;
    L.view = { r, scene, camera, controls, obj: null, grid };
    const loop = () => {
      if ($("lib").classList.contains("hide")) { L.view.raf = 0; return; }
      const w = box.clientWidth, h = box.clientHeight;
      if (r.domElement.width !== Math.floor(w * r.getPixelRatio()) || r.domElement.height !== Math.floor(h * r.getPixelRatio())) {
        r.setSize(w, h, false); camera.aspect = w / Math.max(1, h); camera.updateProjectionMatrix();
      }
      if (L.spin && L.view.obj) { L.view.obj.rotation.y += 0.004; }
      controls.update(); r.render(scene, camera);
      L.view.raf = requestAnimationFrame(loop);
    };
    L.view.start = () => { if (!L.view.raf) L.view.raf = requestAnimationFrame(loop); };
    return L.view;
  }
  // ---- поворот и перенос стоящего здания ----
  async function editStart(owner) {
    const b = L.cat.built.find(x => String(x.owner) === String(owner));
    if (!b) return;
    L.edit = { owner: String(owner), turns: 0, dx: 0, dz: 0, builder: b.builder, b };
    if (b.type && L.sel !== b.type) { L.sel = b.type; cards(); }
    await editShow();
  }
  async function editShow() {
    const E = L.edit, V = L.view;
    if (!E || !V) return;
    $("libHint").textContent = "Строю модель…";
    const pv = await fetch(`/api/buildings/preview?owner=${encodeURIComponent(E.owner)}&turns=${E.turns}&dx=${E.dx}&dz=${E.dz}`).then(r => r.ok ? r.json() : null).catch(() => null);
    if (!pv || L.edit !== E) return;
    const g = await build(pv);
    if (L.edit !== E) return;
    // Где дом стоит сейчас — голубой след на земле; стрелка — к центру деревни.
    const ghost = new THREE.MeshBasicMaterial({ color: 0x6fa3c8, transparent: true, opacity: 0.32, depthWrite: false });
    for (const [x, z] of pv.ghost) {
      const m = new THREE.Mesh(new THREE.PlaneGeometry(0.96, 0.96), ghost);
      m.rotation.x = -Math.PI / 2; m.position.set(x + 0.5, 0.03, z + 0.5); g.add(m);
    }
    if (pv.centerRel) {
      const c = new THREE.Vector3(pv.size[0] / 2, 0.15, pv.size[2] / 2), to = new THREE.Vector3(pv.centerRel[0] + 0.5, 0.15, pv.centerRel[1] + 0.5);
      const dir = to.clone().sub(c); dir.y = 0;
      if (dir.length() > 0.5) g.add(new THREE.ArrowHelper(dir.normalize(), c, Math.max(pv.size[0], pv.size[2]) * 0.9, 0xd9a441, 0.9, 0.6));
    }
    if (V.obj) V.scene.remove(V.obj);
    V.obj = g; V.scene.add(g);
    $("libCut").max = pv.size[1]; $("libCut").value = pv.size[1]; cut();
    if (!E.framed) { frame(V.camera, V.controls, g); E.framed = true; }
    $("libHint").textContent = "Голубым — где дом стоит сейчас; стрелка — к центру деревни";
    E.pv = pv;
    editPanel();
  }
  function editPanel() {
    const E = L.edit, pv = E.pv, b = E.b, f = pv.facing;
    const turn = ["без поворота", "на 90° по часовой", "на 180°", "на 90° против часовой"][E.turns];
    const shift = (E.dx || E.dz) ? `сдвиг ${E.dx > 0 ? "на восток " + E.dx : E.dx < 0 ? "на запад " + -E.dx : ""}${E.dx && E.dz ? ", " : ""}${E.dz > 0 ? "на юг " + E.dz : E.dz < 0 ? "на север " + -E.dz : ""}` : "на том же месте";
    const bots = (S && S.bots || []).filter(x => !x.removing && !x.dead);
    const opts = bots.map(x => `<option value="${x.id}" ${x.id === E.builder ? "selected" : ""}>${esc(x.name)}${x.id === b.builder ? " (строил этот дом)" : ""}</option>`).join("");
    const same = !E.turns && !E.dx && !E.dz;
    setHtml("libInfo", `<div class="libtitle">Дом ${esc(b.ownerName ? gen(b.ownerName) : "жителя " + b.owner)}: поворот и перенос</div>
      <div class="meta">${esc(turn)}, ${esc(shift)} · дверь ${f ? "на " + (SIDE[f.side] || f.side) : "—"} ${facing(f)}</div>
      <div class="row" style="margin:8px 0;flex-wrap:wrap;gap:6px">
        <button class="small" data-libturn="-1" title="На 90° против часовой стрелки">↺ повернуть</button>
        <button class="small" data-libturn="1" title="На 90° по часовой стрелке">↻ повернуть</button>
        <button class="small" data-libcenter ${f && f.kind !== "center" ? "" : "disabled"} title="Повернуть так, чтобы дверь смотрела к центру деревни">🚪 дверью к центру</button>
        <span style="width:12px"></span>
        <button class="small" data-libmove="0,-1" title="На блок к северу">↑ север</button>
        <button class="small" data-libmove="0,1" title="На блок к югу">↓ юг</button>
        <button class="small" data-libmove="-1,0" title="На блок к западу">← запад</button>
        <button class="small" data-libmove="1,0" title="На блок к востоку">→ восток</button>
        <button class="small" data-libmove="reset" ${same ? "disabled" : ""}>сбросить</button>
      </div>
      <div class="row" style="gap:8px;align-items:center;flex-wrap:wrap">
        <label>Перестроит: <select id="libBuilder">${opts}</select></label>
        <span class="spacer"></span>
        <button data-libcancel>Отмена</button>
        <button class="go" data-libgo ${same ? "disabled" : ""}>Перестроить</button>
      </div>
      <div class="hint">Строитель разберёт дом — крышу, стены, дверь, лежанку, поленницы (всё в сумку, что не влезет — у дома) — и соберёт его заново по тому же чертежу, ${esc(turn)}${E.dx || E.dz ? ", " + esc(shift) : ""}. Высота та же: на новом месте земля должна быть вровень.</div>`);
  }
  function editTurn(d) { const E = L.edit; if (!E) return; E.turns = (E.turns + d + 4) % 4; editShow(); }
  function editCenter() {
    const E = L.edit, f = E && E.pv && E.pv.facing;
    if (!f) return;
    const order = ["north", "east", "south", "west"];
    E.turns = (E.turns + order.indexOf(f.best) - order.indexOf(f.side) + 8) % 4;
    editShow();
  }
  function editMove(v) {
    const E = L.edit;
    if (!E) return;
    if (v === "reset") { E.turns = 0; E.dx = 0; E.dz = 0; }
    else { const [x, z] = v.split(",").map(Number); E.dx += x; E.dz += z; }
    editShow();
  }
  async function editGo() {
    const E = L.edit;
    if (!E) return;
    const builder = +($("libBuilder") || {}).value || E.builder;
    const ok = await act("rebuild", { owner: E.owner, turns: E.turns, dx: E.dx, dz: E.dz, builder });
    if (!ok) return;
    L.edit = null;
    await catalog(true);
    if (L.sel) show(L.sel);
  }
  function editCancel() { L.edit = null; if (L.sel) show(L.sel); }

  async function open(id) {
    $("lib").classList.remove("hide");
    setHtml("libCards", `<div class="empty">Загружаю…</div>`);
    if (!await three()) { setHtml("libCards", `<div class="empty" style="color:var(--red)">Не загрузился three.js (нужен интернет): без него 3D не показать.</div>`); return; }
    await catalog(true);
    if (!L.cat) { setHtml("libCards", `<div class="empty">Панель не ответила.</div>`); return; }
    $("libSub").textContent = `зданий в рамках: ${(L.cat.boxes || []).length} · типов в чертежах: ${L.cat.types.length}`;
    viewer().start();
    if (id && String(id).startsWith("box:")) { L.tab = "boxes"; id = +String(id).slice(4); }
    else if (id) L.tab = "types";
    cards();
    if (L.tab === "boxes") {
      const first = (typeof id === "number" ? id : null) || L.selBox || ((L.cat.boxes || [])[0] || {}).id;
      if (first) showBox(first);
    } else {
      const first = id || L.sel || (L.cat.types[0] || {}).id;
      if (first) show(first);
    }
    thumbs();
    if (!L.timer) L.timer = setInterval(refresh, 30000);
  }
  function close() { $("lib").classList.add("hide"); clearInterval(L.timer); L.timer = 0; }
  function tabTo(t) {
    L.tab = t; L.edit = null;
    cards();
    if (t === "boxes") { const b = L.selBox || ((L.cat.boxes || [])[0] || {}).id; if (b) showBox(b); }
    else { const s = L.sel || (L.cat.types[0] || {}).id; if (s) show(s); }
  }

  // Карточка на вкладке «Деревня»: здания этого места в рамках — что с ними, куда двери.
  async function card(place) {
    const C = await catalog(Date.now() - L.at > 10000);
    if (!C) return;
    const mine = b => place && place.id != null ? b.village === place.name || (!!b.facing && b.facing.village === place.name) : !b.village && !b.facing;
    const list = (C.boxes || []).filter(mine);
    setHtml("vilBuild", (list.length ? list.map(b => `<div class="librow"><b>${esc(b.name || "постройка " + b.id)}</b>
        <span class="muted">${b.size[0]}×${b.size[2]} · осмотрена ${b.scanned ? ago(b.scanned) : "—"}</span> ${boxTags(b)}
        <span class="spacer"></span><button class="small" data-libbox-open="${b.id}">3D</button></div>`).join("")
      : `<div class="empty">Зданий в рамках здесь пока нет.</div>`)
      + `<div class="hint">Рамки ставятся сами вокруг домов и построек; раз в пару минут мод их осматривает — видно, что изменилось.</div>`);
  }

  document.addEventListener("click", e => {
    const ed = e.target.closest("[data-libedit]");
    if (ed) { editStart(ed.dataset.libedit); return; }
    const tn = e.target.closest("[data-libturn]");
    if (tn) { editTurn(+tn.dataset.libturn); return; }
    if (e.target.closest("[data-libcenter]")) { editCenter(); return; }
    const mv = e.target.closest("[data-libmove]");
    if (mv) { editMove(mv.dataset.libmove); return; }
    if (e.target.closest("[data-libgo]")) { editGo(); return; }
    if (e.target.closest("[data-libcancel]")) { editCancel(); return; }
    const rt = e.target.closest("[data-libretry]");
    if (rt) { act("rebuild", { retry: rt.dataset.libretry }).then(ok => { if (ok) catalog(true).then(() => { if (L.sel) show(L.sel); }); }); return; }
    const bx = e.target.closest("[data-libbox]");
    if (bx) { showBox(+bx.dataset.libbox); return; }
    const tb = e.target.closest("[data-libtab]");
    if (tb) { tabTo(tb.dataset.libtab); return; }
    const t = e.target.closest("[data-libtype]");
    if (t) { show(t.dataset.libtype); return; }
    const ob = e.target.closest("[data-libbox-open]");
    if (ob) { open("box:" + ob.dataset.libboxOpen); return; }
  });
  document.addEventListener("keydown", e => { if (e.key === "Escape" && !$("lib").classList.contains("hide")) close(); });
  return { open, close, card, cut, reset: () => { if (L.view && L.view.obj) { L.view.obj.rotation.y = 0; frame(L.view.camera, L.view.controls, L.view.obj); } },
           spin: () => { L.spin = !L.spin; $("libSpin").classList.toggle("on", L.spin); } };
})();
const zoneStatuses = {active:'Активна', planned:'Запланирована', depleted:'Выработана', paused:'Приостановлена', retired:'Выведена из работы'};
// Вкладка «Зоны» (28.11, обзор панели № 11) — только короткий список: название, тип, состояние и «Открыть»; вся правка —
// в окне зоны (zone-editor.js). Вложенные зоны — под своей, с отступом.
function renderZones(cur) {
  $('zoneNew').dataset.zoneNew = cur.id == null ? 'base' : cur.id;
  const all = (S?.village?.zones || []).filter(z => z.place === cur.id), ids = new Set(all.map(z => z.id)), out = [];
  const walk = (parent, depth) => { for (const z of all.filter(z => (ids.has(z.parent) ? z.parent : null) === parent).sort((a, b) => a.name.localeCompare(b.name, 'ru'))) { out.push([z, depth]); if (depth < 6) walk(z.id, depth + 1); } };
  walk(null, 0);
  const q = ($('zoneFind').value || '').trim().toLocaleLowerCase();
  const rows = q ? out.filter(([z]) => (ruText(z.name) + ' ' + z.kindName).toLocaleLowerCase().includes(q)) : out;
  const when = t => new Date(t * 1000).toLocaleString('ru-RU', { day: 'numeric', month: 'numeric', hour: '2-digit', minute: '2-digit' });
  setHtml('vilZones', rows.map(([z, depth]) => {
    const o = z.observation || {};
    const scan = z.pending ? 'осматривается…' : (z.scanError ? '⚠ ' : '') + (o.scanned ? 'осмотрена ' + when(o.scanned) : z.scanError ? 'осмотр не удался' : 'не осмотрена');
    const st = z.status && z.status !== 'active' ? (zoneStatuses[z.status] || z.status).toLowerCase() : '';
    const run = z.run ? `<span class="tag" title="Идёт работа по шагам">⚙ ${esc(botOf(z.run.bot)?.name || 'житель')}</span>` : '';
    const tip = [ruText(z.name), z.kindName, z.boxes.map(b => posText(b.slice(0, 3)) + ' → ' + posText(b.slice(3))).join('; '), z.scanError ? 'осмотр: ' + ruLog(z.scanError).text : ''].filter(Boolean).join('\n');
    return `<div class="zrow${st ? ' off' : ''}" style="padding-left:${8 + depth * 18}px" title="${esc(tip)}">
      <span class="lnk zname" data-zone-manage="${esc(z.id)}">${depth ? '↳ ' : ''}${esc(ruText(z.name))}</span>
      <span class="muted">${esc(z.kindName)}${st ? ' · ' + esc(st) : ''}</span>${run}<span class="muted zscan">${esc(scan)}</span>
      <span class="acts"><button class="small" data-zone-manage="${esc(z.id)}" title="Настроить зону; там же — показать на карте, границы, работы, удаление">Открыть</button></span></div>`;
  }).join('') || `<div class="empty">${q ? 'Таких зон нет.' : 'Зон пока нет. «＋ Новая зона» — или житель скажет «зона создать».'}</div>`);
  if (typeof ZEDIT !== "undefined") ZEDIT.live();
}
$('zoneFind').addEventListener('input', () => { if (S?.village) renderVillage(); });
document.addEventListener('click', e => {
  const b = e.target.closest('[data-zone-map]'); if (!b || !b.dataset.zoneMap) return;
  const z = (S?.village?.zones || []).find(z => z.id === b.dataset.zoneMap); if (!z) return;
  const q = z.boxes[0]; if ($('zoneEditor').open) $('zoneEditor').close();
  $('follow').checked = false; showTab('map'); M.x = (q[0] + q[3] + 1) / 2; M.z = (q[2] + q[5] + 1) / 2; if (M.scale < 4) M.scale = 4; redraw();
});
function renderVillage() {
  $("vilBotNew").classList.toggle("hide", !S.npcMod);
  const V = S.village;
  if (!V) { setHtml("vilMembers", `<div class="empty">Доска деревни недоступна.</div>`); return; }
  const P = vilPlaces(V);
  if (VPLACE === "newest") VPLACE = Math.max(...P.map(p => p.id ?? 0)) || null;     // только что основанная
  const cur = P.find(p => p.id === VPLACE) || P[0];
  VPLACE = cur.id;
  renderZones(cur);
  const all = S.bots || [], bots = all.filter(b => !b.dead && placeOf(V, b.id) === cur.id), sp = spawn();
  const xz = (x, z) => xzOf(x, z);
  const at = p => posText(p);
  const since = t => { const s = Math.max(0, S.now - t); return s < 3600 ? Math.max(1, Math.round(s / 60)) + " мин" : s < 86400 ? Math.round(s / 3600) + " ч" : Math.round(s / 86400) + " д"; };
  $("vilTitle").textContent = cur.id == null ? "Жители без деревни" : "Жители";
  $("vilCount").textContent = bots.length || "";
  setHtml("vilPlaces", P.map(p => {
    const n = all.filter(b => !b.dead && placeOf(V, b.id) === p.id).length;
    return `<button data-vilplace="${p.id ?? "base"}" class="${p.id === cur.id ? "on" : ""}">${p.id == null ? "🌲 без деревни" : "🏘 " + esc(p.name)} <span class="count">${n}</span></button>`;
  }).join("") + `<button data-vilnew title="Новая деревня: название, потом центр щелчком по карте">＋ деревня</button>`);
  // строка жителя: имя (карточка бота), кем себя считает (его слова; ролей нет), чем занят и по чьему слову; ниже «сам о себе», распорядок, настроение
  setHtml("vilMembers", bots.length ? bots.map(b => {
    const m = V.members[String(b.id)] || {}, cl = String(m.calling || "").trim(), a = activityOf(b.id);
    const plot = m.plot ? (cur.plots || []).find(p => p.id === m.plot) : null;
    const tip = [brainLine(b), m.home ? "дом: " + at(m.home) : "", plot ? `участок ${plot.id}: ${VIL_PURPOSE[plot.purpose] || plot.purpose}` : ""].filter(Boolean).join(" · ");
    const self = m.doing ? `сам о себе: ${ruText(ruCoords(m.doing))}${m.doingAt ? ` (${since(m.doingAt)} назад)` : ""}` : "";
    const rt = (((S.brains || {}).bots || {})[String(b.id)] || {}).routine, rl = routineLine(b.id);
    const rtip = !rt ? "" : rt.paused ? (rt.on === false ? "распорядок выключен" : "распорядок на паузе") : `распорядок: ${ruText(ruCoords(rt.job || rt.current || "ждёт"))}${rt.aside && rt.aside.length ? " · отложено: " + rt.aside.map(ruDeed).join(", ") : ""}${rt.last ? " · " + ruLog(rt.last).text : ""}`;
    const roleTag = (m.elder ? `<span class="tag" title="Староста деревни — назначает админ">староста</span>` : "")
      + (cl ? `<span class="tag" title="${esc("Кем себя считает (его слова, не ограничение): " + cl)}">${esc(cl.length > 30 ? cl.slice(0, 29) + "…" : cl)}</span>` : "");
    const td = (V.todo || {})[String(b.id)] || [];      // дела, которые агент записал себе сам (todo add)
    const tdText = td.map(i => ruText(i.text) + (i.for ? " — для " + i.for : "")).join(" · ");
    const body = (self ? `<div class="meta vline" title="${esc(self)}">${esc(self)}</div>` : "")
      + (td.length ? `<div class="meta vline lnk" data-pplopen="${b.id}" title="${esc("Свои дела (записал агент) — щёлкните, чтобы открыть карточку и снять лишнее:\n" + td.map(i => `№${i.id} ${i.text}${i.for ? " — для " + i.for : ""} (${agoWord(i.t)} назад)`).join("\n"))}">📝 дела: ${esc(tdText)}</div>` : "")
      + (rl ? `<div class="vline" title="${esc(rtip)}">${rl}</div>` : "") + mindBlock(b.id);
    return `<div class="vilrow" title="${esc(tip)}">${avatar(b.name || "?", false, true, b.color)}
      <div class="vhead"><span class="lnk" data-pplopen="${b.id}" style="color:${b.color || "inherit"}" title="Карточка жителя: управление, нужды, характер, вещи">${esc(b.name)}</span>
        ${roleTag}<span class="vact" title="${esc(a.text + (a.who ? " — по слову: " + a.who : ""))}">${a.icon} ${esc(a.text)}${a.who ? ` <span class="muted">(${esc(a.who)})</span>` : ""}</span></div>
      <div class="pick"><input type="text" maxlength="200" data-vilcalling="${b.id}" value="${esc(cl)}" placeholder="кем себя считает" title="Кем себя считает — слова для отыгрыша (обычно житель пишет их сам). Ничего не ограничивают: любое дело доступно любому">
        <select data-vilmove="${b.id}" title="Где живёт: переселить">${placeOpts(V, cur.id)}</select>
        <button class="small" data-botedit="${b.id}" title="Настроить жителя: имя, характер, ИИ, внешность">⚙</button></div>
      ${body ? `<div class="vbody">${body}</div>` : ""}</div>`;
  }).join("") : `<div class="empty">${cur.id == null ? "На базе никто не живёт."
    : S.npcMod ? "В деревне пока никто не живёт: «＋ Новый житель» выше создаст жителя прямо сюда, или переселите жителя с другого места («где живёт»)."
    : "В деревне пока никто не живёт: переселите сюда жителя с другого места («где живёт»). Новых жителей можно создать, когда сервер запущен."}</div>`);
  const needs = cur.needs || [];
  $("vilNeedCount").textContent = needs.length || "";
  $("vilNeedCount").title = needs.length ? "записанных нужд: " + needs.length : "";
  setHtml("vilNeeds", (needs.length ? needs.map(x => `<div class="vilneed"><span class="muted vid">${x.id}.</span><span class="grow">${ruLogHtml(x.what)}</span>
      <span class="muted nowrap" title="${x.at ? "записано " + since(x.at) + " назад" : ""}">${esc(x.by || "?")}${x.at ? " · " + since(x.at) : ""}</span><button class="small" data-vilneeddone="${x.id}" title="Отметить: сделано">сделано</button></div>`).join("")
    : `<div class="empty">Записанных нужд нет.</div>`)
    // запросы жителей друг к другу (распорядок): кто что просит — у кого есть лишнее, тот отдаст
    + ((cur.wants || []).length ? `<div class="meta vwants">Просят у соседей: ${cur.wants.map(w =>
        `<b>${esc(w.name || w.for)}</b> — ${esc(itemRu(w.item))} ×${w.n}${w.why ? ` <span class="muted">(${esc(ruText(w.why))})</span>` : ""}`).join(" · ")}</div>` : ""));
  // участки: по хозяину и назначению, у каждого — «на карте» и «освободить»
  const plots = cur.plots || [], pg = new Map(), sameArea = p => plots.filter(q => q !== p && q.area.join() === p.area.join()).map(q => "№" + q.id);
  for (const p of plots) { const k = (p.bot ?? p.name) + "|" + p.purpose; if (!pg.has(k)) pg.set(k, []); pg.get(k).push(p); }
  $("vilPlotsN").textContent = plots.length || "";
  setHtml("vilPlots", plots.length ? [...pg.values()].map(list => {
    const p0 = list[0], what = VIL_PURPOSE[p0.purpose] || itemRu(p0.purpose);
    return `<div class="vgroup"><div><b style="color:${p0.bot != null ? botColor(p0.bot) : "inherit"}">${esc(p0.name || "?")}</b>: ${esc(what)}${list.length > 1 ? ` <span class="muted">×${list.length}</span>` : ""}</div>
      <div class="vchips">${list.map(p => {
        const w = p.area[2] - p.area[0] + 1, h = p.area[3] - p.area[1] + 1, dup = sameArea(p);
        const t = `участок ${p.id}: ${what}, ${w}×${h} м · ${xz((p.area[0] + p.area[2]) / 2, (p.area[1] + p.area[3]) / 2)}${p.at ? " · занят " + since(p.at) + " назад" : ""}${dup.length ? " · то же место, что " + dup.join(", ") : ""}`;
        return `<span class="vchip" title="${esc(t)}">№${p.id} · ${w}×${h}${dup.length ? ` <span class="vdup">= ${dup.join(", ")}</span>` : ""}<button class="small" data-vilonmap="${p.id}" title="Показать участок на карте">на карте</button><button class="small warn" data-vilunplot="${p.id}" title="Освободить участок">✕</button></span>`;
      }).join("")}</div></div>`;
  }).join("") : `<div class="empty">Участков пока нет: жители занимают их сами, когда собираются строиться.</div>`);
  // журнал: новые сверху, по дням
  const dayOf = t => { const d = new Date(t * 1000), n = Math.round((new Date(new Date().toDateString()) - new Date(d.toDateString())) / 864e5);
    return n === 0 ? "сегодня" : n === 1 ? "вчера" : d.toLocaleDateString("ru", { day: "numeric", month: "long" }); };
  let lastDay = "";
  setHtml("vilLog", (cur.log || []).length ? cur.log.slice().reverse().map(e => {
    const d = dayOf(e.t), head = d !== lastDay ? `<div class="vday">${d}</div>` : "";
    lastDay = d;
    return head + `<div><span class="t">${hm(e.t)}</span><b${e.bot != null ? ` style="color:${botColor(e.bot)}"` : ""}>${esc(e.name || "")}</b> ${ruLogHtml(e.text)}</div>`;
  }).join("") : `<div class="empty">Пока тихо.</div>`);
  // «Деревня «Деревня»» — повтор: название, которое уже начинается со слова «деревня», пишется как есть
  $("vilAreaTitle").textContent = cur.id == null ? "Без деревни" : /^деревн/i.test(cur.name || "") ? cur.name : `Деревня «${cur.name}»`;
  const rings = "Деревня растёт кольцами вокруг центра: до 12 блоков — общий склад и костёр, 12–40 — дома, 40–70 — огороды, загоны и мастерские, "
    + "дальше — лес, шахта и глина. Жители гуляют в 24 блоках от центра.";
  setHtml("vilArea", placeLife(cur) + (cur.id == null
    ? (cur.hasBase === false ? `<div class="meta">Без деревни — жители, что живут сами по себе: центра, общих складов и участков нет. Деревню основывают сами жители.</div>`
       : `<div class="meta">Без деревни — соседи у базы игрока, не деревня: центра нет, нужды, склады и участки общие для соседей.</div>`)
    : `<div class="vstage" title="${esc((cur.stage ? "По этапу живёт распорядок жителей. " : "") + rings)}">${cur.stage
        ? `<b>Этап ${cur.stage}: ${esc(VSTAGES[cur.stage] || "")}</b> <span class="muted">·</span> ` : ""}<span class="muted">центр</span> ${posHtml(cur.center)}</div>
      <div class="vpurpose" title="Зачем деревню основали: жители видят цель в каждом ходе агента, смотритель судит деревню по ней">🎯 ${(cur.purposeText || (cur.purpose || {}).text)
        ? `<span class="muted">цель:</span> ${esc(cur.purposeText || cur.purpose.text)}` : `<span class="muted">цель не записана</span>`}
        <button class="small plain" data-vilpurpose title="Записать или поменять цель деревни">изменить</button></div>
      ${foodBudgetLine((cur.done || {})["food-budget"])}
      <div class="vbtns"><button class="small" data-vilareaon title="Открыть карту на центре деревни">🗺 Показать на карте</button>
        <button class="small" data-vilarea title="Щелчок по карте — там будет новый центр">Перенести центр</button>
        <button class="small" data-vilrename>Переименовать</button>
        <button class="small warn" data-vilareaclear title="Только с доски: постройки в мире останутся. В деревне не должно быть жителей.">Убрать деревню</button></div>`));
  // сводка одной строкой (эскиз А): «Смоляной Бор · ○ выключена · в мире 0 из 7 · этап 4 · 🍲 0 дн ⚠ · ❄ 0 % к зиме»; подробности — «⋯»
  const lkey = cur.id == null ? "base" : String(cur.id), LP = S.life && S.life.places ? S.life.places[lkey] : null;
  const lw = lifeWho(S.life).filter(x => x.place === lkey), fb = (cur.done || {})["food-budget"], wn = fb && fb.winter;
  const life = !LP || (LP.on == null && !lw.length) ? "" : LP.on === true ? `<span style="color:var(--green)" title="Деревня живёт: агенты и распорядок включены">● живёт</span>`
    : LP.on === false ? `<span class="muted" title="Выключена: жители вне мира, агенты выключены. Включить — «⋯»">○ выключена</span>` : `<span class="muted" title="Панель жителей не трогает">◐ вручную</span>`;
  const fd = fb && fb.sat != null ? +fb.days || 0 : null;
  const food = fd == null ? "" : `<span style="color:${fd < 3 ? "#e0605a" : fd < 10 ? "#d9a441" : "inherit"}" title="Еда деревни: на сколько дней хватит всем жителям">🍲 ${fd < 10 ? fd.toFixed(1).replace(".", ",") : Math.round(fd)} дн${fd < 3 ? " ⚠" : ""}</span>`;
  const winter = wn && wn.need ? `<span title="Запас на зиму: ${esc(String(wn.usable))} из ${esc(String(wn.need))} порций">❄ ${Math.round(100 * Math.min(1, wn.progress || 0))} % ${wn.inWinter ? "зимы" : "к зиме"}</span>` : "";
  const sum = [`<span class="vsname">${esc($("vilAreaTitle").textContent)}</span>`, life,
    lw.length ? `<span title="${esc(lw.map(x => x.name + (x.inWorld ? " — в мире" : " — не в мире")).join("\n"))}">в мире ${lw.filter(x => x.inWorld).length} из ${lw.length}</span>` : "",
    cur.stage ? `<span title="${esc("Этап " + cur.stage + ": " + (VSTAGES[cur.stage] || ""))}">этап ${cur.stage}</span>` : "", food, winter].filter(Boolean);
  setHtml("vilSum", `<span data-vilmore title="Подробно — щелчок или «⋯»">${sum.join(`<span class="vsdot">·</span>`)}</span>`);
  // склады: одинаковые («разное: склад-дом» ×13) — одной строкой, места — в подсказке
  const ST = cur.stores || [], TG = Object.entries(cur.targets || {}), sg = new Map();
  for (const s of ST) { const k = s.holds || "разное"; if (!sg.has(k)) sg.set(k, []); sg.get(k).push(s); }
  const idList = xs => {
    const a = xs.map(x => x.id).sort((p, q) => p - q), out = [];
    for (let i = 0; i < a.length; i++) { let j = i; while (j + 1 < a.length && a[j + 1] === a[j] + 1) j++; out.push(j > i ? a[i] + "–" + a[j] : String(a[i])); i = j; }
    return out.join(", ");
  };
  const kinds = xs => { const c = {}; for (const s of xs) if (s.kind) { const k = VIL_KIND[s.kind] || itemRu(s.kind); c[k] = (c[k] || 0) + 1; }
    return Object.entries(c).map(([k, n]) => xs.length > 1 ? `${k} ${n}` : k).join(" · "); };
  $("vilStoresN").textContent = ST.length || "";
  // кто записал склад на доску (не хозяин): «записал Тихон», «записала Ждана», «записали Тихон, админ»
  const wrote = names => !names.length ? "" : (names.length > 1 ? "записали "
    : (all.find(b => b.name === names[0]) || {}).female ? "записала " : "записал ") + names.join(", ");
  setHtml("vilStores", (ST.length ? [...sg.entries()].map(([holds, list]) => {
    const t = list.map(s => `№${s.id}: ${at(s.pos)}${s.pos ? " (абсолютные " + s.pos.join(", ") + ")" : ""}${s.kind ? " — " + (VIL_KIND[s.kind] || itemRu(s.kind)) : ""}${s.by ? " — " + wrote([s.by]) : ""}`).join("\n");
    const by = wrote([...new Set(list.map(s => s.by).filter(Boolean))]), k = kinds(list);
    const one = list.length === 1 && list[0].pos ? ` <span class="muted vid">${esc(at(list[0].pos))}</span>` : "";
    return `<div class="vilneed" title="${esc(t)}"><span class="muted vid">${idList(list)}.</span><span class="grow">${esc(ruText(holds))}${list.length > 1 ? ` <span class="muted">×${list.length}</span>` : one}</span>
      <span class="muted nowrap">${esc([k, by].filter(Boolean).join(" · "))}</span></div>`;
  }).join("") : `<div class="empty">Складов на доске нет: строитель записывает их сам, когда построит.</div>`)
    + (TG.length ? `<div class="meta" style="margin-top:6px">Копим: ${TG.map(([w, t]) => `<b>${esc(itemRu(w))}</b> ${t.n}${t.why ? ` <span class="muted">(${esc(ruText(t.why))})</span>` : ""}`).join(" · ")}</div>`
      : `<div class="hint">Целей запаса нет: жители ставят их сами, когда что-то понадобится.</div>`));
  // заказы построек (claudebot/village.py projects): что, кто заказал, на каком шаге; плотник строит по срочности
  const PJ = cur.projects || [], PJS = { idea: "задумано", design: "чертёж", gather: "материалы", build: "стройка", done: "готово", dropped: "отменено" };
  const pjOpen = PJ.filter(p => p.state !== "done" && p.state !== "dropped").sort((a, b) => (a.prio || 3) - (b.prio || 3) || a.t - b.t);
  const pjDone = PJ.filter(p => p.state === "done").sort((a, b) => (b.tdone || 0) - (a.tdone || 0)).slice(0, 8);
  $("vilProjN").textContent = pjOpen.length || "";
  setHtml("vilProj", pjOpen.length || pjDone.length ? [...pjOpen, ...pjDone].map(p => {
    const t = [ruText(p.why || ""), ruText(p.note || ""), p.at && p.at.length ? "место: " + at(p.at) : "", p.plan ? "чертёж: " + p.plan : "", p.fill ? "внутри поставит заказчик: " + p.fill.map(itemRu).join(", ") : ""].filter(Boolean).join("\n");
    return `<div class="vilneed" title="${esc(t)}"><span class="muted vid">${p.id}.</span><span class="grow">${esc(ruText(p.title || p.kind))} <span class="muted">· ${esc(p.forName || String(p.for ?? ""))}</span></span>
      <span class="nowrap${p.state === "done" ? " muted" : ""}">${PJS[p.state] || esc(p.state)}${p.state !== "done" && p.prio && p.prio !== 3 ? ` <span class="muted">· срочность ${p.prio}</span>` : ""}</span></div>`;
  }).join("") : `<div class="empty" title="Админ ставит заказ командой: village project add …">Заказов построек нет: их ставят жители, распорядок или админ, плотник строит по срочности.</div>`);
  const goods = g => (g || []).map(x => `${esc(x.name || x.what)} ×${x.n}`).join(", ") || "даром";
  const DEAL = { offered: "ждёт оплаты", paid: "оплачена", working: "в работе", delivering: "несёт заказ", stopped: "прервана" };
  const trade = bots.filter(b => b.trade).map(b => {
    const T = b.trade, rep = Object.entries(T.rep || {}), open = (T.deals || []).filter(d => DEAL[d.state]);
    const done = (T.deals || []).filter(d => d.state === "done").slice(-3);
    if (!rep.length && !open.length && !done.length && !(T.offers || []).length && !(T.wants || []).length) return "";
    return `<div class="vilrole" style="border-left:3px solid ${b.color || "#888"}"><div><b>${esc(b.name)}</b>${T.letters ? ` <span class="muted">· писем ждут: ${T.letters}</span>` : ""}</div>
      ${rep.length ? `<div class="meta">отношение: ${rep.map(([p, v]) => `${esc(p)} <b>${v.rep}</b> <span class="muted">${esc(v.level)}</span>`).join(" · ")}</div>` : ""}
      ${open.map(d => `<div class="meta">сделка ${d.id} с ${esc(d.player)}: ${esc(d.text)} — ${esc(goods(d.price))} · <b>${DEAL[d.state]}</b></div>`).join("")}
      ${done.map(d => `<div class="meta muted">выполнено для ${esc(d.player)}: ${esc(d.text)} — ${esc(goods(d.price))}</div>`).join("")}
      ${(T.offers || []).length ? `<div class="meta">предлагает: ${T.offers.map(o => esc(o.text) + " — " + esc(goods(o.price))).join("; ")}</div>` : ""}
      ${(T.wants || []).length ? `<div class="meta">нужно: ${T.wants.map(w => esc(w.text) + " ×" + w.n + " (даст " + esc(goods(w.pay)) + ")").join("; ")}</div>` : ""}
    </div>`;
  }).filter(Boolean);
  $("vilTradeN").textContent = bots.reduce((k, b) => k + ((b.trade || {}).deals || []).filter(d => DEAL[d.state]).length, 0) || "";
  setHtml("vilTrade", (trade.length ? trade.join("") : `<div class="empty">Сделок и отношений пока нет.</div>`)
    + `<div class="hint" title="Житель называет цену, игрок платит ссылкой [Оплатить] или словом «да», стоя рядом; потом житель работает. Shift+ПКМ с вещью в руке — подарить её жителю. Ударишь жителя — запомнит.">Сделки игрок заключает с жителем во вкладке жителя в игре (ПКМ по жителю).</div>`);
  const c = V.cfg || {}, B = S.brains || {};
  setHtml("vilAgents", `<div class="meta">Агенты ${B.on ? "включены" : "выключены"} (кнопка «агенты» — выше). Жителей с мозгом «свой агент» будят чат, конец их работы, голод, а ещё:</div>
    <label class="chk"><input type="checkbox" data-vilcfg="clock" ${c.clock !== false ? "checked" : ""}> часы игры: рассвет, полдень, вечер, ночь</label>
    <label class="chk"><input type="checkbox" data-vilcfg="idle" ${c.idleMinutes ? "checked" : ""}> долгий простой: через
      <input type="number" min="5" max="240" value="${c.idleMinutes || 20}" data-vilidle style="width:58px"> мин без дела</label>
    <label class="chk"><input type="checkbox" data-vilcfg="onlyWithPlayers" ${c.onlyWithPlayers !== false ? "checked" : ""}> только когда на сервере есть игроки</label>
    <div class="hint">Каждое пробуждение — ход агента, он тратит лимиты подписки Claude: чем реже, тем дешевле.</div>`);
  if (tab === "village") LIB.card(cur);       // постройки запрашиваются, только когда Деревня на экране
  if (tab === "village") MECH.refresh();
  if (COMM) COMM.card(cur);
  if (window.ARCH) ARCH.card(cur);
  if (window.ELCH) ELCH.card(cur);
}
// «Община» (20.10, docs/soul.md «Деревня и сход — община»): деревню основывают, в неё вступают и уходят жители и игроки,
// сход решает. Здесь — кто живёт, кто основал и зачем, просьбы и зовы, вопросы схода с мнениями и итогами.
// /api/community?place= раз в 15 с, пока панель «Община» на экране; кнопки — /api/community (убрать игрока, закрыть просьбу/зов).
var COMM = {
  cache: {}, folds: new Set(), cur: null,
  key(place) { return place == null ? "base" : String(place); },
  shown() { const el = $("vilComm"); return tab === "village" && !!el && !el.closest("[data-pane-body]").classList.contains("hide"); },
  card(cur) {
    this.cur = cur;
    const n = (cur.requests || []).length + (cur.councils || []).length;      // ждут ответа жителей: просьбы и открытые вопросы схода
    $("vilCommN").textContent = n || "";
    if (!this.shown()) return;
    this.load(cur.id);
    this.render();
  },
  load(place, force) {
    const k = this.key(place), c = this.cache[k] || (this.cache[k] = { at: 0, data: null, busy: false, again: false });
    if (c.busy) { if (force) c.again = true; return; }
    if (!force && Date.now() - c.at < 15000) return;
    c.busy = true;
    fetch(`/api/ladder?place=${encodeURIComponent(k)}`).then(r => r.json()).then(d => { c.lad = d; if (c.data) this.render(); }).catch(() => {});
    fetch(`/api/village-agents?place=${encodeURIComponent(k)}`).then(r => r.json()).then(d => { c.ag = d; if (c.data) this.render(); }).catch(() => {});
    fetch(`/api/community?place=${encodeURIComponent(k)}`).then(r => r.json()).then(d => { c.data = d; c.at = Date.now(); })
      .catch(() => {}).finally(() => { c.busy = false; if (c.again) { c.again = false; this.load(place, true); } else this.render(); });
  },
  // «Ступень деревни» (docs/ladder.md): последний счёт ladder.py, только чтение; /api/ladder?place= грузится вместе с общиной
  ladder(d) {
    if (!d) return "";
    if (d.error) return `<div class="commsec"><h4>Ступень деревни</h4><div class="muted">Не прочитана: ${esc(d.error)}</div></div>`;
    if (d.empty) return `<div class="commsec"><h4>Ступень деревни</h4><div class="muted">${esc(d.why || "")}</div></div>`;
    const S = d.steps || [], nx = S.find(s => s.next), mark = m => m === true ? "✓" : m === false ? "✗" : "?";
    const row = r => `<div class="meta" title="${esc(r.why || "")}">${r.wait ? "⏳" : mark(r.met)} ${esc(ruText(r.text))}${r.wait ? ` <span class="muted">(ждёт: ${esc(r.wait)})</span>` : ""}${r.can === false ? ` <span class="muted">— пока не умеем</span>` : ""}</div>`;
    const gaps = S.filter(s => s.reached).flatMap(s => s.signs), ahead = nx ? nx.signs : [];
    const age = Math.floor((d.age || 0) / 60);
    return `<div class="commsec"><h4>Ступень деревни: ${d.index ? esc(d.name) + ` (${esc(d.index)} из ${esc(d.of)})` : `в начале пути (0 из ${esc(d.of)})`}</h4>
      <div class="laddchips">${S.map(s => `<span class="chip${s.reached ? " got" : s.next ? " nxt" : ""}">${esc(s.name)}</span>`).join("")}</div>`
      + (gaps.length ? `<div><span class="lbl">Упущено</span></div>` + gaps.map(row).join("") : "")
      + (nx ? `<div><span class="lbl">Дальше — ${esc(nx.name)}</span></div>` + (ahead.length ? ahead.map(row).join("") : `<div class="muted">признаков не посчитано</div>`) : "")
      + `<div class="pplhint">${age < 1 ? "посчитано только что" : "посчитано " + age + " мин назад"}</div></div>`;
  },
  // «Системные агенты деревни» (22.11.2026, docs/village-elder.md): смотритель, инженер, архитектор, староста — у каждого свой
  // выключатель на эту деревню; /api/village-agents?place= грузится вместе с общиной, кнопки — POST /api/village-agents
  agents(ag, place) {
    if (!ag || (!ag.error && !(ag.agents || []).length)) return "";      // база игрока: у неё системных агентов нет
    if (ag.error) return `<div class="commsec"><h4>Системные агенты деревни</h4><div class="muted">Не прочитаны: ${esc(ag.error)}</div></div>`;
    const ago = t => t ? agoWord(t) + " назад" : "", usd = x => x == null ? "—" : weekShare(x) + " недели";
    const OFFWHERE = { overseer: "Жители → Смотритель", engineer: "Жители → Смотритель" };
    const rows = ag.agents.map(a => {
      const gl = a.global && a.global.on === false ? ` <span class="muted">· выключен на всём сервере — «${esc(OFFWHERE[a.key] || "")}»</span>` : "";
      const sw = `<label class="chk"><input type="checkbox" data-commagsw="${esc(a.key)}" ${a.on ? "checked" : ""}> ${a.on ? "включён" : "выключен"} для этой деревни</label>`;
      const mlist = (a.models || []).length && a.model && !a.models.includes(a.model) ? [a.model, ...a.models] : a.models || [];       // the chosen one is always in the list
      const model = mlist.length ? ` <select data-commagmodel="${esc(a.key)}" title="Модель агента для этой деревни">${mlist.map(m => `<option value="${esc(m)}"${m === a.model ? " selected" : ""}>${esc(brainModelLabel(m))}</option>`).join("")}</select>`
        : a.model ? ` <span class="muted">модель ${esc(brainModelLabel(a.model))}</span>` : "";
      const srv = a.scope === "server" ? " (на весь сервер)" : "";
      const last = a.last ? `последнее${srv}: ${ruLogHtml(a.last.text || "")}${a.last.t ? " (" + esc(ago(a.last.t)) + ")" : ""}` : `последнего действия не видно${srv}`;
      const cost = a.spentDay != null ? ` · за сутки${srv}: <span title="Оценка по ценам API (${esc(money(a.spentDay))}) в долях недельного лимита подписки; не списание денег">${esc(usd(a.spentDay))}</span> <button class="small plain" data-gotab="spend" title="Расход всех агентов: Жители → Расход">Расход →</button>` : "";
      let extra = "";
      const E = a.elder;
      const ELDER_CHECK = { done: "сделано", doing: "делается", stuck: "застряло", idle: "не брали", wrong: "уже не к месту" };
      if (E) {
        const T = E.tasks || [], P = Object.entries(E.postponed || {});
        const who = t => Array.isArray(t.whoNames) && t.whoNames.length ? t.whoNames.join(", ") : Array.isArray(t.who) ? (t.who.join(", ") || "кто свободен") : (t.who || "кто свободен");
        extra = `<div class="meta">Дела деревни (${T.length}):</div>` + (T.length ? T.map(t => `<div class="meta">• ${esc(t.title)} — ${esc(who(t))}${t.why ? " — зачем: " + esc(t.why) : ""}${t.until ? " — до дня " + esc(t.until) : ""}${t.status && t.status !== "open" ? ` <span class="muted">(${esc(t.status)})</span>` : ""}${t.check ? ` <span class="muted" title="${esc(t.check.why || "")}">· проверка: ${esc(ELDER_CHECK[t.check.s] || t.check.s)}</span>` : ""}</div>`).join("") : `<div class="meta muted">пока нет</div>`)
          + ((E.closed || []).length ? `<div class="meta" title="Прошлые дела, которые староста или проверка закрыли, с причиной">Закрыто недавно:</div>`
            + E.closed.map(c => `<div class="meta">• ${esc(c.title)} — ${c.status === "done" ? "сделано" : "снято"}${c.by ? " (" + esc(c.by) + ")" : ""}${c.why ? ": " + esc(c.why) : ""}</div>`).join("") : "")
          + (P.length ? `<div class="meta">Отложено:</div>` + P.map(([n, w]) => `<div class="meta">• ${esc(n)} — ${esc(w)}</div>`).join("") : "")
          + ((E.blocked || []).length ? `<div class="meta" title="Староста видит, что без вашей помощи деревня этого не сделает">Чего деревня сама не может (${E.blocked.length}):</div>`
            + E.blocked.map(b => `<div class="meta">• ${esc(b.lever)}${b.cause ? " — " + esc(b.cause) : ""}${b.needs ? " — нужно: " + esc(b.needs) : ""}</div>`).join("") : "")
          + (E.lastError ? `<div class="meta" style="color:var(--bad,#c33)">Последняя ошибка: ${esc(E.lastError)}</div>` : "")
          + `<div class="vbtns" style="margin-top:4px">потолок за сутки, $ <input type="number" min="0" step="0.5" style="width:84px" placeholder="не задан" data-commagbudget value="${E.budgetDayUsd == null ? "" : esc(E.budgetDayUsd)}">
              <button class="small" data-commagrun title="Позвать старосту разобрать деревню сейчас, не дожидаясь игрового дня">Спросить сейчас</button></div>`;
      }
      return `<div class="commrow"><span class="grow"><b>${esc(a.title)}</b>${gl} <span class="muted">— ${esc(a.what)}</span>
        <div class="meta">${sw}${model}</div>
        <div class="meta">${last}${cost}${a.note ? " · " + esc(a.note) : ""}</div>${extra}</span></div>`;
    }).join("");
    const c = this.cache[this.key(place)] || {}, tx = c.texts;
    const body = !tx ? `<div class="muted">Читаю…</div>` : tx.error ? `<div class="muted">Не прочитано: ${esc(tx.error)}</div>`
      : [["digest", "Сводка"], ["answer", "Ответ"], ["applied", "Что применено"]].map(([k, t]) => `<div class="lbl">${t}</div><pre style="white-space:pre-wrap">${esc(tx[k] || "— пусто —")}</pre>`).join("");
    const fold = (ag.agents.find(a => a.key === "elder") || {}).elder ? this.fold("agtexts-" + place, "Последняя сводка и ответ старосты", body) : "";
    return `<div class="commsec"><h4>Системные агенты деревни</h4>
      <div class="pplhint">Каждый агент работает для деревни только пока включён здесь. Староста по умолчанию выключен. Игроки и жители этого меню не видят.</div>${rows}${fold}</div>`;
  },
  agpost(args) {
    return fetch("/api/village-agents", { method: "POST", headers: { "Content-Type": "application/json", "X-Panel": "1" }, body: JSON.stringify(args) }).then(r => r.json());
  },
  fold(key, title, body) { return `<details class="fold" data-commfold="${esc(key)}"${this.folds.has(key) ? " open" : ""}><summary>${title}</summary>${body}</details>`; },
  render() {
    if (!this.cur || !this.shown()) return;
    const k = this.key(this.cur.id), d = (this.cache[k] || {}).data;
    const top = `<div class="vbtns" style="margin-bottom:6px"><button class="small" data-commref title="Перечитать сейчас (само — раз в 15 секунд)">⟳ Обновить</button></div>`;
    if (!d) return setHtml("vilComm", top + `<div class="empty">Читаю общину…</div>`);
    if (d.ok === false) return setHtml("vilComm", top + `<div class="empty">Община не прочитана: ${esc(d.error || "?")}</div>`);
    const ago = t => t ? agoWord(t) + " назад" : "", V = d.villages || [];
    if (d.kind === "base") return setHtml("vilComm", top + `<div class="pplhint">${baseless(S.village) ? "Без деревни — не община: эти жители живут сами по себе" : "Без деревни — не община: здесь живут соседи игрока у его базы"}, сход и вступление бывают только у деревни.
      Деревню основывают сами жители (или игрок через жителя) — она появится в списке мест вверху.</div>`
      + (V.length ? `<h4>Деревни</h4>` + V.map(v => `<div class="commrow"><span class="grow"><button class="small plain" data-vilplace="${v.id}">🏘 ${esc(v.name)}</button>
          <span class="muted">${v.people} чел.${v.players ? ", игроков " + v.players : ""}${v.requests ? " · просятся: " + v.requests : ""}${v.councils ? " · на сходе вопросов: " + v.councils : ""}</span></span></div>`).join("") : ""));
    const vname = d.name, f = d.founded || {};
    let h = top + this.ladder((this.cache[k] || {}).lad) + this.agents((this.cache[k] || {}).ag, this.cur.id) + `<div class="pplhint">Деревню не назначают: её основывают, в неё просятся и зовут, из неё уходят — жители и игроки. Решают они сами
      (кто принять, что строить — на сходе). Здесь всё только видно; кнопки — убрать игрока и закрыть просьбу или зов.</div>`;
    h += `<div class="commsec"><div><span class="lbl">основание</span>${f.by ? `${esc(f.by)} ${f.t ? esc(when(f.t)) : ""}${f.writ ? ` <span class="muted">(записал(а) ${esc(f.writ)})</span>` : ""}${f.why ? " — «" + esc(f.why) + "»" : ""}`
      : `<span class="muted">основателя нет на доске — деревню поставил админ</span>`}</div>
      <div><span class="lbl">зачем</span>${d.purpose ? esc(d.purpose) : `<span class="muted">не записано</span>`}</div></div>`;
    // правление (17.11, решение 6): «староста ведёт» — слово головы деревни (игрок-староста или житель в роли «староста», лучше на
    // более сильном агенте) слушают все; «каждый сам» — как у обычных игроков, слово головы — просьба соседа
    const GV = d.governance || {}, GH = GV.heads || [], GM = (d.members || []).filter(m => !m.player && !m.elder);
    h += `<div class="commsec"><h4>Правление <span class="count">${esc(GV.label || "")}</span></h4>
      <div class="pplhint">Как живёт деревня. <b>Староста ведёт</b> — слово головы деревни (игрока-старосты или жителя в роли «староста») слушают все жители, его поручения берут целью.
        <b>Каждый сам</b> — никто никому не приказывает, слово старосты — просьба соседа; жители договариваются словами.
        ${GV.explicit ? `Выбрано: ${esc(GV.by || "?")}${GV.council != null ? ", по сходу №" + esc(GV.council) : ""}${GV.why ? " — «" + esc(GV.why) + "»" : ""}.` : "Не выбрано: так, как есть староста (есть — он ведёт, нет — каждый сам)."}
        Жители тоже могут выбрать на сходе; то, что назначил админ, они не меняют.</div>
      <div class="vbtns"><button class="small ${GV.mode === "elder" ? "" : "plain"}" data-commgov="elder">👑 Староста ведёт</button>
        <button class="small ${GV.mode === "each" ? "" : "plain"}" data-commgov="each">🧑‍🤝‍🧑 Каждый сам</button></div>`
      + (GH.length ? GH.map(x => `<div class="commrow"><span class="grow"><b>${x.kind === "player" ? "🎮" : "🏡"} ${esc(x.name)}</b> <span class="tag">👑 голова деревни</span>
          <span class="muted">${x.kind === "player" ? "игрок" : "житель, ИИ " + esc(brainModelLabel(x.model) || "?")}</span></span>
          ${x.kind === "bot" ? `<button class="small warn" data-commresunelder="${esc(x.key)}" title="Снять с жителя должность старосты">снять</button>` : ""}</div>`).join("")
        : `<div class="muted">Головы деревни нет: ни игрока-старосты, ни жителя в роли «староста».</div>`)
      + `<div class="vbtns" style="margin-top:6px"><select id="commResElder">${GM.map(m => `<option value="${esc(m.key)}">${esc(m.name)}</option>`).join("")}</select>
          <button class="small" data-commreselder title="Сделать жителя головой деревни (должность «староста»; ролей нет). Дайте ему агента посильнее: «Жители → карточка → модель»">🏡 Житель — староста</button></div></div>`;
    // староста-игрок (10.11): его слово жители деревни берут целью от него и не бросают; отказ — словами, ему в чат
    const E = d.elders || [];
    h += `<div class="commsec"><h4>Староста — игрок <span class="count">${E.length || ""}</span></h4>
      <div class="pplhint">Игрок-староста командует жителями этой деревни: его поручение житель берёт целью и доводит, отказать может только словами (отказ и итог придут старосте в чат).
        Жители слышат его в общем чате в 50 м, а в чате деревни «${esc(vname)}» — где угодно; «жители, …» доходит до всех жителей деревни.</div>`
      + (E.length ? E.map(n => `<div class="commrow"><span class="grow"><b>🎮 ${esc(n)}</b> <span class="tag">👑 староста</span></span>
          <button class="small warn" data-communelder="${esc(n)}" title="Снять со старосты: игрок останется жителем деревни">снять</button></div>`).join("")
        : `<div class="muted">Старосты-игрока нет.</div>`)
      + `<div class="vbtns" style="margin-top:6px"><input id="commElderName" placeholder="ник игрока, как в игре" value="${esc(this.elderDraft || "")}" style="width:180px">
          <button class="small" data-commelder title="Сделать игрока старостой этой деревни (и её жителем, если ещё не живёт)">👑 Назначить старостой</button></div></div>`;
    // кто живёт: жители и игроки
    const M = d.members || [];
    h += `<div class="commsec"><h4>Живут <span class="count">${M.length}</span></h4>` + (M.length ? M.map(m => {
      const who = m.player ? `<b>🎮 ${esc(m.name)}</b> <span class="tag lock">игрок</span>` : `<span class="lnk" data-pplopen="${esc(m.key)}" style="color:${botColor(+m.key)}" title="Карточка жителя">${esc(m.name)}</span>`;
      const role = (m.elder ? `<span class="tag" title="Староста деревни">староста</span>` : "")
        + (m.calling ? `<span class="tag" title="${esc("Кем себя считает (его слова, не ограничение): " + m.calling)}">${esc(m.calling.length > 30 ? m.calling.slice(0, 29) + "…" : m.calling)}</span>` : "");
      const meta = [m.home ? "дом есть" : "своего дома нет", m.soul === true ? "душа включена" : m.soul === false ? "без души — по распорядку" : "",
        m.joined ? `вступил(а) ${when(m.joined)}${m.joinBy && m.joinBy !== m.name ? ", принял(а) " + m.joinBy : ""}${m.joinWhy ? " — «" + m.joinWhy + "»" : ""}` : ""].filter(Boolean);
      return `<div class="commrow"><span class="grow">${who} ${role}<div class="meta">${meta.map(esc).join(" · ")}</div></span>`
        + (m.player ? `<button class="small warn" data-commrm="${esc(m.key)}" data-commname="${esc(m.name)}" title="Убрать игрока из деревни: он больше не её член">убрать</button>` : "") + `</div>`;
    }).join("") : `<div class="muted">Никто не живёт.</div>`) + `</div>`;
    if ((d.fallen || []).length) h += this.fold("fallen-" + d.id, `💀 погибли (${d.fallen.length})`, d.fallen.map(x => `<div class="meta"><span class="lnk" data-pplopen="${esc(x.bot)}" title="Карточка погибшего">${esc(x.name || "житель " + x.bot)}</span>${x.cause ? " — " + ruLogHtml(x.cause) : ""}${x.t ? " · " + esc(when(x.t)) : ""}</div>`).join(""));
    if ((d.left || []).length) h += this.fold("left-" + d.id, `ушли (${d.left.length})`, d.left.map(x => `<div class="meta">${x.player ? "🎮 " : ""}${esc(x.name)}${x.t ? " · " + esc(when(x.t)) : ""}${x.by ? " · " + esc(x.by) : ""}${x.why ? " — «" + esc(x.why) + "»" : ""}</div>`).join(""));
    // просьбы и зовы
    const R = d.requests || [], I = d.invites || [];
    h += `<div class="commsec"><h4>Просятся жить <span class="count">${R.length}</span></h4>` + (R.length ? R.map(r => `<div class="commrow"><span class="vid">№${r.n}</span>
        <span class="grow"><b>${esc(r.whoName)}</b>${r.why ? " — «" + esc(r.why) + "»" : ""}<div class="meta">${esc(ago(r.t))}${r.by && r.by !== r.whoName ? " · записал(а) " + esc(r.by) : ""} · жители решают сами: принять или отказать</div></span>
        <button class="small warn" data-commclose="${r.n}" data-commkind="request" data-commname="${esc(r.whoName)}" title="Закрыть просьбу: пропадёт с доски">закрыть</button></div>`).join("")
      : `<div class="muted">Никто не просится.</div>`);
    h += `<h4>Позвали жить <span class="count">${I.length}</span></h4>` + (I.length ? I.map(r => `<div class="commrow"><span class="vid">№${r.n}</span>
        <span class="grow"><b>${esc(r.whoName)}</b> <span class="muted">— звал(а) ${esc(r.by || "?")}</span>${r.why ? ": «" + esc(r.why) + "»" : ""}<div class="meta">${esc(ago(r.t))}</div></span>
        <button class="small warn" data-commclose="${r.n}" data-commkind="invite" data-commname="${esc(r.whoName)}" title="Снять зов: пропадёт с доски">снять</button></div>`).join("")
      : `<div class="muted">Никого не звали.</div>`) + `</div>`;
    // сход
    const stand = s => `<span class="commstand ${s === "за" ? "za" : s === "против" ? "protiv" : ""}">${esc(s || "?")}</span>`;
    const ops = list => list.map(o => `<div class="meta">${esc(o.name)}: ${stand(o.stand)}${o.why ? " — «" + esc(o.why) + "»" : ""}${o.writ ? ` <span class="muted">(записал(а) ${esc(o.writ)})</span>` : ""}</div>`).join("");
    const C = d.councils || [];
    h += `<div class="commsec"><h4>Сход — открытые вопросы <span class="count">${C.length}</span></h4>` + (C.length ? C.map(c => `<div class="commrow"><span class="vid">№${c.n}</span>
        <span class="grow"><b>«${esc(c.topic)}»</b><div class="meta">поднял(а) ${esc(c.by || "?")} ${esc(ago(c.t))} · ${esc(c.count)}</div>${ops(c.opinions || [])}
        ${(c.silent || []).length ? `<div class="meta">не высказались: ${esc(c.silent.join(", "))}</div>` : ""}</span></div>`).join("")
      : `<div class="muted">Открытых вопросов нет: любой житель может поднять свой.</div>`);
    const D = d.decided || [];
    if (D.length) h += `<h4>Сход решил</h4>` + D.map(c => `<div class="commrow"><span class="vid">№${c.n}</span><span class="grow"><b>«${esc(c.topic)}»</b> — ${esc(c.outcome || "")}
        <div class="meta">записал(а) ${esc(c.decidedBy || "?")} ${c.decided ? esc(when(c.decided)) : ""} · ${esc(c.count)}</div>${(c.opinions || []).length ? this.fold(`dec-${d.id}-${c.n}`, "мнения", ops(c.opinions)) : ""}</span></div>`).join("");
    if ((d.dropped || []).length) h += this.fold("drop-" + d.id, `снятые вопросы (${d.dropped.length})`, d.dropped.map(c => `<div class="meta">№${c.n} «${esc(c.topic)}» — снял(а) ${esc(c.droppedBy || "?")}${c.why ? ": " + esc(c.why) : ""}</div>`).join(""));
    h += `</div>`;
    const HB = d.halfbuilt || [];
    h += `<div class="commsec"><h4>Недострои <span class="count">${HB.filter(i => !i.gone).length}</span></h4>`
      + `<div class="pplhint">Начатые и брошенные постройки: каждый житель раз в 10 минут смотрит свои чертежи и решает — забыть, достроить или разобрать (слово старосты сильнее).</div>`
      + (HB.length ? HB.map(i => `<div class="commrow"><span class="grow"><b>${esc(i.kind || "постройка")}</b> ${esc(i.who || "")}${i.at ? " у " + esc(i.at[0] + "," + i.at[2]) : ""}
        ${i.cells ? `<span class="muted">— ${esc(i.laid || 0)} из ${esc(i.cells)}</span>` : ""}
        <div class="meta">${esc(i.verdict || "")}${i.gone ? " — сделано" : ""}: ${esc(i.why)} · ${esc(i.name)}${i.t ? " · " + esc(when(i.t)) : ""}</div></span></div>`).join("")
      : `<div class="muted">Недостроев нет.</div>`) + `</div>`;
    const CF = d.clayforms || [];
    h += `<div class="commsec"><h4>Начатые заготовки из глины <span class="count">${CF.length}</span></h4>`
      + `<div class="pplhint">Глиняные формы, брошенные на земле (лепку прервали). Сломанная форма глину не возвращает, поэтому житель доделывает её сам между делами; лепка того же рядом сперва доделывает начатую.</div>`
      + (CF.length ? CF.map(i => `<div class="commrow"><span class="grow"><b>${esc(i.what || i.code || "заготовка")}</b>${i.at ? " у " + esc(i.at[0] + "," + i.at[1] + "," + i.at[2]) : ""}
        ${i.clay != null ? `<span class="muted">— ещё ~${esc(i.clay)} глины</span>` : ""}
        <div class="meta">${i.own ? "начал(а) " + esc(i.who) : "видел(а) " + esc(i.who)}: ${esc(i.why)}${i.fail ? " · не вышло: " + esc(i.fail) : ""}${i.t ? " · " + esc(when(i.t)) : ""}</div></span></div>`).join("")
      : `<div class="muted">Брошенных заготовок нет.</div>`) + `</div>`;
    const RW = d.running || [], PG = d.parked || [];
    const rwState = s => ({ burning: "горит", ready: "готово — забрать", out: "погасла", gone: "выгорела" })[s] || s || "?";
    h += `<div class="commsec"><h4>Идёт само — печи, ямы, горны <span class="count">${RW.filter(r => r.state === "burning").length} горит</span></h4>`
      + `<div class="pplhint">Работы, что идут без рук (мод следит и говорит «готово» тому, кто разжёг, и старосте). Пока горит, житель занят другим: цель, которой нужно обожжённое или уголь, отложена и вернётся сама.</div>`
      + (RW.length ? RW.map(r => `<div class="commrow"><span class="grow"><b>${esc(r.kind)}</b> ${esc(r.who)}${r.pos ? " у " + posHtml(r.pos) : ""}
        <span class="muted">— ${esc(rwState(r.state))}${r.state === "burning" && r.until ? " до " + esc(new Date(r.until * 1000).toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" })) : ""}</span>
        <div class="meta">${esc(ruText(r.what))}${r.lit ? " · разожжена " + esc(when(r.lit)) : ""}</div></span></div>`).join("")
      : `<div class="muted">Сейчас ничего не горит.</div>`)
      + (PG.length ? `<h4>Отложенные цели <span class="count">${PG.length}</span></h4>` + PG.map(g => `<div class="commrow"><span class="grow"><b>${esc(g.who)}</b>: «${esc(g.goal)}»
        <div class="meta">${g.work ? (g.ready ? esc(g.work) + " готова — вернётся, как освободится" : "ждёт: " + esc(g.work)) : "вернётся после текущего занятия"}${g.at ? " · отложена " + esc(when(g.at)) : ""}</div></span></div>`).join("") : "")
      + `</div>`;
    const L = d.log || [];
    h += `<div class="commsec"><h4>Журнал общины</h4>` + (L.length ? `<div class="plog">${L.slice().reverse().map(e => `<div><span class="t">${esc(when(e.t))}</span>${ruLogHtml(e.text)}</div>`).join("")}</div>`
      : `<div class="muted">Пока тихо: здесь будут основание, просьбы, приёмы, уходы и решения схода.</div>`) + `</div>`;
    this.vname = vname;
    setHtml("vilComm", h);
  },
};
$("vilComm").addEventListener("toggle", e => {
  const f = e.target;
  if (!f || !f.dataset || f.dataset.commfold === undefined) return;
  if (f.open) COMM.folds.add(f.dataset.commfold); else COMM.folds.delete(f.dataset.commfold);
  if (f.open && f.dataset.commfold.startsWith("agtexts-") && COMM.cur) {      // староста: тексты последней сводки — только по открытию
    const place = COMM.cur.id, c = COMM.cache[COMM.key(place)];
    COMM.agpost({ op: "texts", place }).then(r => { if (c) c.texts = r.error ? { error: r.error } : r.texts; COMM.render(); }).catch(() => {});
  }
}, true);
$("vilComm").addEventListener("click", async e => {
  const t = e.target.closest("[data-commref],[data-commrm],[data-commclose],[data-commelder],[data-communelder],[data-commgov],[data-commreselder],[data-commresunelder],[data-commagrun]");
  if (!t || !COMM.cur) return;
  const d = t.dataset, place = COMM.cur.id, vn = COMM.vname || COMM.cur.name || "?";
  if (d.commref !== undefined) return COMM.load(place, true);
  if (d.commagrun !== undefined) {
    act("village-agents", { op: "run", place }).then(() => COMM.load(place, true));
    return;
  }
  if (d.commgov !== undefined) {
    act("community", { op: "governance", place, mode: d.commgov }).then(ok => ok && COMM.load(place, true));
    return;
  }
  if (d.commreselder !== undefined) {
    const sel = $("commResElder"), bot = sel && sel.value;
    if (!bot) return tell("В деревне нет жителя, которого можно назначить.");
    if (!await ask(`Сделать жителя ${sel.selectedOptions[0].textContent} головой деревни «${vn}»?\n\nЕго слово жителям — слово деревни (если правление «староста ведёт»). Лучше дать ему агента посильнее.`)) return;
    act("village", { op: "elder", bot: +bot, on: true, place }).then(ok => ok && COMM.load(place, true));
    return;
  }
  if (d.commresunelder !== undefined) {
    act("village", { op: "elder", bot: +d.commresunelder, on: false, place }).then(ok => ok && COMM.load(place, true));
    return;
  }
  if (d.commelder !== undefined) {
    const name = (($("commElderName") || {}).value || "").trim();
    if (!name) return tell("Впишите ник игрока, как он в игре.");
    if (!await ask(`Сделать игрока ${name} старостой деревни «${vn}»?\n\nОн станет жителем этой деревни (уйдёт из другой, если жил там), а жители будут брать его поручения целью.`)) return;
    act("community", { op: "elder", place, player: name }).then(ok => { if (ok) { COMM.elderDraft = ""; COMM.load(place, true); } });
    return;
  }
  if (d.communelder !== undefined) {
    if (!await ask(`Снять ${d.communelder} со старосты деревни «${vn}»?\n\nИгрок останется жителем деревни.`)) return;
    act("community", { op: "unelder", place, player: d.communelder }).then(ok => ok && COMM.load(place, true));
    return;
  }
  if (d.commrm !== undefined) {
    if (!await ask(`Убрать игрока ${d.commname} из деревни «${vn}»?\n\nОн больше не будет её членом: его нет в списке жителей и его слово не идёт на сходе. В журнале общины останется запись, что его убрал админ.`)) return;
    act("community", { op: "rmplayer", key: d.commrm }).then(ok => ok && COMM.load(place, true));
    return;
  }
  if (d.commclose !== undefined) {
    const inv = d.commkind === "invite";
    if (!await ask(inv ? `Снять зов №${d.commclose}: ${d.commname} звали жить в «${vn}»?\n\nЗов пропадёт с доски; в журнале общины останется запись.`
      : `Закрыть просьбу №${d.commclose}: ${d.commname} просится жить в «${vn}»?\n\nПросьба пропадёт с доски — жителям больше не нужно решать по ней. В журнале общины останется запись.`)) return;
    act("community", { op: "closeask", place, n: +d.commclose, kind: inv ? "invite" : "request" }).then(ok => ok && COMM.load(place, true));
  }
});
$("vilComm").addEventListener("input", e => { if (e.target && e.target.id === "commElderName") COMM.elderDraft = e.target.value; });
// «Системные агенты деревни»: выключатель, модель, потолок старосты (22.11.2026)
$("vilComm").addEventListener("change", async e => {
  const t = e.target, d = t && t.dataset;
  if (!d || !COMM.cur) return;
  const place = COMM.cur.id, vn = COMM.vname || COMM.cur.name || "?", after = ok => ok && COMM.load(place, true);
  if (d.commagsw !== undefined) {
    const on = t.checked;
    if (!on && (d.commagsw === "overseer" || d.commagsw === "engineer")
        && !await ask(`Выключить ${d.commagsw === "overseer" ? "смотрителя" : "инженера"} для деревни «${vn}»?\n\n${d.commagsw === "overseer"
          ? "Смотритель перестанет следить за её жителями и разбирать их просьбы о помощи."
          : "Инженер не будет брать задачи, которые касаются только жителей этой деревни: они ждут в очереди, пока его не включат снова."}`)) { t.checked = true; return; }
    act("village-agents", { op: "set", place, agent: d.commagsw, on }).then(after);
  } else if (d.commagmodel !== undefined) {
    act("village-agents", { op: "model", place, agent: d.commagmodel, model: t.value }).then(after);
  } else if (d.commagbudget !== undefined) {
    act("village-agents", { op: "budget", place, usd: t.value }).then(after);
  }
});
$("vilPanes").addEventListener("pane", e => { if (e.detail === "comm" && COMM.cur) COMM.card(COMM.cur); });
// «Староста» (22.11.2026, docs/village-elder.md «Разговор админа со старостой»): лента разговора админа со старостой деревни.
// Читает /api/elder-chat?place=&since= (раз в 3 с, пока староста отвечает, иначе раз в 15 с — только пока панель на экране),
// пишет POST /api/elder-chat {op: say | vision-clear}. Картинки браузер сам переводит в PNG не крупнее 1568 px.
var ELCH = {
  place: null, last: 0, busy: false, on: false, vision: null, note: "", timer: 0, tick: 0, imgs: [], sending: false, stick: true,
  list: [], cur: null, MAXPX: 1568, MAXBYTES: 4.5e6, MAXIMGS: 2,
  HEX: /^[0-9a-f]{8,32}$/,
  shown() { const b = $("elPane"); return tab === "village" && !!b && !b.classList.contains("hide"); },
  isVillage(id) { return id != null && /^\d+$/.test(String(id)); },
  img(id) { return this.HEX.test(String(id)) ? `/api/elder-chat/image?place=${encodeURIComponent(this.place)}&id=${id}` : ""; },
  card(cur) {
    this.cur = cur || this.cur;
    if (!this.shown()) return;
    const id = cur && this.isVillage(cur.id) ? String(cur.id) : null;
    if (id !== this.place) this.reset(id);
    if (!this.timer && this.place && !this.inflight) this.load();
    this.paint();
  },
  reset(id) {
    this.place = id; this.last = 0; this.busy = false; this.on = false; this.vision = null; this.note = ""; this.list = []; this.stick = true;
    clearTimeout(this.timer); this.timer = 0;
    this.clearImgs(); $("elText").value = "";
    $("elMsgs").textContent = "";
    this.paint();
  },
  // за последним виденным id; пока есть ждущее ответа сообщение — с него, чтобы увидеть, как оно закрылось
  sinceId() { const p = this.list.find(m => m.pending); return p ? Math.max(0, p.id - 1) : this.last; },
  load() {
    const place = this.place;
    if (!place || this.inflight === place) return;
    clearTimeout(this.timer); this.timer = 0; this.inflight = place;
    fetch(`/api/elder-chat?place=${encodeURIComponent(place)}&since=${this.sinceId()}`).then(r => r.json()).then(d => {
      if (place !== this.place) return;
      this.on = !!d.on; this.busy = !!d.busy; this.vision = d.vision || null; this.note = d.note || "";
      this.merge(d.messages || []);
    }).catch(() => {}).finally(() => {
      if (this.inflight === place) this.inflight = null;
      if (place !== this.place) return;
      this.paint();
      this.timer = this.shown() ? setTimeout(() => { this.timer = 0; this.load(); }, this.busy ? 3000 : 15000) : 0;
    });
  },
  merge(msgs) {
    const box = $("elMsgs"), near = box.scrollHeight - box.scrollTop - box.clientHeight < 40;
    let changed = false;
    for (const m of msgs) {
      if (!m || !Number.isFinite(+m.id)) continue;
      m.id = +m.id;
      const i = this.list.findIndex(x => x.id === m.id);
      if (i >= 0) {
        if (JSON.stringify(this.list[i]) === JSON.stringify(m)) continue;     // the same: the row stays
        this.list[i] = m;
      } else {
        this.list.push(m); this.list.sort((a, b) => a.id - b.id);
      }
      this.last = Math.max(this.last, m.id); changed = true;
    }
    if (!changed) return;
    // rows are few (a talk, not a log): rebuild the feed only when something is new or changed
    let day = "";
    box.innerHTML = this.list.map(m => {
      const d = new Date(m.t * 1000).toDateString(), head = d !== day ? `<div class="day"><span>${esc(when(m.t).replace(/ \d\d:\d\d$/, "") || "—")}</span></div>` : "";
      day = d;
      return head + this.row(m);
    }).join("") || "";
    if (this.stick || near) box.scrollTop = box.scrollHeight;
  },
  row(m) {
    const own = m.from === "admin", pics = (m.images || []).map(i => i && this.img(i.id)).filter(Boolean)
      .map(u => `<a href="${u}" target="_blank" rel="noopener"><img class="elimg" src="${u}" alt="картинка"></a>`).join("");
    const acts = !own ? (m.actions || []).map(a => `<div class="elact${a && a.kind === "skip" ? " skip" : ""}" title="${esc(a && a.kind)}">• ${esc(a && a.text)}</div>`).join("") : "";
    const cost = !own && Number(m.cost) > 0 ? ` <span class="muted">· $${Number(m.cost).toFixed(2)}</span>` : "";
    const wait = own && m.pending ? `<div class="elact">староста отвечает… <button type="button" class="small plain" data-elcancel title="Закрыть это сообщение без ответа, чтобы можно было писать снова">отменить</button></div>` : "";
    const err = m.error ? `<div class="elerr">${esc(m.error)}</div>` : "";
    const head = `<div class="mhead"><span class="who"${own ? "" : ` style="color:#7aa2d6"`}>${own ? "Вы" : "Староста"}</span>${cost}</div>`;
    return `<div class="mrow first${own ? " own" : ""}" data-elid="${m.id}"><div class="ava">${own ? "" : avatar("Староста", false, true)}</div><div class="mcol">${head}`
      + `<div class="bub" title="${esc(when(m.t))}">${pics ? `<div class="elimgs">${pics}</div>` : ""}${esc(m.text || "")}<span class="tm">${hm(m.t)}</span></div>${acts}${wait}${err}</div></div>`;
  },
  paint() {
    if (!$("elTop")) return;
    const v = this.vision, inGame = "В игре этого разговора никто не видит.";
    let top;
    if (!this.place) top = `<div class="muted">Староста есть только у деревни: выберите деревню вверху (у жителей без деревни его нет).</div>`;
    else if (this.note) top = `<div class="muted">${esc(this.note)}</div>`;
    else if (!this.on) top = `<div class="muted">Староста этой деревни выключен. Включите его во вкладке «Община» → «Системные агенты деревни» — тогда он ответит. ${inGame}</div>`;
    else top = `<div class="muted">Староста включён. ${inGame}</div>`;
    if (this.place && v && (v.text || (v.images || []).length)) {
      top += `<div><b>Замысел деревни:</b> ${esc(v.text || "")} <button class="small warn" data-elvisclear title="Староста перестанет держать этот замысел в голове">убрать замысел</button></div>`
        + ((v.images || []).filter(i => this.HEX.test(String(i))).length ? `<div class="elthumbs">${v.images.filter(i => this.HEX.test(String(i))).map(i => `<a class="elthumb small" href="${this.img(i)}" target="_blank" rel="noopener"><img src="${this.img(i)}" alt="образец"></a>`).join("")}</div>` : "");
    }
    setHtml("elTop", top);
    const off = !this.place || !this.on || this.busy || this.sending;
    $("elSend").disabled = off;
    $("elPick").disabled = !this.place;
    $("elText").disabled = !this.place;
    $("elHint").textContent = !this.place ? "" : this.busy ? "Староста отвечает — следующее сообщение можно отправить, когда он закончит." : !this.on ? "Староста выключен: сообщение некому принять." : "";
  },
  // ---- картинки: в PNG, длинная сторона не больше 1568 px, а если PNG всё ещё крупнее 4,5 МБ — уменьшать по шагам 0,8 ----
  async toPng(file) {
    const url = URL.createObjectURL(file);
    try {
      const im = await new Promise((ok, bad) => { const i = new Image(); i.onload = () => ok(i); i.onerror = () => bad(new Error("не картинка")); i.src = url; });
      const w0 = im.naturalWidth, h0 = im.naturalHeight;
      if (!w0 || !h0) throw new Error("не картинка");
      let k = Math.min(1, this.MAXPX / Math.max(w0, h0)), blob = null;
      for (;;) {
        const c = document.createElement("canvas"); c.width = Math.max(1, Math.round(w0 * k)); c.height = Math.max(1, Math.round(h0 * k));
        c.getContext("2d").drawImage(im, 0, 0, c.width, c.height);
        blob = await new Promise(r => c.toBlob(r, "image/png"));
        if (!blob) throw new Error("не картинка");
        if (blob.size <= this.MAXBYTES || (c.width <= 64 && c.height <= 64)) break;
        k *= 0.8;
      }
      const b64 = await new Promise((ok, bad) => { const rd = new FileReader(); rd.onload = () => ok(String(rd.result).split(",")[1] || ""); rd.onerror = () => bad(new Error("не прочиталась")); rd.readAsDataURL(blob); });
      return { b64, prev: URL.createObjectURL(blob) };
    } finally { URL.revokeObjectURL(url); }
  },
  async addFiles(files) {
    if (!this.place) return toast("Староста есть только у деревни");
    for (const f of files) {
      if (!f || !/^image\//.test(f.type)) continue;
      if (this.imgs.length >= this.MAXIMGS) { toast("К одному сообщению — не больше двух картинок"); break; }
      try { this.imgs.push(await this.toPng(f)); } catch (e) { toast("Не получилось взять картинку: " + (e.message || e)); }
      this.thumbs();
    }
  },
  thumbs() {
    const box = $("elThumbs");
    box.classList.toggle("hide", !this.imgs.length);
    box.innerHTML = this.imgs.map((x, i) => `<div class="elthumb"><img src="${x.prev}" alt="картинка"><button type="button" class="small" data-elrm="${i}" title="Убрать картинку">×</button></div>`).join("");
  },
  clearImgs() { for (const x of this.imgs) URL.revokeObjectURL(x.prev); this.imgs = []; if ($("elThumbs")) this.thumbs(); },
  async send() {
    if (!this.place || this.sending || this.busy || !this.on) return;
    const ta = $("elText"), text = ta.value.trim();
    if (!text && !this.imgs.length) return;
    this.sending = true; this.paint();
    try {
      const r = await fetch("/api/elder-chat", { method: "POST", headers: { "Content-Type": "application/json", "X-Panel": "1" },
        body: JSON.stringify({ op: "say", place: this.place, text, images: this.imgs.map(x => x.b64) }) }).then(r => r.json());
      if (r.error) toast(r.error);
      else { ta.value = ""; this.clearImgs(); this.stick = true; this.busy = true; }
    } catch (e) { toast("Панель не отвечает"); }
    this.sending = false; this.paint(); this.load();
  },
};
(function () {
  const pane = $("elPane"), box = $("elMsgs");
  $("elForm").addEventListener("submit", e => { e.preventDefault(); ELCH.send(); });
  $("elText").addEventListener("keydown", e => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); ELCH.send(); } });
  $("elPick").addEventListener("click", () => $("elFile").click());
  $("elFile").addEventListener("change", e => { const fs = [...e.target.files]; e.target.value = ""; ELCH.addFiles(fs); });
  $("elThumbs").addEventListener("click", e => {
    const b = e.target.closest("[data-elrm]");
    if (!b) return;
    const x = ELCH.imgs.splice(+b.dataset.elrm, 1)[0];
    if (x) URL.revokeObjectURL(x.prev);
    ELCH.thumbs();
  });
  $("elTop").addEventListener("click", async e => {
    if (!e.target.closest("[data-elvisclear]") || !ELCH.place) return;
    if (!await ask("Убрать замысел деревни?\n\nСтароста перестанет держать его в голове и не будет передавать архитектору. Сам разговор останется.")) return;
    fetch("/api/elder-chat", { method: "POST", headers: { "Content-Type": "application/json", "X-Panel": "1" }, body: JSON.stringify({ op: "vision-clear", place: ELCH.place }) })
      .then(r => r.json()).then(r => { if (r.error) toast(r.error); else if (r.info) toast(r.info, true); ELCH.load(); }).catch(() => toast("Панель не отвечает"));
  });
  box.addEventListener("click", async e => {
    if (!e.target.closest("[data-elcancel]") || !ELCH.place) return;
    if (!await ask("Отменить это сообщение?\n\nСтароста не ответит на него, и можно будет писать снова.")) return;
    fetch("/api/elder-chat", { method: "POST", headers: { "Content-Type": "application/json", "X-Panel": "1" }, body: JSON.stringify({ op: "cancel", place: ELCH.place }) })
      .then(r => r.json()).then(r => { if (r.error) toast(r.error); else if (r.info) toast(r.info, true); ELCH.load(); }).catch(() => toast("Панель не отвечает"));
  });
  pane.addEventListener("paste", e => {
    const fs = [...(e.clipboardData ? e.clipboardData.items : [])].filter(i => i.kind === "file" && /^image\//.test(i.type)).map(i => i.getAsFile());
    if (fs.length) { e.preventDefault(); ELCH.addFiles(fs); }
  });
  const hasFiles = e => e.dataTransfer && [...(e.dataTransfer.types || [])].includes("Files");
  pane.addEventListener("dragover", e => { if (hasFiles(e)) { e.preventDefault(); pane.classList.add("drop"); } });
  pane.addEventListener("dragleave", e => { if (!pane.contains(e.relatedTarget)) pane.classList.remove("drop"); });
  pane.addEventListener("drop", e => { if (!hasFiles(e)) return; e.preventDefault(); pane.classList.remove("drop"); ELCH.addFiles([...e.dataTransfer.files]); });
  box.addEventListener("scroll", () => { ELCH.stick = box.scrollHeight - box.scrollTop - box.clientHeight < 40; });
  box.addEventListener("load", () => { if (ELCH.stick) box.scrollTop = box.scrollHeight; }, true);     // a picture grows the feed when it loads
  $("vilPanes").addEventListener("pane", e => { if (e.detail === "elder" && ELCH.cur) ELCH.card(ELCH.cur); });
})();
const MECH = {
  at:0, serial:0, place:undefined, data:null,
  previewSerial:0, previewAt:0, previewKey:"", previewData:null, view:"current",
  icon(code) {
    return `<span class="mech-icon"><img loading="lazy" src="/api/icon?code=${encodeURIComponent(code.includes(":")?code:"game:"+code)}&v=${S.iconVer}" alt="" onerror="this.hidden=true;this.parentNode.textContent='◇'"></span>`;
  },
  amount(n) { return Number(n).toLocaleString("ru-RU",{maximumFractionDigits:2}); },
  resourceIdentity(q) {
    const alternatives=q.alternatives||q.items||[], first=q.items?.[0]||alternatives[0]||{code:"",name:"Материал"};
    if(q.tool&&alternatives.length>1) {
      const ignition=alternatives.some(i=>i.code==='firestarter')&&alternatives.some(i=>i.code.startsWith('torch-basic-lit-'));
      const torches=ignition?alternatives.filter(i=>i.code.startsWith('torch-basic-lit-')):[];
      const shown=ignition?[{code:'torch-basic-lit-up',name:'Горящий факел',have:torches.reduce((s,i)=>s+(i.have||0),0),bag:torches.reduce((s,i)=>s+(i.bag||0),0)},...alternatives.filter(i=>i.code==='firestarter')]:alternatives;
      const icons=shown.map(i=>`<span class="mech-tool-option${i.have>0?' available':''}" title="${esc(i.name)} · на базе ${this.amount(Math.max(0,(i.have||0)-(i.bag||0)))} · у исполнителя ${this.amount(i.bag||0)}">${this.icon(i.code)}</span>`).join('');
      return {icon:'',name:q.title||(ignition?'Розжиг: горящий факел или огниво':'Подходящий инструмент'),details:`<small>${ignition?'Нужен один · потухший факел не подходит':`Любой из ${alternatives.length} · нужен один`}</small><div class="mech-tool-options" aria-label="Подходящие инструменты">${icons}</div>`};
    }
    const more=alternatives.length>1?`<small title="${esc(alternatives.map(i=>i.name).join(' / '))}">Любой из ${alternatives.length} вариантов</small>`:'';
    return {icon:this.icon(first.code),name:q.title||(alternatives.length>1&&q.items?.length>1?'Подходящий материал':first.name),details:more};
  },
  stockCard(q) {
    const identity=this.resourceIdentity(q);
    return `<div class="mech-resource">${identity.icon}<div>${esc(identity.name)}${identity.details}<div class="mech-stock-counts"><span title="Расчётное количество">${q.reserve?"Запас":"Нужно"} ${this.amount(q.n)}${q.unit==="л"?" л":""}</span><span title="Свежий запас базы">🏠 ${this.amount(Math.max(0,q.have-(q.bag||0)))}</span><span title="В инвентаре исполнителя">🎒 ${this.amount(q.bag||0)}</span></div>${q.missing?`<small class="mech-short">Не хватает ${this.amount(q.missing)}</small>`:""}</div></div>`;
  },
  cardCache:new Map(), cardPending:new Map(),
  async loadCards(orders) {
    const generation=this.serial;
    for(const o of orders.filter(o=>o.mechanical&&o.item&&!['done','cancelled'].includes(o.phase))) {
      if(generation!==this.serial)return;
      const key=o.bot+":"+o.id, cached=this.cardCache.get(key);
      let r=cached?.data;
      if(!cached||Date.now()-cached.at>15000) {
        try {
          if(!this.cardPending.has(key)) {
            const pending=fetch(`/api/mechanical-preview?bot=${o.bot}&order=${encodeURIComponent(o.id)}`).then(r=>r.json()).finally(()=>this.cardPending.delete(key));
            this.cardPending.set(key,pending);
          }
          r=await this.cardPending.get(key); if(r.error)throw Error(r.error);this.cardCache.set(key,{at:Date.now(),data:r});
        }
        catch(e){const box=document.getElementById('resources-'+o.id);if(box)box.textContent=e.message;continue;}
      }
      if(generation!==this.serial)return;
      const box=document.getElementById('resources-'+o.id);if(!box)continue;
      const material=r.current.resources;
      box.innerHTML=`<div class="hint">🏠 На базе · 🎒 У исполнителя · запасы не резервируются между заказами</div>${r.estimate?.length?`<details><summary>Расчёт при добавлении заказа</summary><div class="mech-resources">${r.estimate.map(q=>{const item=q.items[0];return `<div class="mech-resource">${this.icon(item.code)}${esc(item.name)} ×${this.amount(q.n)}</div>`;}).join('')}</div></details>`:''}<div class="mech-resources">${material.map(q=>this.stockCard(q)).join('')}</div>${(r.current.reserves||[]).length?`<div class="hint">Пополняемый запас топлива · не расход на весь заказ</div><div class="mech-resources">${r.current.reserves.map(q=>this.stockCard(q)).join('')}</div>`:''}${!material.length?'<div class="hint">Готовое изделие доступно; изготовление не требуется.</div>':''}${r.operational.filter(q=>q.current).length?`<details><summary>Инструменты и запас топлива</summary><div class="mech-resources">${r.operational.filter(q=>q.current).map(q=>this.stockCard(q)).join('')}</div></details>`:''}`;
    }
  },
  resource(q) {
    const identity=this.resourceIdentity(q);
    const source=q.source?` · из шага ${q.source}`:"";
    return `<div class="mech-resource">${identity.icon}<div><span>${esc(identity.name)}</span>${identity.details}<small>${q.reserve?"Запас для растопки":"Нужно"} ${this.amount(q.n)} ${q.unit||"шт."}${q.tool?" · инструмент":""}${q.reserve?" · пополняется по мере расхода":""}${source}</small>
      <small class="${q.missing?"mech-short":""}">${q.water?"В бочках":"Доступно сейчас"}: ${this.amount(q.have)}${q.unit==="л"?" л":""}${q.bag?` · в сумке ${this.amount(q.bag)}`:""}${q.missing?` · не хватает ${this.amount(q.missing)}`:""}${q.water?" · воду можно набрать":""}</small></div></div>`;
  },
  drawPreview() {
    const r=this.previewData;if(!r)return;
    const plan=r[this.view], mode=this.view, ops=r.operational.filter(q=>this.view==="theory"||q.current);
    const heat=r.heat?` · ${r.heat.mode==="power"?"на эффективность":"на прочность"}`:"";
    const html=`<div class="mech-preview-head">${this.icon(r.item.code)}<div><strong>${esc(r.item.name)} ×${r.n} ${r.unit||"шт."}</strong><div class="mech-status">${esc(r.worker)} → ${esc(r.recipient||"оставить у себя")}</div></div><button type="button" data-mech-expand class="small">Развернуть цепочку</button></div>
      <div class="mech-preview-tabs"><button type="button" data-mech-view="current" aria-pressed="${mode==="current"}">С учётом запасов</button><button type="button" data-mech-view="theory" aria-pressed="${mode==="theory"}">Полная цепочка с нуля</button></div>
      <p class="mech-status">${mode==="theory"?"Теоретический расход для изготовления всей партии с нуля. Этот вариант рецептов может отличаться от пути с готовыми деталями.":"Порядок работ с учётом готовых вещей и материалов. По мере выполнения исполнитель пересчитывает оставшуюся цепочку."}</p>
      ${(r.stations||[]).some(s=>!s.available)?`<p class="mech-short" role="status">Для выполнения нужно: ${r.stations.filter(s=>!s.available).map(s=>esc(s.name)+(s.present?' — занято':' — не найдено на базе')).join('; ')}. Заказ можно добавить в очередь; он дождётся рабочего места.</p>`:''}
      <div class="mech-chain">${plan.steps.map(s=>`<article class="mech-stage"><div class="mech-stage-title"><span class="mech-stage-number">${s.number}</span><strong>${esc(s.label)}${s.kind==="heat"?heat:""}</strong></div>${s.cycles?`<p class="hint">Для каждой вещи: нагрев → закалка → нагрев → отпуск. Повторить ${s.cycles} раз(а).</p>`:""}
        <div class="mech-resources">${s.needs.map(q=>this.resource(q)).join("")}</div><div class="mech-output">→ ${this.icon(s.output.code)}<span>${esc(s.output.name)} ×${this.amount(s.produced)} ${s.unit||"шт."}${s.produced>s.n?` <small class="hint">(нужно ${this.amount(s.n)}, остаток ${this.amount(s.produced-s.n)})</small>`:""}</span></div>${s.hours?`<p class="hint">Ожидание: ${this.amount(s.hours)} игровых ч.</p>`:""}</article><div class="mech-arrow" aria-hidden="true">↓</div>`).join("")}
      <article class="mech-stage"><div class="mech-stage-title"><span class="mech-stage-number">✓</span><strong>${r.recipient?"Выдача получателю":"Оставить у исполнителя"}</strong></div><div class="mech-output">${this.icon(r.item.code)}<span>${esc(r.item.name)} ×${r.n} ${r.unit||"шт."} → ${esc(r.recipient||r.worker)}</span></div>${!plan.steps.length?`<p class="hint">${plan.missing?"По доступным данным путь изготовления не найден; проверьте полную цепочку и недостающие условия.":"Изготовление не требуется: готовые вещи уже есть в доступном запасе."}</p>`:""}</article></div>
      ${plan.resources.length?`<details open><summary>${mode==="theory"?"Исходные ресурсы для всей цепочки":"Что потребуется взять или найти"}</summary><div class="mech-resources">${plan.resources.map(q=>this.resource(q)).join("")}</div></details>`:""}
      ${(plan.reserves||[]).length?`<details open><summary>Пополняемый запас топлива · не расход на весь заказ</summary><div class="mech-resources">${plan.reserves.map(q=>this.resource(q)).join('')}</div><p class="hint">Это запас для одной растопки. Горячая печь используется повторно; дрова пополняются по мере остывания. Итоговый расход зависит от числа прогревов и пауз между партиями.</p></details>`:''}
      ${ops.length?`<details open><summary>Оснащение и запас для нагрева</summary><div class="mech-resources">${ops.map(q=>this.resource(q)).join("")}</div><p class="hint">Топливо: минимум 4 единицы в запасе перед нагревом. Это не точный расход на весь заказ: он зависит от температуры и длительности. Инструменты используются повторно и изнашиваются.</p></details>`:""}
      ${plan.incomplete?`<p class="mech-short">Достигнут предел расчёта: часть веток показана как недостающий ресурс.</p>`:""}
      ${r.warnings.length?`<details><summary>Уточнения расчёта · ${r.warnings.length}</summary>${r.warnings.map(w=>`<p class="hint">${esc(w)}</p>`).join("")}</details>`:""}
      ${(r.stations||[]).length?`<details open><summary>Рабочие места</summary><div class="mech-resources">${r.stations.map(s=>`<div class="mech-resource">${this.icon(s.code)}<div>${esc(s.name)}<div class="${s.available?'hint':'mech-short'}">${s.available?'Есть на базе':s.present?'Рабочая поверхность занята':'Не найдено в свежем осмотре базы'}</div></div></div>`).join('')}</div></details>`:''}
      <p class="mech-status">Запасы: сумка и ${r.stocks.containers} склад(а) этого поселения; снимки не старше 2 минут. «Доступно сейчас» — общий снимок, его нельзя складывать между шагами. ${plan.resources.some(q=>q.water)?"Вода из водоёма — условие работы, её наличие ещё проверит исполнитель.":""} Расчёт не резервирует вещи.</p>`;
    setHtml("mechPreview",html);
    if($("mechPreviewDialog").open)setHtml("mechPreviewLarge",html);
  },
  preview(force=false) {
    const args={bot:$("mechWorker").value,item:$("mechItem").value,n:$("mechCount").value,heat:$("mechHeat").value,cycles:$("mechCycles").value,recipient:$("mechRecipient").value};
    const key=new URLSearchParams(args).toString();
    if(!force&&key===this.previewKey&&Date.now()-this.previewAt<30000)return;
    if(key===this.previewPending)return;
    const changed=key!==this.previewKey;
    this.previewKey=key;this.previewAt=Date.now(); const serial=++this.previewSerial;
    clearTimeout(this.previewTimer); this.previewController?.abort(); this.previewPending=null; if(changed)this.previewData=null;
    if(!args.bot||!args.item){setHtml("mechPreview",'<div class="mech-status">Выберите изделие и исполнителя для расчёта.</div>');return;}
    if(changed||!this.previewData)setHtml("mechPreview",'<div class="mech-status" role="status">Рассчитываю цепочку и ресурсы…</div>');
    this.previewPending=key;
    this.previewTimer=setTimeout(async()=>{
      const controller=new AbortController(); this.previewController=controller;
      const timeout=setTimeout(()=>controller.abort(),20000);
      try {
        const r=await fetch("/api/mechanical-preview?"+key,{signal:controller.signal}).then(r=>r.json());
        if(serial!==this.previewSerial)return;if(r.error)throw Error(r.error);
        this.previewData=r;this.drawPreview();
      } catch(e) {if(serial===this.previewSerial)setHtml("mechPreview",`<div class="mech-status" role="status">${esc(e.name==="AbortError"?"Расчёт не ответил за 20 секунд. Повторная попытка при следующем обновлении.":e.message||"Не удалось рассчитать цепочку.")}</div>`);}
      finally {clearTimeout(timeout);if(serial===this.previewSerial){this.previewPending=null;this.previewController=null;}}
    },250);
  },
  heat() {
    const product=(this.data?.products||[]).find(p=>p.code===$("mechItem").value);
    const supported=product?.heat;
    $("mechCountLabel").textContent="Количество, "+(product?.unit||"шт.");
    for(const id of ["mechHeatField","mechCyclesField","mechHeatHint"])$(id).hidden=!supported;
    $("mechHeat").disabled=!supported;
    if(!supported)$("mechHeat").value="none";
    const mode=$("mechHeat").value;
    $("mechCycles").disabled=mode==="none";
    $("mechHeatHint").textContent=!supported?"Закалка для выбранного изделия недоступна.":mode==="none"?"Можно закалить изделие целиком или его металлическую деталь перед сборкой.":
      (mode==="power"?"Эффективность повышает урон и скорость добычи там, где предмет их использует. ":"Прочность увеличивает срок службы; нужна огнеупорная глина. ")+"Циклы считаются с начала жизни вещи. После каждой закалки — отпуск. Риск 15% — рекомендация, прямой заказ её переопределяет. Возможен раскол. Допустимо 1–1000 циклов; больше циклов не всегда означает больше эффективности.";
  },
  options(id, html) {
    const select=$(id), previous=select.value;
    setHtml(id,html);
    if ([...select.options].some(o=>o.value===previous)) select.value=previous;
  },
  async refresh(force=false) {
    if (!force && this.place===VPLACE && Date.now()-this.at<5000) return;
    this.at=Date.now(); this.place=VPLACE;
    const serial=++this.serial, query=$("mechSearch").value;
    try {
      const r=await etagFetch("/api/mechanical-orders?q="+encodeURIComponent(query)).then(r=>r.json());
      if(serial!==this.serial||query!==$("mechSearch").value)return;
      if(r.error)throw Error(r.error);
      this.data=r;
      const workers=r.workers.filter(w=>w.place===VPLACE), ids=new Set(workers.map(w=>w.id));
      this.options("mechWorker",`<option value="">Выберите исполнителя</option>`+workers.map(w=>`<option value="${w.id}">${esc(w.name)}</option>`).join(""));
      if(!r.products.some(p=>p.code===$("mechItem").value))$("mechItem").value="";
      // только русские названия (обзор панели № 2): английское или код — по коду из языка игры; служебные варианты без названия — скрыты
      const prods=r.products.map(p=>Object.assign({},p,{ru:ruName(p.name,p.code)})).filter(p=>p.ru||p.code===$("mechItem").value);
      setHtml("mechProducts",prods.map(p=>`<button type="button" class="mech-product" data-mech-item="${esc(p.code)}" aria-pressed="${p.code===$("mechItem").value}" title="${esc(p.ru||p.name)}">${this.icon(p.code)}<span>${esc(p.ru||p.name)}</span></button>`).join(""));
      this.heat();
      this.options("mechRecipient",`<option value="">Оставить у исполнителя</option>`+r.recipients.map(p=>`<option value="${esc(p.key)}">${esc(p.name)} · ${p.kind==="bot"?"житель":"игрок"}</option>`).join(""));
      this.preview();
      $("mechFound").textContent=r.total>100?`Первые 100 из ${r.total}. Уточните поиск.`:r.total?`Найдено: ${r.total}`:"Изделия не найдены. Попробуйте другое название.";
      $("mechError").textContent=workers.length?"":"В этом поселении нет исполнителей.";
      const queryOrders=$("mechOrderSearch").value.toLocaleLowerCase();
      const orders=r.orders.filter(o=>ids.has(o.bot)&&(!queryOrders||[o.name,o.worker,o.item].join(' ').toLocaleLowerCase().includes(queryOrders)));
      $("vilCraftN").textContent=orders.filter(o=>!["done","cancelled"].includes(o.phase)).length||"";
      const phases={queued:"В очереди",ready:"Подготовка",working:"В работе",waiting:"Ожидание",review:"Нужна проверка",done:"Готово",cancelled:"Отменён",draft:"Черновик"};
      setHtml("mechOrders",orders.length?orders.map(o=>{
        const finished=["done","cancelled"].includes(o.phase);
        const status=finished?phases[o.phase]:o.cancel?"Завершает действие перед отменой":o.paused?(o.job?"Завершает действие перед паузой":"На паузе"):phases[o.phase]||o.phase;
        const controls=!finished&&o.mechanical?`<div class="mech-actions">${!o.queued&&o.phase!=="review"?`<button type="button" class="small" data-mech-op="${o.paused?"resume":"pause"}" data-mech-bot="${o.bot}" data-mech-id="${esc(o.id)}">${o.paused?"Продолжить":"Пауза"}</button>`:""}<button type="button" class="small" data-mech-op="${o.queued?'dequeue':'cancel'}" data-mech-bot="${o.bot}" data-mech-id="${esc(o.id)}">Отменить</button></div>`:"";
        const stageCode=(o.stageItem||o.item||'').replace(/^=/,'').split('|')[0];
        const stageNames={craft:'Сборка',smith:'Ковка',quench:'Закалка / отпуск',give:'Выдача',take:'Получение материалов',goto:'Подготовка',barrel:'Обработка в бочке',grind:'Помол',form:'Лепка',kiln:'Обжиг'};
        return `<article class="mech-order"><div class="mech-top">${o.item?this.icon(o.item):''}<strong>${esc(ruName(o.name,o.item)||o.name)}${o.queued?' ×'+o.quantity+' '+(o.unit||'шт.'):''}</strong><span class="tag">${esc(status)}</span></div>
          <div class="meta">${esc(o.worker)} → ${esc(o.recipient||"оставить у себя")}${o.recipient?` · передано ${o.delivered}/${o.quantity} ${o.unit||"шт."}`:""}${o.mechanical?"":" · ранее назначенное дело"}</div>
          ${o.heat?`<div class="meta">Закалка ${o.heat.mode==="power"?"на эффективность":"на прочность"} · циклов ${o.heat.cycles} · с отпуском</div>`:""}
          ${!finished?`<div class="mech-order-stage">${stageCode?this.icon(stageCode):''}<span>${esc(o.queued?'Ожидает своей очереди':stageNames[o.stageKind]||status)}</span></div><div id="resources-${esc(o.id)}">Обновление запасов…</div>`:""}${!finished&&o.reason?`<div class="hint" style="margin-top:6px">${ruLogHtml(o.reason)}</div>`:""}
          ${o.chain?`<details><summary>Подробный журнал</summary><pre>${esc(o.chain)}${o.log.length?"\n\n"+o.log.map(l=>l[1]).join("\n"):""}</pre></details>`:""}${controls}</article>`;
      }).join(""):`<div class="empty">Заказов пока нет. Создайте первый выше.</div>`);
      this.loadCards(orders);
    } catch(e) { if(serial===this.serial)$("mechError").textContent=e.message||"Не удалось загрузить заказы."; }
  }
};
$("mechSearch").oninput=()=>{clearTimeout(MECH.timer); MECH.timer=setTimeout(()=>MECH.refresh(true),250);};
$("mechOrderSearch").oninput=()=>{clearTimeout(MECH.orderTimer);MECH.orderTimer=setTimeout(()=>MECH.refresh(true),250);};
$("mechProducts").onclick=e=>{const b=e.target.closest("[data-mech-item]");if(!b)return;$("mechItem").value=b.dataset.mechItem;document.querySelectorAll("[data-mech-item]").forEach(x=>x.setAttribute("aria-pressed",x===b));MECH.heat();MECH.preview(true);};
const mechPreviewClick=e=>{const b=e.target.closest("[data-mech-view]");if(b){MECH.view=b.dataset.mechView;MECH.drawPreview();}if(e.target.closest("[data-mech-expand]")){$("mechPreviewDialog").showModal();MECH.drawPreview();}};
$("mechPreview").onclick=mechPreviewClick;
$("mechPreviewLarge").onclick=mechPreviewClick;
$("mechPreviewClose").onclick=()=>$("mechPreviewDialog").close();
$("mechHeat").onchange=()=>{MECH.heat();MECH.preview(true);};
for(const id of ["mechWorker","mechRecipient"])$(id).onchange=()=>MECH.preview(true);
for(const id of ["mechCount","mechCycles"])$(id).oninput=()=>MECH.preview(true);
$("mechForm").onsubmit=async e=>{
  e.preventDefault(); if(!$("mechItem").value){$("mechError").textContent="Выберите изделие.";return;} $("mechSubmit").disabled=true;
  try {
    const args={op:"enqueue",bot:+$("mechWorker").value,item:$("mechItem").value,n:+$("mechCount").value,recipient:$("mechRecipient").value,heat:$("mechHeat").value,cycles:+$("mechCycles").value};
    const key=JSON.stringify(args);
    if(MECH.enqueuePending?.key!==key)MECH.enqueuePending={key,id:crypto.randomUUID()};
    if(!await act("mechanical-orders",{...args,requestId:MECH.enqueuePending.id}))return;
    MECH.enqueuePending=null;
    await MECH.refresh(true);
    $("mechLibrary").open=false;
  } finally { $("mechSubmit").disabled=false; }
};
$("mechOrders").onclick=async e=>{
  const b=e.target.closest("[data-mech-op]"); if(!b)return;
  b.disabled=true;
  try { await act("mechanical-orders",{op:b.dataset.mechOp,bot:+b.dataset.mechBot,id:b.dataset.mechId}); await MECH.refresh(true); }
  finally { b.disabled=false; }
};
$("vilLibOpen").onclick = () => LIB.open();
function vilMore(open) {
  if (open == null) open = $("vilMore").classList.contains("hide");
  $("vilMore").classList.toggle("hide", !open);
  $("vilMoreBtn").setAttribute("aria-expanded", open ? "true" : "false");
  try { localStorage.setItem("vilMore", open ? "1" : ""); } catch (e) {}
}
$("vilMoreBtn").onclick = () => vilMore();
document.addEventListener("click", e => { if (e.target.closest("[data-vilmore]")) vilMore(); });
try { if (localStorage.getItem("vilMore")) vilMore(true); } catch (e) {}
$("libClose").onclick = () => LIB.close();
$("lib").addEventListener("mousedown", e => { if (e.target.id === "lib") LIB.close(); });
$("libCut").oninput = () => LIB.cut();
$("libSpin").onclick = () => LIB.spin();
$("libReset").onclick = () => LIB.reset();
function villageCfg() {
  const box = $("vilAgents"), q = s => box.querySelector(s);
  act("village", { op: "cfg", clock: q('[data-vilcfg="clock"]').checked, onlyWithPlayers: q('[data-vilcfg="onlyWithPlayers"]').checked,
                   idleMinutes: q('[data-vilcfg="idle"]').checked ? +q("[data-vilidle]").value || 20 : 0 });
}
document.addEventListener("click", e => {
  const mo = e.target.closest("[data-mindopen]");
  if (mo) PPL.open(+mo.dataset.mindopen);         // карточка бота в «НПС → Боты»: нужды, мысли, работы, расписание
});
document.addEventListener("change", e => {
  const t = e.target;
  if (!t.dataset) return;
  // «кем себя считает» — слова для отыгрыша (ролей нет с 28.11): ничего не ограничивают
  if (t.dataset.vilcalling !== undefined) act("village", { op: "calling", bot: +t.dataset.vilcalling, calling: t.value.trim() });
  if (t.dataset.vilmove !== undefined) act("village", { op: "join", bot: +t.dataset.vilmove, place: t.value });
  if (t.dataset.vilcfg !== undefined || t.dataset.vilidle !== undefined) villageCfg();
});
$("vilNeedForm").onsubmit = e => {
  e.preventDefault();
  const t = $("vilNeedText").value.trim();
  if (t) act("village", { op: "needadd", what: t, place: VPLACE ?? "base" }).then(ok => ok && ($("vilNeedText").value = ""));
};

// ---------- окно «Новый бот» / «Настройки бота» ----------
// Внешность — из деталей тела игрока (как в мод-менеджере ClaudeBot): случайная, перебирается кубиком.
const LOOKS = {
  skins: Array.from({ length: 20 }, (_, i) => "skin" + (i + 1)),
  eyes: ["acid-green", "aquamarine", "azure", "bitter-lemon", "cadmium-orange", "citron", "dark-green", "forest-green", "goldenrod", "jade",
         "lavander", "malachite", "mantis", "midnight", "phthalo-blue", "purple", "sand", "sapphire"],
  voices: ["altoflute", "harmonica", "oboe", "clarinete", "accordion", "trumpet", "tuba"],
  hairHim: ["short", "short-parted", "shortspiky", "short-trimmed", "messy", "classic", "combed", "balding", "kniaz", "layered"],
  hairHer: ["longflowing", "longwithstrands", "mediumlength-bangs", "layered", "combed", "classic", "messy2", "dreadlocks"],
  extraHim: ["none", "none", "none", "ponytail", "tiedback", "topknot", "vikingtopbraid"],
  extraHer: ["none", "backbun", "braidedup", "neatbraid", "classicponytail", "ponytail", "sidebraids", "thicklongfrenchbraid", "vikingtopbraid", "topbun", "tiedback"],
  faces: ["kind", "grin", "smirk", "neutral", "serious"],
  beards: ["none", "brd-stubble", "brd-box05-anchor", "brd-box10-short", "brd-box20-full", "brd-chin15-goatee", "brd-full01-trimmedfull",
           "brd-full05-cleanfull", "brd-full10-shaggy", "brd-mut05-friendly", "brd-side05-sideburns", "brd-wisp10-wiseman"],
  mustaches: ["none", "none", "mst-line05-seargent", "mst-u01-horseshoe", "mst-walrus05-neat", "mst-whiskbroom"],
  hairColors: ["eerieblack", "wheat", "ecru", "sanddune", "harvestgold", "cordovan", "rosewood", "russet", "liver", "oldburgundy", "lightgray", "silverchalice", "slategray"],
};
// внешность первого бота (Клода), если своей в списке нет
const FIRST_LOOK = { baseskin: "skin4", eyecolor: "azure", underwear: "breeches", voicetype: "clarinete", voicepitch: "medium",
  hairbase: "short-parted", hairextra: "none", facialexpression: "kind", mustache: "none", beard: "brd-stubble", haircolor: "russet" };
function randomLook(female) {
  const P = a => a[Math.floor(Math.random() * a.length)];
  return { baseskin: P(LOOKS.skins), eyecolor: P(LOOKS.eyes), underwear: female ? "leotard" : "breeches", voicetype: P(LOOKS.voices),
    voicepitch: female ? P(["high", "medium"]) : P(["verylow", "low", "medium"]), hairbase: P(female ? LOOKS.hairHer : LOOKS.hairHim),
    hairextra: P(female ? LOOKS.extraHer : LOOKS.extraHim), facialexpression: P(LOOKS.faces),
    mustache: female ? "none" : P(LOOKS.mustaches), beard: female ? "none" : P(LOOKS.beards), haircolor: P(LOOKS.hairColors) };
}
const BD = { bot: null, female: false, brain: "agent", model: "haiku", look: null, lookChanged: false, color: null,
             roll: null, lock: {}, callingAuto: true, rolling: false };
// Бросок нового жителя (claudebot/persona_gen.py через /api/botroll): part — "all" или одна часть; закреплённое не меняется.
async function bdRoll(part) {
  if (BD.bot != null || BD.rolling) return;
  const r0 = BD.roll || {}, L = BD.lock, keep = {};
  const stays = k => part === "all" ? !!L[k] : part !== k;
  const nm = $("bdName").value.trim();
  if (stays("name") && nm) { keep.name = nm; if (r0.age) keep.age = r0.age; }
  if (stays("traits") && r0.traits) keep.traits = r0.traits;
  // склонности идут от прошлого: новое детство или взрослая жизнь — и они новые, если не закреплены 🔒
  const aptStay = L.aptitudes || (part !== "all" && !["childhood", "adulthood", "aptitudes"].includes(part));
  if (aptStay && r0.aptitudes) keep.aptitudes = r0.aptitudes;
  for (const k of ["childhood", "adulthood"]) if (stays(k) && r0[k]) keep[k] = { i: r0[k].i };
  if (part === "all" && !L.look) { BD.look = randomLook(BD.female); BD.lookChanged = true; }
  BD.rolling = true;
  try {
    const r = await fetch("/api/botroll", { method: "POST", headers: { "Content-Type": "application/json", "X-Panel": "1" },
                                            body: JSON.stringify({ female: BD.female, keep }) }).then(r => r.json());
    if (r.error || !r.roll) { $("bdNote").textContent = r.error || "Генератор жителей не ответил"; return; }
    BD.roll = r.roll;
    $("bdName").value = r.roll.name;
    $("bdPersona").value = r.roll.persona;
    if (BD.callingAuto && r.roll.calling) $("bdCalling").value = r.roll.calling;     // из взрослой жизни, пока не набрано своё
    $("bdNote").textContent = "";
  } catch (e) { $("bdNote").textContent = "Панель не отвечает"; }
  finally { BD.rolling = false; bdRender(); }
}
function bdSheet() {
  const r = BD.roll, L = BD.lock;
  if (BD.bot != null || !r) return "";
  const tools = k => `<span class="bdtools"><button class="small ${L[k] ? "on" : ""}" data-lock="${k}" title="${L[k] ? "Закреплено — снять" : "Закрепить"}">🔒</button>`
    + `<button class="small" data-roll="${k}" title="Перебросить только это">🎲</button></span>`;
  const years = n => n % 10 === 1 && n % 100 !== 11 ? "год" : [2, 3, 4].includes(n % 10) && ![12, 13, 14].includes(n % 100) ? "года" : "лет";
  const row = (k, label, v, t) => `<div class="bdrow"><span class="k">${label}</span><span class="v">${v}</span>${t || ""}</div>`;
  return row("age", "Возраст", `<b>${r.age}</b> ${years(r.age)}`)
    + row("childhood", "Детство", `<b>${esc(r.childhood.title)}</b><div class="t">${esc(r.childhood.text)}</div>`, tools("childhood"))
    + row("adulthood", "Взрослая жизнь", `<b>${esc(r.adulthood.title)}</b><div class="t">${esc(r.adulthood.text)}</div>`, tools("adulthood"))
    + row("traits", "Черты", `<span class="bdtraits">${r.traits.map((t, i) => {
        // цвет — дурная (красная) или добрая (зелёная) черта; пунктир — соседи её сразу не видят (воровство, ложь, зависть)
        const hid = (r.traitHidden || []).includes(t), tone = (r.traitTone || {})[t] || "";
        const tip = ((r.traitInfo || {})[t] || "") + (hid ? " · соседи сразу не видят" : "");
        return `<span class="bdtrait ${tone} ${hid ? "hid" : ""}" title="${esc(tip)}">${esc((r.traitWords || [])[i] || t)}</span>`;
      }).join("")}</span>`, tools("traits"))
    + (r.aptitudes ? row("aptitudes", "Склонности", bdAptHtml(r), tools("aptitudes")) : "");
}
// «к чему руки лежат / не лежат» (claudebot/traits.json aptitudes): знание для души жителя, без чисел тела
function bdAptHtml(r) {
  const A = r.aptitudes || {}, info = r.aptInfo || {};
  const list = (ids, cls) => (ids || []).map(a => `<span class="${cls}" title="${esc(info[a] || "")}">${esc(a)}</span>`).join(", ");
  return `<div class="bdapt">${A.good && A.good.length ? `руки лежат: ${list(A.good, "good")}` : ""}`
    + `${A.bad && A.bad.length ? `<br>не лежат: ${list(A.bad, "bad")}` : ""}</div>`;
}
function openBotDlg(id) {
  const b = id != null ? botOf(id) : null;
  BD.bot = b ? b.id : null;
  BD.female = b ? !!b.female : false;
  BD.brain = b ? b.brain || "agent" : "agent";
  BD.model = b && b.model === "sonnet" ? "sonnet" : "haiku";
  BD.look = b ? (b.look || FIRST_LOOK) : randomLook(false);
  BD.lookChanged = !b;
  BD.color = b ? b.color || null : null;
  BD.roll = null; BD.lock = {}; BD.callingAuto = true;
  $("bdName").value = b ? b.name || "" : "";
  $("bdPersona").value = b ? b.persona || "" : "";
  const V = S && S.village, m = b && V ? (V.members || {})[String(b.id)] || {} : {};
  $("bdPlace").innerHTML = placeOpts(V, b ? placeOf(V, b.id) : vilPlaces(V).some(p => p.id === VPLACE) ? VPLACE : null, true);
  $("bdCalling").value = String(m.calling || "");
  BD.place0 = $("bdPlace").value; BD.calling0 = $("bdCalling").value.trim();
  $("bdTitle").textContent = b ? `Настройки жителя «${b.name}»` : "Новый житель";
  $("bdOk").textContent = b ? "Сохранить" : "Создать";
  $("bdNote").textContent = "";
  bdRender();
  $("botdlg").classList.remove("hide");
  if (!b) bdRoll("all");            // окно открывается уже со случайным жителем
  else $("bdName").focus();
}
function bdRender() {
  for (const x of $("bdSex").children) x.classList.toggle("on", (x.dataset.sex === "f") === BD.female);
  for (const x of $("bdBrain").children) x.classList.toggle("on", x.dataset.brain === BD.brain);
  for (const x of $("bdModel").children) x.classList.toggle("on", x.dataset.model === BD.model);
  $("bdModelRow").classList.toggle("hide", BD.brain !== "agent");
  const fresh = BD.bot == null;
  for (const id of ["bdRollTop", "bdNameTools", "bdLookLock"]) $(id).classList.toggle("hide", !fresh);
  for (const x of $("botdlg").querySelectorAll("[data-lock]")) x.classList.toggle("on", !!BD.lock[x.dataset.lock]);
  $("bdSheet").innerHTML = bdSheet();
  $("bdPersonaLbl").textContent = fresh ? "Описание для агента — собрано из черт и предыстории, можно дописать" : "Характер и занятие";
  $("bdBrainWhy").textContent = {
    agent: "Отвечает в чате и берётся за дела сам. Агенты работают, пока открыта панель и включён переключатель «🧠 Агенты» в «Правилах жителей» (Жители, слева под списком); они тратят лимиты подписки Claude.",
    session: "Решения принимает оператор в отдельном чате (Claude или Codex). Чат назначается отдельно. У жителя деревни распорядок может продолжать работу без нейросети, пока включён его исполнитель.",
    none: "Житель выполняет только короткие просьбы в чате: «стоп», «за мной», «иди сюда», «жди».",
  }[BD.brain];
  $("bdFig").src = "/api/lookpreview?look=" + encodeURIComponent(JSON.stringify(BD.look));
  $("bdColor").innerHTML = swatches(BD.color, c => `data-bdcol="${c}"`) + (BD.color ? "" : `<span class="muted" style="margin-left:6px">или выберется сам</span>`);
}
$("bdSex").onclick = e => {
  const x = e.target.closest("[data-sex]"); if (!x) return;
  const f = x.dataset.sex === "f";
  if (f !== BD.female) {
    BD.female = f;
    if (!BD.lock.look) { BD.look = randomLook(f); BD.lookChanged = true; }
    if (BD.bot == null && BD.roll) { bdRoll(BD.lock.name ? "sex" : "name"); return; }     // предыстория и черты — в форме нового пола
  }
  bdRender();
};
$("botdlg").addEventListener("click", e => {
  const r = e.target.closest("[data-roll]"), l = e.target.closest("[data-lock]");
  if (r) bdRoll(r.dataset.roll);
  if (l) { BD.lock[l.dataset.lock] = !BD.lock[l.dataset.lock]; bdRender(); }
});
$("bdName").addEventListener("input", () => { if (BD.bot == null && !BD.lock.name) { BD.lock.name = true; bdRender(); } });
$("bdCalling").addEventListener("input", () => { BD.callingAuto = false; });
$("bdBrain").onclick = e => { const x = e.target.closest("[data-brain]"); if (x) { BD.brain = x.dataset.brain; bdRender(); } };
$("bdModel").onclick = e => { const x = e.target.closest("[data-model]"); if (x) { BD.model = x.dataset.model; bdRender(); } };
$("bdReroll").onclick = () => { BD.look = randomLook(BD.female); BD.lookChanged = true; bdRender(); };     // 🎲 только внешность (и при 🔒)
$("bdColor").onclick = e => { const x = e.target.closest("[data-bdcol]"); if (x) { BD.color = x.dataset.bdcol; bdRender(); } };
$("bdCancel").onclick = () => $("botdlg").classList.add("hide");
function bdDirty() {             // имя или характер набраны, но не сохранены — по фону такое окно не закрывается
  const b = BD.bot != null ? botOf(BD.bot) : null;
  return $("bdName").value.trim() !== ((b && b.name) || "").trim() || $("bdPersona").value.trim() !== ((b && b.persona) || "").trim();
}
$("botdlg").addEventListener("mousedown", e => {          // щелчок по фону — закрыть
  if (e.target.id !== "botdlg") return;
  if (bdDirty()) { $("bdNote").textContent = "Не сохранено. Закрыть без сохранения — «Отмена»"; return; }
  $("botdlg").classList.add("hide");
});
$("bdOk").onclick = async () => {
  const name = $("bdName").value.trim();
  if (name.length < 2) { $("bdNote").textContent = "Имя — от 2 до 24 букв"; $("bdName").focus(); return; }
  const args = { name, female: BD.female, persona: $("bdPersona").value.trim(), brain: BD.brain, model: BD.model };
  if (BD.bot == null && BD.roll && BD.roll.traits) {
    args.traits = BD.roll.traits;
    // весь характер — в claudebots/N/traits.json (черты, прошлое, склонности): его читает «Я» души
    const R = BD.roll;
    args.character = { traits: R.traits, age: R.age, female: BD.female, childhood: R.childhood, adulthood: R.adulthood,
                       aptitudes: R.aptitudes };
  }
  if (BD.lookChanged) args.look = BD.look;
  if (BD.color) args.color = BD.color;
  if (BD.bot == null || $("bdPlace").value !== BD.place0) args.place = $("bdPlace").value;
  if ($("bdCalling").value.trim() !== BD.calling0) args.calling = $("bdCalling").value.trim();
  if (BD.bot != null) {
    if (await act("npc", Object.assign({ op: "set", bot: BD.bot }, args))) $("botdlg").classList.add("hide");
    return;
  }
  $("bdOk").disabled = true;
  try {
    const r = await fetch("/api/npc", { method: "POST", headers: { "Content-Type": "application/json", "X-Panel": "1" },
                                        body: JSON.stringify(Object.assign({ op: "create" }, args)) }).then(r => r.json());
    if (r.error) { toast(r.error); return; }
    $("botdlg").classList.add("hide");
    toast(r.info, true);
    await poll();
    M.sel = "npc:" + r.bot;
    PPL.open(r.bot);                // новый бот выбран в «Ботах»: на карте «← Боты» вернёт к его карточке
    $("follow").checked = false; showTab("map"); setPlace(true, r.bot);
  } catch (e) { toast("Панель не отвечает"); }
  finally { $("bdOk").disabled = false; }
};

// Расход бодрости или досуга у жителя (11.11: «чтобы усталость у них копилась в 4 раза медленнее»): mind.py rate.
document.addEventListener("click", async e => {
  const b = e.target.closest("[data-nrate]");
  if (!b) return;
  const what = b.dataset.nrate === "rest" ? "бодрость" : "досуг";
  const s = await askText(`Как быстро убывает ${what} у этого жителя — множитель от 0,05 до 4 (1 — как у всех, 0,25 — вчетверо медленнее):`,
                   String(b.dataset.nval || 1).replace(".", ","));
  if (s !== null && s.trim()) act("need", { bot: +b.dataset.nbot, need: b.dataset.nrate, op: "rate", value: s.trim().replace(",", ".") });
});

// ---------- «Деревня живёт», расход агентов, смотритель (пакет 7: claudebot/life.py, claudebot/overseer.py) ----------
// Желаемое — claudebots/life.json: панель раз в 30 с делает шаг к нему (по одному приказу). Расход — по отчётам агентов
// (log.jsonl), потолок — brains-config.json. Смотритель — отдельный модуль; пока его нет, вкладка так и говорит.
function money(v) {
  v = +v || 0;
  return "$" + v.toLocaleString("en-US", { minimumFractionDigits: v >= 10 ? 0 : 2, maximumFractionDigits: v >= 10 ? 1 : v >= 1 ? 2 : 3 });
}
function pctOf(v) {
  v = +v || 0;
  return "≈" + (v > 0 && v < 0.01 ? "<0,01" : v.toLocaleString("ru-RU", { maximumFractionDigits: v < 1 ? 2 : 1 })) + "%";
}
async function lifeToggle(on, key) {      // выключатель места («НПС → Поселения»): с вопросом, что сейчас произойдёт
  const L = S && S.life;
  if (!L || !L.available) { toast("«Деревня живёт» недоступна" + (L && L.error ? ": " + L.error : "")); return false; }
  if (!L.places) { toast("Панель старее этой страницы — перезапустите панель"); return false; }
  key = String(key || "base");
  const P = L.places[key] || {}, name = P.name || "деревня", all = lifeWho(L).filter(x => x.place === key);
  const who = all.filter(x => x.want && x.want.on).map(x => x.name).join(", ") || "никто";
  const out = all.filter(x => !(x.want && x.want.on)).map(x => x.name).join(", ");
  const where = key === "base" ? "на своих местах" : "у центра деревни";
  if (on && !await ask(`Оживить «${name}»? ${who} появятся ${where}, их агенты (маленькие Claude) и распорядок включатся сразу; выпавших из мира панель будет возвращать.${out ? `\nНе участвуют (их не трогаю): ${out}.` : ""}\n\nАгенты тратят лимиты подписки Claude.`)) return false;
  if (!on && !await ask(`Выключить «${name}»? Агенты и распорядок гаснут, и ${all.map(x => x.name).join(", ") || "никто"} сразу уходят из мира — вещи останутся при них. Включите снова — появятся ${where}.`, { danger: true, yes: "Выключить" })) return false;
  act("life", { on, place: key });
  return true;
}
// Еда деревни в сытости и днях (claudebot/foodbudget.py; хозяйка пишет на доску раз в 10 мин, 19.10 e346).
function foodBudgetLine(f) {
  if (!f || f.sat == null) return `<div class="vpurpose"><span class="muted">🍲 еда: счёта ещё нет (его ведёт хозяйка или первый житель)</span></div>`;
  const days = Number(f.days || 0), alarm = days < 3, low = days < 10;
  const color = alarm ? "#e0605a" : low ? "#d9a441" : "inherit";
  return `<div class="vpurpose" title="Сумки жителей и склады деревни: печёный корень — 100 сытости, мясо — 280; житель тратит около ${f.daily || 1200} в сутки. Сырые корни не портятся.">🍲 <span class="muted">еда:</span>
    <b style="color:${color}">${days < 10 ? days.toFixed(1) : Math.round(days)} дн.</b> на ${f.residents || "?"} жителей
    <span class="muted">· ≈${f.sat} сытости · сырых корней в запасе ${f.rawRoots || 0} · счёт ${hm(f.at)}</span>
    ${alarm ? ` <b style="color:${color}">тревога</b>` : low ? ` <span style="color:${color}">мало</span>` : ""}</div>${winterLine(f.winter, f.residents)}`;
}
// Запас на зиму (claudebot/foodbudget.py winter, 02.11): к 1 ноября — порции на всех до 1 апреля; что испортится до еды.
function winterLine(w, residents) {
  if (!w || !w.need) return "";
  const per = Math.max(1, residents || 1), pct = Math.round(100 * Math.min(1, w.progress || 0));
  const behind = !w.inWinter && (w.progress || 0) < (w.expected || 0) - 0.1;
  const color = w.short <= 0 ? "#6fbf73" : behind || w.inWinter ? "#e0605a" : "#d9a441";
  const when = w.inWinter ? `зима: до весны ${w.days} дн.` : `к зиме (через ${w.toWinter} дн., на ${w.days} дн.)`;
  const tip = `Цель по календарю: с 1 ноября до 1 апреля деревня ест только запас. Порция — ${w.portion || 400} сытости (миска блюда; в крынке 4).`
    + ` «Доживёт» — что из запаса не испортится до того, как его съедят: по свежести еды, погребу (≤5 °C), сосудам и запечатанным крынкам.`
    + (w.lost && w.lost.length ? ` Портится больше всего: ${w.lost.join(", ")}.` : "");
  return `<div class="vpurpose" title="${esc(tip)}">❄ <span class="muted">${when}:</span>
    <b style="color:${color}">${w.usable} из ${w.need}</b> порций (${pct}%) <span class="muted">· ≈${Math.round(w.need / per)} на жителя
    · в запасе ${w.have}${w.spoiled ? `, испортится ${w.spoiled}` : ""}${w.short > 0 ? ` · не хватает ${w.short}` : " · хватит"}</span>
    ${behind ? ` <span style="color:${color}">отстаём от календаря</span>` : ""}</div>`;
}
// Выключатель места в «НПС → Поселения» (claudebot/life.py): все жители этой деревни (или базы) разом.
function placeLife(cur) {
  const L = S.life;
  if (!L || !L.available || !L.places) return "";
  const key = cur.id == null ? "base" : String(cur.id), P = L.places[key] || { on: null };
  const all = lifeWho(L).filter(x => x.place === key), part = all.filter(x => x.want && x.want.on);
  if (!all.length && P.on == null) return "";
  const on = P.on === true, word = on ? "Живёт" : P.on === false ? "Выключена" : "Вручную";
  const where = key === "base" ? "на своих местах" : "у центра деревни";
  const tip = on ? "Выключить: агенты и распорядок гаснут, жители сразу уходят из мира (вещи при них)"
    : `Включить: жители появятся ${where}, агенты и распорядок включатся сразу`;
  const sub = P.rush ? (on ? "включаю: жители выходят в мир…" : "выключаю: жители уходят из мира…")
    : on ? "выключить — жители сразу уходят из мира, агенты и распорядок гаснут (вещи при них)"
    : P.on === false ? (all.some(x => x.inWorld) ? "жители уходят из мира…" : `жители вне мира, агенты выключены · включить — появятся ${where}`)
    : `панель жителей не трогает · включить — появятся ${where}, агенты и распорядок включатся`;
  let h = `<div class="lifehead placelife"><label class="switch big" title="${esc(tip)}"><input type="checkbox" data-lifeon="${esc(key)}" ${on ? "checked" : ""}><i></i><b>${word}</b></label>`
    + `<span class="meta">${esc(sub)}</span></div>`;
  const names = all.map(x => `<span class="nm ${x.inWorld ? "" : "away"}" style="color:${esc(botColor(x.id))}" title="${esc(x.name)}: ${x.inWorld ? "в мире" : "не в мире"}${x.want && !x.want.on ? " · не участвует" : x.hand ? " · оставлен вручную: " + x.hand : ""}">${esc(x.name)}${x.want && !x.want.on ? "⁻" : x.hand ? "✋" : ""}</span>`).join(", ");
  h += `<div class="lifewho"><span class="muted">в мире ${all.filter(x => x.inWorld).length} из ${all.length} ·</span> ${names}</div>`;
  const act1 = part.find(x => x.next), wait1 = part.find(x => x.wait && !x.next && x.want.state === "live"), bad = part.find(x => x.fail && x.want.state === "live");
  const now = act1 && on ? `Дальше: <b>${esc(act1.next)}</b>` : on && wait1 ? `Ждёт: ${esc(wait1.name)} — ${esc(wait1.wait)}` : on && !P.rush ? "Всё как велено" : "";
  const last = L.last && all.some(x => x.id === L.last.bot) ? `${hm(L.last.t)} — <span class="${L.last.ok === false ? "bad" : ""}">${esc(L.last.text)}</span>` : "";
  if (now || last) h += `<div class="lifenow">${[now, last].filter(Boolean).join(" · ")}</div>`;
  if (bad && on) h += `<div class="lifenote">⚠ ${esc(bad.name)}: не вышло — ${esc(bad.fail)}</div>`;
  if (on && L.flags && !L.flags.brains) h += `<div class="lifenote">агенты выключены — жители живут только распорядком ${brainsSwitch("Включить агентов")}</div>`;
  return `<div class="placelifebox">${h}</div>`;
}
function weekShare(usd) {            // доллары по ценам API → доля недельного лимита подписки («≈0,4%»)
  const w = (S && S.costs && S.costs.weekUsd) || 1300;
  return pctOf(100 * (+usd || 0) / w);
}
function costLine(c) {              // строка «Расход агентов» на «Обзоре»: доли лимита подписки, подробности — «Жители → Расход»
  if (!c || c.error || !c.hour) return "";
  const b = c.budget || {}, cap = [b.hourUsd != null ? "в час " + money(b.hourUsd) : "", b.dayUsd != null ? "в сутки " + money(b.dayUsd) : ""].filter(Boolean).join(", ");
  const tip = `Расход агентов жителей — оценка по ценам API из отчётов Claude CLI, не списание денег.\nЗа 5 часов: ${pctOf(c.windowPct)} окна лимита подписки (≈ ${money(c.five.usd)} из ≈ $${c.windowUsd || 200}).\n`
    + `За сутки: ${pctOf(c.dayWeekPct)} недели (≈ ${money(c.day.usd)} из ≈ $${c.weekUsd || 1300}), ${c.day.turns} ${ovPlural(c.day.turns, "ход", "хода", "ходов")}.` + (cap ? `\nПотолок: ${cap}.` : "");
  return `<div class="costline" title="${esc(tip)}"><span>💰 Агенты жителей: <b>${pctOf(c.windowPct)}</b> окна за 5 ч · <b>${pctOf(c.dayWeekPct)}</b> недели за сутки</span>`
    + (b.over ? `<span class="over">⚠ потолок</span>` : cap ? `<span>с потолком</span>` : "")
    + `<button class="small plain" data-gotab="spend" title="Жители → Расход: все агенты вместе, доли лимита подписки">Расход →</button></div>`;
}
function renderLife() {             // «Жизнь неписей» на «Обзоре»: какие места живут (выключатель — в «НПС → Поселения»), расход, смотритель
  const L = S.life;
  if (!L || !L.available || !L.places) {
    setHtml("ovLife", `<div class="empty">«Деревня живёт» недоступна${L && L.error ? ": " + esc(L.error) : " — панель старее этой страницы"}</div>` + costLine(S.costs) + overseerLine() + engineerLine());
    return;
  }
  const rows = lifePlaces(L).filter(p => (p.bots || []).length || p.on != null).map(p => {
    const word = p.on === true ? "живёт" : p.on === false ? "выключена" : "вручную";
    const who = lifeWho(L).filter(x => x.place === p.key).map(x => `<span class="nm ${x.inWorld ? "" : "away"}" style="color:${esc(botColor(x.id))}">${esc(x.name)}</span>`).join(", ");
    return `<div class="lifeplace"><button class="small plain" data-lifego="${esc(p.key)}" title="Открыть «Жители → Поселения»: выключатель и жители">${p.kind === "base" ? "🏠" : "🏘"} ${esc(p.name)}</button>`
      + `<span class="lptag ${p.on === true ? "on" : ""}">${word}${p.rush ? "…" : ""}</span><span class="lifewho muted">в мире ${p.inWorld} из ${(p.bots || []).length}${who ? " · " : ""}${who}</span></div>`;
  }).join("");
  setHtml("ovLife", (rows || `<div class="empty">Ни в деревнях, ни на базе пока никто не живёт</div>`) + costLine(S.costs) + overseerLine() + engineerLine());
}

// Окно с полями (общее #modal): «＋ деревня» — название и цель, «изменить» цель в карточке «Место». У поля цели — пример.
const PURPOSE_HINT = "например: проверка всех механик и рост эффективности жителей";
function vilDialog(title, fields, okText, onOk) {
  $("mTitle").textContent = title;
  $("mBody").innerHTML = fields.map(f => `<div class="mfield"><div class="lbl">${esc(f.label)}</div>`
    + `<input type="text" id="${f.id}" maxlength="${f.max || 200}" value="${esc(f.value || "")}" placeholder="${esc(f.ph || "")}" autocomplete="off"></div>`).join("");
  $("mOk").textContent = okText;
  $("modal").classList.remove("hide");
  const first = $(fields[0].id);
  first.focus(); first.select();
  const go = async () => {
    const vals = {};
    for (const f of fields) vals[f.id] = $(f.id).value.trim().replace(/\s+/g, " ");
    if (await onOk(vals) !== false) $("modal").classList.add("hide");
  };
  $("mOk").onclick = go;
  for (const f of fields) $(f.id).onkeydown = e => { if (e.key === "Enter") go(); if (e.key === "Escape") $("modal").classList.add("hide"); };
}

// Занятость жителей (НПС → Боты → Занятость, claudebot/busyness.py): /api/busy раз в минуту, пока вид открыт, и по «Обновить»
const BUSY = { data: null, at: 0, busy: false };
async function busyLoad(force) {
  if (BUSY.busy || (!force && Date.now() - BUSY.at < 60000)) return;
  BUSY.busy = true;
  try { BUSY.data = await fetch("/api/busy?days=4").then(r => r.json()); BUSY.at = Date.now(); } catch (e) { }
  BUSY.busy = false;
  if (tab === "people" || tab === "summary") PPL.render();
}
const BUSY_PARTS = [["work", "работа", "Все приказы, кроме сна и отдыха: дело, ходьба к нему, ожидание передачи"],
  ["rest", "отдых", "Сон и отдых у костра — по расписанию характера (сон, досуг)"],
  ["empty", "нечего делать", "Распорядок не нашёл дела: всё сделано или отложено"],
  ["agent", "ИИ думает", "Тело стояло, пока агент жителя делал ход"],
  ["short", "мелкие паузы", "Паузы короче 15 с между приказами"],
  ["other", "прочее", "Прочий простой: застрял, ждёт передачи, держит смотритель, распорядок молчал"]];
function busyBar(d) {
  const t = Math.max(d.there || 0, 0.1);
  return `<div class="busybar">` + BUSY_PARTS.map(([k, name]) => d[k] > 0
    ? `<span class="b-${k}" style="width:${(100 * d[k] / t).toFixed(1)}%" title="${esc(name)}: ${Math.round(d[k])} мин (${Math.round(100 * d[k] / t)}%)"></span>` : "").join("") + `</div>`;
}
function busyCell(d) {
  if (!d) return `<td></td>`;
  if (d.error) return `<td class="busycell"><span class="bad">${esc(d.error)}</span></td>`;
  if (!d.there) return `<td class="busycell muted">не было в мире</td>`;
  const t = d.there, p = v => Math.round(100 * v / t) + "%";
  const why = `простой: нечего делать ${Math.round(d.empty)} мин, ИИ думает ${Math.round(d.agent)}, мелкие паузы ${Math.round(d.short)}, прочее ${Math.round(d.other)}; в мире ${Math.round(t)} мин`;
  return `<td class="busycell" title="${esc(why)}">${busyBar(d)}<div class="busynums"><b class="g">${p(d.work)}</b> · <span class="u">${p(d.rest)}</span> · <b class="r">${p(d.idle)}</b></div></td>`;
}
function busySum(rows, i) {
  const s = { there: 0, work: 0, rest: 0, idle: 0, short: 0, agent: 0, empty: 0, other: 0 };
  for (const r of rows) { const d = r.days[i]; if (d && !d.error) for (const k in s) s[k] += d[k] || 0; }
  return s;
}
// Четыре числа живости (НПС → Боты → Занятость, claudebot/liveliness.py, пункт К разбора 17.11): /api/liveliness по окну
const LIVE = { data: null, at: 0, busy: false, win: "day", anchor: "now" };
try { LIVE.win = localStorage.getItem("liveWin") || "day"; LIVE.anchor = localStorage.getItem("liveAnchor") || "now"; } catch (e) { }
async function liveLoad(force) {
  const key = LIVE.win + "|" + LIVE.anchor;
  if (LIVE.busy) { if (force || LIVE.key !== key) LIVE.again = true; return; }
  if (!force && LIVE.data && LIVE.dkey === key && Date.now() - LIVE.at < 60000) return;
  LIVE.busy = true; LIVE.key = key;
  let got = null;
  try { got = await fetch(`/api/liveliness?window=${encodeURIComponent(LIVE.win)}&anchor=${LIVE.anchor}`).then(r => r.json()); } catch (e) { }
  LIVE.busy = false;
  if (got && LIVE.win + "|" + LIVE.anchor === key) { LIVE.data = got; LIVE.dkey = key; LIVE.at = Date.now(); }     // ответ на уже сменённое окно не берём
  const again = LIVE.again;
  LIVE.again = false;
  if (again || (got && LIVE.dkey !== LIVE.win + "|" + LIVE.anchor)) { liveLoad(true); return; }
  if (tab === "people" || tab === "summary") PPL.render();
}
// Числа аудита (liveliness.audit_numbers) за последние 3 суток: итого по жителям, раз в минуту
const AUD = { data: null, at: 0, busy: false };
async function audLoad() {
  if (AUD.busy || (AUD.data && Date.now() - AUD.at < 60000)) return;
  AUD.busy = true;
  let got = null;
  try { got = await fetch("/api/audit-numbers").then(r => r.json()); } catch (e) { }
  AUD.busy = false;
  if (got) { AUD.data = got; AUD.at = Date.now(); if (tab === "people" || tab === "summary") PPL.render(); }
}
function audSection() {
  audLoad();
  const A = AUD.data;
  if (!A || A.error || !A.total) return `<div class="pplhint">Числа аудита: ${A && A.error ? esc(A.error) : "считаю…"}</div>`;
  const t = A.total, o = t.occupations || {};
  const c = (v, name, tip) => `<span title="${esc(tip)}">${esc(name)}: <b>${liveNum(v, 1)}</b></span>`;
  return `<div class="pplhint" style="white-space:normal;overflow:visible;height:auto;display:block">Числа аудита, последние ${A.days} суток (${t.turns} ходов агентов, ${o.count || 0} занятий): `
    + [c(o.done_pct, "занятий доведено, %", "Доля законченных занятий со статусом «готово»"),
       c(t.no_command_pct, "ходов без команды, %", "Ходы агента, где он не выдал ни одной команды"),
       c(t.waiting_pct, "итогов «стою/жду», %", "Ходы, чей итог говорит «стою», «жду», «до утра»…"),
       c(t.turns_per_hour, "ходов в час", "Ходов агента на жителя в час, где был хотя бы один ход"),
       c(t.trivial_wake_pct, "пробуждений по пустякам, %", "Ходы, разбуженные только своей речью, концом ожидания или мелким замечанием")].join(" · ") + `</div>`;
}
const liveNum = (v, d = 0) => v == null ? "—" : (+v).toLocaleString("ru-RU", { maximumFractionDigits: d, minimumFractionDigits: d });
function liveCells(d) {
  if (d.error) return `<td colspan="4"><span class="bad">${esc(d.error)}</span></td>`;
  if (d.busy_pct == null) return `<td colspan="4" class="muted">в мире меньше 5 минут: ${liveNum(d.hours * 60)} мин</td>`;
  const bar = `<div class="busybar"><span class="b-work" style="width:${d.busy_pct}%" title="осмысленное дело ${liveNum(d.busy_pct, 1)}%"></span><span class="b-rest" style="width:${d.rest_pct || 0}%" title="сон и отдых ${liveNum(d.rest_pct, 1)}%"></span></div>`;
  const c1 = `<td class="busycell" title="Доля времени «в мире» с занятием (кроме пустых итогов) или приказом телу из дела: ходьба, работа. Не считается речь, вопросы, ожидание, сон. Занятия отдельно (любые, как в разборе): ${liveNum(d.occ_any_pct, 1)}%. Простой: ${liveNum(d.idle_pct, 1)}%.">${bar}<div class="busynums"><b class="g">${liveNum(d.busy_pct)}%</b> <span class="muted">занятие ${liveNum(d.occ_pct)} · приказы ${liveNum(d.deed_pct)}</span></div></td>`;
  const c2 = d.idle_turns
    ? `<td title="Ходы агента с побудкой «[без дела]», после которых телу не ушло ни одного приказа (речь, вопросы, память и отклонённые команды приказом не считаются).">${liveNum(d.idle_no_order)} из ${liveNum(d.idle_turns)} <b class="r">${liveNum(d.idle_no_order_pct)}%</b></td>`
    : `<td class="muted" title="В окне агента не будили побудкой «[без дела]»">нет ходов «без дела»</td>`;
  const plan = d.plan_set || d.plan_done ? ` · план дня: записано ${d.plan_set}, готово ${d.plan_done}` : "";
  const c3 = d.goals_finished
    ? `<td title="Свои цели и занятия жителя (кроме порученных старостой), законченные в окне. «Пустых» готово — где делать было нечего («уже есть», «уже пробовал и не вышло»): ${d.goals_done_empty}. Отложено у печи: ${d.goals_parked}, отказов: ${d.goals_refused}, от старосты: ${d.goals_elder}.">готово <b class="g">${liveNum(d.goals_done_pct)}%</b> <span class="muted">(${d.goals_done} из ${d.goals_finished})</span><div class="busynums muted">оборвано ${d.goals_cut} · не вышло ${d.goals_failed} · пустых ${d.goals_done_empty}${plan}</div></td>`
    : `<td class="muted">целей не кончалось${plan}</td>`;
  const c4 = `<td title="Ходы агента (log.jsonl) и их цена по счёту Claude CLI на житель-час «в мире». За окно: ${d.turns} ходов, ${money(d.cost)}.">${d.turns_h == null ? "—" : `<b>${liveNum(d.turns_h, 1)}</b> ходов/ч · <b>${money(d.cost_h)}</b>/ч`}<div class="busynums muted">за окно ${d.turns} · ${money(d.cost)} · в мире ${liveNum(d.hours, 1)} ч</div></td>`;
  return c1 + c2 + c3 + c4;
}
function liveSection() {
  liveLoad();
  const L = LIVE.data;
  const hm = t => new Date(t * 1000).toLocaleString("ru-RU", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
  const wins = [["hour", "Час"], ["day", "Сутки"], ["test", "Весь тест"]];
  const marks = (L && L.marks || []).slice(0, 3);
  const segs = wins.map(([k, name]) => `<button data-livewin="${k}" class="${LIVE.win === k ? "on" : ""}">${name}</button>`).join("")
    + marks.map((m, i) => `<button data-livewin="mark${i + 1}" class="${LIVE.win === "mark" + (i + 1) ? "on" : ""}" title="С ${hm(m.t)}">С «${esc(String(m.label).slice(0, 22))}»</button>`).join("");
  const ctl = `<div class="busyhead livehead"><span class="segs">${segs}</span>`
    + `<label class="muted">считать от <select data-liveanchor><option value="now"${LIVE.anchor === "now" ? " selected" : ""}>сейчас</option><option value="last"${LIVE.anchor === "last" ? " selected" : ""}>последней записи</option></select></label>`
    + `<button class="small" data-livemark title="Запомнить этот момент: после правки жителей окно «С …» покажет только то, что было после неё">＋ Отметка</button></div>`;
  let h = `<h4>Живость: четыре числа <span class="muted" style="text-transform:none">· ${L && L.window ? esc(L.window.label) + ", " + hm(L.window.from) + " — " + hm(L.window.to) : "считаю…"}</span></h4>` + audSection() + ctl;
  if (!L) return h + `<div class="empty">Считаю…</div>`;
  if (L.error) return h + `<div class="empty">Не посчитать: ${esc(L.error)}</div>`;
  if (!L.villages.length) {
    const last = L.window && L.window.latest ? ` Последняя запись жителей — ${hm(L.window.latest)}: выберите «считать от последней записи».` : "";
    return h + `<div class="empty">В этом окне данных нет (сервер не работал или жителей не было в мире).${last}</div>`;
  }
  h += `<table class="mx busytab livetab"><thead><tr><th class="nm">Житель</th>`
    + `<th title="Доля времени «в мире» с осмысленным занятием или делом">1 · осмысленное дело</th>`
    + `<th title="Ходы «без дела», что кончились без приказа телу">2 · «без дела» без приказа</th>`
    + `<th title="Свои цели и занятия: готово против оборванных и не вышедших">3 · свои цели</th>`
    + `<th title="Ходов агента и расход на жителя в час">4 · ходов и расход в час</th></tr></thead><tbody>`;
  const all = L.villages.length > 1 ? `<tr class="busyplace"><td class="nm">Все жители</td>${liveCells(L.total)}</tr>` : "";
  h += all + L.villages.map(v => `<tr class="busyplace"><td class="nm">🏘 ${esc(v.name || "без места")} <span class="muted">— все вместе</span></td>${liveCells(v.total)}</tr>`
    + v.bots.map(b => `<tr><td class="nm"><b style="color:${esc(botColor(b.bot))}">${esc(b.name)}</b></td>${liveCells(b)}</tr>`).join("")).join("");
  h += `</tbody></table><div class="pplhint">Время — «в мире» (когда сервер стоял, не считается). <b class="g">Дело</b> — занятие или приказ телу из дела (не речь, не ожидание, не сон); «занятие» — только занятия, «приказы» — только приказы.
    «Без дела» — побудки агента при простое. Цели — свои занятия и цели жителя (не поручения старосты) по времени конца; «пустых» — готово, где делать было нечего.
    Расход — оценка по счёту Claude CLI. Чтобы судить о правке — «＋ Отметка» в момент выката, потом окно «С …». Пересчёт — «⟳ Обновить» выше.</div>`;
  return h;
}

function busyView() {
  busyLoad();
  const B = BUSY.data;
  const live = liveSection();
  const head = `<div class="busyhead"><button class="small" data-busyload>⟳ Обновить</button><span class="muted">${BUSY.at ? "посчитано " + new Date(BUSY.at).toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" }) : ""}</span></div>`;
  if (!B) return `<div class="insp"><div class="ibody">${head}${live}<div class="empty">Считаю занятость…</div></div></div>`;
  if (B.error) return `<div class="insp"><div class="ibody">${head}${live}<div class="empty">Не посчитать: ${esc(B.error)}</div></div></div>`;
  const hm = t => new Date(t * 1000).toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" });
  const days = B.days || [];
  const title = (d, i) => i === 0 ? (d.whole ? "Последние сутки" : "Сегодня (с полуночи игры)") : i === 1 ? "Сутки назад" : `${i} суток назад`;
  let h = head + live + `<h4>Занятость по игровым суткам</h4><div class="busylegend">` + BUSY_PARTS.map(([k, name, tip]) => `<span title="${esc(tip)}"><i class="b-${k}"></i>${esc(name)}</span>`).join("") + `</div>`;
  h += `<table class="mx busytab"><thead><tr><th class="nm">Житель</th>` + days.map((d, i) => `<th title="по часам компьютера ${hm(d.from)}–${hm(d.to)}">${title(d, i)}<div class="muted">${hm(d.from)}–${hm(d.to)}</div></th>`).join("") + `</tr></thead><tbody>`;
  const places = [...new Set((B.bots || []).map(r => r.place || ""))];      // где жители в мире — выше
  const inWorld = pl => busySum(B.bots.filter(r => (r.place || "") === pl), 0).there;
  places.sort((p, q) => inWorld(q) - inWorld(p));
  for (const pl of places) {
    const rows = B.bots.filter(r => (r.place || "") === pl);
    h += `<tr class="busyplace"><td class="nm">🏘 ${esc(pl || "без места")} <span class="muted">— все вместе</span></td>` + days.map((_, i) => busyCell(busySum(rows, i))).join("") + `</tr>`;
    h += rows.map(r => `<tr><td class="nm"><b style="color:${esc(botColor(r.bot))}">${esc(r.name)}</b></td>` + days.map((_, i) => busyCell(r.days[i])).join("") + `</tr>`).join("");
  }
  h += `</tbody></table>`;
  h += `<div class="pplhint">В клетке — <b class="g">работа</b> · <span class="u">отдых</span> · <b class="r">простой</b> от времени, когда житель был в мире (сервер лежал или жителя убрали — не считается). Наведите на клетку — причины простоя в минутах.
    Сутки — от полуночи до полуночи игры${B.known ? "" : " (полночи ещё не замечены — пока сутки считаются по 45 минут)"}. Сон и досуг — по расписанию характера, это не простой.</div>`;
  return `<div class="insp"><div class="ibody">${h}</div></div>`;
}

// ---------- «Жители → Расход» (28.11): все агенты в одном месте — жители, смотритель, архитектор, староста, инженер ----------
// /api/spend раз в 10 с, пока вкладка видна. Главное — доля лимита подписки (5-часовое окно, неделя); доллары по ценам API — мелко:
// это оценка по отчётам Claude CLI, а не списание денег. Потолок расхода жителей правится здесь; потолки смотрителя и старосты — у них самих.
const COST = { draft: {} };        // вписанный потолок не пропадает при перерисовке
const SPEND = {
  data: null, at: 0, busy: false, opened: new Set(),
  COLORS: { residents: "#6fa8dc", overseer: "#c9a24b", architect: "#8fbf7a", elder: "#b58bd6", engineer: "#d98a6a" },
  onTab() { this.load(true); this.render(); },
  async load(force) {
    if (this.busy || (!force && Date.now() - this.at < 10000)) return;
    this.busy = true;
    try { this.data = await fetch("/api/spend").then(r => r.json()); this.at = Date.now(); } catch (e) { }
    this.busy = false;
    this.render();
  },
  pct(usd, base) { return pctOf(100 * (+usd || 0) / (base || 1)); },
  cell(m, d, kind) {                // доля — крупно, доллары по ценам API — мелко
    if (!m) return "<td>—</td>";
    const base = kind === "day" ? d.weekUsd : d.windowUsd;
    return `<td><b>${this.pct(m.usd, base)}</b> <span class="muted usd" title="Оценка по ценам API, не списание">${esc(money(m.usd))}</span></td>`;
  },
  big(name, usdTotal, pct, sub, tip) {
    return `<div class="spendbig" title="${esc(tip)}"><span class="muted">${esc(name)}</span><b>${pctOf(pct)}</b><span class="meta">${esc(sub)}</span>`
      + `<span class="usd muted">≈ ${esc(money(usdTotal))} по ценам API</span></div>`;
  },
  render() {
    if (tab !== "spend") return;
    if (!S) { setTimeout(() => this.render(), 500); return; }      // цвета жителей берутся из первого опроса
    const ae = document.activeElement;        // пока вписывают потолок — не перерисовывать
    if (ae && ae.closest && ae.closest("#tab-spend") && /^(INPUT|SELECT|TEXTAREA)$/.test(ae.tagName)) return;
    const d = this.data;
    if (!d) { setHtml("spendBody", `<div class="empty">Считаю расход…</div>`); return; }
    if (d.error) { setHtml("spendBody", `<div class="empty">Расход не посчитать: ${esc(d.error)}</div>`); return; }
    const turns = n => `${n} ${ovPlural(n, "ход", "хода", "ходов")}`;
    const T = d.total, G = d.groups || [];
    let h = `<div class="spendnote">Это <b>оценка</b> по ценам API из отчётов Claude CLI, а не списанные деньги: подписка стоит одинаково, сколько ни потрать. `
      + `Доля — от лимита подписки: окно за 5 часов ≈ $${d.windowUsd}, неделя ≈ $${d.weekUsd} по ценам API (замер 11.10).</div>`;
    h += `<div class="spendbigs">`
      + this.big("За последний час", T.hour.usd, d.hourWindowPct, "от 5-часового окна лимита", `${turns(T.hour.turns)} всех агентов`)
      + this.big("За 5 часов", T.five.usd, d.windowPct, "от окна лимита подписки", `${turns(T.five.turns)} всех агентов; лимит подписки считается окнами по 5 часов`)
      + this.big("За сутки", T.day.usd, d.dayWeekPct, "от недельного лимита", `${turns(T.day.turns)} всех агентов; лимит подписки считается и неделями`)
      + `</div>`;
    const five = G.filter(g => g.five && g.five.usd > 0);
    if (five.length && T.five.usd > 0) {
      h += `<div class="spendbar" title="Из чего сложилось окно за 5 часов">` + five.map(g => `<i style="flex:${g.five.usd};background:${this.COLORS[g.key] || "#888"}" title="${esc(g.title)}: ${this.pct(g.five.usd, d.windowUsd)} окна"></i>`).join("") + `</div>`
        + `<div class="spendlegend">` + five.map(g => `<span><i style="background:${this.COLORS[g.key] || "#888"}"></i>${esc(g.title)} ${this.pct(g.five.usd, d.windowUsd)}</span>`).join("") + `</div>`;
    }
    h += `<table class="mx costtab spendtab"><thead><tr><th class="nm">Кто</th><th title="От 5-часового окна лимита подписки">за час</th><th title="От 5-часового окна лимита подписки">за 5 часов</th><th title="От недельного лимита подписки">за сутки</th><th>ходов за сутки</th></tr></thead><tbody>`;
    for (const g of G) {
      const sub = g.rows || [], open = this.opened.has(g.key);
      const who = `<b style="color:${this.COLORS[g.key] || "inherit"}">${esc(g.title)}</b>` + (g.on === false ? ` <span class="muted">· выключен</span>` : "")
        + (sub.length ? ` <button class="small plain" data-spendopen="${esc(g.key)}">${open ? "▾" : "▸"} ${sub.length} ${g.key === "residents" ? ovPlural(sub.length, "житель", "жителя", "жителей") : ovPlural(sub.length, "деревня", "деревни", "деревень")}</button>` : "")
        + `<div class="meta">${esc(g.note || g.what || "")}</div>`;
      h += `<tr class="spendgrp"><td class="nm">${who}</td>` + (g.hour ? this.cell(g.hour, d, "hour") + this.cell(g.five, d, "five") + this.cell(g.day, d, "day") + `<td>${g.day.turns}</td>` : `<td colspan="4" class="muted">нет данных</td>`) + `</tr>`;
      if (open) for (const r of sub) {
        const nm = g.key === "residents" ? `<b style="color:${esc(botColor(r.id))}">${esc(r.name)}</b> <span class="muted">${r.brain === "agent" ? esc(brainModelLabel(r.model)) : r.brain === "session" ? "оператор" : "без мозга"}</span>` : `🏘 ${esc(r.name)}`;
        const more = g.key === "residents" ? `<div class="meta">${esc((r.kinds || []).map(k => k[0] + " " + k[1]).join(", "))}${r.limited ? ` <span class="bad">· упирался в лимит ${r.limited}</span>` : ""}${r.last ? " · последний ход " + when(r.last) : ""}</div>` : "";
        h += `<tr class="spendsub"><td class="nm">${nm}${more}</td>` + this.cell(r.hour, d, "hour") + this.cell(r.five, d, "five") + this.cell(r.day, d, "day") + `<td>${r.day.turns}</td></tr>`;
      }
    }
    h += `</tbody></table>`;
    // потолки: жителей — здесь, смотрителя и старосты — у них самих (там же их выключатели и модель)
    const R = G.find(g => g.key === "residents") || {}, B = R.cap || d.budget || {}, val = (k, v) => COST.draft[k] != null ? COST.draft[k] : v == null ? "" : String(v);
    h += `<h4>Потолок расхода</h4>`
      + `<div class="pplhint">Потолок задаётся в долларах по ценам API (так их считает Claude CLI). Когда он достигнут, будить агентов может только слово игрока; остальные ждут, пока окно пройдёт.</div>`
      + `<div class="lbl">Агенты жителей — все вместе</div>`
      + `<div class="budgetrow"><label>в час $ <input type="text" inputmode="decimal" id="budHour" data-costdraft="hour" value="${esc(val("hour", B.hourUsd))}" placeholder="нет"></label>`
      + `<label>в сутки $ <input type="text" inputmode="decimal" id="budDay" data-costdraft="day" value="${esc(val("day", B.dayUsd))}" placeholder="нет"></label>`
      + `<button class="go small" data-budgetsave>Сохранить</button></div>`
      + `<div class="budgetstate ${B.over ? "over" : ""}">${B.over ? `Потолок достигнут (${B.over === "hour" ? "за последний час" : "за последние сутки"}): агентов будит только слово игрока, остальное подождёт, пока окно не пройдёт.`
        : B.hourUsd != null || B.dayUsd != null ? "Потолок не достигнут." : "Потолка нет: агенты думают, когда их будят."} Пустое поле — без потолка. Работа без нейросети (распорядок, характер) от него не зависит.</div>`;
    const O = G.find(g => g.key === "overseer") || {}, E = G.find(g => g.key === "elder") || {};
    h += `<div class="lbl">Смотритель</div><div class="meta">${O.capDay != null ? `не больше ${esc(money(O.capDay))} в сутки · ` : "потолка нет · "}меняется в <button class="small plain" data-gotab="overseer">Жители → Смотритель</button></div>`;
    const capped = (E.rows || []).filter(r => r.capDay != null);
    h += `<div class="lbl">Староста</div><div class="meta">${capped.length ? capped.map(r => `${esc(r.name)}: не больше ${esc(money(r.capDay))} в сутки`).join(" · ") + " · " : "потолок — у каждой деревни свой · "}меняется в <button class="small plain" data-gotab="village">Поселения → Община</button> («Системные агенты деревни»)</div>`;
    // на что ушло время жителей (efficiency.py; прежде стояло здесь же, в «Расходе» карточки)
    const F = R.efficiency;
    if (F && (F.rows || F.error)) {
      h += `<h4>Эффективность жителей <span class="muted" style="text-transform:none">· за ${String(F.windowH || 2).replace(".", ",")} ч</span></h4>`;
      h += F.error ? `<div class="meta err">${esc(F.error)}</div>` : `<table class="mx costtab efftab"><tbody>` + F.rows.map(r => `<tr title="${esc(r.line || r.error || "")}">`
        + `<td class="nm"><b style="color:${esc(botColor(r.bot))}">${esc(r.name || "?")}</b></td>`
        + `<td class="kinds">${esc(r.error || r.compact || "")}${(r.flags || []).length ? ` <span class="bad">‼ ${esc(r.flags.join(", "))}</span>` : ""}</td></tr>`).join("")
        + `</tbody></table><div class="pplhint">«На ходу» — доля времени, когда житель шёл (по следу смотрителя, любой ходьбой, и прогулками); «ходьба» — доля приказов ходьбы во времени дела; «без приказа» — время без дела, прогулки тоже, поэтому вместе с «на ходу» бывает больше 100 %; склад — ходки в час и вещей за ходку, сумка — места (16 своих + сумки) и занятость. Наведите на строку — подробно.</div>`;
    }
    h += `<p class="muted">Ход агента Haiku ≈ $0,0015 по ценам API. Строки «деревня» у архитектора и старосты — по журналам их вызовов (последние сутки).</p>`;
    setHtml("spendBody", h);
  },
};
setInterval(() => { if (tab === "spend") SPEND.load(); }, 3000);
function costView() {               // карточка жителя → «Расход»: страница переехала, здесь только ссылка на неё
  return `<div class="insp"><div class="ibody"><div class="empty">Расход агентов теперь на отдельной странице: там жители, смотритель, архитектор, староста и инженер вместе, доли лимита подписки и потолок.</div>`
    + `<div class="vbtns"><button class="go" data-gotab="spend">Открыть «Расход» →</button></div></div></div>`;
}

// НПС → Смотритель: один на сервер (claudebot/overseer.py, claudebots/overseer.json). /api/overseer — раз в 20 с, пока
// вкладка видна (в нём сводка «что смотритель видит сейчас»); коротко (вкл, последний осмотр, очередь) — в /api/state.
const WATCH = { data: null, at: 0, busy: false, draft: {} };
async function watchLoad(force) {
  if (WATCH.busy || (!force && Date.now() - WATCH.at < 20000)) return;
  WATCH.busy = true;
  try { WATCH.data = await fetch("/api/overseer").then(r => r.json()); WATCH.at = Date.now(); } catch (e) { }
  WATCH.busy = false;
  if (tab === "overseer") renderOverseer();
}
function sugHtml(x) {               // совет смотрителя: кому, что сделать (команда), почему
  if (!x || typeof x !== "object") return esc(textOf(x));
  return (x.bot ? `<b style="color:${esc(botColor(((S.bots || []).find(b => b.name === x.bot) || {}).id))}">${esc(x.bot)}</b>: ` : "")
    + (x.action ? `<b title="${esc("команда: " + x.action)}">${esc(ruAction(x.action))}</b>` : "") + (x.why ? ` <span class="muted">— ${esc(ruCmd(ruText(ruCoords(x.why))))}</span>` : "");
}
function renderOverseer() {         // вкладка «НПС → Смотритель»: слева он сам (настройки, сводка, что видит), справа — инженеру
  if (tab !== "overseer") return;
  const ae = document.activeElement;        // пока вписывают интервал или потолок — не перерисовывать
  if (ae && ae.closest && ae.closest("#tab-overseer") && /^(INPUT|SELECT|TEXTAREA)$/.test(ae.tagName)) return;
  watchLoad();
  const w = WATCH.data;
  if (!w || !w.available) {
    const why = !w ? "Загрузка…" : `Смотрителя пока нет (claudebot/overseer.py)${w.error && !/No module named/.test(w.error) ? ": " + esc(w.error) : ""}. Когда он появится, панель подхватит его сама в течение 5 минут.`;
    setHtml("ovsMain", `<div class="empty">${why}</div>`);
    setHtml("engList", "");
    $("engCount").textContent = "0";
    return;
  }
  const cfg = w.config || {}, s = Object.assign({}, cfg, w.status || {}), last = s.last || null, q = Array.isArray(w.queue) ? w.queue : [];
  const val = (k, v) => WATCH.draft[k] != null ? WATCH.draft[k] : v == null ? "" : String(v);
  const nextT = tsOf(s.next), open = q.filter(qOpen), done = q.filter(x => !qOpen(x));
  let h = `<div class="pplhint" style="-webkit-line-clamp:unset">Один на весь сервер: раз в ${esc(String(s.intervalMin || 45))} мин читает, что творится со всеми жителями
    (петли, застревания, ошибки кода, расход впустую), пишет одну сводку на деревню и советы, а настоящие ошибки кода ставит в очередь инженеру. Сам в игре ничего не делает.</div>`;
  h += `<div class="watchbar"><label class="switch big" title="Включить или выключить смотрителя (один на сервер). Модель зовётся, только когда есть что рассудить; тратит лимиты подписки, не больше дневного потолка"><input type="checkbox" data-ovon ${s.on ? "checked" : ""}><i></i><b>${s.on ? "Смотрит" : "Выключен"}</b></label>`
    + `<span class="meta">${s.running ? "осматривает прямо сейчас · " : s.on && nextT ? "следующий осмотр " + when(nextT) + " · " : ""}${last && tsOf(last.t) ? "последний " + when(tsOf(last.t)) + " · " : ""}${s.spentDay != null ? `потрачено сегодня <span title="Оценка по ценам API (${esc(money(s.spentDay))}) в долях недельного лимита подписки; не списание денег">${esc(weekShare(s.spentDay))} недели</span> <button class="small plain" data-gotab="spend" title="Расход всех агентов: Жители → Расход">Расход →</button>` : ""}</span></div>`;
  if (s.error) h += `<div class="meta err">ошибка смотрителя: ${esc(String(s.error))}</div>`;
  h += `<div class="ovform">`
    + `<span class="segs" title="Что смотритель делает"><button data-ovmode="watch" class="${(val("mode", s.mode) || "watch") === "watch" ? "on" : ""}">наблюдает</button><button disabled title="позже: сначала смотритель только наблюдает и советует">действует</button></span>`
    + `<label>модель <select id="ovModel" data-ovdraft="model">${["sonnet", "opus", "haiku"].map(m => `<option value="${m}" ${val("model", s.model || "sonnet") === m ? "selected" : ""}>${brainModelLabel(m)}</option>`).join("")}</select></label>`
    + `<label>раз в <input type="text" inputmode="numeric" id="ovInterval" data-ovdraft="intervalMin" value="${esc(val("intervalMin", s.intervalMin))}"> мин</label>`
    + `<label>не больше $ <input type="text" inputmode="decimal" id="ovBudget" data-ovdraft="budgetDayUsd" value="${esc(val("budgetDayUsd", s.budgetDayUsd))}"> в сутки</label>`
    + `<button class="go small" data-ovsave>Сохранить</button></div>`;
  if (w.errors) h += `<div class="meta err">${esc(Object.entries(w.errors).map(([k, v]) => k + ": " + v).join("; "))}</div>`;
  h += `<h4>Последняя сводка</h4>`;
  if (last) {
    const lt = tsOf(last.t), sug = Array.isArray(last.suggestions) ? last.suggestions : [], note = Array.isArray(last.notable) ? last.notable : [];
    h += `<div class="ovlast"><div class="meta">${lt ? when(lt) : ""}${last.cost ? " · " + money(last.cost) : ""}</div>`
      + (last.summary ? `<div class="sum">${ruLogHtml(textOf(last.summary))}</div>`
        : `<div class="sum muted">Модель не понадобилась: ${note.length ? "заметное — ниже" : "ничего заметного"}.</div>`)
      + (sug.length ? `<div class="meta" style="margin-top:6px">Советует админу:</div><ul>${sug.map(x => `<li>${sugHtml(x)}</li>`).join("")}</ul>` : "")
      + (note.length ? `<div class="meta" style="margin-top:6px">Заметил:</div><ul>${note.slice(0, 8).map(x => `<li>${ruLogHtml(textOf(x))}</li>`).join("")}</ul>` : "") + `</div>`;
  } else h += `<div class="empty">Осмотров ещё не было — включите смотрителя или нажмите «🔍 Осмотреть сейчас».</div>`;
  if (w.report) h += `<details class="fold" style="margin-top:12px"><summary>Что смотритель видит сейчас (отчёт без модели)</summary><div class="braintrace">${esc(textOf(w.report))}</div></details>`;
  setHtml("ovsMain", h);
  $("engCount").textContent = open.length;
  setHtml("engList", engineerCard() + `<div class="pplhint" style="-webkit-line-clamp:unset">Настоящие ошибки кода и механизмов, которые совет не вылечит. Их по одной берёт инженер-конвейер (сам, слова игроков — первыми; после прогона пауза), а можно отдать и своей сессии Claude или Codex по брифу (кнопка выше).</div>`
    + (open.length || done.length ? open.concat(done.slice(0, 5)).map(x => {
      const t = tsOf(x.last || x.t), isOpen = qOpen(x);
      const fromPlayer = x.source === "player";      // игрок сам написал смотрителю в игре («Смотритель, …» или /смотритель)
      return `<div class="ovq ${isOpen ? "" : "closed"}"><div class="t">${fromPlayer ? `<b title="Написал смотрителю в игре">🗣 от игрока ${esc(String(x.player || "?"))}:</b> ` : ""}${textOf(x.title) ? ruLogHtml(textOf(x.title)) : "без названия"}</div>`
        + (isOpen ? `<button class="small" data-ovresolve="${esc(String(x.id))}" title="Отметить, что решено (можно написать как)">закрыть</button>`
          : `<span class="meta" title="${esc(x.note || "")}">закрыта${x.note ? ": " + esc(String(x.note).slice(0, 60)) : ""}</span>`)
        + `<div class="meta">${[x.bots && textOf(x.bots) ? (fromPlayer ? "рядом: " : "жители: ") + esc(textOf(x.bots)) : "", x.count > 1 ? "повторялось " + x.count + " раз" : "", t ? when(t) : ""].filter(Boolean).join(" · ")}</div>`
        + (x.evidence ? `<div class="ev">${esc(textOf(x.evidence))}</div>` : "") + `</div>`;
    }).join("") : `<div class="empty">Очередь пуста.</div>`));
}
function engineerCard() {           // «Смотритель» → справа сверху: инженер-конвейер сейчас и его последние прогоны
  const e = S && S.engineer;
  if (!e || !e.available) return e && e.error ? `<div class="meta err">инженер: ${esc(e.error)}</div>` : "";
  const c = e.current, now = S.now || Date.now() / 1000, nx = tsOf(e.nextAt), since = c && tsOf(c.since);
  // ⏸ / ▶ / ⏹ (19.10: «кнопка … позволяет поставить штатного инженера на паузу»)
  let h = `<div class="ovlast engnow"><div class="watchbar">`
    + (e.on ? `<button class="small" data-engon="0" title="Новых задач инженер не возьмёт; начатый прогон доделает">⏸ Пауза</button>`
      : `<button class="small go" data-engon="1" title="Инженер снова будет брать задачи из очереди и сам выкатывать исправления">▶ Продолжить</button>`)
    + (e.busy ? `<button class="small warn" data-engstop title="Оборвать прогон сразу и поставить инженера на паузу">⏹ Остановить сейчас</button>` : "")
    + `<span class="meta">🛠 ${e.on ? "инженер работает" : "<b>инженер на паузе</b> — новых задач не берёт"}</span></div>`;
  if (!e.service) h += `<div class="sum"><b>Служба деревень не работает</b> — инженер живёт в ней и сейчас не запустится.</div>`;
  else if (e.busy) {
    h += `<div class="meta">${e.on ? "чинит сейчас" : "на паузе, но доделывает начатое"}${since ? " · с " + esc(hm(since)) + " (" + esc(dur(now - since)) + ")" : ""}${c && c.attempt > 1 ? " · попытка " + esc(String(c.attempt)) : ""}${e.timeoutMin ? " · не дольше " + esc(String(e.timeoutMin)) + " мин" : ""}</div>`
      + `<div class="sum"><b>${c ? esc(c.id) : "?"}</b> ${c && c.title ? esc(textOf(c.title)) : "(какая задача — не видно)"}</div>`
      + (e.branch ? `<div class="meta">ветка ${esc(e.branch)}</div>` : "")
      + (e.files && e.files.length ? `<div class="meta">меняет: ${e.files.map(esc).join(", ")}</div>` : e.files ? `<div class="meta">файлы пока не менял</div>` : "");
  } else if (!e.on) {
    h += e.next ? `<div class="sum muted">После паузы возьмёт: <b>${esc(e.next.id)}</b> ${esc(textOf(e.next.title))}</div>` : "";
  } else {
    h += `<div class="meta">сейчас ничего не правит${nx && nx > now ? " · следующий прогон в " + esc(hm(nx)) + " (пауза " + esc(String(e.cooldownMin)) + " мин после прошлого)" : " · возьмёт задачу в ближайшую минуту"}</div>`
      + (e.next ? `<div class="sum">Следующая: <b>${esc(e.next.id)}</b> ${esc(textOf(e.next.title))}</div>` : `<div class="sum muted">Брать нечего: открытых задач, которые он ещё не пробовал трижды, нет.</div>`);
  }
  h += `</div>`;
  const runs = (e.runs || []).slice(0, 4);
  if (runs.length) h += `<h4>Последние прогоны инженера</h4>` + runs.map(r => {
    const end = tsOf(r.end);
    return `<div class="ovq closed"><div class="t">${r.resolved ? "✅" : r.ok ? "⚠️" : "❌"} ${esc(String(r.id || ""))} ${esc(textOf(r.title))}</div>`
      + `<div class="meta">${[end ? when(end) : "", r.min != null ? r.min + " мин" : "", r.cost ? money(r.cost) : "", r.resolved ? "задача закрыта" : "задача осталась открытой"].filter(Boolean).map(esc).join(" · ")}</div>`
      + (r.result ? `<div class="ev">${esc(r.result)}</div>` : "") + `</div>`;
  }).join("") + `<h4>Очередь</h4>`;
  return h;
}
function overseerLine() {           // «Обзор»: одна строка о смотрителе, ведёт на его вкладку
  const o = S.overseer;
  if (!o || !o.available) return "";
  const lt = tsOf(o.last), n = +o.queue || 0, today = lt && new Date(lt * 1000).toDateString() === new Date().toDateString();
  const tip = `Смотритель деревни (один на сервер): ${o.on ? "включён" : "выключен"}${o.running ? ", осматривает сейчас" : ""}; `
    + `${lt ? "последний осмотр " + when(lt) : "осмотров ещё не было"}; в очереди инженеру: ${n}`;
  return `<div class="costline" title="${esc(tip)}"><span>👁 Смотритель: <b>${o.on ? "вкл" : "выкл"}</b>${o.running ? " · смотрит" : ""} · ${lt ? "осмотр " + esc(today ? hm(lt) : when(lt)) : "осмотров не было"}</span>`
    + `<span class="${n ? "over" : ""}">инженеру: ${n}</span>`
    + `<button class="small plain" data-gotab="overseer" title="Жители → Смотритель: один на сервер — сводки, советы, очередь инженеру">→</button></div>`;
}
async function copyBrief() {
  let text;
  try {
    const r = await fetch("/api/overseer/brief");
    if (!r.ok) { toast("Бриф недоступен: смотрителя нет"); return; }
    text = await r.text();
  } catch (e) { toast("Панель не отвечает"); return; }
  try { await navigator.clipboard.writeText(text); }
  catch (e) {
    const ta = document.createElement("textarea");
    ta.value = text; ta.style.position = "fixed"; ta.style.opacity = "0";
    document.body.appendChild(ta); ta.select();
    try { document.execCommand("copy"); } catch (e2) { }
    ta.remove();
  }
  toast("Бриф скопирован — вставьте его в сессию инженера", true);
}
document.addEventListener("input", e => {         // вписанное в поля расхода и смотрителя не пропадает при перерисовке
  const t = e.target, d = t && t.dataset;
  if (!d) return;
  if (d.costdraft) COST.draft[d.costdraft] = t.value;
  if (d.ovdraft) WATCH.draft[d.ovdraft] = t.value;
});
document.addEventListener("change", async e => {
  const t = e.target, d = t && t.dataset;
  if (!d) return;
  if (d.lifeon !== undefined && !await lifeToggle(t.checked, d.lifeon)) t.checked = !t.checked;
  if (d.liveanchor !== undefined) { LIVE.anchor = t.value === "last" ? "last" : "now"; try { localStorage.setItem("liveAnchor", LIVE.anchor); } catch (err) { } LIVE.data = null; liveLoad(true); PPL.render(); }
  if (d.ovdraft) WATCH.draft[d.ovdraft] = t.value;
  if (d.ovon !== undefined) {
    if (t.checked && !await ask("Включить смотрителя? Раз в несколько десятков минут он читает, что происходит в деревне (Sonnet), и пишет сводку и советы. Тратит лимиты подписки Claude — не больше дневного потолка.")) { t.checked = false; return; }
    act("overseer", { on: t.checked }).then(() => watchLoad(true));
  }
});
document.addEventListener("click", async e => {
  const b = e.target.closest("button");
  if (!b) return;
  const d = b.dataset;
  if (d.lifego !== undefined) {          // «Обзор» → место в «НПС → Поселения»
    VPLACE = d.lifego === "base" ? null : +d.lifego;
    try { localStorage.setItem("vilPlace", d.lifego); } catch (err) { }
    showTab("village");
  }
  if (d.lifebot !== undefined) { let v = {}; try { v = JSON.parse(d.lifeset || "{}"); } catch (err) { } act("life", Object.assign({ bot: +d.lifebot }, v)); }
  if (d.errdel !== undefined) {          // «Свои дела» в карточке бота: снять одно
    let v = null; try { v = JSON.parse(d.errdel); } catch (err) { }
    const who = v ? ((S.bots || []).find(x => x.id === v.bot) || {}).name || "жителя" : "";
    if (v && await ask(`${who}: снять «${d.errtext || "дело"}»?\nВ дневнике жителя появится строка, что дело снял админ.`)) act("village", Object.assign({ op: "errand" }, v));
  }
  if (d.pplview === "cost") showTab("spend");      // «Расход» в карточке жителя — переход на общую страницу
  if (d.spendopen) { if (SPEND.opened.has(d.spendopen)) SPEND.opened.delete(d.spendopen); else SPEND.opened.add(d.spendopen); SPEND.render(); }
  if (d.busyload !== undefined) { busyLoad(true); liveLoad(true); }
  if (d.livewin) { LIVE.win = d.livewin; try { localStorage.setItem("liveWin", LIVE.win); } catch (err) { } LIVE.data = null; liveLoad(true); PPL.render(); }
  if (d.livemark !== undefined) {
    const label = await askText("Что поменялось сейчас? (например: «включили меню дел»). Окно «С отметки» будет считать от этого момента:", "");
    if (label && label.trim() && await act("liveliness-mark", { label: label.trim() })) liveLoad(true);
  }
  if (d.budgetsave !== undefined) {
    const hv = $("budHour") ? $("budHour").value : "", dv = $("budDay") ? $("budDay").value : "";
    if (await act("budget", { hourUsd: hv.trim(), dayUsd: dv.trim() })) { COST.draft = {}; SPEND.load(true); }
  }
  if (d.ovmode) { WATCH.draft.mode = d.ovmode; renderOverseer(); }
  if (d.ovlook !== undefined) {
    b.disabled = true;
    try { if (await act("overseer-look")) watchLoad(true); } finally { b.disabled = false; }
  }
  if (d.ovsave !== undefined) {
    const s = (WATCH.data && WATCH.data.status) || {}, args = {};
    const pick = (k, el, num) => { const v = el ? el.value.trim() : ""; if (v === "") return; args[k] = num ? +v.replace(",", ".") : v; };
    pick("model", $("ovModel"));
    pick("intervalMin", $("ovInterval"), true);
    pick("budgetDayUsd", $("ovBudget"), true);
    if (WATCH.draft.mode || s.mode) args.mode = WATCH.draft.mode || s.mode;
    if (Object.values(args).some(v => typeof v === "number" && !Number.isFinite(v))) { toast("Интервал и потолок — числа"); return; }
    if (await act("overseer", args)) { WATCH.draft = {}; watchLoad(true); }
  }
  if (d.ovresolve !== undefined) {
    const note = await askText("Закрыть запись в очереди инженеру? Что сделано (можно оставить пустым):", "");
    if (note !== null && await act("overseer-resolve", { id: d.ovresolve, note })) watchLoad(true);
  }
  if (d.ovbrief !== undefined) copyBrief();
  if (d.engon !== undefined) {           // инженер-конвейер: ⏸ пауза / ▶ продолжить (19.10)
    const on = d.engon === "1";
    if (on && !await ask("Снять инженера с паузы?\n\nОн снова будет брать задачи из очереди по одной, править код и сам выкатывать исправления (Opus, лимиты подписки Claude).")) return;
    b.disabled = true;
    try { await act("engineer", { on }); } finally { b.disabled = false; }
  }
  if (d.engstop !== undefined) {         // ⏹ оборвать прогон сразу и встать на паузу
    const c = S && S.engineer && S.engineer.current;
    if (!await ask(`Остановить инженера сейчас?\n\nПрогон${c ? " " + c.id : ""} оборвётся на середине. Начатые правки останутся в основной папке проекта (ветка eng/…), попытка не засчитается. Инженер встанет на паузу.`, { danger: true, yes: "Остановить" })) return;
    b.disabled = true;
    try { await act("engineer", { on: false, stop: true }); } finally { b.disabled = false; }
  }
  if (d.vilpurpose !== undefined && S) {          // цель деревни в карточке «Место»
    const v = vilPlaces(S.village).find(p => p.id === VPLACE && p.id != null);
    if (!v) return;
    vilDialog(`Цель деревни «${v.name}»`, [{ id: "vpText", label: "Зачем деревню основали — жители видят это в каждом ходе, смотритель судит по этому",
      value: (v.purpose || {}).text || "", ph: PURPOSE_HINT, max: 300 }], "Сохранить", async vals => {
      if (!vals.vpText) { toast("Напишите цель — " + PURPOSE_HINT); return false; }
      return await act("village", { op: "purpose", place: v.id, text: vals.vpText });
    });
  }
});

// часть общей отрисовки (render() ядра) и запуск раздела
SEC.ready("npc", {
  render({ s, st, owned, canCmd, nobody, dis }) {
    if (tab === "village" || tab === "people") renderVillage();
    PPL.render();
    renderOverseer();
    renderBotTools();
  },
});
