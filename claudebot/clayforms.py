"""Begun clay forms: a workpiece left on the ground is remembered and finished, as a player comes back to the pot he began.

16.11 «Проба» (the player, screenshots «Глиняная форма — Результат: Сосуд для хранения из красной глины, Доступно вокселей:
1»): 7 begun forms by Зарево's store, 19 round валундрагм's — crocks and storage vessels the routine began (`form`, r…) and
the resident's own agent broke off within seconds by an order of its own (Путята 13:59–14:08: a stew, `storeall`, `store`,
`give`; Марфа 23:28–23:37: `stones` ×4, `go`), a stop, a restart. Nobody came back: the next form began a new piece beside.
The game gives nothing back for a broken clay form (BlockClayForm.GetDrops is empty) — taking one apart loses its clay,
finishing costs a few lumps more and gives the thing, so a begun form is finished, never broken.

Three layers:
- the mod (Clay.cs): a `form` finishes a begun form of the same recipe within a few steps before it starts a new one, and a
  form broken off by an order is paused and given back after it (Jobs.cs ResumableVerbs); `form at= resume=true` finishes
  the form there by its own recipe; `clayforms` lists the begun forms around;
- this memory: every form of the resident's that ended without its piece (stopped, failed, its pause lost to a restart) is
  remembered from its events; brain/clayforms.json. A place no form stands on any more is forgotten at the first try
  («no begun clay form at …», answered before any walk);
- the tree's node (lifetree.PROVIDERS): the nearest one the village remembers (its own or a neighbour's) finished
  (`form at=… resume=true`) above the occupation — a minute's work before the next thing; no clay to be had — again in a
  few hours, said in the resident's turn.

    nodes(ctx, rt)                (importance, Deed) — finish one
    note(data, bot, events)       the resident's form events read into its memory
    turn_line(data, bot)          the village's begun forms for the resident's turn
    village_items(data, bots)     the same for the panel («Поселения → Община → Начатые заготовки»)
"""
import json
import os
import re
import time

import geom
import jsonio

IMP_FINISH = 7.3        # lifetree: above the occupation (7) — a begun pot is finished before the next thing (bagwear is 7.7)
FAR = 160               # a remembered one farther than this from the resident: not now
AGAIN = 1800            # finishing failed: again after this
NO_CLAY_AGAIN = 3 * 3600
TRIES = 4               # failed this often (not for want of clay): left alone, said why
PAUSE_HOLD = 3600       # paused by an order: the mod gives it back itself — not taken up by the memory before this
FORGET = 7 * 86400      # remembered and never seen again this long: forgotten
EVENTS_FIRST = 8 << 20  # bytes of the events read at the first look (and the .old file: the forms before the memory)

FORMING = re.compile(r"forming (\S+) x(\d+) at (-?\d+) (-?\d+) (-?\d+)")
GONE = re.compile(r"no begun clay form at (-?\d+) (-?\d+) (-?\d+)|the clay form at (-?\d+) (-?\d+) (-?\d+) is gone")
COLUMN_DY = 4           # (Clay.cs resume looks this many cells up and down in the form's column)
GONE_SPREAD = 3 * 3600  # an answer «no begun clay form» newer than this is passed on to the other residents' records
BUSY = re.compile(r"is forming the clay at")          # another bot works that form now (Clay.cs FormingNow)
BUSY_AGAIN = 600
NO_CLAY = re.compile(r"I have no|I have none|takes about \d+ (more )?clay|ran out of clay|only fire clay")
# A look before the walk (17.11, e156 «Проба» 16.11 15:04: Василиса's routine tried 14 remembered forms in 30 s — 8 refused
# «takes about N more clay, I have none», 6 «no begun clay form at … any more»; Ярополк 18:05 the same): the forms round
# the one to finish are looked at once (`clayforms`, Clay.cs ClayFormsOrder — what stands there and the clay it takes)
# before the order, and a place where none stands is forgotten by every resident who remembers it.
LOOK_AGAIN = 600        # a remembered form seen this long ago: looked at again before it is finished
LOOK_R = 12             # the look's reach round the form (the answer lists 24 forms at most)
LOOK_DY = 8             # (ClayFormsOrder looks 8 cells up and down)
SEEN = re.compile(r"(\S+) x(\d+) at (-?\d+) (-?\d+) (-?\d+) \(voxels left \d+, about (\d+) clay; clay (\w+|\?)"
                  r"(?:; (.+?) forms it now)?\)")
