/* Границы — перетягиванием за контур (18.10: «размер всех зон можно было менять перетягиванием за их контуры,
   расширяя и сужая как по ширине так и по высоте, абсолютно во всех вкладках»).
   Карта мира: всё, что обведено, — зоны селения (/api/zones reshape, с версией и защитой идущих работ), рамки построек
   (мод, Buildings.cs box act=set — рамка осматривается заново), участки (village.py set_plot_area), зоны прогулок ботов
   (npc set zone). Край тянет ширину или длину, угол — обе сразу; отпустили — сохранено, «↶ Вернуть» откатывает.
   Высоту Y зоны и перенос целиком — по-прежнему «Изменить границы» в реестре (zone-map.js). Генплан (genplan3d.js) тянет
   участки и рамки в 3D и сохраняет через ZDRAG.save. */
window.ZDRAG = (() => {
  "use strict";
  const TOL = 6;                     // на сколько пикселей от линии контура можно промахнуться
  // самое большее по стороне: у зон — сканер (zones.py, 128 по оси), у участка — как при захвате (village.py)
  const MAXSIDE = { zone: 128, plot: 65, frame: 128, wander: 512 };
  const WHAT = { zone: "зоны", plot: "участка", frame: "рамки постройки", wander: "зоны прогулок" };
  let g = null;                      // жест: {s — что тянем, e — край (n/s/w/e и углы), b0 — было, b — черновик, saving}
  let hover = null;                  // {s, e} под мышью
  let bar = null, barT = 0;          // полоска «сохранено · ↶ Вернуть»

  const post = (url, body) => fetch(url, { method: "POST", headers: { "Content-Type": "application/json", "X-Panel": "1" },
    body: JSON.stringify(body) }).then(r => r.json());
  const norm = q => [Math.min(q[0], q[2]), Math.min(q[1], q[3]), Math.max(q[0], q[2]), Math.max(q[1], q[3])];
  const side = (b, i) => b[i + 3] - b[i] + 1;
  const sizeText = b => `${side(b, 0)} × ${side(b, 2)}` + (b[1] != null ? ` · Y ${b[1]}–${b[4]}` : "");

  // Всё, что сейчас обведено на карте, одной коробкой [x1, y1, z1, x2, y2, z2]; у участков и прогулок y нет (null).
  function shapes() {
    const out = [];
    if (typeof MARKS === "undefined") return out;
    for (const r of MARKS.items()) {
      if (r.dynamic || r.layer || !MARKS.visible(r.id)) continue;
      if (r.zone) {
        const z = ((S && S.village && S.village.zones) || []).find(z => z.id === r.zone);
        if (z) z.boxes.forEach((b, i) => out.push({ kind: "zone", id: z.id, i, name: r.name, box: b.slice() }));
      } else if (/^building:/.test(r.id) && r.boxes && r.boxes[0]) out.push({ kind: "frame", id: +r.id.slice(9), name: r.name, box: r.boxes[0].slice() });
      else if (/^(plot|wander):/.test(r.id) && r.rect) {
        const q = norm(r.rect), kind = r.id.startsWith("plot:") ? "plot" : "wander", id = +r.id.slice(kind.length + 1);
        // одна зона прогулок на всю деревню (у жителей она одинаковая) — один контур, тянется у всех сразу
        const same = kind === "wander" && out.find(s => s.kind === "wander" && s.box[0] === q[0] && s.box[2] === q[1] && s.box[3] === q[2] && s.box[5] === q[3]);
        if (same) { same.ids.push(id); same.name += ", " + r.name.replace(/^Прогулки: /, ""); continue; }
        out.push({ kind, id, ids: [id], name: kind === "plot" ? `участок ${id} · ${r.name}` : r.name, box: [q[0], null, q[1], q[2], null, q[3]] });
      }
    }
    return out;
  }
  const blocked = () => (window.ZMAP && ZMAP.busy && ZMAP.busy()) || M.place || M.zone || M.pick || tab !== "map" || !MARKS.enabled();

  // Ближайший край под мышью; при равенстве — меньшая фигура (так внутри большой зоны можно взять маленькую).
  function hit(mx, my) {
    let best = null;
    for (const s of shapes()) {
      if (s.kind === "wander" && !S.npcMod) continue;       // прогулки задаёт мод: без него не сохранить
      const b = s.box, [l, t] = toScreen(b[0], b[2]), [r, bt] = toScreen(b[3] + 1, b[5] + 1);
      if (mx < l - TOL || mx > r + TOL || my < t - TOL || my > bt + TOL) continue;
      const dl = Math.abs(mx - l), dr = Math.abs(mx - r), dt = Math.abs(my - t), db = Math.abs(my - bt);
      let e = "", d = 99;
      if (dt <= TOL && dt <= db) { e += "n"; d = dt; } else if (db <= TOL) { e += "s"; d = db; }
      if (dl <= TOL && dl <= dr) { e += "w"; d = Math.min(d, dl); } else if (dr <= TOL) { e += "e"; d = Math.min(d, dr); }
      if (!e) continue;
      const area = (r - l) * (bt - t);
      if (!best || d < best.d - 1 || (Math.abs(d - best.d) <= 1 && area < best.area)) best = { s, e, d, area };
    }
    return best;
  }
  const CURSOR = { n: "ns-resize", s: "ns-resize", w: "ew-resize", e: "ew-resize", nw: "nwse-resize", se: "nwse-resize", ne: "nesw-resize", sw: "nesw-resize" };

  // Края держатся за клетки: левый/верхний — первая клетка, правый/нижний — последняя; меньше клетки не сжать.
  function drag(mx, my) {
    const b = g.b0.slice(), [wx, wz] = toWorld(mx, my), X = Math.round(wx), Z = Math.round(wz), max = MAXSIDE[g.s.kind] || 128;
    if (g.e.includes("w")) b[0] = Math.max(b[3] - max + 1, Math.min(b[3], X));
    if (g.e.includes("e")) b[3] = Math.min(b[0] + max - 1, Math.max(b[0], X - 1));
    if (g.e.includes("n")) b[2] = Math.max(b[5] - max + 1, Math.min(b[5], Z));
    if (g.e.includes("s")) b[5] = Math.min(b[2] + max - 1, Math.max(b[2], Z - 1));
    g.b = b;
  }

  // Сохранить новую коробку s (вид, номер) — с карты и из генплана. Бросает ошибку с понятным текстом.
  async function save(s, b) {
    const flat = [b[0], b[2], b[3], b[5]];
    let r;
    if (s.kind === "zone") {
      const z = ((S && S.village && S.village.zones) || []).find(z => z.id === s.id);
      if (!z) throw Error("Зона не найдена — обновите страницу");
      const boxes = z.boxes.map(x => x.slice());
      boxes[s.i || 0] = b.slice();
      r = await post("/api/zones", { action: "reshape", id: z.id, revision: z.revision, boxes });
      if (r.ok && r.zones && S.village) S.village.zones = r.zones;
    } else if (s.kind === "frame") r = await post("/api/village", { op: "framebox", id: s.id, box: b });
    else if (s.kind === "plot") r = await post("/api/village", { op: "plotarea", id: s.id, area: flat });
    else if (s.kind === "wander") {
      for (const id of s.ids || [s.id]) {
        r = await post("/api/npc", { op: "set", bot: id, zone: flat });
        if (!r || r.ok === false || r.error) break;
      }
    } else throw Error("Это не меняется");
    if (!r || r.ok === false || r.error) throw Error((r && r.error) || "Панель не ответила");
    // до следующего опроса карта рисует уже новое
    if (s.kind === "frame") { const x = ((S.village || {}).boxes || []).find(x => x.id === s.id); if (x) x.box = b.slice(); }
    if (s.kind === "plot") for (const p of vilPlaces(S.village)) for (const q of p.plots || []) if (q.id === s.id) q.area = flat;
    if (s.kind === "wander") for (const x of S.bots || []) if ((s.ids || [s.id]).includes(x.id)) x.zone = flat;
    if (typeof poll === "function") poll();
    return r;
  }

  // Полоска над картой (host — её обёртка): что вышло и, если есть fn, кнопка «↶ Вернуть». Сама прячется через 20 с.
  function note(host, msg, fn) {
    if (!bar) {
      bar = document.createElement("div");
      const st = document.createElement("style");
      st.textContent = `.zdbar{position:absolute;left:50%;transform:translateX(-50%);bottom:40px;z-index:6;display:flex;gap:10px;align-items:center;
        background:#211d15f2;border:1px solid #d9a441;border-radius:8px;padding:6px 10px;font-size:13px;box-shadow:0 6px 22px #0008;max-width:calc(100% - 40px)}
        .zdbar.hide{display:none}.zdbar span{min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.zdbar button{flex:none}`;
      document.head.append(st);
    }
    host.append(bar);
    bar.className = "zdbar";
    bar.innerHTML = `<span title="${esc(msg)}">${esc(msg)}</span>` + (fn ? `<button class="small">↶ Вернуть</button>` : "")
      + `<button class="small plain" title="Скрыть">×</button>`;
    const btns = bar.querySelectorAll("button");
    if (fn) btns[0].onclick = () => { bar.classList.add("hide"); fn(); };
    btns[btns.length - 1].onclick = () => bar.classList.add("hide");
    clearTimeout(barT); barT = setTimeout(() => bar.classList.add("hide"), 20000);
  }
  // «Границы … сохранены · ↶ Вернуть»; «Вернуть» — та же запись со старой коробкой, after — что перерисовать потом
  function saved(host, s, b0, b, after) {
    note(host, `Границы ${WHAT[s.kind]} «${s.name}» сохранены: ${sizeText(b)}`, async () => {
      try { await save(s, b0); note(host, `Прежние границы «${s.name}» возвращены: ${sizeText(b0)}`); }
      catch (e) { note(host, "Не вернулось: " + e.message); }
      if (after) after();
    });
  }

  cv.addEventListener("mousedown", e => {
    if (e.button !== 0 || blocked() || (g && g.saving)) return;
    const r = cv.getBoundingClientRect(), h = hit(e.clientX - r.left, e.clientY - r.top);
    if (!h) return;
    e.preventDefault(); e.stopImmediatePropagation();
    g = { s: h.s, e: h.e, b0: h.s.box.slice(), b: h.s.box.slice() };
    M.drag = null; redraw();
  }, true);
  window.addEventListener("mousemove", e => {         // тянут: карта не едет, подсказки телепортов не мешают
    if (!g || g.saving) return;
    e.stopImmediatePropagation();
    const r = cv.getBoundingClientRect();
    drag(e.clientX - r.left, e.clientY - r.top);
    M.mouse = [e.clientX - r.left, e.clientY - r.top];
    redraw();
  }, true);
  // наведение — после обработчика карты (он каждый раз ставит курсор телепортов): край под мышью берёт курсор себе
  window.addEventListener("mousemove", e => {
    if (g || e.target !== cv || M.drag) return;
    if (blocked()) { if (hover) { hover = null; redraw(); } return; }
    const r = cv.getBoundingClientRect(), h = hit(e.clientX - r.left, e.clientY - r.top);
    const was = hover;
    hover = h ? { s: h.s, e: h.e } : null;
    if (hover) cv.style.cursor = CURSOR[hover.e];
    if (!!was !== !!hover || (was && hover && (was.s.kind !== hover.s.kind || was.s.id !== hover.s.id || was.e !== hover.e))) redraw();
  });
  window.addEventListener("mouseup", async e => {
    if (!g || g.saving) return;
    e.stopImmediatePropagation();
    const same = g.b.every((v, i) => v === g.b0[i]);
    if (same) { g = null; redraw(); return; }
    const cur = g, host = cv.parentElement;
    cur.saving = true; hover = null; redraw();       // старый «край под мышью» держал бы прежний размер в подписи
    try { await save(cur.s, cur.b); saved(host, cur.s, cur.b0, cur.b, redraw); }
    catch (err) { note(host, "Не сохранилось: " + err.message); }
    g = null; redraw();
  }, true);
  cv.addEventListener("mouseleave", () => { if (hover && !g) { hover = null; cv.style.cursor = ""; redraw(); } });
  window.addEventListener("keydown", e => { if (e.key === "Escape" && g && !g.saving) { e.stopImmediatePropagation(); g = null; redraw(); } }, true);
  window.addEventListener("blur", () => { if (g && !g.saving) { g = null; redraw(); } });

  // Рисуется поверх отметок (drawMap → MARKS.draw → ZDRAG.draw): край под мышью — ярче, черновик — сплошной рамкой с размером.
  function draw(c) {
    const one = g || hover;
    if (!one) return;
    const b = g ? g.b : one.s.box, [l, t] = toScreen(b[0], b[2]), [r, bt] = toScreen(b[3] + 1, b[5] + 1);
    c.save();
    if (g) {
      c.fillStyle = "rgba(255, 211, 121, .16)"; c.fillRect(l, t, r - l, bt - t);
      c.strokeStyle = "#ffd379"; c.lineWidth = 2.5; c.strokeRect(l, t, r - l, bt - t);
    }
    c.strokeStyle = "#fff"; c.lineWidth = 3.5; c.lineCap = "round"; c.beginPath();
    const e = one.e;
    if (e.includes("n")) { c.moveTo(l, t); c.lineTo(r, t); }
    if (e.includes("s")) { c.moveTo(l, bt); c.lineTo(r, bt); }
    if (e.includes("w")) { c.moveTo(l, t); c.lineTo(l, bt); }
    if (e.includes("e")) { c.moveTo(r, t); c.lineTo(r, bt); }
    c.stroke();
    const text = `${one.s.name}: ${sizeText(b)}${g && g.saving ? " · сохраняю…" : g ? "" : " · тяните за край"}`;
    c.font = "600 12px 'Segoe UI', sans-serif"; c.textAlign = "center"; c.lineJoin = "round";
    const y = t > 30 ? t - 8 : bt + 18;
    c.lineWidth = 3; c.strokeStyle = "rgba(0,0,0,.85)"; c.strokeText(text, (l + r) / 2, y); c.fillStyle = "#ffe08a"; c.fillText(text, (l + r) / 2, y);
    c.restore();
  }

  return { draw, save, saved, note, sizeText, MAXSIDE, busy: () => !!g };
})();
