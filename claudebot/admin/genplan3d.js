/* Генплан в 3D (14.10: «в уголке админа 3D-вид, который позволит летать прямо по серверу и наблюдать как бы
   с гост-мода за будущей постройкой в реальной среде карты, переключая текущее состояние и финальное»).
   Подгружается вкладкой «Мир → Генплан» (panel.html → GENPLAN). Местность — снимки мода (Terrain.cs → claudebot/terrain.py),
   план — claudebot/genplan.py; сервер панели отдаёт по колонке чанка то, что видно (/api/genplan/chunk), здесь из этого
   собирается геометрия на колонку с текстурами игры в общем атласе, светом и тенями gamevisuals.js. */
(function () {
  "use strict";
  const CS = 32, ATLAS = 4096, TILE = 64, PAD = 2;
  const LAYERS = {
    road: { name: "Дороги", color: 0xd9a441 }, tunnel: { name: "Тоннели", color: 0x6fa3c8 },
    building: { name: "Постройки", color: 0x7fb36a }, plot: { name: "Участки", color: 0xc8a06f },
    asbuilt: { name: "Стоит (рамки)", color: 0x9c8f78 }, ruin: { name: "Развалины", color: 0xa77fd0 },
  };
  const STATE = { done: "готово", build: "строится", plan: "в плане", idea: "задумка", error: "ошибка", dropped: "снято" };
  const MODES = { now: "Сейчас", after: "После стройки", diff: "Разница" };

  const G = {
    root: null, open: false, ready: false, plan: null, mode: "now", place: null, sel: null, radius: 96,
    layers: { road: true, tunnel: true, building: true, plot: true, asbuilt: true, ruin: true },
    chunks: new Map(), loading: 0, missing: new Set(), askedAt: 0, models: new Map(), tiles: new Map(),
    keys: {}, speed: 12, yaw: 0, pitch: -0.5, fly: null, last: 0, streamAt: 0, planAt: 0,
  };

  const $ = id => document.getElementById(id);
  const esc = s => String(s == null ? "" : s).replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  // по-русски (panel.html: коды вещей — названиями игры, английские причины — фразами, координаты — как в игре)
  const ru = s => window.ruText ? ruText(window.ruCoords ? ruCoords(s) : s) : String(s == null ? "" : s);
  const ruL = s => window.ruLog ? ruLog(s).text : String(s == null ? "" : s);
  const getJSON = url => fetch(url).then(r => r.ok ? r.json() : null).catch(() => null);
  const post = (name, args) => fetch("/api/" + name, { method: "POST", headers: { "Content-Type": "application/json", "X-Panel": "1" },
    body: JSON.stringify(args || {}) }).then(r => r.json()).catch(() => null);
  function script(src) {
    return new Promise((ok, bad) => { const s = document.createElement("script"); s.src = src; s.onload = ok; s.onerror = () => bad(new Error(src)); document.head.appendChild(s); });
  }
  const game = (x, z) => `${x - 512000}, ${z - 512000}`;

  // ---------- разметка и стили ----------
  const CSS = `
#tab-genplan.on { display: grid; grid-template-columns: 330px minmax(0, 1fr); grid-template-rows: minmax(0, 1fr); }
.gpside { display: flex; flex-direction: column; gap: 8px; min-height: 0; }
.gpside .row { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }
.gpside .seg button.on { border-color: var(--accent); color: var(--accent); background: rgba(217,164,65,.12); }
.gpstat { font-size: 12.5px; color: var(--muted); }
.gplayers { display: grid; grid-template-columns: 1fr 1fr; gap: 2px 8px; }
.gplist { flex: 1; min-height: 120px; overflow-y: auto; border-top: 1px solid var(--line); padding-top: 6px; }
.gpgroup { font-size: 12px; color: var(--muted); text-transform: uppercase; letter-spacing: .04em; margin: 8px 0 3px; }
.gpobj { padding: 5px 7px; border-radius: 6px; cursor: pointer; border: 1px solid transparent; }
.gpobj:hover { border-color: var(--line); }
.gpobj.on { border-color: var(--accent); background: rgba(217,164,65,.10); }
.gpobj .t { display: flex; gap: 6px; align-items: baseline; }
.gpobj .t b { font-weight: 600; flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.gpobj .m { font-size: 12px; color: var(--muted); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.gpchip { font-size: 11px; padding: 0 6px; border-radius: 9px; background: var(--panel2); color: var(--muted); white-space: nowrap; }
.gpchip.done { color: var(--green); } .gpchip.build { color: var(--accent); } .gpchip.warn { color: var(--red); }
.gpdetail { border-top: 1px solid var(--line); padding-top: 6px; font-size: 13px; max-height: 38%; overflow-y: auto; }
.gpdetail .sec { display: flex; flex-wrap: wrap; gap: 3px; margin: 4px 0; }
.gpdetail .sec span { font-size: 11px; padding: 0 5px; border-radius: 4px; background: var(--panel2); cursor: pointer; }
.gpdetail .sec span.done { background: #34502a; } .gpdetail .sec span.active { background: #6b5320; } .gpdetail .sec span.bad { background: #5a2f22; }
.gpdetail .conf { color: var(--red); cursor: pointer; font-size: 12.5px; margin: 2px 0; }
.gpview { position: relative; min-height: 0; border: 1px solid var(--line); border-radius: 8px; overflow: hidden; background: #8fb3d4; }
.gpview canvas { display: block; width: 100%; height: 100%; outline: none; }
.gphud { position: absolute; left: 10px; top: 8px; font: 12px var(--mono); color: #fff; text-shadow: 0 1px 2px #000; pointer-events: none; white-space: pre; }
.gphelp { position: absolute; left: 10px; bottom: 8px; font-size: 12px; color: #fff; text-shadow: 0 1px 2px #000; pointer-events: none; }
.gplabel { position: absolute; transform: translate(-50%, -120%); background: rgba(23,20,15,.85); color: var(--text); border: 1px solid var(--accent);
  border-radius: 6px; padding: 2px 8px; font-size: 12.5px; pointer-events: none; white-space: nowrap; }
.gpnote { position: absolute; right: 10px; top: 8px; max-width: 46%; background: rgba(23,20,15,.88); color: var(--text); border: 1px solid var(--line);
  border-radius: 6px; padding: 6px 10px; font-size: 12.5px; }
`;

  function layout(root) {
    if (!$("gpStyle")) { const s = document.createElement("style"); s.id = "gpStyle"; s.textContent = CSS; document.head.appendChild(s); }
    root.innerHTML = `
      <section class="card fill gpside">
        <h2 style="margin:0">Генплан <span class="muted plain" id="gpTs"></span></h2>
        <div class="row seg" id="gpPlaces"></div>
        <div class="row seg" id="gpModes">${Object.entries(MODES).map(([k, v]) => `<button class="small" data-mode="${k}">${v}</button>`).join("")}</div>
        <div class="gplayers" id="gpLayers">${Object.entries(LAYERS).map(([k, v]) =>
          `<label class="chk"><input type="checkbox" data-layer="${k}" checked><span style="color:#${v.color.toString(16).padStart(6, "0")}">■</span> ${v.name}</label>`).join("")}
          <label class="chk" title="Не рисовать листву деревьев: видно землю и трассы под кронами"><input type="checkbox" id="gpNoLeaves"> без листвы</label></div>
        <div class="row seg" id="gpRadius" title="Как далеко от камеры грузить местность">дальность
          ${[64, 96, 160, 256].map(r => `<button class="small${r === 96 ? " on" : ""}" data-r="${r}">${r}</button>`).join("")}</div>
        <div class="row">
          <button class="small" id="gpRebuild" title="Пересобрать план из доски, чертежей и снимков местности">↻ План</button>
          <button class="small" id="gpScan" title="Попросить мод снять местность, которой ещё нет">Снять местность</button>
          <button class="small" id="gpRescan" title="Снять заново колонки вокруг камеры (после стройки или копки)">Переснять вокруг</button>
        </div>
        <div class="gpstat" id="gpStat">—</div>
        <div class="gplist" id="gpList"></div>
        <div class="gpdetail" id="gpDetail"></div>
      </section>
      <section class="gpview" id="gpView">
        <div class="gphud" id="gpHud"></div>
        <div class="gphelp">Зажать ЛКМ — смотреть · WASD — лететь · E/пробел — вверх · Q/C — вниз · Shift — быстрее · колесо — вперёд/назад · двойной щелчок — подлететь · контур участка или рамки — тянуть, меняя размер</div>
        <div class="gplabel hide" id="gpLabel"></div>
        <div class="gpnote hide" id="gpNote"></div>
      </section>`;
    $("gpModes").onclick = e => { const b = e.target.closest("[data-mode]"); if (b) setMode(b.dataset.mode); };
    $("gpLayers").onchange = e => {
      if (e.target.id === "gpNoLeaves") { G.noLeaves = e.target.checked; reloadChunks(); return; }
      const c = e.target.closest("[data-layer]"); if (c) { G.layers[c.dataset.layer] = c.checked; overlays(); list(); }
    };
    $("gpRebuild").onclick = () => loadPlan(true, true);
    $("gpScan").onclick = async () => { const r = await post("genplanscan", { place: G.place }); note(r && r.message || "не вышло"); };
    $("gpRescan").onclick = rescanAround;
    $("gpRadius").onclick = e => {
      const b = e.target.closest("[data-r]"); if (!b) return;
      G.radius = Number(b.dataset.r);
      for (const x of document.querySelectorAll("#gpRadius [data-r]")) x.classList.toggle("on", x === b);
    };
    $("gpPlaces").onclick = e => { const b = e.target.closest("[data-place]"); if (b) goPlace(b.dataset.place); };
    $("gpList").onclick = e => { const o = e.target.closest("[data-id]"); if (o) select(o.dataset.id, true); };
    $("gpDetail").onclick = e => {
      const p = e.target.closest("[data-at]");
      if (p) { const a = p.dataset.at.split(",").map(Number); flyTo(new THREE.Vector3(a[0] + .5, a[1] + .5, a[2] + .5), 10); }
    };
  }

  function note(text) {
    const n = $("gpNote");
    if (!n) return;
    n.textContent = text;
    n.classList.toggle("hide", !text);
    clearTimeout(note.t);
    if (text) note.t = setTimeout(() => n.classList.add("hide"), 6000);
  }

  // ---------- three.js, сцена ----------
  async function setup() {
    if (!window.THREE) await script("/vendor/three.r128.min.js");
    if (!window.VS_VISUALS) await script("/gamevisuals.js");
    const view = $("gpView");
    G.renderer = new THREE.WebGLRenderer({ antialias: true });
    G.renderer.setPixelRatio(Math.min(2, window.devicePixelRatio || 1));
    VS_VISUALS.renderer(G.renderer);
    G.renderer.shadowMap.autoUpdate = false;
    G.renderer.shadowMap.needsUpdate = true;
    view.insertBefore(G.renderer.domElement, view.firstChild);
    G.renderer.domElement.tabIndex = 0;
    G.scene = new THREE.Scene();
    G.scene.background = new THREE.Color(VS_VISUALS.sky);
    G.scene.fog = new THREE.Fog(VS_VISUALS.sky, G.radius * 0.7, G.radius * 1.35);
    G.camera = new THREE.PerspectiveCamera(70, 1, 0.1, 2000);
    G.camera.rotation.order = "YXZ";
    G.world = new THREE.Group(); G.scene.add(G.world);
    G.over = new THREE.Group(); G.scene.add(G.over);
    G.lightRig = VS_VISUALS.lights(G.scene, {center:G.camera.position, span:80, radius:72, streaming:true});
    // Атлас: все текстуры местности в одном холсте — одна геометрия и один материал на колонку.
    G.atlas = document.createElement("canvas"); G.atlas.width = G.atlas.height = ATLAS;
    G.actx = G.atlas.getContext("2d"); G.actx.imageSmoothingEnabled = false;
    G.atex = new THREE.CanvasTexture(G.atlas);
    G.atex.magFilter = THREE.NearestFilter; G.atex.minFilter = THREE.NearestMipmapLinearFilter; G.atex.generateMipmaps = true;
    G.atex.anisotropy = Math.min(8, G.renderer.capabilities.getMaxAnisotropy());
    G.atex.flipY = false; G.atex.encoding = THREE.sRGBEncoding;
    G.mat = new THREE.MeshLambertMaterial({ map: G.atex, vertexColors: true, alphaTest: 0.4, side: THREE.DoubleSide });
    G.plantMat = new THREE.MeshLambertMaterial({ map:G.atex, vertexColors:true, alphaTest:.4,
      side:THREE.DoubleSide, polygonOffset:true, polygonOffsetFactor:-1, polygonOffsetUnits:-4 });
    G.glassMat = new THREE.MeshLambertMaterial({ map:G.atex, vertexColors:true, alphaTest:.04,
      transparent:true, opacity:.65, depthWrite:false, side:THREE.DoubleSide });
    G.depthMat = new THREE.MeshDepthMaterial({map:G.atex, alphaTest:.4, depthPacking:THREE.RGBADepthPacking, side:THREE.DoubleSide});
    G.waterMat = new THREE.MeshPhongMaterial({ vertexColors: true, transparent: true, opacity: 0.68,
      specular:0x7396ac, shininess:70, depthWrite: false, side: THREE.DoubleSide });
    G.digMat = new THREE.MeshBasicMaterial({ color: 0xd66a4f, transparent: true, opacity: 0.38, depthWrite: false });
    G.placeMat = new THREE.MeshBasicMaterial({ color: 0x7fd36a, transparent: true, opacity: 0.42, depthWrite: false });
    G.box = new THREE.BoxGeometry(1.02, 1.02, 1.02);
    edgeDrag(G.renderer.domElement);
    controls(G.renderer.domElement);
    new ResizeObserver(resize).observe(view);
    resize();
    G.ready = true;
  }

  function resize() {
    const v = $("gpView");
    if (!v || !G.renderer) return;
    const w = Math.max(10, v.clientWidth), h = Math.max(10, v.clientHeight);
    G.renderer.setSize(w, h, false);
    G.camera.aspect = w / h; G.camera.updateProjectionMatrix();
  }

  // ---------- управление «призраком» ----------
  function controls(cv) {
    let drag = null;
    cv.addEventListener("mousedown", e => { if (e.button === 0 || e.button === 2) { drag = { x: e.clientX, y: e.clientY }; cv.focus(); } });
    window.addEventListener("mouseup", () => { drag = null; });
    window.addEventListener("mousemove", e => {
      if (!drag || !G.open) return;
      G.yaw -= (e.clientX - drag.x) * 0.0042; G.pitch -= (e.clientY - drag.y) * 0.0042;
      G.pitch = Math.max(-1.55, Math.min(1.55, G.pitch));
      drag = { x: e.clientX, y: e.clientY }; G.fly = null;
    });
    cv.addEventListener("contextmenu", e => e.preventDefault());
    cv.addEventListener("wheel", e => {
      e.preventDefault();
      if (e.shiftKey) { G.speed = Math.max(2, Math.min(120, G.speed * (e.deltaY < 0 ? 1.25 : 0.8))); return; }
      const f = new THREE.Vector3(); G.camera.getWorldDirection(f);
      G.camera.position.addScaledVector(f, (e.deltaY < 0 ? 1 : -1) * Math.max(2, G.speed * 0.35)); G.fly = null;
    }, { passive: false });
    cv.addEventListener("dblclick", e => {
      const r = cv.getBoundingClientRect(), ray = new THREE.Raycaster();
      ray.setFromCamera({ x: (e.clientX - r.left) / r.width * 2 - 1, y: -(e.clientY - r.top) / r.height * 2 + 1 }, G.camera);
      const hit = ray.intersectObjects(G.world.children, true)[0];
      if (hit) flyTo(hit.point, 9);
    });
    const typing = () => /^(INPUT|TEXTAREA|SELECT)$/.test((document.activeElement || {}).tagName || "");
    window.addEventListener("keydown", e => { if (G.open && !typing()) { G.keys[e.code] = true; if (/^(KeyW|KeyA|KeyS|KeyD|KeyQ|KeyE|Space|KeyC)$/.test(e.code)) e.preventDefault(); } });
    window.addEventListener("keyup", e => { G.keys[e.code] = false; });
    window.addEventListener("blur", () => { G.keys = {}; });
  }

  // ---------- границы участков и рамок: тянуть за контур (18.10, как на карте мира — admin/zone-drag.js) ----------
  // Нижний и верхний прямоугольники коробки ложатся на экран; край ближе 7 px можно тянуть — мышь ведёт его по
  // горизонтальной плоскости на высоте этого прямоугольника. Сохраняет ZDRAG.save: участок — доска деревни, рамка — мод.
  const RESIZABLE = { plot: "plot", asbuilt: "frame" };
  function edgeDrag(cv) {
    const TOL = 7;
    let gest = null;
    const proj = (x, y, z) => {
      const v = new THREE.Vector3(x, y, z).project(G.camera);
      return v.z > 1 || v.z < -1 ? null : [(v.x + 1) / 2 * cv.clientWidth, (1 - v.y) / 2 * cv.clientHeight];
    };
    const seg = (p, a, b) => {
      const dx = b[0] - a[0], dy = b[1] - a[1], l = dx * dx + dy * dy;
      const t = l ? Math.max(0, Math.min(1, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / l)) : 0;
      return Math.hypot(p[0] - a[0] - t * dx, p[1] - a[1] - t * dy);
    };
    const at = e => { const r = cv.getBoundingClientRect(); return [e.clientX - r.left, e.clientY - r.top]; };
    function hit(m) {
      if (!G.plan || !G.camera) return null;
      let best = null;
      for (const o of G.plan.objects) {
        if (!RESIZABLE[o.layer] || !visible(o) || !o.bbox) continue;
        const b = o.bbox, x0 = b[0], x1 = b[3] + 1, z0 = b[2], z1 = b[5] + 1;
        for (const y of [b[1], b[1] + Math.max(0.1, b[4] - b[1] + 1)]) {
          const c = [proj(x0, y, z0), proj(x1, y, z0), proj(x1, y, z1), proj(x0, y, z1)];
          if (c.some(p => !p)) continue;
          const d = { n: seg(m, c[0], c[1]), e: seg(m, c[1], c[2]), s: seg(m, c[2], c[3]), w: seg(m, c[3], c[0]) };
          let e = "", dm = 99;
          const ns = d.n <= d.s ? "n" : "s", we = d.w <= d.e ? "w" : "e";
          if (d[ns] <= TOL) { e += ns; dm = d[ns]; }
          if (d[we] <= TOL) { e += we; dm = Math.min(dm, d[we]); }
          if (e && (!best || dm < best.d)) best = { o, e, y, d: dm };
        }
      }
      return best;
    }
    function ground(m, y) {
      const ray = new THREE.Raycaster(), p = new THREE.Vector3();
      ray.setFromCamera({ x: m[0] / cv.clientWidth * 2 - 1, y: -m[1] / cv.clientHeight * 2 + 1 }, G.camera);
      return ray.ray.intersectPlane(new THREE.Plane(new THREE.Vector3(0, 1, 0), -y), p) ? p : null;
    }
    const CURSOR = { n: "ns-resize", s: "ns-resize", w: "ew-resize", e: "ew-resize", nw: "nwse-resize", se: "nwse-resize", ne: "nesw-resize", sw: "nesw-resize" };
    const kindOf = o => RESIZABLE[o.layer];
    const shapeOf = o => ({ kind: kindOf(o), id: kindOf(o) === "plot" ? o.source.plot : o.source.box, name: String(o.title).replace(/^Участок: /, "") });
    cv.addEventListener("mousedown", e => {
      if (e.button !== 0 || !G.open || (gest && gest.saving)) return;
      const h = hit(at(e));
      if (!h) return;
      e.preventDefault(); e.stopImmediatePropagation(); cv.focus();
      gest = { o: h.o, e: h.e, y: h.y, b0: h.o.bbox.slice() };
      G.edge = { id: h.o.id, e: h.e }; G.dragging = true;
    }, true);
    window.addEventListener("mousemove", e => {
      if (!G.open) return;
      if (gest && !gest.saving) {
        e.stopImmediatePropagation();
        const p = ground(at(e), gest.y);
        if (!p) return;
        const b = gest.b0.slice(), X = Math.round(p.x), Z = Math.round(p.z), max = (window.ZDRAG && ZDRAG.MAXSIDE[kindOf(gest.o)]) || 64;
        if (gest.e.includes("w")) b[0] = Math.max(b[3] - max + 1, Math.min(b[3], X));
        if (gest.e.includes("e")) b[3] = Math.min(b[0] + max - 1, Math.max(b[0], X - 1));
        if (gest.e.includes("n")) b[2] = Math.max(b[5] - max + 1, Math.min(b[5], Z));
        if (gest.e.includes("s")) b[5] = Math.min(b[2] + max - 1, Math.max(b[2], Z - 1));
        if (b.some((v, i) => v !== gest.o.bbox[i])) { gest.o.bbox = b; overlays(); }
        note(`${gest.o.title}: ${b[3] - b[0] + 1} × ${b[5] - b[2] + 1}`);
        return;
      }
      if (gest || e.buttons || e.target !== cv) return;
      const h = hit(at(e)), was = G.edge;
      G.edge = h ? { id: h.o.id, e: h.e } : null;
      cv.style.cursor = h ? CURSOR[h.e] : "";
      if (JSON.stringify(was) !== JSON.stringify(G.edge)) overlays();
    }, true);
    window.addEventListener("mouseup", async e => {
      if (!gest || gest.saving) return;
      e.stopImmediatePropagation();
      const g = gest, o = g.o, b = o.bbox;
      if (b.every((v, i) => v === g.b0[i])) { gest = null; G.dragging = false; return; }
      if (!window.ZDRAG) { o.bbox = g.b0; gest = null; G.dragging = false; overlays(); note("Не загрузился модуль границ (zone-drag.js) — обновите страницу"); return; }
      g.saving = true;
      const s = shapeOf(o), box = s.kind === "plot" ? [b[0], null, b[2], b[3], null, b[5]] : b.slice();
      try {
        await ZDRAG.save(s, box);
        ZDRAG.saved($("gpView"), s, g.b0, box, () => loadPlan(false));
        note("");
        loadPlan(false);
      } catch (err) {
        o.bbox = g.b0; overlays();
        ZDRAG.note($("gpView"), "Не сохранилось: " + err.message);
      }
      gest = null; G.dragging = false;
    }, true);
    cv.addEventListener("mouseleave", () => { if (!gest && G.edge) { G.edge = null; cv.style.cursor = ""; overlays(); } });
    window.addEventListener("keydown", e => {
      if (e.key === "Escape" && gest && !gest.saving) { e.stopImmediatePropagation(); gest.o.bbox = gest.b0; gest = null; G.dragging = false; G.edge = null; overlays(); note(""); }
    }, true);
  }

  function move(dt) {
    const k = G.keys, v = new THREE.Vector3();
    const fwd = new THREE.Vector3(-Math.sin(G.yaw), 0, -Math.cos(G.yaw)), right = new THREE.Vector3(Math.cos(G.yaw), 0, -Math.sin(G.yaw));
    if (k.KeyW) v.add(fwd); if (k.KeyS) v.sub(fwd); if (k.KeyD) v.add(right); if (k.KeyA) v.sub(right);
    if (k.KeyE || k.Space) v.y += 1; if (k.KeyQ || k.KeyC) v.y -= 1;
    if (v.lengthSq() > 0) {
      G.fly = null;
      G.camera.position.addScaledVector(v.normalize(), G.speed * (k.ShiftLeft || k.ShiftRight ? 4 : 1) * dt);
    }
    if (G.fly) {
      const f = G.fly, t = Math.min(1, (performance.now() - f.t0) / 900), s = t * t * (3 - 2 * t);
      G.camera.position.lerpVectors(f.from, f.to, s);
      G.yaw = f.yaw0 + (f.yaw1 - f.yaw0) * s; G.pitch = f.p0 + (f.p1 - f.p0) * s;
      if (t >= 1) G.fly = null;
    }
    G.camera.rotation.set(G.pitch, G.yaw, 0);
  }

  function flyTo(target, dist, from) {
    const d = dist || 20;
    const dir = from ? from.clone().sub(target).normalize() : new THREE.Vector3(Math.sin(G.yaw), 0.75, Math.cos(G.yaw)).normalize();
    const to = target.clone().addScaledVector(dir, d);
    const look = target.clone().sub(to);
    let yaw1 = Math.atan2(-look.x, -look.z);
    while (yaw1 - G.yaw > Math.PI) yaw1 -= 2 * Math.PI;
    while (yaw1 - G.yaw < -Math.PI) yaw1 += 2 * Math.PI;
    const p1 = Math.atan2(look.y, Math.hypot(look.x, look.z));
    G.fly = { from: G.camera.position.clone(), to, t0: performance.now(), yaw0: G.yaw, yaw1, p0: G.pitch, p1 };
  }

  // ---------- атлас и модели блоков ----------
  function tile(loc) {
    if (G.tiles.has(loc)) return G.tiles.get(loc);
    const n = G.tiles.size, per = ATLAS / TILE;
    const t = { x: n % per, y: Math.floor(n / per) };
    G.tiles.set(loc, t);
    if (n >= per * per) return t;            // атлас полон: текстура останется пустой
    const img = new Image();
    img.onload = () => {
      const x=t.x*TILE+PAD, y=t.y*TILE+PAD, size=TILE-2*PAD;
      // Preserve the whole texture (doors and other tall textures were cropped).
      G.actx.drawImage(img, 0, 0, img.width, img.height, x, y, size, size);
      // Extruded edges keep mip levels from sampling a different atlas tile.
      G.actx.drawImage(G.atlas,x,y,1,size,x-PAD,y,PAD,size);
      G.actx.drawImage(G.atlas,x+size-1,y,1,size,x+size,y,PAD,size);
      G.actx.drawImage(G.atlas,x-PAD,y,size+2*PAD,1,x-PAD,y-PAD,size+2*PAD,PAD);
      G.actx.drawImage(G.atlas,x-PAD,y+size-1,size+2*PAD,1,x-PAD,y+size,size+2*PAD,PAD);
      G.atex.needsUpdate = true;
      G.renderer.shadowMap.needsUpdate = true;
    };
    img.src = "/api/tex?loc=" + encodeURIComponent(loc);
    return t;
  }

  async function ensureModels(codes) {
    const need = codes.filter(c => c !== "air" && !G.models.has(c));
    for (let i = 0; i < need.length; i += 60) {
      const part = need.slice(i, i + 60);
      const res = await getJSON("/api/blockmodels?v=3&codes=" + encodeURIComponent(part.join(","))) || {};
      for (const c of part) G.models.set(c, prepare(res[c], /^leaves/.test(c), c));
    }
  }

  // Грани модели: углы в долях блока, uv в атласе, затенение по стороне, направление (для кубов — какую грань рисовать).
  function prepare(m, leafy, code = "") {
    if (!m || !m.q || !m.q.length) return null;
    const out = [];
    for (const q of m.q) {
      const tl = q.slice(0, 3), tr = q.slice(3, 6), bl = q.slice(6, 9);
      const br = [tr[0] + bl[0] - tl[0], tr[1] + bl[1] - tl[1], tr[2] + bl[2] - tl[2]];
      const ua = q.slice(9, 11), ub = q.slice(11, 13), uc = q.slice(13, 15), ud = [ub[0] + uc[0] - ua[0], ub[1] + uc[1] - ua[1]];
      const loc=m.tex[q[15]], t = tile(loc);
      const map = uv => [(t.x * TILE + PAD + 0.5 + Math.max(0, Math.min(1, uv[0])) * (TILE - 2*PAD - 1)) / ATLAS,
                         (t.y * TILE + PAD + 0.5 + Math.max(0, Math.min(1, uv[1])) * (TILE - 2*PAD - 1)) / ATLAS];
      let dir = -1;
      for (let k = 0; k < 3 && dir < 0; k++) {
        const v = [tl[k], tr[k], bl[k], br[k]];
        if (v.every(a => Math.abs(a - v[0]) < 1e-3) && (Math.abs(v[0]) < .002 || Math.abs(v[0] - 1) < .002)) {
          const hi = v[0] > 0.5;
          dir = k === 1 ? (hi ? 0 : 1) : k === 2 ? (hi ? 3 : 2) : (hi ? 4 : 5);
        }
      }
      const tint = q[16] || leafy ? VS_VISUALS.tint : [1, 1, 1];
      const kind = /\/glass\//.test(loc) ? "glass" :
        /^tallgrass|^flower|^fern|^crop|^mushroom|^reeds/.test(code) || /grasscoverage/.test(loc) ? "plant" : "solid";
      out.push({ v: [bl, br, tr, bl, tr, tl], uv: [map(uc), map(ud), map(ub), map(uc), map(ub), map(ua)], dir,
                 c: tint, kind });
    }
    return out;
  }

  // ---------- колонки чанков ----------
  const key = (cx, cz) => cx + "," + cz;

  function chunkMesh(d) {
    const batches = Object.fromEntries(["solid","plant","glass"].map(k=>[k,{pos:[],uv:[],col:[]}]));
    const x0 = d.cx * CS, z0 = d.cz * CS;
    const put = (quads, x, y, z, mask) => {
      for (const q of quads) {
        if (mask !== undefined && q.dir >= 0 && !(mask & (1 << q.dir))) continue;
        const {pos,uv,col} = batches[q.kind || "solid"];
        for (let i = 0; i < 6; i++) {
          const p = q.v[i]; pos.push(x - x0 + p[0], y + p[1], z - z0 + p[2]);
          uv.push(q.uv[i][0], q.uv[i][1]); col.push(q.c[0], q.c[1], q.c[2]);
        }
      }
    };
    const c = d.cubes, skip = G.noLeaves ? d.codes.map(s => /^leaves/.test(s)) : null;
    for (let i = 0; i < c.length; i += 5) {
      if (skip && skip[c[i + 3]]) continue;
      const m = G.models.get(d.codes[c[i + 3]]);
      if (m) put(m, x0 + c[i], c[i + 1], z0 + c[i + 2], c[i + 4]);
    }
    const o = d.models;
    for (let i = 0; i < o.length; i += 4) {
      if (skip && skip[o[i + 3]]) continue;
      const m = G.models.get(d.codes[o[i + 3]]);
      if (m) put(m, x0 + o[i], o[i + 1], z0 + o[i + 2]);
    }
    const g = new THREE.Group();
    g.position.set(x0,0,z0);
    for (const [kind,{pos,uv,col}] of Object.entries(batches)) if (pos.length) {
      const geo = new THREE.BufferGeometry();
      geo.setAttribute("position", new THREE.Float32BufferAttribute(pos, 3));
      geo.setAttribute("uv", new THREE.Float32BufferAttribute(uv, 2));
      geo.setAttribute("color", new THREE.Float32BufferAttribute(col, 3));
      geo.computeVertexNormals();
      geo.computeBoundingSphere();
      const mesh = new THREE.Mesh(geo, kind==="glass"?G.glassMat:kind==="plant"?G.plantMat:G.mat);
      mesh.receiveShadow = true; mesh.userData.castsTerrainShadow = kind==="solid";
      mesh.castShadow = mesh.userData.castsTerrainShadow;
      mesh.customDepthMaterial = G.depthMat;
      g.add(mesh);
    }
    const w = d.water;
    if (w && w.length) {
      const wp = [], wc = [];
      const colors = [[0.23, 0.45, 0.72], [0.95, 0.42, 0.1], [0.78, 0.9, 0.98]];
      for (let i = 0; i < w.length; i += 4) {
        const x = x0 + w[i], y = w[i + 1] + 0.88, z = z0 + w[i + 2], k = colors[w[i + 3]] || colors[0];
        for (const [a, b] of [[0, 0], [1, 0], [1, 1], [0, 0], [1, 1], [0, 1]]) { wp.push(x - x0 + a, y, z - z0 + b); wc.push(...k); }
      }
      const geo = new THREE.BufferGeometry();
      geo.setAttribute("position", new THREE.Float32BufferAttribute(wp, 3));
      geo.setAttribute("color", new THREE.Float32BufferAttribute(wc, 3));
      geo.computeVertexNormals();
      const m = new THREE.Mesh(geo, G.waterMat); m.receiveShadow=true; m.renderOrder = 2; g.add(m);
    }
    const diffBoxes=(flat,mat)=>{const mesh=boxes(flat,3,mat);mesh.position.set(-x0,0,-z0);g.add(mesh);};
    if (d.dig && d.dig.length) diffBoxes(d.dig, G.digMat);
    if (d.place && d.place.length) diffBoxes(d.place.flatMap(p => p.slice(0, 3)), G.placeMat);
    return g;
  }

  function boxes(flat, stride, mat) {
    const n = flat.length / stride, m = new THREE.InstancedMesh(G.box, mat, n), t = new THREE.Matrix4();
    for (let i = 0; i < n; i++) { t.makeTranslation(flat[i * stride] + .5, flat[i * stride + 1] + .5, flat[i * stride + 2] + .5); m.setMatrixAt(i, t); }
    m.renderOrder = 3;
    m.frustumCulled = false;      // r128: границы экземпляров не считаются — иначе всё отсекается по одному кубу в начале координат
    return m;
  }

  async function loadChunk(cx, cz) {
    const k = key(cx, cz), mode = G.mode, ch = { state: "loading", mode };
    G.chunks.set(k, ch); G.loading++;
    try {
      const d = await getJSON(`/api/genplan/chunk?cx=${cx}&cz=${cz}&mode=${mode}`);
      if (!d || d.error) { ch.state = "error"; ch.retry = performance.now() + 15000; return; }
      if (d.missing) { ch.state = "missing"; ch.retry = performance.now() + 4000; G.missing.add(k); return; }
      await ensureModels(d.codes);
      if (G.chunks.get(k) !== ch || ch.mode !== G.mode) return;
      ch.group = chunkMesh(d); ch.state = "ready"; ch.ts = d.ts;
      G.world.add(ch.group);
      G.renderer.shadowMap.needsUpdate = true;
    } finally { G.loading--; }
  }

  function dropChunk(k) {
    const ch = G.chunks.get(k);
    if (ch && ch.group) {
      G.world.remove(ch.group);
      ch.group.traverse(o => { if (o.geometry && o.geometry !== G.box) o.geometry.dispose(); });
    }
    G.chunks.delete(k);
    if (G.renderer) G.renderer.shadowMap.needsUpdate = true;
  }

  function stream() {
    const p = G.camera.position, r = G.radius, cx0 = Math.floor(p.x / CS), cz0 = Math.floor(p.z / CS), n = Math.ceil(r / CS);
    const want = [];
    for (let dx = -n; dx <= n; dx++) for (let dz = -n; dz <= n; dz++) {
      const cx = cx0 + dx, cz = cz0 + dz, ddx = (cx + .5) * CS - p.x, ddz = (cz + .5) * CS - p.z, d = Math.hypot(ddx, ddz);
      if (d <= r + CS * .75) want.push([d, cx, cz]);
    }
    want.sort((a, b) => a[0] - b[0]);
    const now = performance.now();
    for (const [, cx, cz] of want) {
      if (G.loading >= 6) break;
      const ch = G.chunks.get(key(cx, cz));
      if (!ch || ((ch.state === "missing" || ch.state === "error") && now > ch.retry)) loadChunk(cx, cz);
    }
    for (const [k, ch] of G.chunks) {
      const [cx, cz] = k.split(",").map(Number);
      if (Math.hypot((cx + .5) * CS - p.x, (cz + .5) * CS - p.z) > r + CS * 2.5 && ch.state !== "loading") dropChunk(k);
    }
    // Колонок нет в снимках: попросить мод (не чаще раза в 5 с).
    if (G.missing.size && now - G.askedAt > 5000) {
      G.askedAt = now;
      const cols = [...G.missing].slice(0, 120).map(k => k.split(",").map(Number));
      G.missing.clear();
      post("genplanscan", { cols });
    }
  }

  function reloadChunks() { for (const k of [...G.chunks.keys()]) dropChunk(k); }

  async function rescanAround() {
    const p = G.camera.position, n = Math.ceil(G.radius / CS), cols = [];
    for (let dx = -n; dx <= n; dx++) for (let dz = -n; dz <= n; dz++) cols.push([Math.floor(p.x / CS) + dx, Math.floor(p.z / CS) + dz]);
    const r = await post("genplanscan", { cols, force: true });
    note((r && r.message) || "не вышло");
    setTimeout(() => { reloadChunks(); }, 4000);
  }

  // ---------- план: список, подробности, контуры ----------
  async function loadPlan(force, rebuild) {
    const p = await getJSON("/api/genplan" + (rebuild ? "?force=1" : ""));
    if (!p || p.error) { $("gpStat").textContent = "План не собрался: " + ((p && p.error) || "нет ответа"); return; }
    const fresh = !G.plan;
    G.plan = p; G.planAt = performance.now();
    $("gpTs").textContent = new Date(p.ts * 1000).toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" });
    $("gpPlaces").innerHTML = p.places.map(q => `<button class="small${q.id === G.place ? " on" : ""}" data-place="${q.id}">${esc(q.name)}</button>`).join("");
    status();
    list(); overlays(); detail();
    if (fresh && p.places.length) goPlace(G.place || p.places[0].id);
    if (rebuild && G.mode !== "now") reloadChunks();
  }

  function status() {
    const p = G.plan; if (!p) return;
    const t = p.terrain || {}, st = t.state || {};
    $("gpStat").innerHTML = `Местность: снято ${t.scanned} колонок, плану нужно ${t.needed}` +
      (t.missing && t.missing.length ? `, не хватает ${t.missing.length}` : "") +
      (st.queue ? ` · мод снимает: в очереди ${st.queue}` : "") + (st.error ? ` · <span style="color:var(--red)">${esc(st.error)}</span>` : "");
  }

  // Развалины — только рядом с выбранным местом (снимки захватывают районы карты по 512 блоков, а в них их сотни).
  function near(o, r) {
    const p = G.plan && G.plan.places.find(q => q.id === G.place), b = o.bbox;
    if (!p || !p.center || !b) return true;
    return Math.hypot((b[0] + b[3]) / 2 - p.center[0], (b[2] + b[5]) / 2 - p.center[p.center.length - 1]) <= r;
  }
  const visible = o => G.layers[o.layer] !== false &&
    (o.layer === "ruin" ? near(o, 200) : !G.place || !o.place || o.place === G.place);

  function list() {
    const p = G.plan; if (!p) return;
    const by = {};
    for (const o of p.objects) if (visible(o) && LAYERS[o.layer]) (by[o.layer] = by[o.layer] || []).push(o);
    let html = "";
    for (const [layer, info] of Object.entries(LAYERS)) {
      const arr = by[layer]; if (!arr || !arr.length) continue;
      arr.sort((a, b) => (a.state === "done") - (b.state === "done") || String(a.title).localeCompare(String(b.title), "ru"));
      html += `<div class="gpgroup">${info.name} · ${arr.length}</div>`;
      for (const o of arr) {
        const conf = (o.conflicts || []).length;
        html += `<div class="gpobj${o.id === G.sel ? " on" : ""}" data-id="${esc(o.id)}"><div class="t"><b>${esc(ru(o.title))}</b>` +
          `<span class="gpchip ${o.state}">${STATE[o.state] || esc(o.state)}</span>${conf ? `<span class="gpchip warn">⚠ ${conf}</span>` : ""}</div>` +
          `<div class="m">${esc(ruL((o.progress && o.progress.text) || ""))}</div></div>`;
      }
    }
    $("gpList").innerHTML = html || `<div class="meta">В этом месте плана нет.</div>`;
  }

  function center(o) {
    const b = o.bbox; if (!b) return null;
    return new THREE.Vector3((b[0] + b[3] + 1) / 2, (b[1] + b[4] + 1) / 2, (b[2] + b[5] + 1) / 2);
  }

  async function select(id, fly) {
    G.sel = id;
    list(); detail(); overlays();
    const o = G.plan.objects.find(x => x.id === id);
    if (!o) return;
    if (fly) {
      const s = o.sections && (o.sections.find(q => q.status === "active") || o.sections.find(q => q.why) || o.sections[0]);
      if (s) {
        // Длинная дорога: к текущему участку (или первому препятствию), а не к середине всей трассы.
        const y = (s.y || (o.sections.find(q => q.y) || {}).y || 116) + 1;
        const t = new THREE.Vector3((s.a[0] + s.b[0]) / 2 + .5, y, (s.a[1] + s.b[1]) / 2 + .5);
        // Сбоку и невысоко — вдоль трассы под кронами, а не над лесом.
        const along = new THREE.Vector3(s.b[0] - s.a[0], 0, s.b[1] - s.a[1]).normalize();
        flyTo(t, 16, t.clone().add(new THREE.Vector3(-along.z * 0.8 - along.x * 0.6, 0.45, along.x * 0.8 - along.z * 0.6)));
      } else {
        const c = center(o), b = o.bbox;
        if (c && b) flyTo(c, Math.max(14, Math.min(70, Math.hypot(b[3] - b[0], b[5] - b[2]) * 0.9)));
      }
    }
    if (o.cellCount && G.mode === "now") {
      const full = await getJSON("/api/genplan/object?id=" + encodeURIComponent(id));
      if (full && full.cells && G.sel === id) { G.selCells = full; overlays(); detail(full); }
    } else G.selCells = null;
  }

  function detail(full) {
    const o = G.plan && G.plan.objects.find(x => x.id === G.sel), box = $("gpDetail");
    if (!o) { box.innerHTML = `<div class="meta">Щёлкните объект в списке — камера подлетит к нему.</div>`; return; }
    let h = `<b>${esc(ru(o.title))}</b> <span class="gpchip ${o.state}">${STATE[o.state] || esc(o.state)}</span><div class="meta">${esc(ru(o.kind))}` +
      `${o.builder ? " · строит житель " + o.builder : ""}${o.bbox ? " · " + game(o.bbox[0], o.bbox[2]) + " … " + game(o.bbox[3], o.bbox[5]) : ""}</div>`;
    if (o.progress && o.progress.text) h += `<div title="${esc(o.progress.text)}">${esc(ruL(o.progress.text))}</div>`;
    if (full && full.cells) h += `<div class="meta">клеток в плане ${full.cells.length}; вынуть ${full.dig}, поставить ${full.place}</div>`;
    if (o.sections) {
      h += `<div class="sec">` + o.sections.map(s => {
        const cls = s.why && s.source !== "unknown" ? "bad" : s.status === "done" ? "done" : s.status === "active" ? "active" : "";
        const a = s.a, y = s.y || 0;
        return `<span class="${cls}" data-at="${a[0]},${y},${a[1]}" title="участок ${s.i + 1}: ${esc(s.status)}; ${esc(s.source)}${s.why ? "; " + esc(ruL(s.why)) : ""}">${s.i + 1}</span>`;
      }).join("") + `</div>`;
    }
    for (const c of (o.conflicts || []).slice(0, 12))
      h += `<div class="conf" ${c.at ? `data-at="${c.at.join(",")}"` : ""} title="${esc(c.why)}">⚠ ${esc(ruL(c.why))}</div>`;
    box.innerHTML = h;
  }

  function overlays() {
    if (!G.ready || !G.plan) return;
    for (const c of [...G.over.children]) { G.over.remove(c); if (c.geometry && c.geometry !== G.box) c.geometry.dispose(); }
    for (const o of G.plan.objects) {
      if (!visible(o) || !LAYERS[o.layer]) continue;
      const on = o.id === G.sel, color = on ? 0xffe08a : LAYERS[o.layer].color;
      if (o.layer === "road" && o.points) {
        const pts = [], cols = [];
        o.sections.forEach((s, i) => {
          const y = (s.y || (o.sections.find(q => q.y) || {}).y || 116) + 0.25;
          const c = s.why && s.source !== "unknown" ? [0.84, 0.42, 0.31] : s.status === "done" ? [0.5, 0.75, 0.42] : s.status === "active" ? [0.85, 0.64, 0.25] : [0.75, 0.75, 0.75];
          pts.push(s.a[0] + .5, y, s.a[1] + .5, s.b[0] + .5, y, s.b[1] + .5); cols.push(...c, ...c);
        });
        const geo = new THREE.BufferGeometry();
        geo.setAttribute("position", new THREE.Float32BufferAttribute(pts, 3));
        geo.setAttribute("color", new THREE.Float32BufferAttribute(cols, 3));
        G.over.add(new THREE.LineSegments(geo, new THREE.LineBasicMaterial({ vertexColors: true, depthTest: !on })));
        continue;
      }
      const b = o.bbox; if (!b) continue;
      const w = b[3] - b[0] + 1, h = Math.max(0.1, b[4] - b[1] + 1), d = b[5] - b[2] + 1;
      const e = new THREE.LineSegments(new THREE.EdgesGeometry(new THREE.BoxGeometry(w, h, d)),
        new THREE.LineBasicMaterial({ color, transparent: !on, opacity: on ? 1 : 0.75, depthTest: !on }));
      e.position.set(b[0] + w / 2, b[1] + h / 2, b[2] + d / 2);
      G.over.add(e);
      if (G.edge && G.edge.id === o.id) {         // край под мышью (edgeDrag) — белым поверх всего, сверху и снизу
        const x0 = b[0], x1 = b[3] + 1, z0 = b[2], z1 = b[5] + 1, pts = [], k = G.edge.e;
        for (const y of [b[1], b[1] + h]) {
          if (k.includes("n")) pts.push(x0, y, z0, x1, y, z0);
          if (k.includes("s")) pts.push(x0, y, z1, x1, y, z1);
          if (k.includes("w")) pts.push(x0, y, z0, x0, y, z1);
          if (k.includes("e")) pts.push(x1, y, z0, x1, y, z1);
        }
        const geo = new THREE.BufferGeometry();
        geo.setAttribute("position", new THREE.Float32BufferAttribute(pts, 3));
        G.over.add(new THREE.LineSegments(geo, new THREE.LineBasicMaterial({ color: 0xffffff, depthTest: false })));
      }
    }
    // Выбранный объект в режиме «Сейчас»: его клетки призраками поверх местности.
    const f = G.selCells;
    if (f && f.id === G.sel && G.mode === "now") {
      const solid = f.cells.filter(c => c[3] !== "air"), air = f.cells.filter(c => c[3] === "air");
      const ghost = new THREE.MeshBasicMaterial({ color: (LAYERS[f.layer] || {}).color || 0xffffff, transparent: true, opacity: 0.35, depthWrite: false });
      if (solid.length) G.over.add(boxes(solid.flatMap(c => c.slice(0, 3)), 3, ghost));
      if (air.length && air.length < 20000) {
        const holes = new THREE.MeshBasicMaterial({ color: 0x6fa3c8, transparent: true, opacity: 0.12, depthWrite: false });
        G.over.add(boxes(air.flatMap(c => c.slice(0, 3)), 3, holes));
      }
    }
  }

  function setMode(m) {
    if (!MODES[m]) return;
    G.mode = m;
    for (const b of document.querySelectorAll("#gpModes [data-mode]")) b.classList.toggle("on", b.dataset.mode === m);
    reloadChunks(); overlays();
    note(m === "after" ? "После стройки: всё незаконченное из плана поставлено и вынуто, как задумано." :
         m === "diff" ? "Разница: красное — вынуть, зелёное — поставить." : "");
  }

  function goPlace(id) {
    G.place = id;
    for (const b of document.querySelectorAll("#gpPlaces [data-place]")) b.classList.toggle("on", b.dataset.place === id);
    list(); overlays();
    const p = G.plan && G.plan.places.find(q => q.id === id);
    if (p && p.center) {
      const t = new THREE.Vector3(p.center[0] + .5, 118, p.center[p.center.length - 1] + .5);
      G.camera.position.set(t.x + 30, t.y + 40, t.z + 45);
      G.yaw = Math.atan2(30, 45); G.pitch = -0.62; G.fly = null;
      reloadChunks();
    }
  }

  // ---------- кадр ----------
  function frame(t) {
    if (!G.open) return;
    requestAnimationFrame(frame);
    const dt = Math.min(0.1, (t - (G.last || t)) / 1000); G.last = t;
    move(dt);
    if (t - (G.shadowAt || 0) > 250) {
      G.shadowAt=t;
      if (G.lightRig.move(G.camera.position)) G.renderer.shadowMap.needsUpdate=true;
      for (const ch of G.chunks.values()) if(ch.group) {
        const near=ch.group.position.distanceTo(new THREE.Vector3(G.camera.position.x,0,G.camera.position.z))<120;
        ch.group.traverse(o=>{if(o.userData.castsTerrainShadow!==undefined)o.castShadow=near&&o.userData.castsTerrainShadow;});
      }
    }
    // Туман — по дальности и высоте: сверху видно дальше, чем у земли.
    const lift = Math.max(0, G.camera.position.y - 120);
    G.scene.fog.near = G.radius * 0.75 + lift; G.scene.fog.far = G.radius * 1.4 + lift;
    if (t - G.streamAt > 150) { G.streamAt = t; stream(); }
    if (t - G.planAt > 30000 && !G.dragging) { G.planAt = t; loadPlan(false); }   // пока тянут край — план не подменять
    G.renderer.render(G.scene, G.camera);
    const p = G.camera.position;
    let ready = 0; for (const ch of G.chunks.values()) if (ch.state === "ready") ready++;
    $("gpHud").textContent = `${MODES[G.mode]} · ${Math.floor(p.x)} ${Math.floor(p.y)} ${Math.floor(p.z)}  (на карте ${game(Math.floor(p.x), Math.floor(p.z))})\n` +
      `колонок ${ready}${G.loading ? ", грузится " + G.loading : ""} · скорость ${Math.round(G.speed)} бл/с`;
    // Подпись выбранного объекта над ним.
    const o = G.sel && G.plan && G.plan.objects.find(x => x.id === G.sel), lab = $("gpLabel");
    if (o && o.bbox) {
      const c = center(o); c.y = o.bbox[4] + 1.5;
      const v = c.clone().project(G.camera), cv = G.renderer.domElement;
      if (v.z < 1 && Math.abs(v.x) < 1.1 && Math.abs(v.y) < 1.1) {
        lab.style.left = ((v.x + 1) / 2 * cv.clientWidth) + "px"; lab.style.top = ((1 - v.y) / 2 * cv.clientHeight) + "px";
        lab.textContent = o.title; lab.classList.remove("hide");
      } else lab.classList.add("hide");
    } else lab.classList.add("hide");
  }

  window.GP3D = {
    async open(root) {
      if (!G.root) {
        G.root = root; layout(root);
        try { await setup(); } catch (e) { root.querySelector("#gpStat").textContent = "Не загрузился three.js: " + e.message; return; }
        setMode("now");
        await loadPlan(false);
      }
      if (G.open) return;
      G.open = true; resize(); G.last = 0;
      requestAnimationFrame(frame);
    },
    close() { G.open = false; G.keys = {}; },
    state: () => G,             // для отладки из консоли браузера
  };
})();
