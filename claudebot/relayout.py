"""«Перестройка деревни» (docs/village-architect.md; the player 17.11 through the chief engineer): on the ADMIN's request only
(the panel «Поселения → Архитектор → Перестроить деревню»; never a resident's), the village's architect proposes a new
layout of the whole village and a staged move into it. Nothing in the world or on the board changes until the admin
accepts a stage; then the stage becomes board orders the residents carry out by the skills there are:
  a building moved / rebuilt / dismantled — a «takedown» order by its plan (routine.takedown_work) and, for a move, a new
      request to the building architect for its new plot (drawn, checked, put on the board as usual);
  a new building — a request to the building architect;
  a store moved — a need on the board («переставить склад N …», the store-move skill `переставить`, storemove.py);
  zones, fields, cellars, buildings with no plan — listed as gaps for the admin (no skill moves them yet).

    objects(data, vid)              every object of the village with an id: B<n> building, S<n> store, Z<n> zone, P<n> order
    request(data, vid, text)        the admin's request (kind relayout)
    run(data, vid, rid, cli, model) proposal: the case file, the call, checks, up to ROUNDS calls -> state «proposed»
    accept(data, vid, rid, stage)   one stage into board orders and architect requests; the layout replaced at stage 1
"""
import json
import os
import time

import village_architect as va

SYSTEM_FILE = os.path.join(va.HERE, "ARCHITECT_RELAYOUT.md")
ACTIONS = ("keep", "move", "rebuild", "dismantle", "new")


def objects(data, vid):
    """[{id, kind, name, box [x1,z1,x2,z2], plan?, planBot?, store?, items?}] — what stands and what is set aside."""
    out = []
    obstacles, zones, roads = va.surroundings(data, vid)
    n = 0
    for o in obstacles:
        if o.get("project") is not None:
            out.append({"id": "P%s" % o["project"], "kind": "order", "name": o["name"], "box": o["box"], "plan": o.get("plan"),
                        "project": o["project"]})
            continue
        n += 1
        out.append({"id": "B%d" % n, "kind": o.get("kind") or "building", "name": o["name"], "box": o["box"],
                    "plan": o.get("plan"), "owner": o.get("owner")})
    b = va._board(data)
    pl = va._place(b, vid if vid is not None else "base")
    census = va._read(os.path.join(data, "claudebots", "stores.json"), {}) or {}
    held = {}
    for a in census.get("areas") or []:
        for s in a.get("stores") or []:
            if s.get("pos"):
                held[tuple(int(v) for v in s["pos"][:3])] = s.get("items") or {}
    for s in pl.get("stores") or []:
        pos = s.get("pos") or []
        if len(pos) < 3:
            continue
        items = held.get(tuple(int(v) for v in pos[:3]), {})
        out.append({"id": "S%s" % s.get("id"), "kind": "store", "name": "склад %s (%s)" % (s.get("id"), s.get("holds") or s.get("kind") or ""),
                    "box": [int(pos[0]), int(pos[-1]), int(pos[0]), int(pos[-1])], "store": s.get("id"),
                    "items": sum(int(v or 0) for v in items.values())})
    for i, z in enumerate(zones, 1):
        out.append({"id": "Z%d" % i, "kind": "zone:%s" % (z.get("kind") or ""), "name": z["name"], "box": z["box"]})
    return out


def request(data, vid, text="перестроить деревню", by="админ"):
    return va.request(data, vid, text or "перестроить деревню", by=by, by_name="админ", kind="relayout")


def brief(data, req, cfg=None):
    text, env = va.brief(data, req, cfg)
    vid = va.vid_of(req["vid"])
    objs = objects(data, vid)
    lines = [text.rsplit("\nОтветь", 1)[0], "", "# Всё, что есть в деревне (id — для moves)"]
    for o in objs:
        lines.append("- %s %s «%s» [%s]%s%s" % (o["id"], o["kind"], o["name"], ", ".join(str(v) for v in o["box"]),
                                              " чертёж %s" % o["plan"] if o.get("plan") else " (без чертежа)" if o["kind"] not in ("store",) and not o["kind"].startswith("zone") else "",
                                              " вещей %d" % o["items"] if o.get("items") is not None else ""))
    if not objs:
        lines.append("- ничего не стоит")
    lines += ["", "Просьба админа: «%s». Ответь одним JSON по схеме из инструкции." % req["text"]]
    env["objects"] = objs
    return "\n".join(lines), env