NONE_SEEN = re.compile(r"no begun clay forms within")
CLAY_RU = {"red": "красной", "blue": "синей", "fire": "огнеупорной"}
NL = bytes([10])


# ---- the memory ----

def state_path(data, bot):
    return os.path.join(data, "claudebots", str(bot), "brain", "clayforms.json")


def _read(path, default=None):
    return jsonio.read(path, default)


def _write(path, obj):
    jsonio.write(path, obj, indent=1)


def load(data, bot):
    s = _read(state_path(data, bot)) or {}
    s.setdefault("items", {})
    s.setdefault("open", {})
    return s


def save(data, bot, s):
    _write(state_path(data, bot), s)


def key_of(at):
    return "%d,%d,%d" % tuple(int(v) for v in at[:3])


def colour_of(code):
    return next((p for p in str(code or "").split("-") if p in ("red", "blue", "fire")), None)


def thing_ru(code):
    try:
        import scene
        name = scene.ru_name(code)
    except Exception:      # noqa: BLE001
        name = ""
    if not name or name == "что-то":
        name = re.sub(r"-(red|blue|fire)|-raw", "", str(code or "")) or "вещь"
    return name


def events_file(data, bot, rel=None):
    return os.path.join(data, *(rel or "claudebots/%d/events.jsonl" % int(bot)).split("/"))


def _lines(path, start, partial=False):
    """The events of a file from byte start (partial: a cut first line skipped), and the offset read to (a line's end)."""
    try:
        size = os.path.getsize(path)
    except OSError:
        return [], start
    start = min(max(0, start), size)
    with open(path, "rb") as f:
        f.seek(start)
        raw = f.read(size - start)
    skip = 0
    if partial and start > 0:
        cut = raw.find(NL)
        if cut < 0:
            return [], start
        skip = cut + 1
    end = raw.rfind(NL)
    if end < skip:
        return [], start + skip
    out = []
    for line in raw[skip:end].split(NL):
        try:
            out.append(json.loads(line.decode("utf-8", "replace")))
        except ValueError:
            continue
    return out, start + end + 1


def forget_elsewhere(data, bot, xyz):
    """A form's place answered «no begun clay form at x y z any more» (the mod looks in the column a few cells up and down
    too): the other residents' records of it go too — else the village's line in the agent's turn names it again (18.11
    «Проба»: Марфа and Василиса kept trying `form at=48758,112,60695 resume=true`, Ярополк's and Луки's old records of the
    jug the village had finished; each refusal forgot only the asker's own)."""
    base = os.path.join(data, "claudebots")
    try:
        names = os.listdir(base)
    except OSError:
        return
    for name in names:
        if not name.isdigit() or int(name) == int(bot):
            continue
        s = _read(state_path(data, name))
        if not s or not s.get("items"):
            continue
        gone = [k for k, it in s["items"].items()
                if len(it.get("at") or []) >= 3 and it["at"][0] == xyz[0] and it["at"][2] == xyz[2]
                and abs(it["at"][1] - xyz[1]) <= COLUMN_DY]
        if gone:
            for k in gone:
                s["items"].pop(k, None)
            save(data, name, s)


