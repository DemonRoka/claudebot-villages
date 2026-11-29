// Ядро уголка админа: общее для всех вкладок — состояние, опрос, act(), помощники, окно вопроса, вкладки и загрузка разделов.
// Разнесено из panel.html 28.11 (обзор панели № 15); порядок кусков прежний.
const $ = id => document.getElementById(id);
const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
const NOISE = /Autosaving|Saved |Offthread save|ticking has been|Defragmented|Mods and systems notified|Will do offthread|World saved|resuming game calendar|pausing game calendar|\] (Оно |Один последний|Затем всё|Воды убывают)/;
const ST = { running: "Работает", external: "Работает (не из панели)", starting: "Запускается…",
             stopping: "Выключается…", stopped: "Выключен" };
const MODES = { Survival: "выживание", Creative: "творческий", Spectator: "наблюдатель", Guest: "гость" };
const ROLES = { admin: "админ", suplayer: "игрок", suvisitor: "гость", crplayer: "игрок (творческий)", crvisitor: "гость (творческий)", limitedsuplayer: "игрок (огранич.)", limitedcrplayer: "игрок (огранич.)" };
let seq = 0, S = null, lines = [], hist = [], hi = -1, tab = "overview", BUILD = null;
const M = { x: null, z: null, scale: 1, tiles: new Map(), gen: null, want: new Map(), extra: new Map(), busy: 0, frame: 0, raf: 0,
            sel: null, drag: null, mouse: null };

// Разметка меняется только когда изменилось содержимое: иначе каждые 2 секунды мигают иконки и сбрасывается наведение.
const htmlCache = {};
function setHtml(id, h) { const el = $(id); if (el && htmlCache[id] !== h) { htmlCache[id] = h; el.innerHTML = h; } }

function dur(sec) {
  sec = Math.max(0, Math.floor(sec));
  const d = Math.floor(sec / 86400), h = Math.floor(sec % 86400 / 3600), m = Math.floor(sec % 3600 / 60);
  if (d) return `${d} д ${h} ч`;
  if (h) return `${h} ч ${m} мин`;
  if (m) return `${m} мин`;
  return `${sec} сек`;
}
function hm(ts) { return ts ? new Date(ts * 1000).toLocaleTimeString("ru", {hour: "2-digit", minute: "2-digit"}) : ""; }
function when(ts) {
  if (!ts) return "—";
  const d = new Date(ts * 1000), now = new Date();
  const days = Math.round((new Date(now.toDateString()) - new Date(d.toDateString())) / 864e5);
  if (days === 0) return "сегодня " + hm(ts);
  if (days === 1) return "вчера " + hm(ts);
  return d.toLocaleDateString("ru", {day: "numeric", month: "short"}) + " " + hm(ts);
}
function color(name) { let h = 0; for (const c of name) h = (h * 31 + c.charCodeAt(0)) % 360; return `hsl(${h} 45% 62%)`; }
function size(b) { return b > 1 << 30 ? (b / (1 << 30)).toFixed(2) + " ГБ" : Math.round(b / (1 << 20)) + " МБ"; }
function liveOf(name) {
  if (!S) return null;
  if (name && name.startsWith("npc:")) return (S.npcs || []).find(n => n.sel === name) || null;   // боты: ключ «npc:номер»
  return S.live ? S.live.players.find(p => p.name === name) : null;
}
function spawn() { return S && S.map ? S.map.spawn : [512000, 512000]; }
// Координаты как на экране игры: относительно спавна, высота как есть.
function coords(p) { const sp = spawn(); return `X ${Math.floor(p.x - sp[0])} · Y ${Math.floor(p.y)} · Z ${Math.floor(p.z - sp[1])}`; }
// То же из массива [x, y, z] или [x, z]; абсолютные — в подсказке (28.11, обзор панели № 4: на экране только как в игре).
function xzOf(x, z) { const sp = spawn(); return `X ${Math.floor(x - sp[0])} · Z ${Math.floor(z - sp[1])}`; }
function posText(p) { return !p || !p.length ? "" : p.length >= 3 ? coords({ x: p[0], y: p[1], z: p[2] }) : xzOf(p[0], p[1]); }
function posHtml(p) { return p && p.length ? `<span title="${esc("абсолютные: " + p.map(v => Math.floor(v)).join(", "))}">${esc(posText(p))}</span>` : ""; }