def check(answer, env):
    """Defects of a proposal."""
    out = []
    objs = {o["id"]: o for o in env.get("objects") or []}
    moves = answer.get("moves") or []
    seen = {}
    for m in moves:
        mid = str(m.get("id") or "")
        if m.get("action") not in ACTIONS:
            out.append({"code": "bad_action", "msg": "%s: action одно из %s" % (mid, ", ".join(ACTIONS))})
        if m.get("action") != "new":
            if mid not in objs:
                out.append({"code": "unknown_object", "msg": "%s нет среди объектов деревни" % mid})
            seen[mid] = seen.get(mid, 0) + 1
        if m.get("action") in ("move", "rebuild", "new") and not (m.get("to") or {}).get("plot") and not (m.get("to") or {}).get("box"):
            out.append({"code": "no_target", "msg": "%s: куда? to.plot или to.box" % mid})
        if not isinstance(m.get("stage"), int) or m["stage"] < 1:
            out.append({"code": "bad_stage", "msg": "%s: stage — номер этапа 1, 2, 3…" % mid})
    for oid in objs:
        if seen.get(oid, 0) != 1:
            out.append({"code": "object_missing" if not seen.get(oid) else "object_twice",
                        "msg": "%s «%s» в moves %s" % (oid, objs[oid]["name"], "нет" if not seen.get(oid) else "дважды")})
    nums = sorted({m.get("stage") for m in moves if isinstance(m.get("stage"), int)})
    if nums and nums != list(range(1, nums[-1] + 1)):
        out.append({"code": "stages_gap", "msg": "этапы должны идти 1, 2, 3 подряд: %s" % nums})
    if nums and len(answer.get("stages") or []) < len(nums):
        out.append({"code": "stages_words", "msg": "у каждого этапа — запись в stages (title, why, keeps)"})
    lay = answer.get("layout") if isinstance(answer.get("layout"), dict) else {}
    plots = {p.get("id"): p for p in lay.get("plots") or []}
    kept = [{"name": objs[str(m.get("id"))]["name"], "box": objs[str(m.get("id"))]["box"]} for m in moves
            if m.get("action") == "keep" and str(m.get("id")) in objs and not str(objs[str(m.get("id"))]["kind"]).startswith("zone")]
    out += [d for d in va.check_layout({}, lay, kept) if d["code"] != "layout_plot_on_building"]
    import archcheck
    targets = []
    for m in moves:
        to = m.get("to") or {}
        box = va._box2(to.get("box")) if to.get("box") else (va._box2((plots.get(to.get("plot")) or {}).get("box"))
                                                             if to.get("plot") else None)
        if to.get("plot") and to.get("plot") not in plots:
            out.append({"code": "no_plot", "msg": "%s: участка %s нет в новой разметке" % (m.get("id"), to.get("plot"))})
        if box:
            for k in kept:
                if archcheck._box_hit(box, k["box"], 0):
                    out.append({"code": "target_on_kept", "msg": "%s ставится на «%s», который остаётся" % (m.get("id"), k["name"])})
            for t in targets:
                if t[1] != to.get("plot") or not to.get("plot"):
                    if archcheck._box_hit(box, t[0], 0) and t[1] != to.get("plot"):
                        out.append({"code": "targets_overlap", "msg": "%s и %s ставятся в одно место" % (m.get("id"), t[2])})
            targets.append((box, to.get("plot"), m.get("id")))
    return out