def note(data, bot, rel=None, now=None, s=None):
    """The resident's form events since the last look read into its memory: a form that ended without its piece is
    remembered (where, what, why), one finished or found gone is forgotten. Returns the state (not saved when s is given)."""
    now = time.time() if now is None else now
    own = s is None
    s = load(data, bot) if s is None else s
    before = json.dumps(s, sort_keys=True) if own else None
    path = events_file(data, bot, rel)
    evs = []
    if "offset" not in s:
        old, _ = _lines(path + ".old", 0) if os.path.exists(path + ".old") else ([], 0)
        try:
            size = os.path.getsize(path)
        except OSError:
            size = 0
        evs, s["offset"] = _lines(path, max(0, size - EVENTS_FIRST), partial=True)
        evs = old + evs
    else:
        try:
            size = os.path.getsize(path)
        except OSError:
            size = 0
        start = int(s["offset"])
        if start > size:
            start = 0                               # the file began anew
        evs, s["offset"] = _lines(path, start)
    items, opened = s["items"], s["open"]
    for e in evs:
        if e.get("type") != "task":
            continue
        oid, st, msg = str(e.get("id") or ""), e.get("state"), str(e.get("msg") or "")
        t = float(e.get("t") or now)
        g = GONE.search(msg)
        if g:
            xyz = [int(v) for v in (g.group(1, 2, 3) if g.group(1) else g.group(4, 5, 6))]
            items.pop(key_of(xyz), None)
            if now - t < GONE_SPREAD:               # (an old answer in the history says nothing of the forms now)
                forget_elsewhere(data, bot, xyz)
        m = FORMING.search(msg) if st == "progress" else None
        if m:
            at = [int(m.group(3)), int(m.group(4)), int(m.group(5))]
            opened[oid] = {"code": m.group(1), "n": int(m.group(2)), "at": at, "t": t}
            it = items.get(key_of(at))
            if it:                                  # at it again (the mod's own resumption, a neighbour's form)
                it["working"] = t
            continue
        if oid not in opened:
            continue
        if st in ("done", "ok"):
            items.pop(key_of(opened.pop(oid)["at"]), None)
        elif st == "paused":
            o = opened[oid]
            items[key_of(o["at"])] = dict(o, t=t, why="прервано приказом (тело само вернётся к ней после него)",
                                          paused=t, own=True, by=int(bot))
        elif st in ("stopped", "failed", "rejected"):
            o = opened.pop(oid)
            if re.search(r"^formed \d+;", msg) and not NO_CLAY.search(msg):
                continue
            why = ("прервано: %s" % msg[:90]) if st == "stopped" else ("не доделано: %s" % msg[:90])
            prev = items.get(key_of(o["at"])) or {}
            items[key_of(o["at"])] = dict(prev, code=o["code"], n=o["n"], at=o["at"], t=t, why=why, own=True, by=int(bot),
                                          paused=None, working=None)
    # an order never ended (its pause lost to a restart): its form remembered after a while
    for oid, o in list(opened.items()):
        if now - float(o.get("t") or now) > 2 * PAUSE_HOLD:
            opened.pop(oid)
            items.setdefault(key_of(o["at"]), dict(o, why="брошено без конца (перезапуск?)", own=True, by=int(bot)))
    for k, it in list(items.items()):
        if now - float(it.get("seen") or it.get("t") or now) > FORGET:
            items.pop(k)
    if own and json.dumps(s, sort_keys=True) != before:
        save(data, bot, s)
    return s


# ---- the tree's node ----

def _dist(a, b):
    return geom.flat_or(a, b)


def deed_key(at):
    return "clayform-%d-%d-%d" % tuple(int(v) for v in at[:3])


def pick(s, pos, now, taken=None, skip=None):
    """The remembered one to finish now (the nearest within FAR), or None. taken(at): another resident is at it; skip(it):
    not now for this resident (no clay of its kind)."""
    best, bd = None, 1e9
    for k, it in s["items"].items():
        if now < float(it.get("next") or 0) or int(it.get("tries") or 0) >= TRIES or (taken and taken(it["at"])):
            continue
        if skip and skip(it):
            continue
        if it.get("paused") and now - float(it["paused"]) < PAUSE_HOLD:
            continue                                # the mod gives it back after the order that broke in
        if it.get("working") and now - float(it["working"]) < 300:
            continue
        d = _dist(it["at"], pos)
        if d <= FAR and d < bd:
            best, bd = it, d
    return best


