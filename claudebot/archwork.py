"""Routine-to-architect bridge. No model calls and no old-generator timeout fallback."""
import os
import shutil
import time

# Board orders the architect draws as site works (23.11.2026, the player: all construction goes through the architect):
# the order's kind -> the request's kind (village_architect.WORKS_KINDS). A pen with beds in it is a garden's fence.
WORKS_ORDER_KINDS = {"pen": "pen", "yard": "yard", "benches": "place", "cellar": "cellar", "works": "works"}


def works_kind(kind, board):
    k = WORKS_ORDER_KINDS.get(kind)
    if k == "pen" and any("гряд" in str(f) for f in (board or {}).get("fill") or []):
        return "garden"
    return k


def next_step(ctx, rt, target, kind, spec):
    """(handled, deed or None). Inspection is read-only; mutations happen in deeds."""
    import archcompose
    import village_architect as va
    import routine
    vid = getattr(ctx, "vid", None)
    if vid is None:
        return False, None
    is_works = kind in WORKS_ORDER_KINDS
    if not is_works and (kind not in archcompose.MASS_KINDS or (spec or {}).get("nodesign")):
        return False, None
    h = rt.st.get("hut") or {}
    if h.get("for") == target and (h.get("at") or h.get("plan")):
        return False, None  # complete a saved construction instead of replacing it
    # There can be a parked construction for the same target too.
    old = (rt.st.get("huts") or {}).get(str(target)) or {}
    if old.get("at") or old.get("plan"):
        return False, None
    project = routine.project_id(target)
    records = rt.st.get("architectRequests") or {}
    record = records.get(str(target)) or {}
    board = (routine.project_of(ctx, target) or {}) if project is not None else {}

    def stale(r):
        # A drawing the board's order has left (`перенести`, project set near=…, redo: its plan cleared, or another put in
        # its place): not taken again — the order is drawn anew at its new place (19.11 «Проба» заказ 367).
        if not r or r.get("state") != "done" or project is None or not board:
            return False
        if str(r.get("projectId")) != str(project) and str(r.get("project")) != str(project):
            return False
        # (explicit signs only: a view taken before the handoff wrote the plan has none yet — that is no move)
        if board.get("plan"):
            return board["plan"] != r.get("plan")
        return board.get("plan") == "" and board.get("at") == []      # (routine.project_undo of a redo clears both)
    req = va.load_req(ctx.data, vid, record.get("id")) if record.get("id") else None
    if stale(req):
        req, record = None, {}
    if req and req.get("state") in ("failed", "cancelled") and project is not None:
        replacement = next((r for r in va.requests(ctx.data, vid) if str(r.get("project")) == str(project)
                            and r.get("state") in ("queued", "working")), None)
        if replacement:
            req = replacement
    if not req:
        req = next((r for r in va.requests(ctx.data, vid) if project is not None and str(r.get("project")) == str(project)
                    and r.get("state") in ("queued", "working", "ask", "done", "failed", "cancelled") and not stale(r)), None)
    def remember(row):
        rt.st.setdefault("architectRequests", {})[str(target)] = row
        if row.get("error") and hasattr(rt, "note"):
            rt.note("Архитектор: " + str(row["error"]))
    if req:
        state = req.get("state")
        if record.get("id") != req["id"] or record.get("state") != state:
            row = {"id": req["id"], "state": state, "error": req.get("error"), "t": time.time()}
            return True, routine.Deed("arch-state-%s" % target,
                "архитектор %s: %s%s" % (req["id"], state, "; " + str(req["error"]) if req.get("error") else ""),
                fn=lambda c: remember(row), night=True)
        if state in ("queued", "working", "ask"):
            return True, None               # (ask: the spot was not kept — the asker asks first, `архитектор да|нет`)
        if state != "done":
            return True, None  # failed/cancelled needs explicit redo, never a fresh Opus request per tick
        name = req.get("plan")
        if not name:
            return True, None
        # (a works plan: worksorder.py digs, tills and waters first and comes here for its blocks — taken as any plan)
        source = os.path.join(va.vdir(ctx.data, vid), "plans", name + ".json")
        mine = os.path.join(routine.plans_dir(ctx), name + ".json")
        if not (os.path.exists(source) or os.path.exists(mine)):
            return True, None
        def take(c):
            if not os.path.exists(mine):
                os.makedirs(os.path.dirname(mine), exist_ok=True)
                shutil.copyfile(source, mine)
            routine.adopt_design(c, target, kind, name)
        return True, routine.Deed("arch-take-%s" % target, "строить по чертежу архитектора: " + name, fn=take, night=True)
    if record.get("retryAfter", 0) > time.time():
        return True, None
    # A resident's different pending request is allowed to finish first.
    if any(r.get("state") in ("queued", "working") and str(r.get("by")) == str(ctx.id) for r in va.requests(ctx.data, vid)):
        return True, None
    def submit(c):
        import archrequirements
        p = routine.project_of(c, target)
        p = p or {}
        # (not an emptied value: a redo clears the order's at to [] — 19.11, «at: нужны 3 целых» would block it an hour)
        opts = {k: p[k] for k in ("size", "roof", "walls", "at", "doorside", "furnishing", "beams") if p.get(k) not in (None, "", [])}
        if p.get("material") in ("wattle", "плетень"):
            opts["walls"] = "wattle:sticks"
        # A project near point is explicit; generated ring/default size/seed is not a requirement.
        if p.get("near") is not None:
            opts["near"] = p["near"]
        text = p.get("title") or (spec or {}).get("ask") or (spec or {}).get("what") or ("склад деревни" if target == "storehouse" else "дом для " + c.name(target))
        text += ". " + str(p.get("why") or "Постройка для жителей деревни")
        if p.get("fill"):
            text += ". Оставить место под: " + ", ".join(p["fill"])
        try:
            wk = works_kind(kind, p) if is_works else None
            if wk:
                if opts.get("size"):
                    text += ". Размер около %s×%s" % tuple(opts["size"][:2])     # (a garden is bigger than a mass: words)
                opts = {k: v for k, v in opts.items() if k in ("near", "at")}
                if p.get("around"):
                    text += ". Вокруг участка %s" % (p["around"],)
            rid = va.request(c.data, vid, text, by=int(c.id), by_name=c.name(c.id),
                for_=p.get("for") if project is not None else target if str(target).isdigit() else None,
                project=project, builder=int(c.id), requirements=archrequirements.construct(None if wk else kind, opts),
                kind=wk)
            remember({"id": rid, "state": "queued", "t": time.time()})
        except ValueError as ex:
            remember({"state": "blocked", "error": str(ex), "retryAfter": time.time()+3600})
    return True, routine.Deed("arch-request-%s" % target, "заказать проект архитектору деревни", fn=submit, night=True)