def run(data, vid, rid, cli=None, model=None):
    req = va.load_req(data, vid, rid)
    if not req or req.get("kind") != "relayout":
        raise ValueError("нет заявки перестройки %s" % rid)
    if req.get("state") not in ("queued", "failed"):
        return req
    cfg = va.config(data, req["vid"])
    model = model or cfg["model"]
    req.update(state="working", model=model, started=round(time.time()), error=None)
    va.save_req(data, req)
    try:
        text, env = brief(data, req, cfg)
        folder = os.path.join(va.vdir(data, req["vid"]), "answers")
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, "%s-brief.txt" % rid), "w", encoding="utf-8") as f:
            f.write(text)
        prompt, answer, defects = text, None, None
        for k in range(va.ROUNDS):
            out, secs = va.ask(data, model, prompt, cwd=va.vdir(data, req["vid"]), cli=cli, system=SYSTEM_FILE, budget=4.0)
            cost = float(out.get("total_cost_usd") or 0)
            rnd = {"t": round(time.time()), "seconds": round(secs, 1), "cost": round(cost, 4), "tokens": va._tokens(out)}
            req["cost"] = round(float(req.get("cost") or 0) + cost, 4)
            va._log_call(data, dict(rnd, vid=req["vid"], rid=rid, model=model, round=k + 1, kind="relayout"))
            raw = out.get("result") or ""
            with open(os.path.join(folder, "%s-%d.txt" % (rid, k + 1)), "w", encoding="utf-8") as f:
                f.write(raw)
            if out.get("is_error"):
                raise RuntimeError("вызов не удался: %s" % str(raw)[:200])
            try:
                answer = va.parse(raw)
            except ValueError as e:
                rnd["defects"] = [{"code": "json", "msg": str(e)}]
                req["rounds"].append(rnd)
                prompt = text + "\n\n# Ответ не читается как JSON (%s). Пришли только JSON." % e
                continue
            defects = check(answer, env)
            rnd.update(ok=not defects, defects=defects[:12])
            req["rounds"].append(rnd)
            va.save_req(data, req)
            if not defects:
                break
            prompt = (text + "\n\n# Твой прошлый ответ\n" + json.dumps(answer, ensure_ascii=False) + "\n\n# Код проверил его:\n" +
                      "\n".join("- %s: %s" % (d["code"], d["msg"]) for d in defects[:14]) + "\nИсправь и пришли весь ответ заново.")
        if defects or answer is None:
            req.update(state="failed", answer=answer, error="предложение не прошло проверку: %s" % "; ".join(
                d["msg"] for d in (defects or [{"msg": "ответа нет"}])[:3]))
        else:
            req.update(state="proposed", answer=answer, objects=env["objects"], before=va.layout(data, req["vid"]),
                       accepted=[])
        va.save_req(data, req)
        return req
    except Exception as e:      # noqa: BLE001
        req.update(state="failed", error=str(e)[:400])
        va.save_req(data, req)
        return req


class _Lock:
    """A lock file for one village's relayout acceptance across processes (the panel's double POST)."""

    def __init__(self, path, wait=10.0):
        self.path, self.wait = path, wait

    def __enter__(self):
        t0 = time.time()
        while True:
            try:
                self.fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                return self
            except FileExistsError:
                if time.time() - os.path.getmtime(self.path) > 120:
                    os.remove(self.path)            # left by a process that died
                    continue
                if time.time() - t0 > self.wait:
                    raise ValueError("этап уже принимается — подождите")
                time.sleep(0.1)

    def __exit__(self, *a):
        os.close(self.fd)
        try:
            os.remove(self.path)
        except OSError:
            pass


def accept(data, vid, rid, stage, by="админ"):
    os.makedirs(va.vdir(data, va.vkey(vid)), exist_ok=True)
    with _Lock(os.path.join(va.vdir(data, va.vkey(vid)), "accept.lock")):
        return _accept(data, vid, rid, stage, by)