def colour_item(it):
    return it.get("colour") or colour_of(it.get("code"))


def _clay_in_bag(ctx, colour):
    try:
        return int(ctx.count(r"^clay-%s$" % re.escape(colour)) or 0)
    except Exception:      # noqa: BLE001 — no bag known
        return 0


def no_clay_note(data, bot, colour, had, now=None):
    """The resident found no clay of this kind for a form (bag, ground, chests within 16 m): every form of that clay waits
    for it — NO_CLAY_AGAIN, or until the bag holds more of it than it did then (e156: one refusal, then the next form of
    the same clay tried at once, eight in a row)."""
    if not colour:
        return
    now = time.time() if now is None else now
    s = load(data, bot)
    s.setdefault("noclay", {})[colour] = {"until": round(now + NO_CLAY_AGAIN), "had": int(had or 0)}
    save(data, bot, s)


def lacks_clay(s, ctx, it, now):
    """True: this resident found no clay of the form's kind lately and the bag holds no more of it than then."""
    c = colour_item(it)
    rec = (s.get("noclay") or {}).get(c) if c else None
    if not rec or now >= float(rec.get("until") or 0):
        return False
    return _clay_in_bag(ctx, c) <= int(rec.get("had") or 0)


def seen_update(data, bots, centre, msg, now=None, r=LOOK_R):
    """The answer of `clayforms x= y= z= r=` read into the memories of bots: a remembered form in the looked-at box that
    stands there — seen now, with the clay it still takes; one that does not — forgotten by all of them. A cut answer
    («first 24») forgets nothing. Returns (kept, forgotten) keys."""
    now = time.time() if now is None else now
    msg = str(msg or "")
    found = {}
    for m in SEEN.finditer(msg):
        at = [int(m.group(3)), int(m.group(4)), int(m.group(5))]
        found[key_of(at)] = {"code": m.group(1), "clay": int(m.group(6)), "colour": None if m.group(7) == "?" else m.group(7),
                             "who": m.group(8)}
    # (land not loaded reads as air in the mod: «none» there forgets nothing — review 17.11)
    whole = bool(found or NONE_SEEN.search(msg)) and "(first " not in msg and "not loaded" not in msg
    kept, gone = set(), set()

    def same(at):
        """The form found at at's cell, or in its column a few cells up or down (the mod's resume finds it there too)."""
        f = found.get(key_of(at))
        if f is not None:
            return key_of(at), f
        for dy in range(1, 5):
            for y in (at[1] + dy, at[1] - dy):
                k2 = key_of([at[0], y, at[2]])
                if k2 in found:
                    return k2, found[k2]
        return None, None
    for b in bots:
        s = load(data, b)
        changed = False
        for k, it in list((s.get("items") or {}).items()):
            at = it.get("at") or []
            if len(at) < 3 or abs(at[0] - centre[0]) > r or abs(at[2] - centre[2]) > r or abs(at[1] - centre[1]) > LOOK_DY:
                continue
            k2, f = same(at)
            if f is not None and k2 != k:          # remembered a cell off in its column: kept under the form's own cell
                s["items"].pop(k)
                it["at"] = [int(v) for v in k2.split(",")]
                k = k2
                s["items"].setdefault(k, it)
                it = s["items"][k]
            if f is not None:
                it.update(seen=round(now), clay=f["clay"], code=f["code"] or it.get("code"))
                if f["colour"]:
                    it["colour"] = f["colour"]
                kept.add(k)
                changed = True
            elif whole:
                s["items"].pop(k)
                gone.add(k)
                changed = True
            else:                       # no answer to go by (the land not loaded, a cut list): finished as before, unlooked
                it["looked"] = round(now)
                changed = True
        if changed:
            save(data, b, s)
    return kept, gone


