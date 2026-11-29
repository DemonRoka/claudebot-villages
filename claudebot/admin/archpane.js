// «Поселения → Архитектор»: заявки архитектору деревни, разметка улиц и участков, чертежи (admin/archview.py).
// Грузится из panel.html; узнаёт выбранное место из ARCH.card(cur) (зовёт панель при каждой перерисовке деревни).
(function () {
  const $ = id => document.getElementById(id);
  const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
  const STATE = { queued: "в очереди", working: "чертит", done: "готово", failed: "не вышло", cancelled: "отменено", ask: "не на названной точке — ждёт согласия" };
  const STATE_COLOR = { queued: "#9a8a5a", working: "#5a8ad0", done: "#5aa06a", failed: "#c45a4a", cancelled: "#888", ask: "#d9a33a", proposed: "#d9a33a", accepting: "#5a8ad0", accepted: "#5aa06a" };
  const REL_STATE = { proposed: "предложено — ждёт решения", accepting: "принимается по этапам", accepted: "принято" };
  const ACTION = { keep: "оставить", move: "перенести", rebuild: "перестроить", dismantle: "разобрать", new: "новое" };
  const stageColor = n => `hsl(${(((+n || 1) - 1) * 67 + 20) % 360},70%,55%)`;
  const PLOT_COLOR = { free: "#8a8a8a", taken: "#d9a33a", built: "#5aa06a" };
  const money = v => "$" + (+v || 0).toFixed(2);

  const ARCH = window.ARCH = {
    cur: null, place: "base", data: null, at: 0, busy: false, plan: null, planData: null, planBusy: false,
    ready: false, timer: null, rel: null,
    key(cur) { return !cur || cur.id == null ? "base" : String(cur.id); },
    el() { return $("vilArch"); },
    shown() {
      const el = this.el(), tabOn = typeof tab !== "undefined" ? tab === "village" : true;
      return !!el && tabOn && !el.closest("[data-pane-body]").classList.contains("hide");
    },
    card(cur) {
      this.cur = cur;
      const k = this.key(cur);
      if (k !== this.place) { this.place = k; this.rel = null; this.data = null; this.plan = null; this.planData = null; this.at = 0; }
      if (!this.shown()) return;
      this.ensure();
      this.load();
      this.render();
    },
    // постоянный каркас: форма не перерисовывается (иначе стирается набираемый текст)
    ensure() {
      const el = this.el();
      if (this.ready && el.querySelector("#archBody")) return;
      el.innerHTML = `<div class="vbtns" style="margin-bottom:6px;flex-wrap:wrap;gap:8px;align-items:center">
          <label>Модель <select id="archModel"><option value="opus">Opus</option><option value="sonnet">Sonnet</option><option value="haiku">Haiku</option></select></label>
          <label title="Сколько заявок жителей в сутки архитектор берёт для этой деревни (заявки админа не в счёт)">В сутки <input id="archCap" type="number" min="1" max="50" style="width:52px"></label>
          <span id="archSpent" class="muted"></span>
          <button class="small" id="archRef" title="Перечитать сейчас (само — раз в 20 секунд)">⟳ Обновить</button>
        </div>
        <div class="vbtns" style="margin-bottom:6px;flex-wrap:wrap;gap:6px;align-items:center;border:1px solid #555;padding:4px 6px">
          <b>Перестроить деревню</b>
          <input id="archRelText" value="перестроить деревню" style="flex:1 1 220px;min-width:160px">
          <button class="small" id="archRelSend">Перестроить деревню</button>
        </div>
        <details class="fold" open><summary>Новая заявка</summary>
          <div class="vbtns" style="gap:6px;flex-wrap:wrap;margin:6px 0">
            <input id="archText" placeholder="Что нужно деревне, например: колодец и три дома у площади" style="flex:1 1 280px;min-width:180px">
            <input id="archBuilder" placeholder="id строителя (можно пусто)" style="width:170px" title="Номер жителя-бота, который будет строить; пусто — как решит архитектор">
            <button class="small" id="archSend">Отправить архитектору</button>
          </div>
        </details>
        <div id="archPlan"></div>
        <div id="archBody"></div>`;
      this.ready = true;
      $("archRef").onclick = () => this.load(true);
      $("archModel").onchange = e => this.post({ op: "model", model: e.target.value });
      $("archCap").onchange = e => this.post({ op: "cap", cap: +e.target.value });
      $("archSend").onclick = () => {
        const t = $("archText").value.trim();
        if (!t) return;
        this.post({ op: "request", text: t, builder: $("archBuilder").value.trim() }).then(ok => { if (ok) $("archText").value = ""; });
      };
      $("archRelSend").onclick = async () => {
        const t = ($("archRelText").value || "").trim() || "перестроить деревню";
        if (!await ask("Архитектор предложит новую разметку всей деревни. Ничего не изменится, пока вы не примете этапы. Отправить?")) return;
        this.post({ op: "relayout", text: t });
      };
      el.addEventListener("click", async e => {
        const feedback = e.target.closest("[data-archfeedback]");
        if (feedback) {
          e.stopPropagation();
          const note = $("archFeedbackNote");
          this.post({ op: "feedback", plan: this.plan, rating: +feedback.dataset.archfeedback, note: note ? note.value : "" }).then(ok => {
            if (ok && $("archFeedbackSaved")) $("archFeedbackSaved").textContent = "Сохранено. Учту в следующих проектах этой деревни.";
          });
          return;
        }
        const sr = e.target.closest("[data-archstyle]");
        if (sr) { this.post({ op: "style-review" }); return; }
        const b = e.target.closest("[data-archact]");
        if (b) { this.post({ op: b.dataset.archact, id: b.dataset.id }); return; }
        const ac = e.target.closest("[data-archaccept]");
        if (ac) {
          const n = +ac.dataset.archaccept;
          if (!await ask(`Принять этап ${n}? Архитектор создаст по нему заказы и заявки.`)) return;
          this.post({ op: "accept", id: ac.dataset.id, stage: n });
          return;
        }
        const rc = e.target.closest("[data-archrelclose]");
        if (rc) { this.rel = null; this.render(); return; }
        const rr = e.target.closest("[data-archrel]");
        if (rr) { this.rel = rr.dataset.archrel; this.render(); return; }
        const r = e.target.closest("[data-archplan]");
        if (r) { this.openPlan(r.dataset.archplan); }
        const x = e.target.closest("[data-archclose]");
        if (x) { this.plan = null; this.planData = null; this.render(); }
      });
    },
    post(p) {
      p.place = this.place;
      return (typeof act === "function" ? act("architect", p) : Promise.resolve(false)).then(ok => { this.load(true); return ok; });
    },
    load(force) {
      if (this.busy) return;
      if (!force && Date.now() - this.at < 20000) return;
      this.busy = true;
      const place = this.place;
      fetch(`/api/architect?place=${encodeURIComponent(place)}`).then(r => r.json())
        .then(d => { if (place === this.place) { this.data = d; this.at = Date.now(); } })
        .catch(() => {}).finally(() => { this.busy = false; this.render(); });
    },
    openPlan(name) {
      this.plan = name; this.planData = null; this.render();
      const place = this.place;
      fetch(`/api/architect?place=${encodeURIComponent(place)}&plan=${encodeURIComponent(name)}`).then(r => r.json())
        .then(d => { if (place === this.place && this.plan === name) { this.planData = d; this.render(); } })
        .catch(() => { if (this.plan === name) { this.planData = { ok: false, error: "не прочитался" }; this.render(); } });
    },
    render() {
      if (!this.ready || !this.shown()) return;
      this.renderPlan();
      const body = $("archBody"), d = this.data;
      if (!body) return;
      if (!d) { body.innerHTML = `<div class="empty">Читаю архитектора…</div>`; return; }
      if (d.ok === false) { body.innerHTML = `<div class="empty">Архитектор не прочитан: ${esc(d.error || "?")}</div>`; return; }
      const ms = $("archModel");
      if (ms && d.model && document.activeElement !== ms) ms.value = d.model;
      $("archSpent").textContent = "потрачено " + money(d.spent);
      const cap = $("archCap");
      if (cap && document.activeElement !== cap) cap.value = d.dailyCap || 5;
      let h = "";
      if (this.rel) h += this.relHtml(d);
      h += this.styleHtml(d.style);
      h += `<h4>Разметка</h4>` + this.layoutSvg(d);
      h += `<h4>Заявки <span class="count">${(d.requests || []).length || ""}</span></h4>` + this.requestsHtml(d);
      if (d.book) h += `<details class="fold"><summary>Книга архитектора</summary><pre style="white-space:pre-wrap">${esc(d.book)}</pre></details>`;
      const openKeys = [...body.querySelectorAll("details[data-k][open]")].map(x => x.dataset.k);
      body.innerHTML = h;
      body.querySelectorAll("details[data-k]").forEach(x => { if (openKeys.includes(x.dataset.k)) x.open = true; });
    },
    renderPlan() {
      // Keep the iframe in place while the requests/layout refresh every 20 s.
      // Recreating it on each poll would reset the camera and GPU scene.
      const host = $("archPlan");
      if (!host) return;
      const key = this.place + "/" + (this.plan || "");
      if (host.dataset.planKey === key && host.planData === this.planData) return;
      host.innerHTML = this.plan ? this.planHtml() : "";
      host.dataset.planKey = key;
      host.planData = this.planData;
    },
    // «Стиль деревни» (22.11.2026: пересматривает архитектор раз в игровую неделю; была отдельная вкладка «Стиль»)
    styleHtml(s) {
      if (!s) return "";
      const date = t => t ? new Date(t * 1000).toLocaleString("ru-RU", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" }) : "?";
      let h = `<h4>Стиль деревни</h4><div class="commsec" style="margin-bottom:8px">`;
      if (!s.exists) return h + `<div class="muted">Стиля пока нет — он появится, как только жители осмотрят землю и выберут дерево.</div></div>`;
      const p = s.parts || {};
      h += `<div><b>${esc(s.name || "без названия")}</b></div>`;
      if (s.text) h += `<div class="meta" style="white-space:pre-wrap">${esc(window.ruText ? ruText(s.text) : s.text)}</div>`;
      const rt = x => window.ruText ? ruText(x) : x;
      h += `<div class="meta">стены: ${esc(rt(p.walls || "—"))} · крыша: ${esc(rt(p.roof || "—"))}${p.roofShape ? " (" + esc(p.roofShape) + ")" : ""}`
        + `${p.floor ? " · пол: " + esc(p.floor) : ""}${p.foundation ? " · фундамент: " + esc(p.foundation) : ""}${p.height ? " · высота стен " + esc(p.height) : ""}</div>`;
      if (p.accents) h += `<div class="meta">отделка: ${esc(p.accents)}</div>`;
      const r = s.review;
      h += r && r.at
        ? `<div class="meta">пересмотрен: ${esc(date(r.at))} — ${r.decision === "keep" ? "оставлен" : "изменён" + (r.change ? " (" + esc(r.change) + ")" : "")}${r.why ? ": " + esc(r.why) : ""}</div>`
        : `<div class="meta">ещё не пересматривался</div>`;
      if (s.queued) h += `<div class="meta">пересмотр в очереди</div>`;
      else if (!s.on) h += `<div class="meta">архитектор выключен — стиль остаётся как есть</div>`;
      else if (s.today != null && s.nextReviewDay != null) {
        const n = s.nextReviewDay - s.today;
        h += `<div class="meta">${n > 0 ? "следующий пересмотр — через " + esc(n) + " игровых дн." : "следующий пересмотр — в ближайший игровой день"}</div>`;
      } else h += `<div class="meta">следующий пересмотр — когда сервер запущен (календарь игры не прочитан)</div>`;
      const hist = Array.isArray(s.history) ? s.history : [];
      if (hist.length) h += `<details class="fold" data-k="arch-style-hist"><summary>как менялся (${hist.length})</summary>${hist.slice().reverse().map(x =>
        `<div class="meta">${esc(date(x.at))}: «${esc(x.from || "?")}» → «${esc(x.to || "?")}» — ${esc(x.change || "")}${x.why ? " (" + esc(x.why) + ")" : ""}</div>`).join("")}</details>`;
      h += `<div class="vbtns" style="margin-top:4px"><button class="small" data-archstyle="1"${s.queued || !s.on ? " disabled" : ""}>Пересмотреть сейчас</button></div>`;
      return h + `</div>`;
    },
    requestsHtml(d) {
      const R = (d.requests || []).slice().sort((a, b) => (b.t || 0) - (a.t || 0));
      if (!R.length) return `<div class="muted">Заявок нет.</div>`;
      return R.map(r => {
        const rounds = (r.rounds || []).map((q, i) => `<div class="meta">круг ${i + 1}: ${Math.round(q.seconds || 0)} с, ${money(q.cost)}${q.ok === false ? ", не вышло" : ""}`
          + ((q.defects || []).length ? `, <span title="${esc((q.defects || []).join("; "))}">дефекты: ${(q.defects || []).length} (в подсказке)</span>` : "") + `</div>`).join("");
        const btns = (r.state === "queued" || r.state === "failed" || r.state === "ask" ? `<button class="small warn" data-archact="cancel" data-id="${esc(r.id)}">Отменить</button> ` : "")
          + (r.state === "done" || r.state === "failed" ? `<button class="small" data-archact="redo" data-id="${esc(r.id)}">Заново</button>` : "");
        const isRel = r.kind === "relayout";
        const open = r.state === "done" && r.plan;
        const relOpen = isRel && !!(r.after || r.moves);
        const when = r.t ? new Date(r.t * 1000).toLocaleString("ru-RU", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" }) : "";
        return `<div class="commsec" style="margin-bottom:8px;${open || relOpen ? "cursor:pointer" : ""}" ${open ? `data-archplan="${esc(r.plan)}" title="Открыть чертёж"` : ""}${relOpen ? `data-archrel="${esc(r.id)}" title="Открыть перестройку"` : ""}>
          <div><b>${isRel ? "Перестройка деревни: " : ""}${esc(r.text)}</b></div>
          <div class="meta"><span style="color:${STATE_COLOR[r.state] || "#888"}">${esc((isRel ? REL_STATE[r.state] : null) || STATE[r.state] || r.state)}</span>
            · ${esc(r.byName || "?")}${r.model ? " · " + esc(window.brainModelLabel ? brainModelLabel(r.model) : r.model) : ""} · ${money(r.cost)}${when ? " · " + esc(when) : ""}${r.plan ? ` · <span title="${esc(r.plan)}">есть чертёж</span>` : ""}</div>
          ${rounds}
          ${r.error ? `<div class="meta" style="color:#c45a4a">${window.ruLogHtml ? ruLogHtml(r.error) : esc(r.error)}</div>` : ""}
          ${r.knowledge?.ids ? `<div class="meta">Библиотека: ${esc(r.knowledge.ids.join(", "))}</div>` : ""}
          ${r.vision?.skipped ? `<div class="meta">Зрение пропущено: ${esc(r.vision.skipped)}</div>` : r.vision?.reviewedRound ? `<div class="meta">Зрение: модель получила обзор и фасад, круг ${esc(r.vision.reviewedRound)}.</div>` : ""}
          ${(r.warnings || []).length ? `<div class="meta">${r.warnings.map(esc).join("<br>")}</div>` : ""}
          ${r.rationale ? `<div style="white-space:pre-wrap">${esc(r.rationale)}</div>` : ""}
          ${r.say ? `<div class="muted" style="white-space:pre-wrap">${esc(r.say)}</div>` : ""}
          ${btns ? `<div class="vbtns" style="margin-top:4px">${btns}</div>` : ""}</div>`;
      }).join("");
    },
    layoutSvg(d) {
      const L = d.layout || {}, plots = L.plots || [], features = L.features || [], streets = L.streets || [], sq = L.square, plans = d.plans || [];
      const xs = [], zs = [];
      plots.forEach(p => { if (p.box) { xs.push(p.box[0], p.box[2]); zs.push(p.box[1], p.box[3]); } });
      features.forEach(f => (f.boxes || []).forEach(b => { xs.push(b[0], b[2]); zs.push(b[1], b[3]); }));
      streets.forEach(s => (s.points || []).forEach(q => { xs.push(q[0]); zs.push(q[1]); }));
      if (sq && sq.center) { xs.push(sq.center[0] - sq.r, sq.center[0] + sq.r); zs.push(sq.center[1] - sq.r, sq.center[1] + sq.r); }
      plans.forEach(p => (p.masses || []).forEach(m => { xs.push(m.box[0], m.box[2]); zs.push(m.box[1], m.box[3]); }));
      if (!xs.length) return `<div class="muted">Разметки пока нет.</div>` + (L.notes ? `<div style="white-space:pre-wrap">${esc(L.notes)}</div>` : "");
      const pad = 6, x0 = Math.min(...xs) - pad, x1 = Math.max(...xs) + pad, z0 = Math.min(...zs) - pad, z1 = Math.max(...zs) + pad;
      const W = Math.max(1, x1 - x0), H = Math.max(1, z1 - z0), sc = 560 / Math.max(W, H);
      const X = x => ((x - x0) * sc).toFixed(1), Z = z => ((z - z0) * sc).toFixed(1);
      let s = `<svg viewBox="0 0 ${(W * sc).toFixed(0)} ${(H * sc).toFixed(0)}" width="${(W * sc).toFixed(0)}" height="${(H * sc).toFixed(0)}" style="max-width:100%;height:auto;background:#2a2a24;border:1px solid #555">`;
      features.forEach(f => (f.boxes || []).forEach(([a, b, c, e]) => {
        const col = f.kind === "access" ? "#7fbfdb" : f.kind === "ruin" ? "#ba8acb" : "#bca073";
        s += `<rect x="${X(a)}" y="${Z(b)}" width="${((c - a + 1) * sc).toFixed(1)}" height="${((e - b + 1) * sc).toFixed(1)}" fill="${col}" fill-opacity=".15" stroke="${col}" stroke-width=".6"><title>${esc(f.title || f.id)}: ${esc(f.notes || "")}</title></rect>`;
      }));
      streets.forEach(st => {
        const pts = (st.points || []).map(q => X(q[0]) + "," + Z(q[1])).join(" ");
        s += `<polyline points="${pts}" fill="none" stroke="#6b6b64" stroke-linecap="round" stroke-linejoin="round" stroke-width="${((st.width || 3) * sc).toFixed(1)}"><title>${esc(st.id)}: улица, ширина ${esc(st.width)}</title></polyline>`;
      });
      if (sq && sq.center) s += `<circle cx="${X(sq.center[0])}" cy="${Z(sq.center[1])}" r="${(sq.r * sc).toFixed(1)}" fill="#7a7a70" fill-opacity="${sq.available === false ? .08 : .6}" stroke="#aaa"><title>${sq.available === false ? "Условный центр — занят" : "площадь"} ${sq.center[0]}, ${sq.center[1]}, r=${sq.r}: ${esc(sq.notes || "")}</title></circle>`;
      plots.forEach(p => {
        if (!p.box) return;
        const [a, b, c, e] = p.box, col = PLOT_COLOR[p.state] || "#8a8a8a", w = (Math.abs(c - a) + 1) * sc, h = (Math.abs(e - b) + 1) * sc;
        s += `<rect x="${X(Math.min(a, c))}" y="${Z(Math.min(b, e))}" width="${w.toFixed(1)}" height="${h.toFixed(1)}" fill="${col}" fill-opacity="${p.state === "free" ? 0.08 : 0.3}" stroke="${col}" stroke-width="1.5"><title>${esc(p.title || p.id)} — ${esc(p.id)} (${esc(p.state)}${p.for ? ", для: " + esc(p.for) : ""}${p.use ? ", " + esc(p.use) : ""}) x ${a}..${c}, z ${b}..${e}. ${esc(p.notes || "")}</title></rect>`;
        s += `<text x="${(+X(Math.min(a, c)) + 3).toFixed(1)}" y="${(+Z(Math.min(b, e)) + 11).toFixed(1)}" font-size="10" fill="#ddd">${esc(p.id)}${p.for ? " · " + esc(p.for) : ""}</text>`;
      });
      plans.forEach(p => {
        (p.masses || []).forEach(m => {
          const [a, b, c, e] = m.box;
          s += `<rect x="${X(Math.min(a, c))}" y="${Z(Math.min(b, e))}" width="${(Math.abs(c - a) * sc).toFixed(1)}" height="${(Math.abs(e - b) * sc).toFixed(1)}" fill="#8b5a2b" fill-opacity=".85" stroke="#d2a679"><title>${esc(p.title || p.plan)}: ${esc(m.kind || "")} ${esc(m.id || "")} x ${a}..${c}, z ${b}..${e}</title></rect>`;
        });
        if (p.door && p.door.at) s += `<circle cx="${X(p.door.at[0] + 0.5)}" cy="${Z(p.door.at[2] + 0.5)}" r="4" fill="#ffe27a" stroke="#000"><title>дверь ${esc(p.title || p.plan)}: ${p.door.at.join(", ")} (${esc(p.door.side)})</title></circle>`;
      });
      s += `<text x="${(W * sc - 16).toFixed(0)}" y="14" font-size="12" fill="#ddd">С↑</text></svg>`;
      return s + (L.notes ? `<div class="muted" style="white-space:pre-wrap;margin-top:4px">${esc(typeof L.notes === "string" ? L.notes : JSON.stringify(L.notes))}</div>` : "");
    },
    // карточка перестройки деревни: «Сейчас» / «После», ходы по этапам, этапы, принятое
    relHtml(d) {
      const r = (d.requests || []).find(q => String(q.id) === String(this.rel));
      if (!r) return "";
      const objs = r.objects || [], moves = r.moves || [], stages = r.stages || [], acc = r.accepted || [];
      const before = r.before || {}, after = r.after || {};
      const byId = {}; objs.forEach(o => { byId[o.id] = o; });
      const afterPlots = {}; (after.plots || []).forEach(p => { afterPlots[p.id] = p; });
      const targetBox = m => {
        const t = m.to || {};
        if (t.box) return t.box;
        if (t.plot && afterPlots[t.plot] && afterPlots[t.plot].box) return afterPlots[t.plot].box;
        return null;
      };
      const landing = m => (m.action === "keep" ? (byId[m.id] || {}).box : targetBox(m));
      // общие границы для обеих карт
      const xs = [], zs = [];
      const add = b => { if (b && b.length >= 4) { xs.push(b[0], b[2]); zs.push(b[1], b[3]); } };
      [before, after].forEach(L => {
        (L.plots || []).forEach(p => add(p.box));
        (L.streets || []).forEach(s => (s.points || []).forEach(q => { xs.push(q[0]); zs.push(q[1]); }));
        if (L.square && L.square.center) { const c = L.square.center, q = L.square.r || 0; xs.push(c[0] - q, c[0] + q); zs.push(c[1] - q, c[1] + q); }
      });
      objs.forEach(o => add(o.box));
      moves.forEach(m => add(landing(m)));
      let h = `<div class="commsec" style="margin-bottom:10px"><h4>Перестройка деревни <button class="small plain" data-archrelclose="1">закрыть ×</button></h4>`
        + `<div class="meta"><span style="color:${STATE_COLOR[r.state] || "#888"}">${esc(REL_STATE[r.state] || STATE[r.state] || r.state)}</span> · ${esc(r.text || "")}</div>`;
      if (!xs.length) return h + `<div class="muted">Разметки нет.</div></div>`;
      const pad = 6, x0 = Math.min(...xs) - pad, x1 = Math.max(...xs) + pad, z0 = Math.min(...zs) - pad, z1 = Math.max(...zs) + pad;
      const W = Math.max(1, x1 - x0), H = Math.max(1, z1 - z0), sc = 420 / Math.max(W, H);
      const X = x => ((x - x0) * sc).toFixed(1), Z = z => ((z - z0) * sc).toFixed(1);
      const rect = (b, attrs, tip) => {
        const [a, bb, c, e] = b;
        return `<rect x="${X(Math.min(a, c))}" y="${Z(Math.min(bb, e))}" width="${(Math.abs(c - a) * sc).toFixed(1)}" height="${(Math.abs(e - bb) * sc).toFixed(1)}" ${attrs}><title>${esc(tip)}</title></rect>`;
      };
      const base = L => {
        let s = "";
        (L.streets || []).forEach(st => {
          const pts = (st.points || []).map(q => X(q[0]) + "," + Z(q[1])).join(" ");
          s += `<polyline points="${pts}" fill="none" stroke="#6b6b64" stroke-linecap="round" stroke-linejoin="round" stroke-width="${((st.width || 3) * sc).toFixed(1)}"><title>${esc(st.id)}: улица</title></polyline>`;
        });
        if (L.square && L.square.center) s += `<circle cx="${X(L.square.center[0])}" cy="${Z(L.square.center[1])}" r="${((L.square.r || 0) * sc).toFixed(1)}" fill="#7a7a70" fill-opacity=".6" stroke="#aaa"><title>площадь</title></circle>`;
        (L.plots || []).forEach(p => {
          if (!p.box) return;
          s += rect(p.box, `fill="#8a8a8a" fill-opacity=".08" stroke="#8a8a8a" stroke-width="1"`, `${p.id}${p.for ? " · " + p.for : ""}`);
          s += `<text x="${(+X(Math.min(p.box[0], p.box[2])) + 2).toFixed(1)}" y="${(+Z(Math.min(p.box[1], p.box[3])) + 9).toFixed(1)}" font-size="8" fill="#999">${esc(p.id)}</text>`;
        });
        return s;
      };
      const svgOpen = `<svg viewBox="0 0 ${(W * sc).toFixed(0)} ${(H * sc).toFixed(0)}" width="${(W * sc).toFixed(0)}" height="${(H * sc).toFixed(0)}" style="max-width:100%;height:auto;background:#2a2a24;border:1px solid #555">`;
      // «Сейчас»
      let a = svgOpen + base(before);
      objs.forEach(o => {
        if (!o.box) return;
        const k = String(o.kind || ""), tip = `${o.id}: ${o.name || k} (${k})`, mv = moves.find(m => m.id === o.id);
        if (k === "store") {
          const cx = (o.box[0] + o.box[2]) / 2, cz = (o.box[1] + o.box[3]) / 2;
          a += `<circle cx="${X(cx)}" cy="${Z(cz)}" r="4" fill="#d04a3a" stroke="#000"><title>${esc(tip)}</title></circle>`;
        } else if (k.indexOf("zone") === 0) a += rect(o.box, `fill="#5aa06a" fill-opacity=".12" stroke="#5aa06a" stroke-width="1.5"`, tip);
        else if (k === "order") a += rect(o.box, `fill="none" stroke="#d9d9d9" stroke-width="1.5" stroke-dasharray="4 3"`, tip);
        else a += rect(o.box, `fill="#8b5a2b" fill-opacity=".85" stroke="#d2a679"`, tip);
        if (mv && mv.action === "dismantle") {
          const [p, q, c, e] = o.box, x1_ = X(Math.min(p, c)), x2_ = X(Math.max(p, c)), y1_ = Z(Math.min(q, e)), y2_ = Z(Math.max(q, e));
          a += `<line x1="${x1_}" y1="${y1_}" x2="${x2_}" y2="${y2_}" stroke="#ff4a3a" stroke-width="2"/><line x1="${x1_}" y1="${y2_}" x2="${x2_}" y2="${y1_}" stroke="#ff4a3a" stroke-width="2"/>`;
        }
      });
      a += `</svg>`;
      // «После»
      let b = svgOpen + base(after);
      moves.forEach(m => {
        if (m.action === "dismantle") return;
        const bx = landing(m);
        if (!bx) return;
        const o = byId[m.id] || {}, col = m.action === "keep" ? "#8b5a2b" : stageColor(m.stage);
        const tip = `${m.id}: ${o.name || m.what || ""} — ${ACTION[m.action] || m.action}${m.stage ? ", этап " + m.stage : ""}`;
        b += rect(bx, `fill="${col}" fill-opacity=".6" stroke="${col}" stroke-width="1.5"`, tip);
        b += `<text x="${(+X(Math.min(bx[0], bx[2])) + 2).toFixed(1)}" y="${(+Z(Math.min(bx[1], bx[3])) + 10).toFixed(1)}" font-size="9" fill="#fff">${esc(m.id)}</text>`;
      });
      b += `</svg>`;
      h += `<div style="display:flex;flex-wrap:wrap;gap:14px;margin-top:6px"><div><div class="lbl">Сейчас</div>${a}</div><div><div class="lbl">После</div>${b}</div></div>`;
      const leg = [...new Set(moves.filter(m => m.action !== "keep" && m.action !== "dismantle").map(m => +m.stage || 1))].sort((p, q) => p - q);
      h += `<div class="meta" style="margin-top:4px">Сейчас: коричневое — здания, красные точки — склады, зелёный контур — зоны, пунктир — заказы, красный крест — разберут. После: коричневое — остаётся, цвет — этап: `
        + leg.map(n => `<span style="color:${stageColor(n)}">■ этап ${n}</span>`).join(" ") + `</div>`;
      // ходы по этапам
      if (moves.length) {
        const nm = m => (byId[m.id] || {}).name || m.what || "";
        const where = m => { const t = m.to || {}; return t.plot ? t.plot : t.box ? t.box.join(", ") : ""; };
        const groups = {};
        moves.forEach(m => { const k = m.action === "keep" ? 0 : (+m.stage || 1); (groups[k] = groups[k] || []).push(m); });
        h += `<h4>Ходы</h4><table style="border-collapse:collapse;width:100%;font-size:12px"><tr class="muted"><th align="left">id</th><th align="left">что</th><th align="left">действие</th><th align="left">куда</th><th align="left">перенос</th><th align="left">труд</th><th align="left">почему</th></tr>`;
        Object.keys(groups).map(Number).sort((p, q) => (p || 99) - (q || 99)).forEach(k => {
          h += `<tr><td colspan="7" style="padding-top:6px;color:${k ? stageColor(k) : "#aaa"}"><b>${k ? "Этап " + k : "Остаётся на месте"}</b></td></tr>`;
          groups[k].forEach(m => {
            h += `<tr><td>${esc(m.id)}</td><td>${esc(nm(m))}</td><td>${esc(ACTION[m.action] || m.action || "")}</td><td>${esc(where(m))}</td><td>${esc(m.carry ?? "")}</td><td>${esc(m.effort ?? "")}</td><td>${esc(m.why || "")}</td></tr>`;
          });
        });
        h += `</table>`;
      }
      if (stages.length) {
        h += `<h4>Этапы</h4>` + stages.map(s => `<div style="margin-bottom:4px"><b style="color:${stageColor(s.n)}">Этап ${esc(s.n)}: ${esc(s.title || "")}</b>`
          + (s.why ? `<div class="meta">${esc(s.why)}</div>` : "")
          + (s.keeps ? `<div class="meta">остаётся: ${esc(Array.isArray(s.keeps) ? s.keeps.join(", ") : s.keeps)}</div>` : "") + `</div>`).join("");
      }
      if (r.effort != null && r.effort !== "") h += `<div class="meta">Общий труд: ${esc(typeof r.effort === "object" ? JSON.stringify(r.effort) : r.effort)}</div>`;
      if ((r.gaps || []).length) h += `<div style="margin-top:6px;color:#d9a33a"><b>Внимание:</b><br>${r.gaps.map(g => "⚠ " + esc(g)).join("<br>")}</div>`;
      if (r.rationale) h += `<div style="white-space:pre-wrap;margin-top:6px">${esc(r.rationale)}</div>`;
      if (acc.length) {
        h += `<h4>Принято</h4>` + acc.map(q => `<div class="meta">Этап ${esc(q.stage)}: заказов ${(q.orders || []).length}, заявок ${(q.requests || []).length}, нужд ${(q.needs || []).length}`
          + ((q.gaps || []).length ? `, пробелы: ${esc(q.gaps.join("; "))}` : "") + `</div>`).join("");
      }
      const maxStage = Math.max(0, ...stages.map(s => +s.n || 0), ...moves.map(m => +m.stage || 0)), nxt = acc.length + 1;
      if ((r.state === "proposed" || r.state === "accepting") && nxt <= maxStage)
        h += `<div class="vbtns" style="margin-top:8px"><button class="small" data-archaccept="${nxt}" data-id="${esc(r.id)}">Принять этап ${nxt}</button></div>`;
      return h + `</div>`;
    },
    planHtml() {
      const p = this.planData;
      let h = `<div class="commsec" style="margin-bottom:10px"><h4>Чертёж «${esc(this.plan)}» <button class="small plain" data-archclose="1">закрыть ×</button></h4>`;
      if (!p) return h + `<div class="empty">Читаю чертёж…</div></div>`;
      if (p.ok === false) return h + `<div class="empty">Чертёж не прочитан: ${esc(p.error || "?")}</div></div>`;
      const leg = p.legend || {}, c = code => (leg[code] || "#888");
      h += `<div class="meta">${esc(p.title || p.name || "")}${p.box ? " · " + esc(p.box.join(", ")) : ""}</div>`;
      const viewUrl = `/api/architect/render?place=${encodeURIComponent(this.place)}&plan=${encodeURIComponent(this.plan)}`;
      h += `<div style="margin:8px 0"><iframe title="3D-просмотр чертежа ${esc(this.plan)}" src="${viewUrl}&embedded=1" allow="fullscreen" allowfullscreen
        style="display:block;width:100%;height:clamp(360px,65vh,720px);border:1px solid var(--line,#555);border-radius:7px;background:#a9c5d8"></iframe>
        <div class="muted" style="margin-top:5px">Мышь — вращать · колесо — приближать · Shift + мышь — сдвигать
          <a target="_blank" rel="noopener" href="${viewUrl}" style="margin-left:10px">В отдельной вкладке ↗</a></div></div>`;
      // сверху
      const top = p.top || [];
      let t = "";
      if (top.length) {
        const tx = top.map(q => q[0]), tz = top.map(q => q[1]), ty = top.map(q => q[2]);
        const mx = Math.min(...tx), Mx = Math.max(...tx), mz = Math.min(...tz), Mz = Math.max(...tz), my = Math.min(...ty), My = Math.max(...ty);
        const cs = Math.max(2, Math.min(14, Math.floor(300 / Math.max(Mx - mx + 1, Mz - mz + 1))));
        t = `<svg width="${(Mx - mx + 1) * cs}" height="${(Mz - mz + 1) * cs}" style="max-width:100%;height:auto;background:#222">`;
        const dr = p.door && p.door.at ? p.door.at : (p.door && p.door.length ? p.door : null);
        top.forEach(q => {
          const col = q[4] || c(q[3]), sh = My > my ? 0.55 + 0.45 * (q[2] - my) / (My - my) : 1;
          t += `<rect x="${(q[0] - mx) * cs}" y="${(q[1] - mz) * cs}" width="${cs}" height="${cs}" fill="${esc(col)}"><title>${q[0]}, ${q[1]}, высота ${q[2]}: ${esc(q[3])}</title></rect>`
            + (sh < 1 ? `<rect x="${(q[0] - mx) * cs}" y="${(q[1] - mz) * cs}" width="${cs}" height="${cs}" fill="#000" fill-opacity="${(1 - sh).toFixed(2)}"/>` : "");
        });
        if (dr) t += `<rect x="${(dr[0] - mx) * cs}" y="${(dr[2] - mz) * cs}" width="${cs}" height="${cs}" fill="none" stroke="#ffe27a" stroke-width="2"><title>дверь</title></rect>`;
        t += `</svg>`;
      }
      // с фасада
      const fr = p.front || [];
      let f = "";
      if (fr.length) {
        const fu = fr.map(q => q[0]), fy = fr.map(q => q[1]);
        const mu = Math.min(...fu), Mu = Math.max(...fu), my2 = Math.min(...fy), My2 = Math.max(...fy);
        const cs = Math.max(2, Math.min(14, Math.floor(300 / Math.max(Mu - mu + 1, My2 - my2 + 1))));
        f = `<svg width="${(Mu - mu + 1) * cs}" height="${(My2 - my2 + 1) * cs}" style="max-width:100%;height:auto;background:#222">`;
        fr.forEach(q => { f += `<rect x="${(q[0] - mu) * cs}" y="${(My2 - q[1]) * cs}" width="${cs}" height="${cs}" fill="${esc(q[3] || c(q[2]))}"><title>${q[0]}, высота ${q[1]}: ${esc(q[2])}</title></rect>`; });
        f += `</svg>`;
      }
      h += `<details class="fold" data-k="arch-diagrams"><summary>Схемы сверху и с фасада</summary><div style="display:flex;flex-wrap:wrap;gap:14px;margin-top:6px"><div><div class="lbl">Сверху</div>${t || `<span class="muted">нет данных</span>`}</div>`
        + `<div><div class="lbl">С фасада (${esc(p.side || "?")})</div>${f || `<span class="muted">нет данных</span>`}</div></div></details>`;
      const lk = Object.keys(leg);
      if (lk.length) h += `<div style="margin-top:6px">${lk.map(k => `<span style="display:inline-block;margin:0 8px 2px 0"><span style="display:inline-block;width:11px;height:11px;background:${esc(leg[k])};border:1px solid #000;vertical-align:-1px"></span> ${esc(k)}</span>`).join("")}</div>`;
      const mat = Object.entries(p.materials || {});
      if (mat.length) h += `<div class="meta" style="margin-top:4px">Материалы: ${mat.map(([k, v]) => esc(k) + " × " + esc(v)).join(", ")}</div>`;
      if (p.rationale) h += `<div style="white-space:pre-wrap;margin-top:4px">${esc(p.rationale)}</div>`;
      if (p.design) {
        h += `<div style="margin-top:6px"><b>Замысел:</b> ${esc(p.design.intent || "")}</div>`;
        if (Array.isArray(p.design.techniques)) h += `<div class="meta">${p.design.techniques.map(t => esc(t.id) + ": " + esc(t.because)).join("<br>")}</div>`;
        if (Array.isArray(p.design.visualReview)) h += `<div style="margin-top:6px"><b>После просмотра:</b><div class="meta">${p.design.visualReview.map(esc).join("<br>")}</div></div>`;
      }
      h += `<div style="margin-top:10px"><b>Вкус деревни</b><div class="meta">Оцените эту композицию — архитектор увидит оценку и пояснение в следующих заявках.</div>
        <textarea id="archFeedbackNote" rows="2" style="width:100%;box-sizing:border-box" maxlength="600" placeholder="Что сохранить или изменить: пропорции, крыша, вход, детали…">${esc(p.feedback?.note || "")}</textarea>
        <div class="vbtns"><button class="small" data-archfeedback="1">Нравится</button><button class="small" data-archfeedback="0">Нейтрально</button><button class="small" data-archfeedback="-1">Не нравится</button></div>
        <div class="meta" id="archFeedbackSaved">${p.feedback ? "Сохранена оценка: " + ({"1":"нравится","0":"нейтрально","-1":"не нравится"}[p.feedback.rating]) : ""}</div></div>`;
      if ((p.notes || []).length) h += `<div class="muted" style="margin-top:4px">${p.notes.map(esc).join("<br>")}</div>`;
      return h + `</div>`;
    },
  };

  const panes = $("vilPanes");
  if (panes) panes.addEventListener("pane", e => { if (e.detail === "arch") { ARCH.timer = ARCH.timer || setInterval(() => { if (ARCH.shown()) ARCH.load(); }, 20000); if (ARCH.cur) ARCH.card(ARCH.cur); } });
  if (!ARCH.timer) ARCH.timer = setInterval(() => { if (ARCH.shown()) ARCH.load(true); }, 20000);
})();