def _accept(data, vid, rid, stage, by="админ"):
    """One stage of an accepted proposal into board orders and architect requests; what no skill does — gaps. Returns the
    stage's record {stage, orders, requests, needs, gaps}."""
    import village
    key = va.vkey(vid)
    req = va.load_req(data, key, rid)
    if not req or req.get("kind") != "relayout" or req.get("state") not in ("proposed", "accepting"):
        raise ValueError("предложения %s нет или оно не ждёт принятия" % rid)
    done = req.get("accepted") or []
    stage = int(stage)
    if stage in [d["stage"] for d in done]:
        raise ValueError("этап %d уже принят" % stage)
    if stage != len(done) + 1:
        raise ValueError("сначала этап %d" % (len(done) + 1))
    ans = req["answer"]
    objs = {o["id"]: o for o in req.get("objects") or []}
    lay = ans.get("layout") or {}
    plots = {p.get("id"): p for p in lay.get("plots") or []}
    vid_b = va.vid_of(key)
    if stage == 1:
        # The new layout replaces the old one (kept beside it): the building architect draws on its plots from now on.
        va._write(os.path.join(va.vdir(data, key), "layout-before-%s.json" % rid), va.layout(data, key))
        new = dict(lay, t=round(time.time()), relayout=rid)
        va._write(os.path.join(va.vdir(data, key), "layout.json"), new)
        if str(ans.get("book") or "").strip():
            with open(os.path.join(va.vdir(data, key), "book.md"), "a", encoding="utf-8") as f:
                f.write("\n## %s — перестройка деревни (%s)\n%s\n" % (time.strftime("%d.%m.%Y"), rid, ans["book"].strip()))
    rec = {"stage": stage, "t": round(time.time()), "orders": [], "requests": [], "needs": [], "gaps": []}
    for m in ans.get("moves") or []:
        if m.get("stage") != stage or m.get("action") == "keep":
            continue
        o = objs.get(str(m.get("id"))) or {}
        act = m.get("action")
        to = m.get("to") or {}
        where = ("участок %s" % to["plot"]) if to.get("plot") else ("место %s" % to.get("box"))
        if o.get("kind") == "store":
            nid = village.add_need(data, None, by, "переставить склад %s → %s (%s): `переставить %s`; %s" % (
                o.get("store"), where, ans.get("layout", {}).get("notes", "")[:40], o.get("store"), m.get("carry") or ""),
                place=vid_b)
            rec["needs"].append(nid)
            if to.get("plot") or to.get("box"):
                rec["gaps"].append("склад %s: умение `переставить` ставит короб у склада деревни или в склад-дом, не в "
                                   "любое место — на %s его переставить вручную" % (o.get("store"), where))
            continue
        if str(o.get("kind") or "").startswith("zone"):
            rec["gaps"].append("зона «%s» → %s: зоны переносит админ («Мир → Зоны»), посевы — нет умения" % (o.get("name"), where))
            continue
        if act in ("move", "rebuild", "dismantle") and o:
            if o.get("plan") and o.get("kind") != "order":
                bj = va._read(os.path.join(data, "claudebots", "buildings.json"), {}) or {}
                box = next((x for x in bj.get("boxes") or [] if x.get("plan") == o["plan"]), {})
                pid = village.project_add(data, vid_b, by, "takedown", "Разобрать «%s» (перестройка)" % o["name"],
                                          why="перестройка деревни %s, этап %d" % (rid, stage), prio=2,
                                          plan=o["plan"], planBot=box.get("owner"), relayout=rid)
                rec["orders"].append(pid)
            elif o.get("kind") == "order":
                village.project_set(data, int(o["project"]), by, state="dropped", note="перестройка деревни %s" % rid)
                rec["orders"].append(int(o["project"]))
            else:
                rec["gaps"].append("«%s»: чертежа нет — разобрать нечем (разбор по чертежу); вручную" % o.get("name"))
        if act in ("move", "rebuild", "new"):
            what = m.get("what") or o.get("name") or "постройка"
            text = "%s на %s (перестройка деревни: %s)" % (
                "построить %s" % what if act == "new" else "перенести «%s»" % what, where, m.get("why") or "")
            plot = plots.get(to.get("plot")) or {}
            r2 = va.request(data, key, text, by=o.get("owner") if str(o.get("owner") or "").isdigit() else None,
                            by_name="перестройка", for_=plot.get("for") or None)
            rec["requests"].append(r2)
    rec["gaps"] += [g for g in ans.get("gaps") or [] if stage == 1]
    done.append(rec)
    req["accepted"] = done
    total = max([m.get("stage") or 1 for m in ans.get("moves") or []] + [1])
    req["state"] = "accepted" if stage >= total else "accepting"
    va.save_req(data, req)
    return rec