def look_deed(ctx, it, bots):
    """`clayforms` round the form about to be finished (one look for the forms round it, before any walk)."""
    import routine as R
    at = [int(v) for v in it["at"][:3]]

    def done(r, c, msg, at=at, bots=tuple(bots)):
        seen_update(c.data, bots, at, msg)

    def failed(r, c, msg, at=at, bots=tuple(bots)):
        seen_update(c.data, bots, at, msg)          # (an empty answer may come as a failure)
    return R.Deed("clayform-look-%d-%d" % (at[0], at[2]), "посмотреть начатые заготовки у %d,%d" % (at[0], at[2]),
                  ["clayforms", "x=%d" % at[0], "y=%d" % at[1], "z=%d" % at[2], "r=%d" % LOOK_R], night=True, quiet=True,
                  done=done, fail=failed)


def finish_deed(ctx, rt, it, bots=None):
    import routine as R
    at = it["at"]
    k = key_of(at)
    ru = thing_ru(it.get("code"))

    # its memory, the finisher's and every neighbour's who may remember it too (a form finished is gone for all of them:
    # e156 Лука's own record of the jug Ярополк had finished sent him to it — «no begun clay form … any more»)
    holders = {int(ctx.id)} | ({int(it["by"])} if it.get("by") is not None else set()) | {int(b) for b in bots or ()}

    def done(r, c, msg, k=k, ru=ru, at=at):
        for b in holders:
            s = load(c.data, b)
            if s["items"].pop(k, None) is not None:
                save(c.data, b, s)
        try:
            import village
            village.diary_add(c.data, c.id, "доделал(а) начатую заготовку — %s у %d,%d" % (ru, at[0], at[2]))
        except Exception:      # noqa: BLE001
            pass

    def failed(r, c, msg, k=k, it=it):
        no_clay = bool(NO_CLAY.search(str(msg or ""))) and not GONE.search(str(msg or ""))
        if no_clay:
            # the finisher's lack, not the form's: every form of that clay waits for clay in its bag; a neighbour with
            # clay finishes this one meanwhile (e156)
            colour = colour_item(it)
            no_clay_note(c.data, c.id, colour, _clay_in_bag(c, colour) if colour else 0)
        for b in holders:
            s = load(c.data, b)
            it2 = s["items"].get(k)
            if it2 is None:
                continue
            if GONE.search(str(msg or "")):
                s["items"].pop(k, None)
            elif BUSY.search(str(msg or "")):
                it2["next"] = time.time() + BUSY_AGAIN     # a neighbour is at it now: no try counted (review of 5fe507ab)
            elif no_clay:
                it2["fail"] = "нет %s глины" % CLAY_RU.get(colour_item(it2), "")
            else:
                it2["tries"] = int(it2.get("tries") or 0) + 1
                it2["next"] = time.time() + AGAIN
                it2["fail"] = str(msg or "")[:120]
            save(c.data, b, s)
    return R.Deed(deed_key(at), "доделать начатую заготовку: %s у %d,%d" % (ru, at[0], at[2]),
                  ["form", "at=%d,%d,%d" % tuple(at), "resume=true"], ok=r"formed|nothing left to finish", done=done,
                  fail=failed, quiet=True, claim=True)


RAW_VESSELS_WAIT = 2        # raw storage vessels unfired in the village (bags, stores) from which a begun one waits


def _raw_vessels(ctx):
    """Raw storage vessels formed and not fired: the own bag, the neighbours' bags, the village's stores."""
    try:
        import cellartree
        return int(ctx.count(cellartree.VESSEL_RAW) or 0) + cellartree.raw_waiting(ctx)
    except Exception:      # noqa: BLE001 — nothing known: the forms are finished as before
        return 0