// ---------- по-русски: названия вещей игры, фразы вместо английских сообщений мода, координаты как в игре ----------
// 28.11 (docs/panel-ux-review-2026-11-28.md № 2): один помощник на всю панель. Названия — самой игры (её ru.json, тот же язык,
// что в подсказках вещей PanelItems): /api/itemnames?codes=… (admin/itemnames.py), ответы помнятся в браузере.
// itemRu(код) — название («clay-» → «глина»); ruText(строка) — коды внутри текста; ruLog(строка) — строка журнала: русская
// часть + короткая фраза вместо английской причины; ruCoords — абсолютные координаты → как на карте игры.
const RUN = { names: new Map(), want: new Set(), timer: 0, busy: false, key: "itemnames:2", failAt: 0 };
try { for (const [k, v] of Object.entries(JSON.parse(localStorage.getItem(RUN.key) || "{}"))) RUN.names.set(k, v); } catch (e) {}
// Название изделия для списка: русское как есть (латинские буквы-двойники внутри русских слов — «Cтупени» — заменены);
// английское или код — по коду из языка игры; null — у игры русского названия нет (служебный вариант).
function ruName(name, code) {
  const cyr = s => String(s).replace(/[ACEHKMOPTXaceopxy](?=[а-яё])|(?<=[а-яё])[ACEHKMOPTXaceopxy]/g, ch => "АСЕНКМОРТХасеорху"["ACEHKMOPTXaceopxy".indexOf(ch)]);
  if (/[а-яё]/i.test(name || "")) return cyr(ruText(name));
  const n = itemRu(code);
  return /[а-яё]/i.test(n) ? n[0].toUpperCase() + n.slice(1) : null;
}
function ruAsk(c) {
  if (RUN.names.has(c) || RUN.want.has(c) || RUN.want.size > 600) return;
  RUN.want.add(c);
  if (!RUN.timer) RUN.timer = setTimeout(ruFetch, Math.max(40, RUN.failAt + 5000 - Date.now()));
}
async function ruFetch() {
  RUN.timer = 0;
  if (RUN.busy) { RUN.timer = setTimeout(ruFetch, 200); return; }
  const list = [...RUN.want].slice(0, 300);
  if (!list.length) return;
  RUN.busy = true;
  let got = 0;
  try {
    const r = await fetch("/api/itemnames?codes=" + encodeURIComponent(list.join(","))).then(r => r.json());
    for (const c of list) { const v = r[c] ?? null; RUN.names.set(c, v); if (v) got++; }
    try {
      const keep = [...RUN.names.entries()].slice(-4000);
      localStorage.setItem(RUN.key, JSON.stringify(Object.fromEntries(keep)));
    } catch (e) {}
  } catch (e) { RUN.failAt = Date.now(); }        // не ответила — спросить те же коды ещё раз позже, не запоминая «нет названия»
  if (!RUN.failAt || Date.now() - RUN.failAt > 1000) for (const c of list) RUN.want.delete(c);
  RUN.busy = false;
  if (RUN.want.size) RUN.timer = setTimeout(ruFetch, Date.now() - RUN.failAt < 1000 ? 5000 : 40);
  if (got && S) { try { render(); } catch (e) {} }          // названия пришли — перерисовать видимое
}
function ruKey(code) { return String(code ?? "").split(":").pop().trim().toLowerCase().replace(/\s*[x×]\s*\d+$/, ""); }
// Название вещи по коду; пока не пришло (первые доли секунды) или игра его не знает — код как есть.
function itemRu(code) {
  const raw = String(code ?? ""), c = ruKey(raw);
  if (!c || !/^[a-z][a-z0-9_]*(?:-[a-z0-9_*]*)*$/.test(c)) return raw;
  const v = RUN.names.get(c);
  if (v === undefined) { ruAsk(c); return raw; }
  return v || raw;
}
// Коды вещей внутри строки («на склад: clay-red ×99», «bag: stick x27») → названия; «x16» после кода → «×16».
const RU_TOKEN = /(^|[^A-Za-z0-9_\-.\/=:#])([a-z][a-z0-9_]*(?:-[a-z0-9_*]*)*)(?:\s+x(\d+)\b)?(?![A-Za-z0-9_\/=(])/g;
// Порода дерева словами, как у брёвен в игре: «pine» → «сосны» (из «бревно сосны»)
function woodRu(w) { const n = itemRu(`log-placed-${w}-ud`); return /[а-яё]/i.test(n) ? n.replace(/^бревно\s+/i, "") : w; }
function ruText(s) {
  s = String(s ?? "");
  if (!/[a-z]{3}/.test(s)) return s;
  // «избы из брёвна pine», «брёвна oak ×12», «штабель брёвен (acacia)» — порода после русского слова
  s = s.replace(/(^|[^а-яё])из брёвна ([a-z]+)\b/gi, (all, pre, w) => `${pre}из брёвен ${woodRu(w)}`)
    .replace(/(брёвна|брёвен|бревно|досок|доски|доска) (\(?)([a-z]+)\b(\)?)(?!-)/gi, (all, word, o, w, c) => `${word} ${o}${woodRu(w)}${c}`)
    // улицы разметки архитектора: «main», «lane-east»
    .replace(/«(main|lane|street|road)(?:-([a-z]+))?»/g, (all, k, d) => "«" + ({ main: "главная", lane: "переулок", street: "улица", road: "дорога" }[k])
      + (d ? " " + ({ east: "восточный", west: "западный", north: "северный", south: "южный" }[d] || d) : "") + "»")
    // английские вставки в кавычках («nothing to set against yet») — фразой, если она известна
    .replace(/«([^«»]*[a-z]{3,} [a-z]{2,}[^«»]*)»/g, (all, t) => { const w = ruWhy(t); return w ? "«" + w + "»" : all; });
  s = s.replace(RU_TOKEN, (all, pre, code, n) => {
    if (code.length < 3) return all;
    if (/^building-\d+$/.test(code)) return pre + "№" + code.slice(9) + (n ? " ×" + n : "");   // «Дом building-39» → «Дом №39»
    const name = itemRu(code);
    return name === code ? all : pre + name + (n ? " ×" + n : "");
  });
  // кучи угля из ямы: «2 piles of древесный уголь, about 13 древесный уголь» → «древесный уголь ≈13 (куч: 2)»
  s = s.replace(/(\d+) piles? of ([^,]+), about (\d+)(?: \2)?/g, (all, k, what, n) => `${what} ≈${n} (куч: ${k})`);
  // служебные метки и коды без русского названия в скобках («Сад у …» (orchard-base-1), (slantedroofing-thatch)) — не на экран
  return s.replace(/\s\((?:[a-z]+-)+\d+(?:-\d+)*\)/g, "").replace(/(?<=[а-яё»])\s\([a-z][a-z0-9]*(?:-[a-z0-9]+)+\)/gi, "");
}
// Слова команд смотрителя и мода в русском тексте («Савва: hint: …», «пробовал unstuck, goto») — словами
const RU_CMD = { hint: "подсказка", unstuck: "вывод из застревания", takeover: "перехват", goto: "ходьба", tp: "перенос", pause: "пауза",
  resume: "продолжение", dig: "копка", store: "на склад", take: "взять", give: "отдать", working: "в работе", done: "готово", queued: "в очереди",
  failed: "не вышло", dropped: "брошено", replaced: "заменено", look: "осмотр", ok: "в порядке" };
function ruCmd(s) { return String(s ?? "").replace(/(?<![A-Za-z0-9_\-.\/=])(hint|unstuck|takeover|goto|tp|pause|resume|dig|store|take|give|working|done|queued|failed|dropped|look ok)(?=[:,.;)\s»]|$)/g, w => w === "look ok" ? "осмотр: в порядке" : RU_CMD[w]); }
// Абсолютные координаты в тексте («у 504842 117 514886», «(64155, 63803)») → как на карте игры.
function ruCoords(s) {
  s = String(s ?? "");
  const sp = spawn(), near = (x, z) => Math.abs(x - sp[0]) < 300000 && Math.abs(z - sp[1]) < 300000;
  s = s.replace(/(-?\d{4,7}(?:\.\d+)?)[ ,]+(-?\d{1,3}(?:\.\d+)?)[ ,]+(-?\d{4,7}(?:\.\d+)?)(?![\d.])/g, (all, x, y, z) =>
    near(+x, +z) ? coords({ x: +x, y: +y, z: +z }) : all);
  return s.replace(/(-?\d{4,7}(?:\.\d+)?),? (-?\d{4,7}(?:\.\d+)?)(?![\d.])/g, (all, x, z) => near(+x, +z) ? xzOf(+x, +z) : all);
}
// Английские причины мода (ходьба, склады, сбор…) → короткая русская фраза. Порядок — от главного к мелкому:
// в списке шагов «1.goto: arrived … | 2.store: skipped (no store …)» важна вторая причина.
const RU_WHY = [
  [/point (\d+): no path to (-?[\d.]+) (-?[\d.]+) (-?[\d.]+)/, m => `не дошёл до точки ${m[1]} у ${xzOf(+m[2], +m[4])}: стена или обрыв`],
  [/no path to ([^\s(0-9][^(]*?) \(([\d.]+) m away/, m => `не подошёл к ${m[1]} (${Math.round(+m[2])} м): нет пути`],
  [/no path to (-?[\d.]+) (-?[\d.]+) (-?[\d.]+)/, m => `не дошёл до ${xzOf(+m[1], +m[3])}: стена или обрыв`],
  [/stuck on the way to (-?[\d.]+) (-?[\d.]+) (-?[\d.]+), ([\d.]+) m left/, m => `застрял по дороге к ${xzOf(+m[1], +m[3])}, осталось ${Math.round(+m[4])} м`],
  [/could not put a block under my feet[^:]*: ([^\s]+) stands in that cell/, m => `не подставить блок под ноги: там стоит ${m[1]}`],
  [/no way out on foot/, () => "пешком отсюда не выбраться"],
  [/the way I found failed/, () => "найденный путь не прошёлся"],
  [/could not get through the (\S+)/, m => `не прошёл через ${itemRu(m[1])}`],
  [/no store with room for (\S+) within (\d+) m/, m => `нет склада с местом для «${itemRu(m[1])}» ближе ${m[2]} м`],
  [/no matching items in the container/, () => "в хранилище нет нужного"],
  [/no container at/, () => "хранилища на месте нет"],
  [/took nothing of (\d+) (\S+)/, m => `не взял ничего из ${m[1]} (${ruText(m[2].replace(/[|=]/g, " "))})`],
  [/could not get to see/, () => "не подойти посмотреть"],
  [/not mine to fill/, () => "место занято чужим"],
  [/placed 0 of (\d+), \d+ were there already/, () => "класть некуда: место уже занято"],
  [/placed 0 of (\d+)/, () => "ничего не положил"],
  [/nothing to forage within (\d+) m/, m => `в ${m[1]} м собрать нечего`],
  [/nothing to pick up within (\d+) m/, m => `в ${m[1]} м подобрать нечего`],
  [/no animals within (\d+) m/, m => `в ${m[1]} м зверей нет`],
  [/no wild game within (\d+) m/, m => `в ${m[1]} м дичи нет`],
  [/no reachable (\S+) leaves among (\d+) inspected trees/, m => `листвы не достать: осмотрено деревьев ${m[2]}`],
  [/mowed 0 ([a-z ]+?) in 0 swings/, () => "косить рядом нечего"],
  [/dug none of (\d+)/, () => "ничего не выкопал"],
  [/rain or snow falls on it/, () => "печь под дождём или снегом: нужна крыша"],
  [/no (?:pit )?kiln at/, () => "печи для обжига на месте нет"],
  [/a hole in the road bed at (-?\d+) (-?\d+) (-?\d+)/, m => `яма в полотне дороги у ${xzOf(+m[1], +m[3])}: засыпать землёй или булыжником`],
  [/road would cover built or cultivated ground/, () => "дорога легла бы на постройку или грядку"],
  [/approach the surveyed section first/, () => "сначала подойти к размеченному участку"],
  [/no fertile ground/, () => "нет подходящей земли"],
  [/where one cannot stand/, () => "дошёл, но встать у цели негде"],
  [/holds things or works/, () => "там лежат вещи или идёт работа"],
  [/(\w+Attack) by ([a-z][a-z0-9-]*)/, m => `ранен: ${itemRu(m[2])}`],
  [/roasted (\S+) x(\d+)/, m => `пожарено: ${itemRu(m[1])} ×${m[2]}`],
  [/felled (\d+) trees?/, m => `срублено деревьев: ${m[1]}`],
  [/took (\S+) x(\d+)/, m => `взято: ${itemRu(m[1])} ×${m[2]}`],
  [/nothing to set (?:\S+ )?against/, () => "не к чему приставить"],
  [/closing it failed/, () => "закрыть не вышло"],
  [/replaced by order/, () => "прервано новым приказом"],
  [/out of reach/, () => "не достать"],
  [/hit your (\d+)-hour limit/, m => `исчерпан ${m[1]}-часовой лимит подписки Claude`],
  [/the turn ended at the step limit/, () => "ход оборвался на пределе шагов"],
  [/dug (\d+) of (\d+) planned blocks; got nothing/, m => `выкопано ${m[1]} из ${m[2]} — ничего не нашлось`],
  [/dug (\d+) of (\d+) planned blocks; got ([^;|]+)/, m => `выкопано ${m[1]} из ${m[2]}, добыто: ${ruText(m[3])}`],
  [/crafted (\d+) ([^;|]+)/, m => `сделано: ${ruText(m[2]).trim()} ×${m[1]}`],
  [/knapped ([^;|]+)/, m => `обколото: ${ruText(m[1]).trim()}`],
  [/foraged ([^;|]+?) from (\d+) plants?/, m => `собрано: ${ruText(m[1])} (с ${m[2]} растений)`],
  [/dug nothing/, () => "ничего не выкопал"],
  [/stopped by order/, () => "остановлено новым приказом"],
  [/arrived at/, () => "дошёл"],
  [/(?:^|: )(working|done|queued|failed|dropped)\b/, m => RU_CMD[m[1]]],
];
// Где начинается английская часть: известные начала причин мода или четыре английских слова подряд.
const RU_EN = /(?:\d+\.[a-z]+: |dug \d+ of \d+|dug nothing|foraged |stopped by order|\b(?:dropped|working|failed)\b|You've hit|\(the turn ended|replaced by|out of reach|in hand |(?:\d+\.[a-z]+: )?(?:point \d+:|no path|stuck on|nothing to|no store|no matching|no container|no animals|no wild|no reachable|no (?:pit )?kiln|the kiln|roadprep:|road would|could not|dug none|mowed \d|placed \d+ of|stripped \d|worms:|no way out|arrived at|took nothing|felled \d|roasted |took [a-z]|skipped \(|FAILED|next: |[A-Z][a-z]+Attack by|(?<![\w-])[a-z]{2,}(?: [a-z]{2,}){3}))/;
function ruWhy(tail) {
  for (const [re, f] of RU_WHY) { const m = tail.match(re); if (m) return f(m); }
  return null;
}
// Строка журнала: {text — по-русски, raw — как было (для подсказки инженеру; пусто, если не менялось)}
function ruLog(s) {
  const raw = String(s ?? "");
  const i = raw.search(RU_EN);
  let head = raw, why = null;
  if (i >= 0) {
    head = raw.slice(0, i).replace(/[\s—:;|,(]+$/, "").replace(/\s*\d+\.[a-z]+$/, "");
    why = ruWhy(raw.slice(i)) || "подробности — в подсказке";
  }
  head = ruCmd(ruText(ruCoords(head)));
  const text = why ? (head ? head + " — " + why : why[0].toUpperCase() + why.slice(1)) : head;
  return { text, raw: text === raw ? "" : raw };
}
// В разметку: короткая русская строка, исходная — в подсказке
function ruLogHtml(s, max) {
  const r = ruLog(s), t = max && r.text.length > max ? r.text.slice(0, max - 1) + "…" : r.text;
  return r.raw ? `<span title="${esc(r.raw)}">${esc(t)}</span>` : esc(t);
}
// Дело распорядка по его ключу («yard-food-0», «craft-cobblestone-granite») — словами
const RU_DEED = [
  [/^yard-food/, () => "взять еду в погребе"], [/^yard-store-(.+)/, m => `убрать в погреб: ${itemRu(m[1])}`], [/^yard-fetch/, () => "принести со двора"],
  [/^craft-(.+)/, m => `сделать: ${itemRu(m[1])}`], [/^excavation-unload/, () => "разгрузить выкопанное"], [/^excavation/, () => "раскопка"],
  [/^garden-sow/, () => "посеять огород"], [/^garden/, () => "огород"], [/^forestry-resin/, () => "собрать смолу"], [/^forestry/, () => "лес"],
  [/^errand-(.+)/, m => `поручение: ${ruText(m[1])}`], [/^kiln/, () => "обжиг в печи"], [/^animals/, () => "животные"],
  [/^logstack-take/, () => "взять брёвна из штабеля"], [/^share-food/, () => "поделиться едой"], [/^ores/, () => "руда"],
  [/^roadprep/, () => "подготовка дороги"], [/^road/, () => "дорога"], [/^firewood/, () => "дрова"], [/^cook/, () => "готовка"],
];
function ruDeed(k) { k = String(k || ""); for (const [re, f] of RU_DEED) { const m = k.match(re); if (m) return f(m); } return ruText(k); }
// Совет смотрителя командой («routine skip yard-food-0 30», «act.py unstuck 4 tp») → действие словами
function ruAction(a) {
  const s = String(a ?? "").trim().replace(/^(?:python\s+)?(?:act\.py|ctl\.py)\s+(?:--bot\s+\d+\s+)?/, "");
  const q = t => t ? ` «${String(t).replace(/^['"]|['"]$/g, "")}»` : "";
  let m;
  if ((m = s.match(/^(?:routine\s+skip|skip\s+\d+)\s+(\S+)\s+(\d+)/))) return `отложить дело «${ruDeed(m[1])}» на ${m[2]} мин`;
  if ((m = s.match(/^(?:routine\s+pause|pause)\s+(?:\d+\s+)?(\d+)\s*$/))) return `приостановить распорядок на ${m[1]} мин`;
  if (/^(?:routine\s+)?resume\b/.test(s)) return "продолжить распорядок";
  if ((m = s.match(/^hint\s+(?:\d+\s+)?([\s\S]*)$/))) return "подсказать:" + q(m[1]);
  if ((m = s.match(/^unstuck(?:\s+\d+)?(\s+tp)?/))) return m[1] ? "перенести к месту появления" : "вывести из застревания";
  if (/^stop\b/.test(s)) return "остановить текущее дело";
  if ((m = s.match(/^takeover\s+(?:\d+\s+)?(\d+)/))) return `взять управление на ${m[1]} мин`;
  if (/^release\b/.test(s)) return "вернуть жителю управление";
  if ((m = s.match(/^tell\s+player=(\S+)\s*([\s\S]*)$/))) return `написать игроку ${m[1]}:` + q(m[2]);
  if (/^gear\b/.test(s)) return "посмотреть снаряжение";
  if ((m = s.match(/^note\s+(?:\d+\s+)?([\s\S]*)$/))) return "записать в дневник:" + q(m[1]);
  if ((m = s.match(/^order\s+(?:\d+\s+)?([\s\S]*)$/))) return "приказ: " + ruText(m[1]);
  return ruText(ruCoords(s));
}
function bar(v, max, col) { return `<span class="bar"><i style="width:${Math.max(0, Math.min(100, 100 * v / (max || 1)))}%;background:${col}"></i></span>`; }
function avatar(name, big, npc, col) { return `<div class="avatar ${big ? "big" : ""} ${npc ? "npc" : ""}" style="background:${col || (npc ? "#7aa2d6" : color(name))}">${esc(name[0].toUpperCase())}</div>`; }

// Ответ на действие (28.11, № 5). Удача — зелёная строка, гаснет сама; ошибка висит, пока её не закроют (✕): раньше
// она пропадала через 3,5 с, и длинную было не дочитать. Одинаковые ошибки не множатся — растёт счётчик «×2».
function toast(msg, ok) {
  msg = String(msg == null ? "" : msg);
  if (!ok) return ERRS.add(msg);
  const t = $("toast"); t.textContent = msg; t.className = "show okk";
  clearTimeout(t._h); t._h = setTimeout(() => { t.className = ""; t._h = setTimeout(() => { t.textContent = ""; }, 400); }, 3500);
}
// GET того, что часто не меняется (руды, дороги, механические заказы, библиотека построек): страница сама спрашивает
// «изменилось ли» (If-None-Match), сервер при той же метке отвечает 304 без тела, ответ берётся из памяти (28.11, № 1).
const ETAG_CACHE = new Map();
async function etagFetch(url) {
  const c = ETAG_CACHE.get(url);
  const r = await fetch(url, c ? { headers: { "If-None-Match": c.tag } } : undefined);
  if (r.status === 304 && c) return new Response(c.body, { status: 200, headers: { "Content-Type": "application/json" } });
  const tag = r.headers.get("ETag");
  if (!r.ok || !tag) return r;
  const body = await r.text();
  if (ETAG_CACHE.size > 50) ETAG_CACHE.clear();          // разные запросы заказов (поиск) не копятся без конца
  ETAG_CACHE.set(url, { tag, body });
  return new Response(body, { status: r.status, headers: { "Content-Type": r.headers.get("Content-Type") || "application/json" } });
}
// Окно вопроса в стиле игры (28.11, обзор панели № 12) вместо белых окон браузера confirm / prompt / alert:
//   await ask(текст, o)            → true / false            (Enter — да, Esc или ✕ — нет)
//   await askText(текст, было, o)  → строка / null           (Enter — ОК, Esc — отмена)
//   tell(текст)                    → окно с одной кнопкой
// Текст тот же, что был у confirm: первый абзац (до пустой строки) — вопрос, остальное — пояснение.
// o: { yes, no, title, danger } — danger красит «да» красным (выключить, убить, удалить, стереть).
// Окно — <dialog> поверх всего, даже поверх окна зоны; вопросы не наслаиваются, следующий ждёт, пока закроют прежний.
const ASK = {
  q: Promise.resolve(),
  el: null,
  open(kind, text, o) {
    const p = this.q.then(() => this.show(kind, String(text == null ? "" : text), o || {}));
    this.q = p.catch(() => {});
    return p;
  },
  build() {
    const el = document.createElement("dialog");
    el.id = "askdlg";
    el.innerHTML = `<div class="ah"><span class="at"></span><button type="button" class="ax" title="Закрыть (Esc)">✕</button></div>`
      + `<div class="ab"><div class="aq"></div><div class="am"></div><input type="text" class="ai" autocomplete="off"></div>`
      + `<div class="af"><span class="ak"></span><button type="button" class="an"></button><button type="button" class="ay"></button></div>`;
    document.body.append(el);
    return this.el = el;
  },
  show(kind, text, o) {
    const el = this.el || this.build(), $q = s => el.querySelector(s);
    let [head, ...rest] = text.split(/\n\s*\n/);
    if (!rest.length) { const m = head.match(/^([^\n]*?\?)\s+(\S[\s\S]*)$/); if (m) { head = m[1]; rest = [m[2]]; } }   // «Убрать X? Папка останется…»
    $q(".at").textContent = o.title || (kind === "tell" ? "Сообщение" : kind === "text" ? "Впишите" : "Подтвердите");
    $q(".aq").textContent = head.trim();
    $q(".am").textContent = rest.join("\n\n").trim();
    $q(".am").classList.toggle("hide", !rest.length);
    const inp = $q(".ai"), yes = $q(".ay"), no = $q(".an");
    inp.classList.toggle("hide", kind !== "text");
    inp.value = kind === "text" && o.def != null ? String(o.def) : "";
    yes.textContent = o.yes || (kind === "ask" ? "Да" : kind === "tell" ? "Понятно" : "ОК");
    no.textContent = o.no || (kind === "ask" ? "Нет" : "Отмена");
    no.classList.toggle("hide", kind === "tell");
    yes.className = "ay " + (o.danger ? "warn" : "go");
    el.classList.toggle("bad", !!o.danger);   // не «danger»: так уже зовётся полоса опасных кнопок в карточке
    $q(".ak").textContent = kind === "tell" ? "Enter — закрыть" : "Enter — " + yes.textContent.toLowerCase() + " · Esc — " + no.textContent.toLowerCase();
    return new Promise(resolve => {
      const done = v => {
        el.removeEventListener("keydown", key); el.removeEventListener("cancel", esc0);
        yes.onclick = no.onclick = $q(".ax").onclick = null;
        el.close();
        resolve(kind === "ask" ? v : kind === "text" ? (v ? inp.value : null) : undefined);
      };
      const key = e => {
        if (e.key !== "Enter" || e.isComposing) return;
        e.preventDefault();
        if (e.repeat) return;                 // зажатый Enter с прошлого окна не отвечает «да» за админа
        done(document.activeElement !== no && document.activeElement !== $q(".ax"));
      };
      const esc0 = e => { e.preventDefault(); done(false); };
      el.addEventListener("keydown", key); el.addEventListener("cancel", esc0);
      yes.onclick = () => done(true); no.onclick = $q(".ax").onclick = () => done(false);
      el.showModal();
      if (kind === "text") { inp.focus(); inp.select(); } else yes.focus();
    });
  },
};
function ask(text, o) { return ASK.open("ask", text, o); }
function askText(text, def, o) { return ASK.open("text", text, Object.assign({ def }, o)); }
function tell(text, o) { return ASK.open("tell", text, o); }
const UNKNOWN_ACT = /^Неизвестное действие/;
const ERRS = {
  list: [],             // [{text, n, el}]
  add(text, go) {
    if (UNKNOWN_ACT.test(text)) {     // 26.11: кнопку добавили, а процесс панели старый — объяснить и дать перезапуск
      STALE.unknown(text);
      text = "Панель обновилась — перезапустите её. Страница уже новая, а сервер панели ещё старый и не знает этого действия ("
        + text.replace(UNKNOWN_ACT, "").trim().replace(/[.:]$/, "") + ")";
      go = { label: "Перезапустить панель", fn: () => STALE.restart() };
    }
    let e = this.list.find(x => x.text === text);
    if (e) { e.n++; e.el.querySelector(".en").textContent = "×" + e.n; $("errs").prepend(e.el); return; }
    const el = document.createElement("div");
    el.className = "err";
    el.innerHTML = `<span class="et"></span><span class="en"></span>`;
    el.querySelector(".et").textContent = text;
    if (go) { const b = document.createElement("button"); b.className = "go"; b.textContent = go.label; b.onclick = go.fn; el.append(b); }
    const x = document.createElement("button"); x.textContent = "✕"; x.title = "Закрыть"; el.append(x);
    e = { text, n: 1, el };
    x.onclick = () => this.drop(e);
    this.list.push(e);
    $("errs").prepend(el);
    while (this.list.length > 5) this.drop(this.list[0]);
  },
  drop(e) { e.el.remove(); this.list = this.list.filter(x => x !== e); },
};
// Код панели на диске новее работающего процесса (S.stale — какие файлы) или ответ «Неизвестное действие»: полоса сверху
// «Панель обновилась — перезапустите её» с кнопкой. Сервер панели без S.stale — старше этой страницы, это тот же случай.
const STALE = {
  files: null, hidden: "", why: "",
  check(s) {
    const f = s.stale === undefined ? ["процесс старше страницы"] : s.stale || [];
    this.files = f.length ? f : (this.why ? this.files : null);
    this.show();
  },
  unknown(text) { this.why = text; this.files = this.files || ["«" + text + "»"]; this.hidden = ""; this.show(); },
  show() {
    const key = (this.files || []).join(",");
    const on = !!this.files && this.hidden !== key;
    $("bnStale").classList.toggle("hide", !on);
    if (on) {
      $("staleText").textContent = "Панель обновилась — перезапустите её: код на диске новее, чем у работающей панели, и новые кнопки могут не работать.";
      $("staleText").title = "Изменились: " + key;
    }
  },
  async restart() {
    if (!await ask("Перезапустить панель? Сервер игры и жители работают дальше, страница оживёт через несколько секунд.")) return;
    let r;
    try {
      r = await fetch("/api/panelrestart", { method: "POST", headers: { "Content-Type": "application/json", "X-Panel": "1" }, body: "{}" }).then(r => r.json());
    } catch (e) { r = { error: "Панель не отвечает" }; }
    if (r.error && UNKNOWN_ACT.test(r.error))
      return ERRS.add("Эта панель старше кнопки перезапуска и сама перезапуститься не может. Перезапустите её вручную: "
        + "закройте процесс панели (python, admin_panel.py) и откройте «Админка.bat».");
    if (r.error) return ERRS.add(r.error);
    toast(r.info || "Панель перезапускается", true);
    this.why = ""; this.files = null; this.show();
    for (const e of ERRS.list.slice()) if (/^Панель обновилась/.test(e.text)) ERRS.drop(e);
    setTimeout(() => pollLoop(), 3000);
  },
};
$("bStaleRestart").onclick = () => STALE.restart();
$("bStaleHide").onclick = () => { STALE.hidden = (STALE.files || []).join(","); STALE.show(); };
// Любой ответ «Неизвестное действие» — и от кнопок, что шлют запрос сами, мимо act() (окно зон, архитектор…)
{
  const f0 = window.fetch.bind(window);
  window.fetch = async (u, o) => {
    const r = await f0(u, o);
    if (o && o.method === "POST" && String(u).startsWith("/api/") && !String(u).startsWith("/api/panelrestart"))
      r.clone().json().then(j => { if (j && typeof j.error === "string" && UNKNOWN_ACT.test(j.error)) STALE.unknown(j.error); }).catch(() => {});
    return r;
  };
}
async function act(name, args = {}) {
  try {
    const r = await fetch("/api/" + name, { method: "POST", headers: {"Content-Type": "application/json", "X-Panel": "1"},
                                            body: JSON.stringify(args) }).then(r => r.json());
    if (r.error) toast(r.error); else if (r.info) toast(r.info, true);
    await poll();
    return !r.error;
  } catch (e) { toast("Панель не отвечает"); return false; }
}

// ---------- разделы панели (28.11, обзор панели № 15) ----------
// Код и стили вкладок лежат в admin/panel/<раздел>.js и .css; раздел грузится, когда его вкладку открыли впервые,
// вместе с разделами, без которых он не работает (deps). Ядро (этот файл) держит общее: состояние S, опрос, act(),
// помощники, окно вопроса, вкладки, режимы карты. Раздел в конце зовёт SEC.ready(имя, { init, render }):
// render(R) — его часть общей отрисовки на каждом опросе (R — { s, st, owned, canCmd, nobody, dis }), init — один раз.
// «Чат» и «Обзор» грузятся сразу после ядра: значок новых сообщений в меню и сезон с датой игры в шапке.
const SEC = {
  files: { home: "overview", chat: "chat", npc: "people", players: "players", world: "world", srv: "server" },
  extra: { npc: ["/zone-editor.js", "/archpane.js"], world: ["/zone-map.js", "/zone-drag.js"] },
  deps: { npc: ["players"], world: ["npc"] },      // карточка жителя рисует вещи; на карте — окно зоны и карточки жителей
  order: ["home", "world", "players", "npc", "srv"],     // порядок частей отрисовки — как в прежнем одном файле
  hooks: {}, pend: {}, loading: {}, want: null,
  has(n) { return !n || n === "core" || !!this.hooks[n]; },
  ready(n, h) { this.pend[n] = h || {}; },
  css(href) {
    return new Promise(res => {
      const l = document.createElement("link");
      l.rel = "stylesheet"; l.href = href; l.onload = l.onerror = () => res();
      document.head.append(l);
    });
  },
  js(src) {
    return new Promise((res, rej) => {
      const s = document.createElement("script");
      s.src = src; s.async = false; s.onload = () => res(); s.onerror = () => rej(new Error(src));
      document.body.append(s);
    });
  },
  need(n) {
    if (this.has(n)) return Promise.resolve();
    if (this.loading[n]) return this.loading[n];
    const f = "/panel/" + this.files[n];
    return this.loading[n] = Promise.all((this.deps[n] || []).map(d => this.need(d)))
      .then(() => Promise.all([this.css(f + ".css"), this.js(f + ".js")]))
      .then(() => (this.extra[n] || []).reduce((p, x) => p.then(() => this.js(x)), Promise.resolve()))
      .then(() => {
        const h = this.hooks[n] = this.pend[n] || {};
        if (h.init) h.init();
        if (S && h.render) h.render(renderCtx());
      })
      .catch(e => { delete this.loading[n]; toast("Не загрузилась часть панели (" + e.message + "). Обновите страницу."); throw e; });
  },
  render(R) { for (const n of this.order) { const h = this.hooks[n]; if (h && h.render) h.render(R); } },
};
function renderCtx() {
  const s = S, st = s.status, canCmd = s.canCmd;
  return { s, st, owned: s.owned, canCmd, dis: canCmd ? "" : "disabled",
           nobody: `<div class="empty">${st === "stopped" ? "Сервер выключен" : "Никого нет"}</div>` };
}
// Кнопка одного раздела, нарисованная другим (карточка жителя с «Обзора», зона с карты, инженер на «Обзоре»):
// пока раздел-обработчик не загружен, щелчок ждёт его и повторяется.
const SEC_ROUTE = [
  ["[data-pplopen],[data-engon],[data-engstop],[data-zone-manage],[data-zone-new],[data-botnew],[data-botedit],#navNpc,#navHelp", "npc"],
  ["[data-gotab]", "chat"],
];
document.addEventListener("click", e => {
  if (!e.target.closest) return;
  for (const [sel, n] of SEC_ROUTE) {
    const el = e.target.closest(sel);
    if (el && !SEC.has(n)) {
      e.preventDefault(); e.stopImmediatePropagation();
      SEC.need(n).then(() => el.click(), () => {});
      return;
    }
  }
}, true);
// Значок новых телепортов у «Мира» в меню при запуске страницы (сами телепорты — в разделе «Мир», TLX пишет тот же значок)
function tlBadge() {
  fetch("/api/translocators").then(r => r.json()).then(d => {
    if (!d || !d.ok || SEC.has("world")) return;
    const n = d.stations.filter(x => x.auto).length + d.lines.filter(x => x.auto).length;
    $("navTl").textContent = n;
    $("navTl").classList.toggle("hide", !n);
  }).catch(() => {});
}

// ---------- вкладки: группы сверху, подвкладки под ними ----------
// Имена вкладок (#tab-<имя>) прежние: на них завязаны ссылки, localStorage "tab" и адрес …/#имя.
const GROUPS = { home: ["overview"], chat: ["chat"], npc: ["people", "summary", "village", "overseer", "spend"], players: ["players", "roster"],
                 world: ["map", "tl", "genplan"], srv: ["server", "servers", "claude", "console", "settings", "mods"] };
const GROUP_OF = {};
for (const [g, list] of Object.entries(GROUPS)) for (const t of list) GROUP_OF[t] = g;
const TAB_ALIAS = { home: "overview", npc: "people", bots: "people", world: "map", srv: "server", stats: "roster", watch: "overseer", cost: "spend", costs: "spend", account: "claude" };
const TAB_LABEL = { overview: "Обзор", chat: "Чат", people: "Жители", summary: "Сводка", village: "Поселения", overseer: "Смотритель", players: "Игроки", roster: "Статистика",
                    map: "Карта", tl: "Телепорты", genplan: "Генплан", spend: "Расход", server: "Управление", servers: "Серверы", claude: "Аккаунт Claude", console: "Консоль", settings: "Настройки", mods: "Моды" };
// Генплан (14.10): 3D-вид — отдельный модуль admin/genplan3d.js, грузится при первом открытии вкладки.
const GENPLAN = {
  open() {
    if (window.GP3D) return GP3D.open($("tab-genplan"));
    if (this.loading) return;
    this.loading = true;
    const s = document.createElement("script");
    s.src = "/genplan3d.js?v=" + Date.now();
    s.onload = () => { this.loading = false; if (window.GP3D && tab === "genplan") GP3D.open($("tab-genplan")); };
    s.onerror = () => { this.loading = false; $("tab-genplan").textContent = "Не загрузился модуль генплана (admin/genplan3d.js)."; };
    document.head.appendChild(s);
  },
  close() { if (window.GP3D) GP3D.close(); },
};
const NAV = { last: {}, back: null };      // last — последняя подвкладка каждой группы; back — откуда пришли ссылкой из другой группы
try { NAV.last = JSON.parse(localStorage.getItem("tabOf") || "{}") || {}; } catch (e) {}
function showTab(name, viaNav) {
  name = TAB_ALIAS[name] || name;
  if (!$("tab-" + name)) name = "overview";
  if (!SEC.has(GROUP_OF[name])) {          // раздел ещё не загружен: загрузить (panel/<раздел>.js) и тогда открыть
    SEC.want = name;
    SEC.need(GROUP_OF[name]).then(() => { if (SEC.want === name) { SEC.want = null; showTab(name, viaNav); } }, () => {});
    return;
  }
  SEC.want = null;
  if (viaNav) NAV.back = null; else if (GROUP_OF[tab] !== GROUP_OF[name]) NAV.back = tab;
  const before = tab;
  tab = name;
  if (S && before !== name) poll();       // вкладке могут быть нужны свои тяжёлые части (PARTS) — сразу, не через 2 с
  const g = GROUP_OF[name] || "home";
  NAV.last[g] = name;
  try { localStorage.setItem("tab", name); localStorage.setItem("tabOf", JSON.stringify(NAV.last)); } catch (e) {}
  for (const b of document.querySelectorAll("#nav [data-group]")) b.classList.toggle("on", b.dataset.group === g);
  for (const b of document.querySelectorAll("#subnav [data-tab]")) {
    b.classList.toggle("on", b.dataset.tab === name);
    b.classList.toggle("hide", GROUP_OF[b.dataset.tab] !== g);
  }
  for (const t of document.querySelectorAll(".tab")) t.classList.toggle("on", t.id === "tab-" + name);
  if (name === "console") { const box = $("console"); box.scrollTop = box.scrollHeight; $("cmdText").focus(); }
  if (name === "map" || name === "tl") TLX.onTab(name);
  if (name === "map" && PRX) PRX.onTab(name);
  if (name === "map") drawMap();
  if (name === "genplan") GENPLAN.open(); else GENPLAN.close();
  if (name === "settings") renderSettings();
  if (name === "mods" && window.MODS) MODS.load();
  if (name === "claude" && window.CLAUDEACC) CLAUDEACC.load();
  if (name === "spend" && typeof SPEND !== "undefined") SPEND.onTab();
  if (name === "overview") CAL.render();
  if (name === "chat") CHAT.onTab();
  if (name === "overview") CHAT.card(true);
  if ((name === "people" || name === "summary") && PPL && S) PPL.render();
  if (name === "overseer" && S) renderOverseer();
  if ((name === "village" || name === "people") && S) renderVillage();      // доска деревни рисуется только там, где видна
  if (SEC.has("world")) renderMapMode();
}
$("nav").onclick = e => { const b = e.target.closest("[data-group]"); if (b) showTab(NAV.last[b.dataset.group] || GROUPS[b.dataset.group][0], true); };
$("subnav").onclick = e => { const b = e.target.closest("[data-tab]"); if (b) showTab(b.dataset.tab, true); };

// Панели внутри карточки: [data-panes=имя] с кнопками [data-pane=id] и телами [data-pane-body=id]; выбор помнится.
function setPane(group, id) {
  const box = document.querySelector(`[data-panes="${group}"]`);
  if (!box) return;
  const own = sel => [...box.querySelectorAll(sel)].filter(el => el.closest("[data-panes]") === box);
  const bodies = own("[data-pane-body]"), ids = bodies.map(b => b.dataset.paneBody);
  if (!ids.includes(id)) id = ids[0];
  for (const b of own("[data-pane]")) b.classList.toggle("on", b.dataset.pane === id);
  for (const b of bodies) b.classList.toggle("hide", b.dataset.paneBody !== id);
  try { localStorage.setItem("pane:" + group, id); } catch (e) {}
  box.dispatchEvent(new CustomEvent("pane", { detail: id }));
}
function initPanes() {
  for (const box of document.querySelectorAll("[data-panes]")) {
    let id = null;
    try { id = localStorage.getItem("pane:" + box.dataset.panes); } catch (e) {}
    setPane(box.dataset.panes, id);
  }
}
document.addEventListener("click", e => {
  const t = e.target.closest("[data-pane]"), box = t && t.closest("[data-panes]");
  if (box) setPane(box.dataset.panes, t.dataset.pane);
});

// «💬 Написать»: вкладка «Чат» с этим ботом в «Кому» (модуль чата сам запомнит выбор и поставит курсор в поле)
function talkTo(id) {
  try { localStorage.setItem("chatTo", String(id)); } catch (e) {}
  const s = $("chatTo");
  if ([...s.options].some(o => o.value === String(id))) s.value = String(id);
  showTab("chat");
  if (s.onchange) s.onchange();
}
document.addEventListener("click", e => { const t = e.target.closest("[data-talkto]"); if (t) talkTo(+t.dataset.talkto); });

// Кнопки-заместители: data-srv="Restart" нажимает настоящую #bRestart в «Сервер → Управление» — с тем же подтверждением и задержкой.
document.addEventListener("click", e => {
  const x = e.target.closest("[data-srv]");
  if (x) { const r = $("b" + x.dataset.srv); if (r && !r.disabled) r.click(); }
});
document.addEventListener("click", e => { const x = e.target.closest("[data-play]"); if (x && !x.disabled) act("play"); });
function renderNav() {
  $("hdStart").classList.toggle("hide", S.status !== "stopped");
  $("hdKill").classList.toggle("hide", $("bKill").classList.contains("hide"));
  for (const x of document.querySelectorAll("[data-srv]")) { const r = $("b" + x.dataset.srv); if (r) x.disabled = r.disabled; }
}

// ---------- боты-компаньоны (мод ClaudeBot) ----------
// Сервер пишет состояние каждого бота в его файл; в панели боты выглядят как игроки с пометкой «НПС».
// Список ботов (и тех, кого сейчас нет в мире) — S.bots, их записи в мире — S.npcs, агенты — S.brains.
const NPC_DO = { goto: "идёт", come: "идёт к человеку", follow: "идёт следом", wait: "ждёт", pickup: "подбирает вещи",
  give: "отдаёт вещь", drop: "бросает вещь", fetch: "ищет инструмент", equip: "берёт в руку", unequip: "убирает из рук",
  store: "кладёт в сундук", take: "берёт из сундука", chop: "рубит дерево", till: "пашет землю", smith: "кует",
  mow: "косит", strip: "обрывает листву", plant: "сажает деревья", mine: "добывает камень", dig: "копает", build: "строит",
  lay: "раскладывает", pan: "промывает песок", campfire: "разводит костёр", roast: "жарит еду", meal: "варит", smelt: "плавит металл",
  form: "лепит из глины", clay: "лепит из глины", kiln: "обжигает глину", climb: "лезет по лестнице", eat: "ест", craft: "мастерит",
  wear: "надевает рюкзак", stash: "убирает инструменты", hang: "вешает инструменты", spawnpoint: "ставит точку возрождения",
  home: "возвращается в свою зону", feed: "кормит животных" };
function npcDoing(n) {
  if (n.task) { const v = n.task.split(" ")[0]; return NPC_DO[v] || DO_MORE[v] || "занят делом"; }
  return n.idle === "stroll" ? "гуляет" : n.idle === "hold" ? "ждёт на месте" : "без дела";
}
// Цвета строк ботов в чате (как в моде): свой у каждого, игроки — как в игре.
const BOT_COLORS = ["#7fd3ff", "#f59bd4", "#b5f27a", "#ffb86b", "#ffe66d", "#a78bfa", "#6ee7c8", "#ff8a80"];
function botColor(id) { const b = (S.bots || []).find(b => b.id === id); return (b && b.color) || "#7aa2d6"; }
const npcOf = id => (S.npcs || []).find(n => n.botId === id) || null;
const botOf = id => (S.bots || []).find(b => b.id === id) || null;
const selBot = () => M.sel && M.sel.startsWith("npc:") ? +M.sel.slice(4) : null;
// Строка о погибшем насовсем (b.dead — запись claudebots/N/dead.json): причина, место, время.
function deadWords(b) {
  const x = b.dead || {}, sp = spawn(), p = x.pos;
  const where = p ? `X ${Math.floor(p[0] - sp[0])} · Y ${Math.floor(p[1])} · Z ${Math.floor(p[2] - sp[1])}` : "место неизвестно";
  return { cause: x.cause || "причина неизвестна", where, when: x.t ? when(x.t) : "—", date: x.date || "", village: x.villageName || "" };
}
function setPick(p) {           // режим «выберите точку на карте»: {note, cb(x, z)} — перенос игрока, точка «Мира сейчас»
  M.pick = p || null;
  if (M.pick) { M.place = false; if (M.zone) setZone(null); }
  $("map").classList.toggle("place", !!M.pick || M.place || !!M.zone);
  if (SEC.has("world")) { if (S) renderMapMeta(); renderMapMode(); }
}
function setPlace(on, bot) {    // режим «поставить бота щелчком по карте»
  M.place = !!on && !!(S && S.npcMod);
  if (M.place) {
    M.pick = null;
    const away = (S.bots || []).find(b => !b.inWorld && !b.removing && !b.dead);
    M.placeBot = bot ?? selBot() ?? (away ? away.id : (S.bots && S.bots[0] ? S.bots[0].id : 1));
  }
  $("map").classList.toggle("place", M.place);
  if (S && SEC.has("world")) renderMapMeta();
}

function setZone(z) {           // режим «зона прогулок»: два щелчка по карте — два угла
  M.zone = z;
  if (z) M.place = false;
  $("map").classList.toggle("place", !!z || M.place);
  if (SEC.has("world")) { if (S) renderMapMeta(); drawMap(); }
}

// ---------- деревня ботов: доска с ролями, нуждами и участками (claudebots/village.json) ----------
// Места ботов: база игрока (соседи, не деревня) и деревни, у каждой своя доска. VPLACE — выбранное место (null — база).
let VPLACE = (() => { try { const v = localStorage.getItem("vilPlace"); return v && v !== "base" ? +v : null; } catch (e) { return null; } })();
// Место «не в деревне»: база игрока, а в мире без неё (village.py has_base, 21.10: в лаборатории базы нет) — «без деревни».
function baseless(V) { const b = vilPlaces(V).find(p => p.id == null); return !!(b && b.hasBase === false); }
// Одно имя месту вне деревни — «без деревни» (28.11, обзор № 8: было «база игрока» и «без деревни» для одного места);
// чем оно на этом сервере (соседи у базы игрока или сами по себе) — в подсказке, baseTip.
function baseName(V, cap) { return cap ? "Без деревни" : "без деревни"; }
function baseTip(V) { return baseless(V) ? "Без деревни — живут сами по себе" : "Без деревни — соседи у базы игрока: живут у вас, не деревня"; }
function vilPlaces(V) {       // [{id: null|N, kind, name, center, needs, plots, stores, targets, style, log}]
  if (!V) return [];
  if (V.places) return V.places;
  // панель старше деревень: одна доска (база) и, если было отмечено место, деревня 1 в его середине
  const base = { id: null, kind: "base", name: "без деревни", needs: V.needs || [], plots: V.plots || [], stores: V.stores || [],
                 targets: V.targets || {}, style: V.style, log: V.log || [] };
  const o = V.center || V.area, c = V.center ? V.center.pos
    : V.area ? [Math.floor((V.area.area[0] + V.area.area[2]) / 2), Math.floor((V.area.area[1] + V.area.area[3]) / 2)] : null;
  return c ? [base, { id: 1, kind: "village", name: o.name || "Деревня", center: c, needs: [], plots: [], stores: [], targets: {}, log: [] }] : [base];
}

// ---------- вкладка «Жители» (claudebot/mind.py) ----------
// Сверху полоса жителей (портрет, настроение, чем занят и по чьему слову), под ней окно осмотра с вкладками «Нужды»,
// «Характер», «Снаряжение», «Отношения», «Журнал»; отдельно таблицы «Работы» (приоритеты видов работ, щелчок — по кругу)
// и «Расписание» (24 часа, раскраска кистью).
const DO_MORE = { sleep: "спит", rest: "сидит у огня", seq: "занят делом", forage: "собирает еду", knap: "откалывает кремень",
  road: "мостит дорожку", scout: "ходит на разведку", survey: "осматривается", sign: "ставит табличку", beam: "ставит балки",
  charcoal: "жжёт уголь", grind: "мелет зерно", bake: "печёт", dough: "месит тесто", water: "набирает воду", quench: "закаляет",
  temper: "отпускает металл", look: "смотрит", emote: "жестикулирует", tell: "говорит", say: "говорит", roots: "копает корни",
  cook: "готовит", putaway: "убирает на склад", restock: "берёт со склада", stones: "собирает камни", flint: "ищет кремень",
  hay: "косит траву", woodcut: "рубит лес", firewood: "колет дрова", digclay: "копает глину", sow: "сеет", harvest: "собирает урожай",
  oredig: "копает руду", ores: "собирает руду", tool: "мастерит инструмент", construct: "строит", site: "выбирает место" };
const WHO = { r: "распорядок", a: "агент", c: "Claude", p: "админ", d: "сделка", m: "характер" };
const ACT_ICON = { sleep: "💤", rest: "🔥", idle: "🚶", work: "⚒", away: "·" };
function activityOf(id) {          // чем житель занят сейчас и по чьему слову (id приказа: r — распорядок, a — агент…)
  const n = npcOf(+id), m = (S.minds || {})[String(id)];
  const r = (((S.brains || {}).bots || {})[String(id)] || {}).routine;
  if (!n) return { icon: "·", text: "не в мире", who: "" };
  const [verb = "", oid = ""] = (n.task || "").split(" ");
  const text = verb ? (oid[0] === "r" && r && r.job ? r.job : NPC_DO[verb] || DO_MORE[verb] || "занят делом") : npcDoing(n);
  const a0 = S.mindAct ? S.mindAct[String(id)] : m && m.activity;     // mindAct — когда полного характера на вкладке нет
  const act = a0 ? a0 : verb === "sleep" ? "sleep" : verb === "rest" ? "rest" : verb ? "work" : "idle";
  return { icon: ACT_ICON[act] || "⚒", text: ruText(ruCoords(text)), who: WHO[oid[0]] || "" };
}

function placeOf(V, id) {     // где живёт бот: номер деревни или null (база игрока)
  const vid = (((V && V.members) || {})[String(id)] || {}).village;
  return vid != null && vilPlaces(V).some(p => p.id === vid) ? vid : null;
}
function placeOpts(V, sel, long) {
  return vilPlaces(V).map(p => `<option value="${p.id ?? "base"}" ${p.id === sel ? "selected" : ""}>${p.id == null
    ? (p.hasBase === false ? (long ? "Без деревни — сам по себе" : "🌲 без деревни") : (long ? "Без деревни — сосед у базы игрока" : "🌲 без деревни")) : (long ? `Деревня «${esc(p.name)}» — житель` : "🏘 " + esc(p.name))}</option>`).join("");
}

// подписи кодов с доски: назначение участка, вид хранилища, материалы стиля (незнакомое — как есть)
const VIL_PURPOSE = { hut: "хижина", house: "дом", storehouse: "склад", cellar: "погреб", field: "поле", farm: "огород", garden: "огород",
  pen: "загон", kiln: "печь", workshop: "мастерская", grove: "роща", mine: "шахта", well: "колодец" };
const VIL_KIND = { chest: "сундук", crate: "ящик", storagevessel: "кувшин", stationarybasket: "корзина", trunk: "ларь", pile: "куча", wall: "у стены" };

// ---------- общая отрисовка ----------
function playerRow(name, meta, extra = "", cls = "") {
  return `<div class="player ${M.sel === name ? "sel" : ""} ${cls}" data-sel="${esc(name)}">
    ${avatar(name)}<div class="grow"><div class="name">${cls === "off" ? "" : `<span class="dot"></span>`}${esc(name)}</div>${meta}</div>${extra}</div>`;
}

function render() {
  const s = S, owned = s.owned, st = s.status, canCmd = s.canCmd;
  $("pill").className = "pill " + (st === "external" && canCmd ? "running" : st);
  $("stText").textContent = st === "external" ? (canCmd ? "Работает · через мод" : "Работает · только смотрю") : ST[st] || st;
  $("stOnline").textContent = s.online.length;
  $("stUp").textContent = s.started ? dur(s.now - s.started) : "—";
  $("stMem").textContent = s.mem ? (s.mem > 1024 ? (s.mem / 1024).toFixed(1) + " ГБ" : s.mem + " МБ") : "—";
  $("bStart").disabled = st !== "stopped";
  $("bStop").disabled = $("bRestart").disabled = !canCmd;
  $("bKill").classList.toggle("hide", !(st === "stopping" || (owned && st === "starting")));
  $("bnExternal").classList.toggle("hide", !(st === "external" && !canCmd));
  $("bnNotice").classList.toggle("hide", !s.notice);
  $("noticeText").textContent = s.notice;
  $("bnCountdown").classList.toggle("hide", !s.countdown);
  if (s.countdown) $("cdText").textContent =
    `${s.countdown.action === "restart" ? "Перезапуск" : "Выключение"} через ${dur(s.countdown.left)} — игроки предупреждены`;
  $("autoRestart").checked = s.autoRestart;
  $("startOnLaunch").checked = !!s.startOnLaunch;
  for (const el of document.querySelectorAll("[data-cmd], #fCmd button, #bSave")) el.disabled = !canCmd;
  $("bBackup").disabled = !(st === "stopped" || canCmd);
  $("bBackup").title = st === "stopped" ? "Скопировать файл мира в Backups" : "/genbackup — копия средствами игры";
  $("navOnline").textContent = s.online.length;
  $("navOnline").classList.toggle("hide", !s.online.length);
  const nobody = `<div class="empty">${st === "stopped" ? "Сервер выключен" : "Никого нет"}</div>`;
  const dis = canCmd ? "" : "disabled";

  if (M.place && !s.npcMod) setPlace(false);
  const ovq = s.overseer && s.overseer.available ? +s.overseer.queue || 0 : 0;     // задачи инженеру — на вкладке «Смотритель»
  $("navOvs").textContent = ovq;
  $("navOvs").classList.toggle("hide", !ovq);
  if (!M.sel && s.online.length) M.sel = s.online[0].name;
  // кто в беде (красное) — значок у «Жители» в меню; раньше считал «Обзор», теперь ядро: значок нужен и без него
  const botRed = attentionRows().filter(x => x.tone === "red" && x.npc).length;
  $("navNpc").textContent = botRed;
  $("navNpc").classList.toggle("hide", !botRed);
  if (SEC.has("chat")) CHAT.card();
  SEC.render({ s, st, owned, canCmd, nobody, dis });      // части вкладок — в их разделах (panel/*.js), только загруженных
  renderNav();
}

// ---------- Обзор: пульт (пакет 1) ----------
// Четыре части: «Сервер» (состояние и частые кнопки), «Требует внимания», «Кто в мире» (игроки и боты), мини-чат со строкой «сказать всем».
// Кнопки сервера — заместители data-srv: нажимают настоящие в «Сервер → Управление», с тем же подтверждением и задержкой.
function ovGen(b) {             // имя в родительном падеже: «агент Жданы», «у Тихона»
  const n = (b && b.name) || "жителя", l = n.slice(-1).toLowerCase(), p = n.slice(-2, -1).toLowerCase();
  if (l === "а") return n.slice(0, -1) + ("гкхжчшщ".includes(p) ? "и" : "ы");
  if (l === "я") return n.slice(0, -1) + "и";
  if (l === "й" || (l === "ь" && !b.female)) return n.slice(0, -1) + "я";
  if ("бвгджзклмнпрстфхцчшщ".includes(l) && !b.female) return n + "а";
  return n;
}
const ovPlural = (n, one, few, many) => n % 10 === 1 && n % 100 !== 11 ? one : n % 10 >= 2 && n % 10 <= 4 && (n % 100 < 10 || n % 100 >= 20) ? few : many;
// Что требует внимания: red — беда, amber — дело, grey — к сведению. С 17.10 этих строк нет на «Обзоре»: строки про жителей
// (npc) — в «НПС → Боты → Нужна помощь» и в карточке бота (bot — чья), красные из них — бейдж «НПС».
function attentionRows() {
  const s = S, st = s.status, up = st === "running" || st === "external", B = s.brains || {};
  const card = id => `<button class="small" data-pplopen="${id}" title="Карточка жителя">Карточка</button>`;
  const go = (t, label, tip) => `<button class="small" data-gotab="${t}"${tip ? ` title="${esc(tip)}"` : ""}>${label}</button>`;
  const newest = (s.backups || []).reduce((t, b) => Math.max(t, b.ts || 0), 0);
  const off = id => $(id).disabled ? " disabled" : "";
  const rows = [];
  // sub — подробность второй строкой (что не вышло у распорядка): в «Нужна помощь» видно, с чем помогать
  const row = (tone, ic, text, btn = "", npc = false, bot = null, sub = "") => rows.push({ tone, npc, bot, ic, text, h: `<div class="att ${tone}"><span class="ic">${ic}</span>`
    + `<span class="tx" title="${esc(text + (sub ? "\n" + sub : ""))}">${esc(ruCmd(ruText(ruCoords(text))))}${sub ? `<span class="sub">${esc(ruLog(sub).text)}</span>` : ""}</span>${btn}</div>` });
  const aside = [];
  // имена дел распорядка (restock-clay, kiln-take…) — по первому слову, по-русски; незнакомое — как есть
  const DEED = { forage: "сбор еды", roots: "корни", cook: "жарка", getfood: "еда со склада", want: "просьба", hay: "сухая трава",
    sticks: "палки", flint: "кремень", stones: "камни", digclay: "глина", clay: "глина", firewood: "дрова", woodcut: "рубка леса",
    wood: "брёвна", form: "лепка", kiln: "обжиг", vessel: "кувшин", cellar: "погреб", store: "склад", restock: "взять со склада",
    basket: "корзина", charpit: "угольная яма", bales: "снопы", campfire: "костёр", garden: "огород", hut: "хижина",
    tidy: "уборка сумки", room: "уборка сумки", give: "передача", pickup: "подобрать", torches: "факелы", torch: "факелы",
    sleep: "сон", rest: "ночь у костра", firestarter: "огниво", signpost: "указатель", style: "стиль", design: "чертёж",
    wear: "надеть", tool: "инструмент", craft: "крафт", smelt: "плавка", plant: "посадка", pan: "промывка", mold: "форма",
    haft: "рукоять", forge: "горн", copper: "медь", drop: "отмена просьбы", plaza: "площадь", yard: "двор", path: "дорожка",
    scout: "разведка", putaway: "на склад", sweep: "уборка у склада" };
  const deeds = list => [...new Set(list.map(k => DEED[String(k).split("-")[0]] || String(k)))].join(", ");
  for (const b of s.bots || []) {
    const n = npcOf(b.id), a = (B.bots || {})[String(b.id)] || {}, r = a.routine, f = b.female;
    if (n && n.alive === false) row("red", "💀", `${b.name} ${f ? "погибла" : "погиб"} — вернётся у точки возрождения`, card(b.id), true, b.id);
    else if (n && n.satMax && n.sat / n.satMax < 0.25) row("red", "🍖", `${b.name} ${f ? "голодна" : "голоден"}: ${Math.round(100 * n.sat / n.satMax)}%`, card(b.id), true, b.id);
    if (n && n.alive !== false && n.hpMax && n.hp / n.hpMax < 0.5) row("red", "❤", `${b.name} ${f ? "ранена" : "ранен"}: ${Math.round(n.hp)} из ${Math.round(n.hpMax)}`, card(b.id), true, b.id);
    if (b.removing) row("grey", "⏳", `${b.name} удаляется — исчезнет, когда загрузится ${f ? "её" : "его"} участок`, "", true, b.id);
    if (B.on && a.state === "error") row("red", "🧠", `Агент ${ovGen(b)}: последний ход не удался`, card(b.id), true, b.id, a.error ? String(a.error).slice(0, 300) : "");
    if (B.on && a.state === "limit") row("grey", "🧠", `Агент ${ovGen(b)} отдыхает: много ходов за час`, "", true, b.id);
    if (r && r.paused) row("red", "📋", `У ${ovGen(b)} распорядок ${r.on === false ? "выключен" : "на паузе"}`, card(b.id), true, b.id,
      r.last ? "последнее: " + String(r.last).slice(0, 300) : "");
    if (r && r.aside && r.aside.length) aside.push(`${b.name} — ${deeds(r.aside)}`);
  }
  if (aside.length) row("grey", "📋", "Отложено: " + aside.join("; "), "", true);
  const L = s.life;
  if (L && L.available) {        // «Деревня живёт»: шаг, который раз за разом не выходит (у живущих мест)
    for (const [id, x] of Object.entries(L.bots || {})) if (x.want && x.want.state === "live" && x.fail)
      row("amber", "🌿", `${((L.places || {})[x.place] || {}).name || "Деревня"} живёт: ${x.name} — не вышло: ${x.fail}`, card(+id), true, +id);
    if (L.on === true && L.flags && !L.flags.brains) row("grey", "🌿", "Деревня живёт, но агенты выключены — жители работают только распорядком", "", true);
  }
  const C = s.costs, over = C && C.budget && C.budget.over;
  if (over) row("amber", "💰", `Агенты дошли до потолка расхода ${over === "hour" ? "за час" : "за сутки"} — отвечают только игрокам`,
    `<button class="small" data-gotab="spend" title="Жители → Расход">Расход</button>`, true);
  if (B.on && B.asleep) row("grey", "🧠", "Сервер выключен — агенты и смотритель спят и не тратят подписку; проснутся вместе с сервером", "", true);
  if (B.on && B.cli === false) row("red", "🧠", "Консольный Claude не найден — агентам нечем думать", go("people", "Жители"), true);
  else if (B.on && B.loggedIn === false) row("red", "🧠", "Консольный Claude не вошёл в аккаунт", go("people", "Жители"), true);
  if (up && !s.npcMod) row("red", "🤖", "Мод жителей не отвечает — жители не слышат приказы", go("console", "Консоль", "Лог сервера: там видно, почему мод не загрузился"), true);
  if (up && !(s.mod && s.mod.ok)) row("red", "🔌", "Мод claudebot не отвечает — нет вещей игроков и переноса", go("server", "Управление"));
  const wait = waitingRestart().length + (SET && SET.pending ? SET.pending.length : 0);
  if (wait) row("amber", "⚙", `${wait} ${ovPlural(wait, "настройка ждёт", "настройки ждут", "настроек ждут")} перезапуска сервера`, go("settings", "Настройки"));
  const tl = +$("navTl").textContent || 0;
  if (tl) row("amber", "🌀", `Телепорты с временными названиями: ${tl}`, go("tl", "Назвать", "Мир → Телепорты"));
  if (!newest) row("grey", "💾", "Копий мира ещё нет", `<button class="small" data-srv="Backup"${off("bBackup")}>Сделать копию</button>`);
  else if (s.now - newest > 86400) row("grey", "💾", `Последняя копия мира — ${when(newest)}`, `<button class="small" data-srv="Backup"${off("bBackup")}>Сделать копию</button>`);
  const needs = vilPlaces(s.village).map(p => [p.kind === "base" ? "база" : p.name, (p.needs || []).filter(x => !x.done).length]).filter(x => x[1]);
  const nAll = needs.reduce((t, x) => t + x[1], 0);
  if (nAll) row("grey", "📝", `Открытых нужд: ${nAll} (${needs.map(x => x[0] + " — " + x[1]).join(", ")})`, go("village", "Поселения", "Жители → Поселения: нужды жителей"), true);
  const order = { red: 0, amber: 1, grey: 2 };
  rows.sort((a, b) => order[a.tone] - order[b.tone]);
  return rows;
}
let drag = null, over = null;
function redraw() { if (!M.raf && SEC.has("world")) M.raf = requestAnimationFrame(() => { M.raf = 0; drawMap(); }); }
function selectPlayer(name, center) {
  M.sel = name;
  const p = name && liveOf(name);
  if (p && center) { M.x = p.x; M.z = p.z; if (M.scale < 1) M.scale = 1; }
  if (S) render();
}

// ---------- настройки мира и сервера ----------
// Список настроек, их русские названия, описания и варианты мод берёт из самой игры (как на экране создания мира).
let SET = null, setCat = "main", setQuery = "", setAt = null, setMode = undefined, setStatus = undefined;
try { setCat = localStorage.getItem("setCat") || "main"; } catch (e) {}      // раздел помнится; незнакомый станет «Главным» в renderSettings
const MAIN_WORLD = ["playerlives", "deathPunishment", "droppedItemsTimer", "allowMap", "colorAccurateWorldmap", "allowCoordinateHud",
                    "creatureHostility", "temporalStability", "temporalStorms", "spawnRadius"];
const SERVER_ROWS = [
  ["ServerName", "Название сервера", "text", "Как сервер называется в списке серверов."],
  ["WelcomeMessage", "Приветствие", "text", "Сообщение в чат, когда игрок заходит. {0} заменяется на его имя."],
  ["MaxClients", "Сколько игроков одновременно", "int", "Больше этого числа на сервер не зайдёт."],
  ["Password", "Пароль на вход", "password", "Сам пароль панель не показывает — только задан он или нет."],
  ["WhitelistMode", "Белый список", "whitelist", "Если включён, зайти могут только игроки из белого списка (команда /whitelist)."],
  ["AllowPvP", "PvP — бои между игроками", "bool", "Могут ли игроки наносить урон друг другу."],
  ["EntitySpawning", "Появление существ", "bool", "Появляются ли со временем новые животные и монстры."],
  ["PassTimeWhenEmpty", "Время идёт без игроков", "bool", "Идёт ли время (растения, сезоны, порча еды), когда на сервере никого нет."],
  ["KickClientsAfterAfkSeconds", "Выкидывать за бездействие", "afk", "Игроков, которые долго ничего не делают, сервер отключает."],
  ["MaxChunkRadius", "Дальность загрузки мира", "radius", "Как далеко вокруг игроков сервер держит мир загруженным. Меньше — легче компьютеру."],
];
const AFK = [[0, "никогда"], [300, "через 5 минут"], [600, "через 10 минут"], [900, "через 15 минут"], [1800, "через 30 минут"], [3600, "через час"]];
const RADIUS = [4, 6, 8, 10, 12, 14, 16, 20, 24, 32];
const WL = [["off", "Выключен"], ["on", "Включён"], ["default", "Как решит игра"]];

const norm = v => v === true ? "true" : v === false ? "false" : v == null ? "" : String(v);
const plain = t => String(t || "").replace(/<[^>]+>/g, "");
function attr(code) { return SET && SET.defs.attrs.find(a => a.code === code); }
function pendingOf(kind, key) { const p = SET && SET.pending.find(x => x.kind === kind && x.key === key); return p ? p.value : undefined; }
function wcValue(a) {               // что стоит сейчас (с учётом отложенного до запуска)
  const q = pendingOf("world", a.code);
  if (q !== undefined) return q;
  return norm(a.code in SET.current ? SET.current[a.code] : a.def);
}
function wcActive(a) { return norm(a.code in SET.active ? SET.active[a.code] : a.def); }
function optName(a, v) {
  if (a.type === "Bool") return v === "true" ? "Вкл." : "Выкл.";
  const i = (a.values || []).indexOf(v);
  return i >= 0 ? a.names[i] : v;
}
function waitingRestart() {         // изменено на работающем сервере, но ещё не действует
  if (!SET || SET.mode !== "live") return [];
  return SET.defs.attrs.filter(a => norm(a.code in SET.current ? SET.current[a.code] : a.def) !== wcActive(a));
}

async function loadSettings() {
  try { SET = await fetch("/api/settings").then(r => r.json()); } catch (e) { return; }
  htmlCache.setList = htmlCache.setNav = null;     // после неудачной правки вернуть элементы к настоящим значениям
  settingsBadge();
  if (SEC.has("srv")) renderSettings();
}
// Значок у «Сервер» в меню: сколько настроек ждут перезапуска или запуска сервера
function settingsBadge() {
  if (!SET) return;
  const wait = waitingRestart(), pend = SET.pending.length;
  $("navSettings").textContent = wait.length + pend;
  $("navSettings").classList.toggle("hide", !(wait.length + pend));
}
$("mCancel").onclick = () => $("modal").classList.add("hide");
function lifeWho(L) { return Object.entries((L && L.bots) || {}).map(([id, x]) => Object.assign({ id: +id }, x)); }
function lifePlaces(L) { return Object.entries((L && L.places) || {}).map(([key, p]) => Object.assign({ key }, p)); }
const textOf = v => v == null ? "" : Array.isArray(v) ? v.map(textOf).filter(Boolean).join(", ")
  : typeof v === "object" ? (v.action ? [v.bot ? v.bot + ":" : "", v.action, v.why ? "— " + v.why : ""].filter(Boolean).join(" ")
    : String(v.title || v.text || v.summary || v.name || JSON.stringify(v))) : String(v);
const qOpen = x => (x.state || "open") !== "resolved";       // смотритель закрывает задачу состоянием resolved
function tsOf(v) { const n = typeof v === "number" ? v : Date.parse(v) / 1000; return Number.isFinite(n) && n > 0 ? n : null; }
function engineerLine(foot) {       // «Обзор»: одна строка об инженере-конвейере (17.10: чинит ли сейчас и что), ведёт на «Смотритель»
  const e = S.engineer;
  if (!e || !e.available) return "";
  const c = e.current, now = S.now || Date.now() / 1000, nx = tsOf(e.nextAt), since = c && tsOf(c.since);
  let what, tip;
  if (!e.on) {
    what = `<b>на паузе</b>${e.busy ? " · доделывает" + (c ? " " + esc(c.id) : "") : ""}`;
    tip = `Инженер-конвейер на паузе: новых задач не берёт${e.busy ? "; начатый прогон" + (c ? " " + c.id : "") + " доделает" : ""}. ▶ — продолжить`;
  } else if (e.busy) {
    what = `<b>чинит${c ? " " + esc(c.id) : ""}</b>${c && c.title ? " «" + esc(textOf(c.title)) + "»" : ""}${since ? " · " + esc(dur(now - since)) : ""}`;
    tip = `Инженер-конвейер работает: ${c ? c.id + " — " + textOf(c.title) : "задача не определена"}${since ? "; начал в " + hm(since) : ""}`
      + `${e.branch ? "; ветка " + e.branch : ""}${e.files && e.files.length ? "; меняет " + e.files.join(", ") : ""}`;
  } else {
    what = `<b>ждёт</b>${e.next ? " · следующая " + esc(e.next.id) + (nx && nx > now ? " в " + esc(hm(nx)) : " — вот-вот") : " · брать нечего"}`;
    tip = `Инженер-конвейер сейчас ничего не правит${nx && nx > now ? "; пауза после прогона до " + hm(nx) : ""}${e.next ? "; следующей возьмёт " + e.next.id + " — " + textOf(e.next.title) : ""}`;
  }
  const btn = (e.on ? `<button class="small plain" data-engon="0" title="Поставить инженера на паузу: новых задач не возьмёт, начатый прогон доделает">⏸</button>`
      : `<button class="small plain" data-engon="1" title="Снять инженера с паузы">▶</button>`)
    + `<button class="small plain" data-gotab="overseer" title="Жители → Смотритель: что чинит инженер, его прогоны и очередь">Инженер →</button>`;
  if (foot) return `<span class="meta" title="${esc(tip)}">🛠 инженер: ${what}</span>` + btn;      // подвал «Кто в мире»
  return `<div class="costline" title="${esc(tip)}"><span>🛠 Инженер: ${what}</span>${btn}</div>`;
}

// ---------- опрос панели ----------
// 28.11 (docs/panel-ux-review-2026-11-28.md № 1): состояние лёгкое — тяжёлые части (доска деревни, заказы с чертежами,
// журналы деревень, зоны, характер, список ботов, «Жизнь») приходят отдельно, /api/part, и только когда сменилась их
// версия. Часть просим, только если её показывает открытая вкладка ("*" — нужна везде). В S они кладутся так же, как
// раньше (S.village с zones, у мест projects и log; S.minds, S.bots, S.life) — рисующий код ничего не заметил.
const PARTS = {
  views: { village: "*", bots: "*", life: "*", projects: ["village"], vlog: ["village"], zones: ["map", "village"], minds: ["people", "summary", "village"] },
  have: {},             // имя -> {v: версия, data}
  want() { return Object.keys(this.views).filter(n => this.views[n] === "*" || this.views[n].includes(tab)); },
  async sync(s) {
    const old = Object.entries(s.parts || {}).filter(([n, v]) => !this.have[n] || this.have[n].v !== v);
    await Promise.all(old.map(async ([n, v]) => {
      const r = await fetch(`/api/part?name=${n}&v=${v}`);
      if (r.ok) this.have[n] = await r.json();
    }));
  },
  apply(s) {
    if (!s.parts) return;           // сервер панели старый: всё уже в ответе
    const h = n => this.have[n] ? this.have[n].data : undefined;
    s.bots = h("bots") || []; s.life = h("life"); s.minds = h("minds");
    const V = h("village"), P = h("projects") || {}, L = h("vlog") || {};
    s.village = V && { ...V, zones: h("zones") || [], places: (V.places || []).map(p => {
      const k = p.id == null ? "base" : String(p.id);
      return { ...p, projects: P[k] || [], log: L[k] || [] };
    }) };
  },
};
async function pollOnce() {
  try {
    const resp = await fetch("/api/state?since=" + seq + "&want=" + PARTS.want().join(","));
    if (resp.status === 503) {      // выбран другой сервер, его панель ещё запускается (несколько серверов, 10.11)
      $("stText").textContent = "Панель сервера запускается…"; $("pill").className = "pill starting"; return;
    }
    const s = await resp.json();
    if (s.seq < seq) { seq = 0; return pollOnce(); }
    if (BUILD === null) BUILD = s.build;
    else if (s.build !== BUILD && !drag) { location.reload(); return; }   // панель обновили — берём новую страницу
    await PARTS.sync(s);
    PARTS.apply(s);
    S = s;
    STALE.check(s);
    if (s.console.length) {
      const first = seq === 0;
      lines.push(...s.console);
      if (lines.length > 1500) lines = lines.slice(-1500);
      if (SEC.has("srv")) renderConsole(first ? null : s.console);
      seq = s.seq;
    }
    render();
    if (SEC.has("chat")) CHAT.poll();      // чат догружается своими порциями (/api/chat)
    if (SEC.has("world")) {
      TLX.tick();       // телепорты перечитываем раз в пару минут, пока их видно
      if (PRX) PRX.tick();      // замеры шахтёра — раз в минуту, пока слой включён
      if (VNX) VNX.tick();
      if (RDX) RDX.tick();
    }
    // настройки перечитываем, когда их обновил мод или поменялся режим работы с ними
    if (s.settingsAt !== setAt || s.settingsMode !== setMode || s.status !== setStatus) {
      setAt = s.settingsAt; setMode = s.settingsMode; setStatus = s.status;
      loadSettings();
    }
  } catch (e) {
    $("stText").textContent = "Панель не отвечает";
    $("pill").className = "pill";
  }
}
// Опрос не накладывается: новый уходит, когда вернулся прежний (раньше на «Тест-100» они копились до 15 с). poll()
// во время опроса (после действия, при смене вкладки) не шлёт второй параллельно, а повторяет опрос сразу после текущего.
let pollP = null, pollMore = false, pollT = 0;
function poll() {
  if (pollP) { pollMore = true; return pollP; }
  pollP = (async () => { try { do { pollMore = false; await pollOnce(); } while (pollMore); } finally { pollP = null; } })();
  return pollP;
}
// Окно свёрнуто или вкладка браузера не на виду — не опрашиваем; вернулись — сразу опрос.
function pollLoop() {
  clearTimeout(pollT);
  if (document.hidden) return;
  poll().finally(() => { clearTimeout(pollT); if (!document.hidden) pollT = setTimeout(pollLoop, 2000); });
}
document.addEventListener("visibilitychange", () => { if (!document.hidden) pollLoop(); else clearTimeout(pollT); });

// ---------- действия ----------
$("bStart").onclick = () => act("start");
$("bStop").onclick = async () => {
  const d = +$("delay").value;
  if (await ask(d ? `Выключить сервер через ${dur(d)}? Игроки получат предупреждение.` : "Выключить сервер сейчас?", { danger: true, yes: "Выключить" })) act("stop", {delay: d});
};
$("bRestart").onclick = async () => {
  const d = +$("delay").value;
  if (await ask(`Перезапустить сервер${d ? " через " + dur(d) : " сейчас"}?`, { danger: true, yes: "Перезапустить" })) act("restart", {delay: d});
};
$("bKill").onclick = async () => await ask("Убить процесс сервера? Несохранённые изменения мира пропадут.", { danger: true, yes: "Убить процесс" }) && act("kill");
$("bCancel").onclick = () => act("cancel");
$("bDismiss").onclick = () => act("dismiss");
$("bBackup").onclick = () => act("backup").then(ok => ok && toast("Копия запущена", true));
$("bSave").onclick = () => act("save");
$("autoRestart").onchange = e => act("autorestart", {on: e.target.checked});
$("startOnLaunch").onchange = e => act("startonlaunch", {on: e.target.checked});
document.addEventListener("click", e => {      // «Название, пароль, белый список →» — Настройки на нужном разделе
  const g = e.target.closest("[data-setgo]");
  if (!g) return;
  setCat = g.dataset.setgo; setQuery = ""; htmlCache.setNav = null;
  try { localStorage.setItem("setCat", setCat); } catch (err) {}
  showTab("settings", true);
  $("setList").scrollTop = 0;
});
document.addEventListener("click", async e => {
  const b = e.target.closest("button");
  if (b) {
    const d = b.dataset;
    if (d.cmd) act("cmd", {text: d.cmd});
    if (d.open) act("open", {what: d.open});
    if (d.kick) { const r = await askText(`Кикнуть ${d.kick}? Причина:`, "", { yes: "Кикнуть" }); if (r !== null) act("kick", {name: d.kick, reason: r}); }
    if (d.ban) { const r = await askText(`ЗАБАНИТЬ ${d.ban}? Причина:`, "", { danger: true, yes: "Забанить" }); if (r !== null) act("ban", {name: d.ban, reason: r}); }
    if (d.inv) { selectPlayer(d.inv); showTab("players"); }
    if (d.onmap) { $("follow").checked = true; showTab("map"); selectPlayer(d.onmap, true); }
    const bn = id => (botOf(+id) || {}).name || "жителя";
    if (d.npcplace !== undefined) { $("follow").checked = false; showTab("map"); setPlace(true, d.npcplace ? +d.npcplace : undefined); }
    if (d.tpplayer) {
      const who = d.tpplayer;
      $("follow").checked = false; showTab("map");
      setPick({ note: `Щёлкните по карте, куда перенести игрока ${who}.`, cb: (x, z) => act("tpplayer", { name: who, x, z }) });
    }
    if (d.deathtp) act("deathtp", { name: d.deathtp });       // к месту последней смерти (сохранение мира, ~7 с)
    if (d.calpt) { CAL.select(d.calpt); }
    if (d.calptdel && await ask("Убрать эту точку из «Мира сейчас»?")) { if (CAL.sel() === d.calptdel) CAL.select("home"); act("calpoint", { op: "remove", id: d.calptdel }); }
    if (d.calptren) {
      const p = (S.calPoints || []).find(x => x.id === d.calptren), nm = p && await askText("Название точки:", p.name);
      if (nm && nm.trim()) act("calpoint", { op: "rename", id: d.calptren, name: nm.trim() });
    }
    if (d.calptadd !== undefined) {
      const nm = await askText("Название новой точки (например, «Деревня» или «Шахта»). Потом щёлкните по карте, где она.", "");
      if (nm !== null) {
        $("follow").checked = false; showTab("map");
        setPick({ note: `Щёлкните по карте, где точка «${nm.trim() || "без названия"}».`,
          cb: (x, z) => act("calpoint", { op: "add", name: nm.trim(), x, z }).then(ok => { if (ok) { CAL.select("newest"); showTab("overview", true); } }) });
      }
    }
    if (d.npcstop !== undefined) act("npc", { op: "stop", bot: +d.npcstop || 1 });
    if (d.npcremove !== undefined && await ask(`Убрать «${bn(d.npcremove)}» из мира? Вещи, одежда и рюкзаки останутся при нём, а сам житель — в списке: когда его поставят снова, всё будет при нём.`, { danger: true, yes: "Убрать из мира" }))
      act("npc", { op: "remove", bot: +d.npcremove || 1 });
    if (d.botnew !== undefined) openBotDlg(null);
    if (d.vilneeddone !== undefined) act("village", { op: "needdone", id: +d.vilneeddone });
    const curV = S ? vilPlaces(S.village).find(p => p.id === VPLACE && p.id != null) : null;
    if (d.vilplace !== undefined) {
      VPLACE = d.vilplace === "base" ? null : +d.vilplace;
      try { localStorage.setItem("vilPlace", d.vilplace); } catch (e) { }
      renderVillage(); redraw();
    }
    if (d.vilnew !== undefined) {         // название и цель — в окне, потом центр щелчком по карте
      vilDialog("Новая деревня", [
        { id: "nvName", label: "Название", value: "Деревня " + vilPlaces(S.village).length, max: 40 },
        { id: "nvPurpose", label: "Цель деревни — зачем её основали (можно оставить пустым): её читают жители и смотритель", ph: PURPOSE_HINT, max: 300 },
      ], "Дальше: центр на карте", v => {
        if (!v.nvName) { toast("Нужно название"); return false; }
        $("follow").checked = false; showTab("map"); setZone({ village: true, newName: v.nvName, purpose: v.nvPurpose });
      });
    }
    if (d.vilarea !== undefined && curV) { $("follow").checked = false; showTab("map"); setZone({ village: true, vid: curV.id }); }
    if (d.vilrename !== undefined && curV) {
      const n = await askText("Новое название деревни", curV.name);
      if (n != null && n.trim()) act("village", { op: "rename", place: curV.id, name: n.trim() });
    }
    if (d.vilareaclear !== undefined && curV && await ask(`Убрать деревню «${curV.name}» с доски? Её нужды, участки и склады с доски пропадут; постройки в мире останутся. В ней не должно быть жителей.`, { danger: true, yes: "Убрать" }))
      act("village", { op: "removevillage", place: curV.id });
    if (d.vilareaon !== undefined && curV) {
      const c = curV.center;
      $("follow").checked = false; showTab("map"); M.x = c[0] + 0.5; M.z = c[1] + 0.5; if (M.scale < 1) M.scale = 1; redraw();
    }
    if (d.vilunplot !== undefined && await ask("Освободить участок? Житель, который его занял, сможет занять другой.")) act("village", { op: "unplot", id: +d.vilunplot });
    if (d.vilonmap !== undefined) {
      const p = vilPlaces(S.village).flatMap(v => v.plots || []).find(p => p.id === +d.vilonmap);
      if (p) { $("follow").checked = false; showTab("map"); M.x = (p.area[0] + p.area[2] + 1) / 2; M.z = (p.area[1] + p.area[3] + 1) / 2; if (M.scale < 1) M.scale = 1; redraw(); }
    }
    if (d.botzone !== undefined) { $("follow").checked = false; showTab("map"); setZone({ bot: +d.botzone, a: null }); }
    if (d.botzoneclear !== undefined) act("npc", { op: "set", bot: +d.botzoneclear, zone: "none" });
    if (d.botwander !== undefined) act("npc", { op: "set", bot: +d.botwander, wander: d.on === "1" });
    if (d.botcolor !== undefined) act("npc", { op: "set", bot: +d.botcolor, color: d.col });
    if (d.botedit !== undefined) openBotDlg(+d.botedit);
    if (d.botdel !== undefined && await ask(`Удалить жителя «${bn(d.botdel)}» насовсем? Он исчезнет из мира и из списка, его вещи останутся на земле (если он убран из мира — там, где был в последний раз).`, { danger: true, yes: "Удалить" }))
      act("npc", { op: "delete", bot: +d.botdel });
    if (d.brains !== undefined) {
      if (d.brains === "1" && !await ask("Включить агентов? У каждого жителя с мозгом «агент» появится свой маленький Claude: он читает чат, отвечает и даёт жителю приказы. Агенты тратят лимиты вашей подписки Claude.")) return;
      act("npc", { op: "brains", on: d.brains === "1" });
    }
    if (d.minds !== undefined) {
      if (d.minds === "1" && !await ask("Включить характер жителей? Они будут спать и отдыхать по нуждам и расписанию (вздремнуть днём, вечер у костра, болтовня жестами), а агенты увидят настроение. Нейросеть на это не тратится.")) return;
      act("npc", { op: "minds", on: d.minds === "1" });
    }
    if (d.wary !== undefined) {
      if (d.wary === "1" && !await ask("Включить настороженность жителей на этом сервере? С чужими они станут сдержанны, просьбы игроков будут взвешивать и могут отказать, а вора, драчуна и того, кого не терпят, прогонят кулаками — соседи помогут. У места появления мира не дерутся."))
        return;
      act("npc", { op: "wary", on: d.wary === "1" });
      return;
    }
    if (d.permadeath !== undefined) {
      if (d.permadeath === "1" && !await ask("Включить пермасмерть? Погибший житель больше не возродится: тело останется лежать, вещи — на земле, агент больше не проснётся. Вернуть его сможет только админ кнопкой «Оживить» в карточке.", { danger: true, yes: "Включить" }))
        return;
      act("npc", { op: "permadeath", on: d.permadeath === "1" });
      return;
    }
    if (d.botrevive !== undefined) {
      if (await ask(`Оживить «${bn(d.botrevive)}»? Житель встанет там, где возрождается игрок (его точка возрождения или деревни) и вернётся в свою деревню. Запись о смерти сохранится.`))
        act("npc", { op: "revive", bot: +d.botrevive });
      return;
    }
    if (d.npchostile !== undefined) {
      if (d.npchostile === "1" && !await ask("Включить? Для мира жители станут игроками: звери и чудища будут нападать на них сами, а вокруг деревень появляться новые, ночью и в бурю тоже. Жители отбиваются сами, но могут погибнуть.")) return;
      act("npc", { op: "hostile", on: d.npchostile === "1" });
      return;
    }
    if (d.npchunger !== undefined) {
      const s = await askText("Расход еды всех жителей — множитель от 0,05 до 2 (1 — как у игрока, 0,25 — в 4 раза медленнее):", String(d.npchunger).replace(".", ","));
      if (s !== null && s.trim()) act("npc", { op: "hungerscale", value: s.trim().replace(",", ".") });
      return;
    }
    if (d.kick || d.ban || d.inv || d.onmap || d.npcplace !== undefined || d.npcstop !== undefined || d.npcremove !== undefined
        || d.botnew !== undefined || d.botedit !== undefined || d.botdel !== undefined || d.brains !== undefined || d.minds !== undefined
        || d.botzone !== undefined || d.botzoneclear !== undefined || d.botwander !== undefined || d.botcolor !== undefined
        || d.vilneeddone !== undefined || d.vilunplot !== undefined || d.vilonmap !== undefined
        || d.vilarea !== undefined || d.vilareaclear !== undefined || d.vilareaon !== undefined
        || d.vilplace !== undefined || d.vilnew !== undefined || d.vilrename !== undefined) return;
  }
  const pl = e.target.closest("[data-sel]");
  if (!pl || b) return;
  const where = pl.closest("[data-ctx]");
  if (where && where.dataset.ctx === "map") { $("follow").checked = true; selectPlayer(pl.dataset.sel, true); }
  else { selectPlayer(pl.dataset.sel); showTab("players"); }     // из обзора и из таблицы — в карточку игрока
});

// свой цвет бота из палитры браузера
document.addEventListener("change", e => {
  const t = e.target;
  if (t && t.dataset && t.dataset.botcolorpick) act("npc", { op: "set", bot: +t.dataset.botcolorpick, color: t.value });
});

let saved = "overview";
try { saved = localStorage.getItem("tab") || saved; } catch (e) {}
const hashTab = location.hash.slice(1);                 // ссылка вида …/#chat или …/#npc — сразу на вкладку
if (hashTab && (TAB_ALIAS[hashTab] || $("tab-" + hashTab))) saved = hashTab;
initPanes();
SEC.need("chat").catch(() => {});      // сразу, какая бы вкладка ни открылась: чат — значок новых сообщений в меню,
SEC.need("home").catch(() => {});      // «Обзор» — сезон и дата игры в шапке (CAL)
showTab(saved, true);
tlBadge();
pollLoop();
// ---------- несколько серверов (10.11, docs/one-folder-package-plan.md, «Несколько серверов») ----------
// Список держит главная панель (/api/servers). Какой сервер показывать, страница говорит кукой srv: все запросы вкладок
// уходят панели этого сервера. Сменить сервер — новая кука и перезагрузка страницы (у каждого сервера свои жители,
// карта, чат). «Запустить»/«Выключить» в списке — у каждого сервера свои, можно держать запущенными несколько.
const SRVS = {
  d: null, form: null,
  ST: { running: "работает", external: "работает (не из панели)", starting: "запускается", stopping: "выключается",
        stopped: "выключен", unknown: "панель сервера запускается…" },
  async load() {
    try { this.d = await fetch("/api/servers").then(r => r.json()); } catch (e) { return; }
    this.render();
  },
  pick(id) {
    document.cookie = "srv" + (location.port || 80) + "=" + id + "; path=/; max-age=31536000; SameSite=Strict";   // своя у каждой панели
    location.reload();
  },
  async op(args) {
    try {
      const r = await fetch("/api/servers", { method: "POST", headers: { "Content-Type": "application/json", "X-Panel": "1" },
                                              body: JSON.stringify(args) }).then(r => r.json());
      if (r.error) toast(r.error); else if (r.info) toast(r.info, true);
      await this.load();
      return r;
    } catch (e) { toast("Панель не отвечает"); return { error: "нет ответа" }; }
  },
  render() {
    const d = this.d;
    if (!d || d.single || !d.servers) return;
    $("srvsCard").classList.remove("hide");
    $("srvsSingle").classList.add("hide");
    const pickBox = $("srvPickBox"), sel = $("srvPick");
    pickBox.classList.toggle("hide", d.servers.length < 2);
    const opts = d.servers.map(s => `<option value="${esc(s.id)}"${s.id === d.cur ? " selected" : ""}>${s.status === "running" || s.status === "external" ? "● " : "○ "}${esc(s.name)} · ${s.port}</option>`).join("");
    if (sel.innerHTML !== opts && document.activeElement !== sel) sel.innerHTML = opts;
    $("srvsCount").textContent = d.servers.length;
    const rows = d.servers.map(s => {
      const b = s.brief || {}, st = s.status, on = st === "running" || st === "external" || st === "starting";
      const who = [`порт ${s.port}`, s.worldName ? `мир «${esc(s.worldName)}»` : "", b.bots != null ? `жителей ${b.bots}` + (b.agents ? `, с агентом ${b.agents}` : "") : "",
                   b.online ? `в игре ${b.online}` : ""].filter(Boolean).join(" · ");
      return `<div class="srvrow2 ${s.id === d.cur ? "cur" : ""}">
        <span class="${st === "unknown" ? "starting" : st}"><span class="dot"></span></span>
        <div class="who"><b>${esc(s.name)}</b> <span class="muted">— ${this.ST[st] || st}${s.id === d.cur ? ", показан" : ""}</span>
          <div class="sub">${who}</div><div class="sub">${esc(s.data)}${s.managed ? " · моды: игра + своя папка Mods" : ""}</div></div>
        ${s.id === d.cur ? "" : `<button class="small" data-srvpick="${esc(s.id)}" title="Показать этот сервер во всех вкладках">Показать</button>`}
        ${st === "stopped" ? `<button class="small go" data-srvop="start" data-id="${esc(s.id)}">▶ Запустить</button>` : ""}
        ${on || st === "stopping" ? `<button class="small warn" data-srvop="stop" data-id="${esc(s.id)}"${st === "stopping" ? " disabled" : ""} title="Сохранить мир и выключить; если в игре кто-то есть — через минуту, с предупреждением">■ Выключить</button>` : ""}
        <button class="small" data-srvop="rename" data-id="${esc(s.id)}" title="Переименовать (только в списке панели)">✎</button>
        ${s.primary ? "" : `<button class="small" data-srvop="remove" data-id="${esc(s.id)}" title="Убрать из списка панели; папка сервера с миром остаётся на диске"${st === "stopped" ? "" : " disabled"}>✕</button>`}
      </div>`;
    }).join("");
    if ($("srvsList").innerHTML !== rows) $("srvsList").innerHTML = rows;
  },
  async openForm(kind) {
    this.form = kind;
    this.worlds = null;         // список миров для копии — заново при каждом открытии формы
    const f = $("srvsForm");
    f.classList.remove("hide");
    if (kind === "new") {
      f.innerHTML = `<span>Имя</span><input type="text" id="sfName" maxlength="40" placeholder="Например, Второй мир">
        <span>Папка данных</span><input type="text" id="sfData">
        <span>Порт игры</span><input type="text" id="sfPort">
        <span>Мир</span><select id="sfWorldKind"><option value="new">новый</option><option value="copy">копия готового мира</option></select>
        <span class="sfnew">Название мира</span><input class="sfnew" type="text" id="sfWorld" maxlength="60" placeholder="По умолчанию — как сервер">
        <span class="sfnew">Сид</span><input class="sfnew" type="text" id="sfSeed" maxlength="20" placeholder="Пусто — случайный">
        <span class="sfcopy hide">Откуда</span><select class="sfcopy hide" id="sfCopyPick"><option value="">загружаю список…</option></select>
        <span class="sfcopy hide">Файл мира</span><input class="sfcopy hide" type="text" id="sfCopy" placeholder="Полный путь к .vcdbs">
        <div class="why sfcopy hide">Панель скопирует файл мира (с -wal и -shm) в папку нового сервера; оригинал не меняется.
          Мир работающего сервера копировать нельзя — файл открыт и копия может выйти битой: берите его копию из «Backups»
          (кнопка «Сделать копию» в «Управлении») или выключите тот сервер. Копия большого мира занимает минуту-две.
          Жители со старого сервера не переезжают: у нового сервера свои.</div>
        <div class="why">Панель создаст папку, serverconfig.json со свободным портом и правилами мира как у первого сервера,
          папку Mods с нашим модом (ссылкой на папку мода — один экземпляр). Клиентские моды игрока на сервер не попадают.
          Мир создастся при первом запуске. Смотритель на новом сервере выключен (вкладка «Смотритель»).</div>
        <div class="btns"><button class="small" id="sfCancel">Отмена</button><button class="small go" id="sfOk">Создать</button></div>`;
      const fill = async () => {
        const r = await fetch("/api/servers", { method: "POST", headers: { "Content-Type": "application/json", "X-Panel": "1" },
                                                body: JSON.stringify({ op: "suggest", name: $("sfName").value }) }).then(r => r.json()).catch(() => ({}));
        if (r.ok) { if (!$("sfData").dataset.edited) $("sfData").value = r.data; if (!$("sfPort").dataset.edited) $("sfPort").value = r.port || ""; }
      };
      $("sfWorldKind").onchange = async e => {
        const copy = e.target.value === "copy";
        for (const el of f.querySelectorAll(".sfnew")) el.classList.toggle("hide", copy);
        for (const el of f.querySelectorAll(".sfcopy")) el.classList.toggle("hide", !copy);
        if (!copy || this.worlds) return;
        const r = await fetch("/api/servers", { method: "POST", headers: { "Content-Type": "application/json", "X-Panel": "1" },
                                                body: JSON.stringify({ op: "worlds" }) }).then(r => r.json()).catch(() => ({}));
        this.worlds = r.worlds || [];
        const gb = n => (n / 1073741824).toFixed(2) + " ГБ";
        const day = t => new Date(t * 1000).toLocaleString("ru-RU", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
        $("sfCopyPick").innerHTML = `<option value="">— выберите или впишите путь ниже —</option>` + this.worlds.map(w =>
          `<option value="${esc(w.path)}"${w.busy ? " disabled" : ""}>${esc(w.server)} · ${w.kind}${w.current ? " (текущий)" : ""} · ${esc(w.path.split("\\").pop())} · ${gb(w.size)} · ${day(w.mtime)}${w.busy ? " — сервер работает" : ""}</option>`).join("");
      };
      $("sfCopyPick").onchange = e => { if (e.target.value) $("sfCopy").value = e.target.value; };
      $("sfData").oninput = e => e.target.dataset.edited = 1;
      $("sfPort").oninput = e => e.target.dataset.edited = 1;
      $("sfName").oninput = () => { clearTimeout(this._fillT); this._fillT = setTimeout(fill, 400); };
      fill();
      $("sfName").focus();
    } else {
      f.innerHTML = `<span>Имя</span><input type="text" id="sfName" maxlength="40" placeholder="Например, Песочница">
        <span>Папка сервера</span><input type="text" id="sfData" placeholder="Папка, где лежит serverconfig.json">
        <div class="why">Порт и мир берутся из её serverconfig.json; панель ничего в ней не меняет. Порт не должен совпадать с портом другого сервера из списка.</div>
        <div class="btns"><button class="small" id="sfCancel">Отмена</button><button class="small go" id="sfOk">Добавить</button></div>`;
      $("sfName").focus();
    }
    $("sfCancel").onclick = () => this.closeForm();
    $("sfOk").onclick = async () => {
      const args = { op: kind === "new" ? "create" : "add", name: $("sfName").value.trim(), data: $("sfData").value.trim() };
      if (kind === "new") Object.assign(args, { port: $("sfPort").value.trim(), world: $("sfWorld").value.trim(), seed: $("sfSeed").value.trim() });
      if (kind === "new" && $("sfWorldKind").value === "copy") {
        args.copyFrom = $("sfCopy").value.trim();
        args.world = args.seed = "";
        if (!args.copyFrom) return toast("Выберите мир для копии");
        toast("Копирую мир — это может занять минуту-две…", true);
      }
      $("sfOk").disabled = true;
      const r = await this.op(args);
      $("sfOk").disabled = false;
      if (r && r.ok) this.closeForm();
    };
  },
  closeForm() { this.form = null; $("srvsForm").classList.add("hide"); $("srvsForm").innerHTML = ""; },
};
$("srvPick").onchange = e => SRVS.pick(e.target.value);
$("bSrvNew").onclick = () => SRVS.openForm("new");
$("bSrvAdd").onclick = () => SRVS.openForm("add");
$("srvsList").addEventListener("click", async e => {
  const p = e.target.closest("[data-srvpick]");
  if (p) return SRVS.pick(p.dataset.srvpick);
  const b = e.target.closest("[data-srvop]");
  if (!b) return;
  const s = (SRVS.d.servers || []).find(x => x.id === b.dataset.id);
  const op = b.dataset.srvop;
  if (op === "stop" && !await ask(`Выключить сервер «${s.name}»?` + ((s.brief || {}).online ? " Игроки получат предупреждение, выключение — через минуту." : ""), { danger: true, yes: "Выключить" })) return;
  if (op === "remove" && !await ask(`Убрать «${s.name}» из списка? Папка ${s.data} с миром останется на диске.`, { danger: true, yes: "Убрать" })) return;
  if (op === "rename") {
    const name = await askText("Новое имя сервера", s.name);
    if (!name || name.trim() === s.name) return;
    return SRVS.op({ op, id: s.id, name: name.trim() }).then(r => r && r.ok && setTimeout(() => location.reload(), 300));
  }
  b.disabled = true;
  SRVS.op({ op, id: s.id });
});
SRVS.load();
// список серверов — так же: не внахлёст и не в свёрнутом окне (28.11)
setInterval(() => { if (!document.hidden && !SRVS.busy) { SRVS.busy = true; SRVS.load().finally(() => { SRVS.busy = false; }); } }, 6000);
// ---------- размеры частей вкладок: тянуть за границу между ними (18.10: «сделать вкладку Боты шире
// относительно карточки… динамически менять соотношение размеров всех зон и вкладок внутри уголка админа») ----------
// Между колонками каждой вкладки, между карточками в стопке (.col), рядами «Обзора» и колонками «Настроек» — ручка
// (тонкая полоса, при наведении золотая). Тянуть — шире/уже или выше/ниже, двойной щелчок — как было. Доли запоминаются
// в этом браузере (localStorage split.v1) для каждой вкладки и её вида (реестр карты свёрнут — свой). Ручки лежат слоем
// поверх страницы (position: fixed), разметку вкладок не трогают; узкое окно (одна колонка) — ручек нет.
const SPLIT = (() => {
  const KEY = "split.v1", MINX = 140, MINY = 70;
  let saved = {};
  try { saved = JSON.parse(localStorage.getItem(KEY)) || {}; } catch (e) { saved = {}; }
  const store = () => { try { localStorage.setItem(KEY, JSON.stringify(saved)); } catch (e) {} };
  const layer = document.createElement("div");
  layer.id = "splitLayer";
  document.body.append(layer);
  const pool = [];
  let drag = null, raf = 0, tickRaf = 0;
  const nums = s => String(s || "").split(/\s+/).map(parseFloat).filter(v => !isNaN(v));
  const kids = el => [...el.children].filter(c => c.offsetParent !== null && getComputedStyle(c).position !== "absolute");
  const variant = el => [...el.classList].filter(c => !["tab", "on", "col", "scroll", "splitrows"].includes(c)).sort().join(".");

  // что делится во вкладке: x — колонки сетки, y — ряды сетки («Обзор»), f — карточки в стопке .col
  function parts(tab) {
    const out = [{ el: tab, dir: "x", id: tab.id }];
    if (tab.id === "tab-overview") out.push({ el: tab, dir: "y", id: tab.id });
    // стопка делится только при колонках рядом: в узком окне вкладка в одну колонку и высоты у стопки нет
    const wide = nums(getComputedStyle(tab).gridTemplateColumns).length > 1;
    tab.querySelectorAll(":scope > .col").forEach((c, i) => out.push({ el: c, dir: "f", id: tab.id + ":col" + i, off: !wide }));
    tab.querySelectorAll(".setwrap").forEach((c, i) => out.push({ el: c, dir: "x", id: tab.id + ":set" + i }));
    for (const p of out) p.key = p.id + "|" + p.dir + "|" + variant(p.el);
    return out;
  }
  function sizes(p) {
    if (p.dir === "f") return kids(p.el).map(c => c.getBoundingClientRect().height);
    const cs = getComputedStyle(p.el);
    return nums(p.dir === "x" ? cs.gridTemplateColumns : cs.gridTemplateRows);
  }
  // w — размеры в пикселях: в сетке они становятся долями (fr), так соотношение держится при любом окне; узкое (< 50,
  // свёрнутый реестр карты) остаётся как есть. null — назад к CSS.
  function set(p, w) {
    if (p.dir === "f") {
      for (const [i, c] of kids(p.el).entries()) {
        if (w) { c.style.flex = `${w[i].toFixed(1)} 1 0px`; c.style.minHeight = "0"; c.style.overflow = "auto"; c.dataset.splitf = "1"; }
        else if (c.dataset.splitf) { c.style.flex = c.style.minHeight = c.style.overflow = ""; delete c.dataset.splitf; }
      }
      p.el.dataset.splitf = w ? p.key : "";
      return;
    }
    p.el.style[p.dir === "x" ? "gridTemplateColumns" : "gridTemplateRows"] =
      w ? w.map(v => v < 50 ? `${v}px` : `minmax(0, ${v.toFixed(1)}fr)`).join(" ") : "";
    if (p.dir === "y") p.el.classList.toggle("splitrows", !!w);
    p.el.dataset["split" + p.dir] = w ? p.key : "";
  }
  // сохранённое — на место, если разметка та же (столько же колонок, тот же вид)
  function ensure(p) {
    const w = saved[p.key], at = p.el.dataset["split" + p.dir] || "";
    if (p.dir === "f") {
      const n = kids(p.el).length;
      if (w && w.length === n && !p.off) { if (at !== p.key) set(p, w); }
      else if (at) set(p, null);
      return;
    }
    if (at && at !== p.key) set(p, null);
    if (w && (p.el.dataset["split" + p.dir] || "") !== p.key && sizes(p).length === w.length) set(p, w);
  }

  // где границы на экране: {i — после какой части, x, y, w, h}
  function bounds(p) {
    const r = p.el.getBoundingClientRect(), out = [];
    if (!r.width || !r.height || p.off) return out;
    const cs = getComputedStyle(p.el), items = kids(p.el).map(c => c.getBoundingClientRect());
    if (p.dir === "f") {
      for (let i = 0; i + 1 < items.length; i++) {
        const y = (items[i].bottom + items[i + 1].top) / 2;
        if (y > r.top + 10 && y < r.bottom - 10) out.push({ i, x: r.left, y: y - 4, w: r.width, h: 8 });
      }
      return out;
    }
    const t = sizes(p), across = p.dir === "x", gap = parseFloat(across ? cs.columnGap : cs.rowGap) || 0;
    if (t.length < 2) return out;
    let at = across ? r.left + (parseFloat(cs.borderLeftWidth) || 0) + (parseFloat(cs.paddingLeft) || 0) - p.el.scrollLeft
                    : r.top + (parseFloat(cs.borderTopWidth) || 0) + (parseFloat(cs.paddingTop) || 0) - p.el.scrollTop;
    for (let i = 0; i + 1 < t.length; i++) {
      at += t[i];
      const b = at + gap / 2;
      at += gap;
      if (t[i] < 50 || t[i + 1] < 50) continue;
      // части по обе стороны границы (то, что лежит поперёк — полоса мест «Поселений», «Мир сейчас», — не в счёт)
      const near = items.filter(q => across ? Math.abs(q.right - (b - gap / 2)) < 3 || Math.abs(q.left - (b + gap / 2)) < 3
                                            : Math.abs(q.bottom - (b - gap / 2)) < 3 || Math.abs(q.top - (b + gap / 2)) < 3);
      if (!near.length) continue;
      if (across) {
        const top = Math.max(r.top, Math.min(...near.map(q => q.top))), bot = Math.min(r.bottom, Math.max(...near.map(q => q.bottom)));
        if (bot - top > 20) out.push({ i, x: b - 4, y: top, w: 8, h: bot - top });
      } else {
        const left = Math.max(r.left, Math.min(...near.map(q => q.left))), right = Math.min(r.right, Math.max(...near.map(q => q.right)));
        if (b > r.top + 10 && b < r.bottom - 10 && right - left > 20) out.push({ i, x: left, y: b - 4, w: right - left, h: 8 });
      }
    }
    return out;
  }

  function place(n, p, b) {
    let h = pool[n];
    if (!h) {
      h = document.createElement("div");
      h.addEventListener("pointerdown", down);
      h.addEventListener("pointermove", move);
      h.addEventListener("pointerup", up);
      h.addEventListener("pointercancel", up);
      h.addEventListener("dblclick", reset);
      layer.append(h);
      pool.push(h);
    }
    h._p = p; h._i = b.i;
    h.className = "splitter " + (p.dir === "x" ? "sx" : "sy");
    h.title = p.dir === "x" ? "Потяните — шире или уже · двойной щелчок — как было" : "Потяните — выше или ниже · двойной щелчок — как было";
    Object.assign(h.style, { display: "", left: b.x + "px", top: b.y + "px", width: b.w + "px", height: b.h + "px" });
  }
  function tick() {
    tickRaf = 0;
    if (drag) return;
    const tab = document.querySelector(".tab.on");
    let n = 0;
    if (tab && !document.querySelector("#modal:not(.hide), #botdlg:not(.hide)"))
      for (const p of parts(tab)) {
        ensure(p);
        for (const b of bounds(p)) place(n++, p, b);
      }
    for (let i = n; i < pool.length; i++) pool[i].style.display = "none";
  }
  const soon = () => { if (!tickRaf) tickRaf = requestAnimationFrame(tick); };
  const relayout = () => { if (!raf) raf = requestAnimationFrame(() => { raf = 0; window.dispatchEvent(new Event("resize")); }); };

  function down(e) {
    if (e.button !== 0) return;
    const h = e.currentTarget, p = h._p;
    e.preventDefault();
    drag = { h, p, i: h._i, at: p.dir === "x" ? e.clientX : e.clientY, s: sizes(p), x0: parseFloat(h.style.left), y0: parseFloat(h.style.top) };
    h.setPointerCapture(e.pointerId);
    h.classList.add("on");
    document.body.classList.add(p.dir === "x" ? "splitting-x" : "splitting-y");
  }
  function move(e) {
    if (!drag) return;
    const p = drag.p, s = drag.s.slice(), i = drag.i, min = p.dir === "x" ? MINX : MINY;
    const d0 = (p.dir === "x" ? e.clientX : e.clientY) - drag.at;
    const d = Math.max(-(s[i] - Math.min(min, s[i])), Math.min(s[i + 1] - Math.min(min, s[i + 1]), d0));
    s[i] += d; s[i + 1] -= d;
    drag.now = s;
    set(p, s);
    if (p.dir === "x") drag.h.style.left = drag.x0 + d + "px"; else drag.h.style.top = drag.y0 + d + "px";
    relayout();                 // карта, генплан, схема телепортов подстраиваются под новый размер
  }
  function up() {
    if (!drag) return;
    if (drag.now) { saved[drag.p.key] = drag.now.map(v => Math.round(v)); store(); }
    drag.h.classList.remove("on");
    document.body.classList.remove("splitting-x", "splitting-y");
    drag = null;
    soon();
  }
  function reset(e) {
    const p = e.currentTarget._p;
    delete saved[p.key]; store();
    set(p, null);
    relayout(); soon();
  }

  setInterval(tick, 300);
  document.addEventListener("scroll", soon, true);
  // окно поменялось — сначала как в CSS (узкое окно складывает колонки), потом сохранённое, если разметка та же
  window.addEventListener("resize", () => {
    if (drag) return;
    const tab = document.querySelector(".tab.on");
    if (tab) for (const p of parts(tab)) if (p.dir !== "f" && p.el.dataset["split" + p.dir]) { set(p, null); ensure(p); }
    soon();
  });
  return { tick, reset: () => { saved = {}; store(); location.reload(); } };
})();