def nodes(ctx, rt):
    if rt is None or getattr(ctx, "data", None) is None:
        return
    now = time.time()
    rel = (getattr(ctx, "entries", {}).get(ctx.id) or {}).get("events")
    s = note(ctx.data, ctx.id, rel, now)
    pos = ctx.pos()
    if not pos:
        return
    import lifetree
    if lifetree.sleep_night(ctx):  # (no sleep: the night is for work — 17.11 №3)
        return
    import routine as R

    def taken(at):
        cl = R.CLAIM.get(deed_key(at))
        return bool(cl) and cl[0] != ctx.id and cl[1] > now
    items = dict(s["items"])
    try:                                    # the neighbours' left ones too: whoever is near finishes it
        mates = [b for b in ctx.residents() if int(b) != int(ctx.id)]
    except Exception:      # noqa: BLE001
        mates = []
    for b in mates:
        for k, it in ((_read(state_path(ctx.data, b)) or {}).get("items") or {}).items():
            items.setdefault(k, it)
    # A begun storage vessel waits while raw ones formed lie unfired (16.11 «Проба»: 31 raw in валундрагм's store, 18 in
    # Зарево's — each finish took 20–30 clay more for a vessel that would lie there too): finished once they are fired.
    # Kept in the memory, not forgotten; other forms (pots, crocks, molds) go on.
    if any(str(it.get("code") or "").startswith("storagevessel-") for it in items.values()) \
            and _raw_vessels(ctx) >= RAW_VESSELS_WAIT:
        items = {k: it for k, it in items.items() if not str(it.get("code") or "").startswith("storagevessel-")}
    it = pick({"items": items}, pos, now, taken, skip=lambda i: lacks_clay(s, ctx, i, now))
    if it is None:
        return
    bots = [int(ctx.id)] + [int(b) for b in mates]
    if now - max(float(it.get("seen") or 0), float(it.get("looked") or 0)) > LOOK_AGAIN:
        yield IMP_FINISH, look_deed(ctx, it, bots)          # what stands there now, before the walk (e156)
        return
    yield IMP_FINISH, finish_deed(ctx, rt, it, bots)


# ---- what is said ----

def village_items(data, bots, names=None):
    """The begun forms the village's residents remember, one per place (the owner's record first)."""
    out = {}
    for b in bots:
        s = _read(state_path(data, b)) or {}
        for k, it in (s.get("items") or {}).items():
            row = dict(it, who=(names or {}).get(b, str(b)), bot=b)
            if k not in out or (it.get("own") and not out[k].get("own")):
                out[k] = row
    return sorted(out.values(), key=lambda r: -float(r.get("t") or 0))


def item_words(i):
    # the form's own cell, all three numbers (e167 «Проба» 16.11: «у 48757,60696» — Марфа gave at=48757,60696, then
    # y=107, 109 by the ground under it; resume needs the form's cell itself)
    w = "%s at=%d,%d,%d" % (thing_ru(i.get("code")), i["at"][0], i["at"][1], i["at"][2])
    if i.get("own"):
        w += " (начал(а) %s)" % i.get("who")
    if i.get("left") is not None:
        w += ", осталось ~%d глины" % int(i.get("clay") or 0)
    if i.get("fail"):
        w += " — %s" % i["fail"]
    elif i.get("paused") and time.time() - float(i["paused"]) < PAUSE_HOLD:
        w += " — отложена, тело вернётся само"
    return w


def turn_line(data, bot):
    """The village's begun clay forms in a resident's turn, one line; "" with none."""
    try:
        import ctl
        import village
        b = village.load(data)
        vid = village.place_of(b, bot)
        entries = {int(e["id"]): e for e in ctl.bots_list()}
        bots = [int(k) for k, m in (b.get("members") or {}).items()
                if str(k).isdigit() and (m.get("village") == vid if vid is not None else int(k) == int(bot))]
        if int(bot) not in bots:
            bots.append(int(bot))
        names = {i: (entries.get(i) or {}).get("name") or str(i) for i in bots}
    except Exception:       # noqa: BLE001
        bots, names = [int(bot)], {}
    items = village_items(data, bots, names)
    if not items:
        return ""
    a = items[0]["at"]
    return ("Начатые заготовки из глины (брошенная форма глину не вернёт — доделать): %s. Тело доделывает их само между делами; "
            "своими руками — `form at=<клетка формы> resume=true`, например `form at=%d,%d,%d resume=true`; что стоит рядом — "
            "`clayforms`." % ("; ".join(item_words(i) for i in items[:6]), a[0], a[1], a[2])
            + (" И ещё %d." % (len(items) - 6) if len(items) > 6 else ""))
