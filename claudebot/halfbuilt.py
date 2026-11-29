"""Недострои деревни: начатое и брошенное — заметить и решить, достроить или разобрать.

14.11: «в деревне Зарево много начатых, но недостроенных домов — нужно как-то с этим разобраться: разобрать их
или достроить. Такой мусор нужно учить обнаруживать и решать, что с ним делать». On «Проба» that evening Гостомысл's plans
held five copies of the elder's house drawn one over another (two stood, three were drafts laid over a standing one), two
hut drafts of 13.11 (one with 19 logs laid once, gone since), Забава's hut draft of 17:45 while she built the storehouse
— and the routine's draft (`hut`) of each kept 43 maple logs, a door, a bed and a thatch roof back from everything else
(building_keeps), as Ярополк's dead `kilnshed` project held 68 sticks the same day.

Each resident looks over the plans in its OWN plans folder (Routine.tick → tend, every LOOK_EVERY, in its own process:
its routine.json is changed under its own lock, never from outside). The village's other plans are read too, only to
know what stands. What a plan is, by facts (facts):
  - its cells laid in the world: the building census (Buildings.cs boxes, scanned every 2 min) where a fresh box covers
    them, else its own last `build plan=` answer (cells − left − not mine; placed + were there already);
  - its laid cells that belong to another plan of the village that stands (a copy drawn again over a finished house):
    not its own, never dug;
  - when it was last built on (the build answers), else when it was drawn (the plan file's time);
  - its records: the routine's draft (`hut`), its building queue (`huts`), a board project (then it is the board's).
What to do, as a sensible villager (decide):
  forget    nothing of its own laid (a draft, a copy over a standing house, the same building as one that stands): the plan
            goes to plans/_forgotten, the draft and the queue's record go — building_keeps keeps nothing for it any more;
  finish    mostly done (FINISH_SHARE), the materials for the rest in the bag, or half done: into the routine's building
            queue (`huts`, as `routine build`) — the carpenter and the occupations «стройка» and «дом» finish it;
  takedown  barely begun (TAKEDOWN_SHARE) and unwanted (its owner has a house, a newer house of the same builder stands,
            it lies over another building) or left over a day: a box of the village round it first (BreakGuard lets a
            resident take down only its own village's building), its own blocks dug top-down with pickup, then forgotten;
  keep      the elder or the resident said «оставить»: nothing is done.
The word comes before the rule: the elder's standing words (village.elder_words: «недострой … разобрать/достроить/оставить»)
and the resident's own (`недострой достроить|разобрать|оставить <имя>`, handles_build). Every decision: a line in the
village's log (the panel's «Поселения»), the resident's diary, once in its agent's turn; the village's list —
turn_line (every resident's turn: «недострои»), village_items (the panel).
"""
import json
import os
import re
import time

import jsonio

STALE = 3 * 3600            # nobody built on it this long (and its builder at other work): left
DRAFT_STALE = 6 * 3600      # drawn and nothing of its own laid this long, nobody gathering for it: a forgotten draft
LONG_STALE = 24 * 3600      # begun a little and left this long: taken down whoever wants it
FINISH_SHARE = 0.6          # laid this much of it: finished
TAKEDOWN_SHARE = 0.35       # laid less: taken down when unwanted
STANDS_SHARE = 0.9          # laid this much: it stands (a house, not a leftover; others drawn over it are its copies)
DUP_SHARE = 0.8             # cells in common with a standing plan this much: the same building
FORGET_LAID = 2             # its own cells laid up to this: nothing to take down
LOOK_EVERY = 600            # a resident looks over its plans this often
CENSUS_FRESH = 3600         # a building census older than this says nothing
BOX_WAIT = 1800             # a box asked for: asked again after this (BOX_ASKS times at most, then kept)
BOX_ASKS = 3
DOWN_TRIES = 3              # a takedown failing this often: kept, said why
CONTAINERS = "chest-|trunk-|crate|storagevessel|labeledchest"      # a whole building's stores (takedown.py), when empty
EVENTS_TAIL = 4 << 20       # bytes of a resident's events read for its build answers
BOARD_STALL = 3600          # a soul's own board build not built on this long: into its «потом» (board_later)
BOARD_AGAIN = STALE         # ... and again after this, while it stays where it was
# What a build ran out of, in words (the routine's huts record `lack`: the mod's code, its prefix).
LACK_RU = (("firewood", "дров"), ("log-placed-", "брёвен"), ("slantedroofing", "кровли"), ("bed-", "кровати"),
           ("door-", "двери"), ("stick", "палок"), ("drygrass", "сухой травы"), ("hay", "сена"), ("cobblestone", "булыжника"),
           ("plank", "досок"), ("wattle", "плетня"), ("supportbeam", "балок"), ("clay", "глины"), ("stone", "камня"))

# Plans that are no building to stand (dig plans, signs, work stages, the sample a copy is taken from): never leftovers.
SKIP_KINDS = {"sample", "dismantle", "cellar", "sign", "signwork", "floor", "path", "road", "bench", "benches", "repair",
              "takedown", "dig", "stair", "mine", "kilnyard", "garden", "plot"}
HOUSE_KINDS = {"hut", "house", "longhouse", "copy"}
KIND_RU = {"hut": "хижина", "house": "дом", "longhouse": "длинный дом", "copy": "дом (копия)", "storehouse": "склад",
           "barn": "сарай", "workshop": "мастерская", "woodshed": "дровяник", "shelter": "навес", "smithy": "кузня",
           "kilnshed": "навес обжига", "stall": "лавка", "coop": "курятник", "pen": "плетень",
           "benches": "лавка у огня", "yard": "двор", "cellar": "погреб"}
VERDICT_RU = {"forget": "забыть чертёж", "finish": "достроить", "takedown": "разобрать", "keep": "оставить как есть"}
# What a takedown digs (a building's own pieces; the ground under it stays): as routine.project_undo, and a copy's floor.
TAKE_ONLY = ("log-placed-|logquad-|slantedroofing|firewood|door-|bed-|plank|thatch|wattle|fence|daub-|ladder-|supportbeam|"
             "stationarybasket|packeddirt|cobblestone|mudbrick|stonebricks|clayshingle|glass")
WORDS = (("takedown", re.compile(r"разбер|разбир|разобр|снес|снос|снест|убер|убра")), ("keep", re.compile(r"не трог|остав|пусть стоит")),
         ("finish", re.compile(r"достро|доделай|доделать|закончи")))
WORD_ABOUT = re.compile(r"недостро|начат|брошен|заброш")


# ---- reading ----

def _read(path, default=None):
    return jsonio.read(path, default)


def _write(path, obj):
    jsonio.write(path, obj, indent=1)


def state_path(data, bot):
    return os.path.join(data, "claudebots", str(bot), "brain", "halfbuilt.json")


def word_path(data, bot):
    return os.path.join(data, "claudebots", str(bot), "brain", "halfbuilt-word.json")


def plans_folder(data, bot):
    return os.path.join(data, "claudebots", str(bot), "plans")


def unsnow(code):
    return re.sub(r"-snow\d?$", "-free", str(code or "").removeprefix("game:"))


def same_block(actual, expected):
    """The block in the world stands for the plan's (snow on it, a log turned another way or of another wood: 14.11 the
    copy 74752 of Гостомысл stood whole, 51 of its walnut logs laid in maple before the elder chose walnut — a wall is a
    wall to whoever looks whether it is built)."""
    a, e = unsnow(actual), unsnow(expected)
    if a == e:
        return True
    return a.startswith("log-placed-") and e.startswith("log-placed-")


def plan_cells(plan):
    out = {}
    for c in plan.get("cells") or []:
        if isinstance(c, list) and len(c) >= 4 and all(isinstance(v, (int, float)) for v in c[:3]):
            out[(int(c[0]), int(c[1]), int(c[2]))] = str(c[3])
    return out


def is_building(name, plan):
    kind = str(plan.get("kind") or "")
    if kind in SKIP_KINDS or not plan.get("cells"):
        return False
    return not (name.endswith(("-dismantle", "-work")) or name.startswith(("sample-", "signwork-", "_")))


def census(data, now=None):
    """The fresh building boxes with what lies in them: [{id, box, plan, village, palette, cells}]."""
    now = time.time() if now is None else now
    rows = (_read(os.path.join(data, "claudebots", "buildings.json")) or {})
    rows = rows.get("boxes", []) if isinstance(rows, dict) else rows or []
    out = []
    for b in rows:
        snap = _read(os.path.join(data, "claudebots", "buildings", "%s.json" % b.get("id"))) or {}
        box, pal, cells = snap.get("box") or b.get("box"), snap.get("palette"), snap.get("cells")
        if not (isinstance(box, list) and len(box) == 6 and pal and isinstance(cells, list)):
            out.append(dict(b, palette=None, cells=None))
            continue
        w, h, d = (box[i + 3] - box[i] + 1 for i in range(3))
        fresh = now - float(snap.get("scanned") or 0) <= CENSUS_FRESH and len(cells) == w * h * d
        out.append(dict(b, box=box, palette=pal if fresh else None, cells=cells if fresh else None))
    return out


def census_look(cells, boxes, strict=False):
    """(laid cells, covered count): the plan's cells seen by the fresh census. strict: the very block of the plan (snow
    aside) — what a takedown digs: a look-alike wall of someone else (another wood) is not ours (14.11 review)."""
    laid, covered = set(), 0
    for (x, y, z), code in cells.items():
        for b in boxes:
            box = b["box"]
            if b.get("cells") is None or not (box[0] <= x <= box[3] and box[1] <= y <= box[4] and box[2] <= z <= box[5]):
                continue
            w, d = box[3] - box[0] + 1, box[5] - box[2] + 1
            i = b["cells"][((y - box[1]) * d + z - box[2]) * w + x - box[0]]
            if not isinstance(i, int) or not 0 <= i < len(b["palette"]):
                continue
            covered += 1
            if (unsnow(b["palette"][i]) == unsnow(code)) if strict else same_block(b["palette"][i], code):
                laid.add((x, y, z))
            break
    return laid, covered


BUILD_ANSWER = re.compile(r"plan (\S+?): (placed \d+ of \d+[^;]*)")


def build_answers(events_path, size=EVENTS_TAIL):
    """{plan name: (t, answer)} — the last answer of the mod to each `build plan=` of this resident."""
    out = {}
    try:
        with open(events_path, "rb") as f:
            f.seek(0, 2)
            end = f.tell()
            f.seek(max(0, end - size))
            raw = f.read().decode("utf-8", "replace")
    except OSError:
        return out
    for line in raw.splitlines():
        if '"build"' not in line or "plan " not in line:
            continue
        try:
            e = json.loads(line)
        except ValueError:
            continue
        m = BUILD_ANSWER.search(str(e.get("msg") or ""))
        if m:
            out[m.group(1)] = (float(e.get("t") or 0), m.group(2))
    return out


def laid_of_answer(answer, n):
    """How many of the plan's n cells stood after that answer."""
    def num(rx):
        m = re.search(rx, answer or "")
        return int(m.group(1)) if m else None
    placed, there, left, notmine = (num(r"placed (\d+) of"), num(r"(\d+) were there already"), num(r"(\d+) left\b"),
                                    num(r"(\d+) not mine to fill"))
    laid = n - left - (notmine or 0) if left is not None else (placed or 0) + (there or 0)
    return max(0, min(n, laid))


# ---- facts ----

def facts(data, bots, routines, boxes, answers, board_projects, homes, now, words=None):
    """Every building plan of the village's residents, with what is known of it.
    bots: the residents; routines: {bot: routine.json}; answers: {bot: build_answers}; board_projects: the village's
    projects; homes: {bot: home or None}; words: {bot: halfbuilt-word.json}."""
    items = []
    for bot in bots:
        folder = plans_folder(data, bot)
        try:
            names = sorted(n[:-5] for n in os.listdir(folder) if n.endswith(".json"))
        except OSError:
            continue
        st = routines.get(bot) or {}
        draft = st.get("hut") or {}
        huts = st.get("huts") or {}
        job = st.get("job") or {}
        for name in names:
            path = os.path.join(folder, name + ".json")
            plan = _read(path) or {}
            if not isinstance(plan, dict) or not is_building(name, plan):
                continue
            cells = plan_cells(plan)
            if not cells:
                continue
            n = len(cells)
            seen, covered = census_look(cells, boxes)
            ans = (answers.get(bot) or {}).get(name)
            ev = laid_of_answer(ans[1], n) if ans else None
            laid = len(seen) if covered >= n or ev is None else max(len(seen), ev)
            rec_key = next((k for k, r in huts.items() if r.get("plan") == name), None)
            rec = huts.get(rec_key) if rec_key is not None else None
            proj = next((p for p in board_projects if p.get("state") not in ("done", "dropped") and (
                p.get("plan") == name or p.get("workplan") == name or (
                    p.get("builder") == bot and p.get("kind") == plan.get("kind") and isinstance(p.get("at"), list)
                    and isinstance(plan.get("origin"), list) and list(p["at"][:1]) == list(plan["origin"][:1])
                    and p["at"][-1] == plan["origin"][-1]))), None)
            try:
                drawn = os.path.getmtime(path)
            except OSError:
                drawn = now
            # Its routine's draft looked again at what it lacks (`checked`): gathered for, not left (14.11 Забава's own hut
            # draft, checked minutes before while she built the storehouse).
            last = max(drawn, ans[0] if ans else 0, float((rec or {}).get("t") or 0),
                       float(draft.get("checked") or 0) if draft.get("plan") == name else 0)
            xs, ys, zs = zip(*cells)
            items.append({
                "bot": bot, "name": name, "kind": str(plan.get("kind") or ""), "cells": n, "laid": laid,
                "seen": sorted(seen), "covered": covered, "answer": ans[1][:160] if ans else None,
                "last": round(last), "drawn": round(drawn),
                "box": [min(xs), min(ys), min(zs), max(xs), max(ys), max(zs)],
                "at": [min(xs), min(ys), min(zs)],
                "draft": draft.get("plan") == name, "for": draft.get("for") if draft.get("plan") == name else
                (int(rec_key) if rec_key and str(rec_key).isdigit() else None),
                "rec": rec_key, "complete": bool((rec or {}).get("complete")), "takedown": bool((rec or {}).get("takedown")),
                "project": proj.get("id") if proj else None,
                "building": bool(job and any(str(a) == "plan=" + name for a in job.get("argv") or [])),
                "hasHome": bool(homes.get(bot)), "_cells": cells,
                "boxed": any(b.get("plan") == name and not str(b.get("note") or "").startswith("недострой") for b in boxes),
                "word": ((words or {}).get(bot) or {}).get(name)})
    # What stands, and what is a copy of what stands.
    for it in items:
        it["share"] = round(it["laid"] / it["cells"], 3)
        it["stands"] = it["complete"] or it["share"] >= STANDS_SHARE
    for it in items:
        others = [o for o in items if o is not it and o["stands"]]
        theirs = set()
        for o in others:
            theirs |= set(o["_cells"])
        seen = set(map(tuple, it["seen"]))
        if it["covered"] >= it["cells"] or not it["answer"]:
            own = len(seen - theirs)
        else:
            own = max(0, it["laid"] - len(seen & theirs))
        it["own"] = own
        it["ownSeen"] = sorted(seen - theirs)          # what a takedown may dig: never a standing neighbour's cell
        it["over"] = None
        for o in others:
            common = len(set(it["_cells"]) & set(o["_cells"]))
            if not common:
                continue
            if common >= DUP_SHARE * it["cells"] and it["stands"] and not prefer(it, o):
                it["dupOf"] = o["name"]
            if not it["stands"]:
                it["over"] = it["over"] or o["name"]
    for it in items:
        it["ownHouse"] = next((o["name"] for o in items if o is not it and o["bot"] == it["bot"] and o["kind"] in HOUSE_KINDS
                               and o["stands"] and (o["complete"] or o["boxed"]) and not o.get("dupOf")), None)
        it["newerHouse"] = next((o["name"] for o in items if o is not it and o["stands"] and not o.get("dupOf")
                                 and o["bot"] == it["bot"] and o["kind"] in HOUSE_KINDS and it["kind"] in HOUSE_KINDS
                                 and (o["complete"] or o["boxed"]) and o["drawn"] > it["drawn"]), None)
    return items


def prefer(a, b):
    """Of two plans of one standing building, the one kept: in the routine's records, later built on, drawn later."""
    return (bool(a["rec"]), a["last"], a["drawn"], a["name"]) > (bool(b["rec"]), b["last"], b["drawn"], b["name"])


# ---- deciding ----

NEGATED = re.compile(r"(?:\bне|\bничего не|\bнельзя)\s+\S*\s*$")


def elder_word(words, item, owner_name=""):
    """The elder's standing word about this leftover, or None: (verdict, text, named). Only a word about leftovers in
    general («недострой», «начатые», «брошенные») or naming the plan itself — not a kind («склад») nor a name (a part of
    «Аве» is in «правда»); a verb under «не»/«ничего не»/«нельзя» is no order (14.11 review: «ничего не сносите» was a
    takedown). owner_name is kept for the callers; it is not matched."""
    for w in reversed(words or []):
        text = str(w.get("text") or "").lower()
        named = item["name"].lower() in text
        if not (named or WORD_ABOUT.search(text)):
            continue
        for verdict, rx in WORDS:
            m = rx.search(text)
            if not m:
                continue
            if verdict != "keep" and NEGATED.search(text[max(0, m.start() - 14):m.start()]):
                return "keep", w.get("text"), named          # «не разбирайте», «ничего не сносите»: leave them be
            return verdict, w.get("text"), named
    return None


def _word_ok(verdict, it, idle, named):
    """Why a word is not followed here, or None: it takes down nothing built on lately, nor what is mostly done unless
    the plan is named; it forgets only what has nothing of its own laid."""
    if verdict == "takedown":
        if idle < STALE:
            return "строили %d мин назад" % (idle // 60)
        if it["share"] >= FINISH_SHARE and not named:
            return "почти готово (%d из %d) — разобрать можно, только назвав чертёж" % (it["laid"], it["cells"])
    if verdict == "forget" and it["own"] > FORGET_LAID:
        return "в нём уже положено %d своих блоков — забыть нельзя, только разобрать или достроить" % it["own"]
    return None


def decide(it, now, have=None, elder=None):
    """(verdict, why) for a plan, or (None, why) — it is in work, or it stands."""
    if it.get("project") is not None:
        # (not taken down or forgotten here: its builder finishes it, a soul's in «стройка» — board_later)
        return None, "заказ доски деревни №%s — достраивает его строитель (занятие «стройка»)" % it["project"]
    if it.get("building"):
        return None, "строится сейчас"
    idle = now - it["last"]
    # What stands is no leftover, whatever word is about «недострои» (a word never takes a finished house down).
    if it.get("complete") or it.get("boxed"):
        # Built by the routine's records, or the building box of the census goes by this plan (the panel's library, a
        # home's bed and furniture read it): it stands for what it is, whatever the count says.
        return None, "постройка записана готовой" if it.get("complete") else "у постройки своя рамка (%d из %d)" % (
            it["laid"], it["cells"])
    if it["stands"] and not it.get("dupOf"):
        return None, "стоит (%d из %d)" % (it["laid"], it["cells"])
    word = it.get("word") or {}
    if word.get("say") in VERDICT_RU:
        if it.get("dupOf") and word["say"] in ("takedown", "finish"):
            return "forget", "та же постройка, что «%s», — она уже стоит (разбирать её нельзя)" % it["dupOf"]
        why = _word_ok(word["say"], it, idle, True)
        if why is None:
            return word["say"], "так решил%s %s" % ("а" if word.get("female") else "", word.get("by") or "житель")
        it["wordWhy"] = "слово «%s» не исполнено: %s" % (VERDICT_RU[word["say"]], why)
    if it.get("dupOf"):
        return "forget", "та же постройка, что «%s», — она уже стоит" % it["dupOf"]
    if elder:
        why = _word_ok(elder[0], it, idle, elder[2] if len(elder) > 2 else False)
        if why is None:
            return elder[0], "слово старосты: «%s»" % str(elder[1])[:80]
        it["wordWhy"] = "слово старосты не исполнено: %s" % why
    if it["own"] <= FORGET_LAID:
        if idle < DRAFT_STALE:
            return None, "начерчено недавно"
        if it.get("over") and it["laid"]:
            return "forget", "начерчено поверх «%s», своего не положено" % it["over"]
        return "forget", "начерчено, но не начато (%d ч)" % (idle // 3600)
    if idle < STALE:
        return None, "строится: последний раз %d мин назад" % (idle // 60)
    if it["share"] >= FINISH_SHARE:
        return "finish", "почти готово: %d из %d" % (it["laid"], it["cells"])
    left = it.get("needLeft") or {}
    if have is not None and left and all(have.get(k, 0) >= v for k, v in left.items()):
        return "finish", "на остальное всё есть в сумке"
    # A home is a house of its OWN that stands (another plan of this builder, complete or in its box) — not the board's
    # `home` (a bed in a shelter is one too: the real hut would be dug, 14.11 review).
    unwanted = (it.get("newerHouse") and "уже стоит новый дом «%s»" % it["newerHouse"]) or         (it["kind"] in HOUSE_KINDS and it.get("ownHouse") and "у хозяина уже стоит дом «%s»" % it["ownHouse"]) or         (it.get("over") and "лежит поверх «%s»" % it["over"])
    if it["share"] < TAKEDOWN_SHARE and unwanted:
        return "takedown", "начато чуть-чуть (%d из %d), %s" % (it["laid"], it["cells"], unwanted)
    if it["share"] < TAKEDOWN_SHARE and idle > LONG_STALE:
        return "takedown", "начато чуть-чуть (%d из %d) и брошено больше суток" % (it["laid"], it["cells"])
    if it["share"] < TAKEDOWN_SHARE:
        # Begun a little and left a few hours, wanted for all one knows: its builder may come back to it.
        return None, "начато чуть-чуть (%d из %d), брошено %d ч — подождёт до суток" % (it["laid"], it["cells"], idle // 3600)
    return "finish", "начато наполовину (%d из %d) — достроить" % (it["laid"], it["cells"])


def title(it, names=None):
    kind = KIND_RU.get(it["kind"], it["kind"] or "постройка")
    who = (names or {}).get(it.get("for")) if it.get("for") is not None else None
    return "%s%s у %d,%d (%s)" % (kind, " для %s" % who if who else "", it["at"][0], it["at"][2], it["name"])


# ---- the resident's own: done in its routine's process ----

def tend(rt, ctx, now=None, force=False):
    """Looks over the village's plans (every LOOK_EVERY) and settles this resident's own leftovers; returns the decisions
    taken now [(item, verdict, why)]."""
    now = time.time() if now is None else now
    if not force and now - float(getattr(rt, "halfbuilt_at", 0) or 0) < LOOK_EVERY:
        return []
    rt.halfbuilt_at = now
    if getattr(ctx, "vid", None) is None:
        return []
    data, me = ctx.data, ctx.id
    bots = list(ctx.residents())
    if me not in bots:
        bots.append(me)
    routines = {b: (rt.st if b == me else _read(os.path.join(data, "claudebots", str(b), "brain", "routine.json")) or {})
                for b in bots}
    answers = {}
    for b in bots:
        e = (ctx.entries.get(b) or {}).get("events") if hasattr(ctx, "entries") else None
        answers[b] = build_answers(os.path.join(data, *(e or "claudebots/%d/events.jsonl" % b).split("/")))
    import village
    words = village.elder_words(village.village_of(ctx.board, ctx.vid)) if getattr(ctx, "board", None) else []
    items = facts(data, bots, routines, census(data, now), answers, ctx.view.get("projects") or [],
                  {b: ctx.home(b) for b in bots}, now, {b: _read(word_path(data, b)) or {} for b in bots})
    have = {}
    try:
        import routine
        for c, n in ctx.bag():
            have[routine.norm(c)] = have.get(routine.norm(c), 0) + n
    except Exception:       # noqa: BLE001
        routine = None
    names = {b: ctx.name(b) for b in bots}
    old = _read(state_path(data, me)) or {}
    done_before = old.get("decided") or {}
    decided, out, mine = {}, [], []
    boxes = None
    for it in items:
        if it["bot"] != me:
            continue
        if it["stands"] and it["covered"] >= it["cells"]:
            boxes = census(data, now) if boxes is None else boxes
            n = align_wood(data, me, it["name"], boxes)
            if n:
                village.diary_add(data, me, "%s стоит, но %d брёвен в нём другой породы, чем в чертеже — чертёж поправлен по "
                                            "тому, что положено (иначе «не моё» и не достроить никогда)" % (it["name"], n))
        if routine is not None and it["covered"] >= it["cells"]:
            seen = set(map(tuple, it["seen"]))
            left = {}
            for xyz, code in it["_cells"].items():
                if xyz not in seen:
                    k = routine.norm(code)
                    left[k] = left.get(k, 0) + 1
            it["needLeft"] = left
        verdict, why = decide(it, now, have, elder_word(words, it, names.get(me, "")))
        it["verdict"], it["why"] = verdict, why
        mine.append(it)
        if verdict is None:
            continue
        prev = done_before.get(it["name"]) or {}
        decided[it["name"]] = prev if prev.get("verdict") == verdict else {"verdict": verdict, "why": why, "t": round(now)}
        if prev.get("verdict") != verdict:
            apply(rt, ctx, it, verdict, why, names)
            out.append((it, verdict, why))
            if verdict in ("finish", "takedown"):
                try:                        # the shadow chooser's line (chooser.py, Д5 step 1): a side look, never fails
                    import chooser
                    chooser.note(data, me, "halfbuilt.tend", "недострой: %s — %s" % (title(it, names), VERDICT_RU[verdict]))
                except Exception:       # noqa: BLE001
                    pass
    for name, prev in done_before.items():
        # Forgotten and taken down ones stay listed a day (the panel and the turn say what was done with them).
        if name not in decided and prev.get("verdict") in ("forget", "takedown") and now - prev.get("t", 0) < 86400 \
                and prev.get("gone"):
            decided[name] = prev
    _write(state_path(data, me), {"t": round(now), "bot": me, "village": ctx.vid,
                                  "items": [{k: v for k, v in it.items() if not k.startswith("_") and k != "seen"}
                                            for it in mine], "decided": decided})
    try:
        if board_later(rt, ctx, now):
            out = out or [None]
    except Exception:       # noqa: BLE001 — the soul's files half-written: the next look
        pass
    if out:
        rt.save()
    return [o for o in out if o is not None]


# ---- the resident's own board builds (16.11 «Проба», заказ 183) ----
# Ярополк ordered «Дом собраний» himself (15.11 12:21), the board made him its builder, 29 of its 161 cells went up at 15:24
# and the build stopped «ran out of firewood». A soul's body builds only in the occupation «стройка» (or «работа»), the soul
# never chose it again, its turn named no board build of its own (decide said «его ведёт доска» — the board drives nothing),
# `недострой` said «недостроев нет», and a day later he told the elder over and over «дом собраний не начат, стен нет».

def lack_words(code):
    """«дров» of firewood, «брёвен» of log-placed-maple-ud; the code itself when unknown."""
    code = str(code or "")
    return next((w for k, w in LACK_RU if code.startswith(k)), code)


def board_builds(data, bot, board=None):
    """The open projects of the village's board this resident builds, with what is known of each: [{id, title, kind,
    state, at, plan, laid, cells, lack, last}] — laid/cells from its own look over its plans (state), lack from its
    routine's record of the build (huts p<id>)."""
    import village
    b = board if board is not None else village.load(data)
    vid = village.place_of(b, bot)
    if vid is None:
        return []
    v = village.village_of(b, vid) or {}
    items = {it.get("project"): it for it in (_read(state_path(data, bot)) or {}).get("items") or []
             if it.get("project") is not None}
    huts = (_read(os.path.join(data, "claudebots", str(bot), "brain", "routine.json")) or {}).get("huts") or {}
    out = []
    for p in v.get("projects") or []:
        if str(p.get("builder")) != str(bot) or p.get("state") not in ("design", "gather", "build") or p.get("road"):
            continue
        it = items.get(p.get("id")) or {}
        rec = huts.get("p%s" % p.get("id")) or {}
        at = p.get("at") or p.get("near") or it.get("at")
        out.append(dict(id=p.get("id"), title=p.get("title") or p.get("kind"), kind=p.get("kind"), state=p.get("state"),
                        at=at, plan=p.get("plan") or rec.get("plan"), laid=it.get("laid"), cells=it.get("cells"),
                        lack=rec.get("lack") if rec and not rec.get("complete") else None,
                        # (its last build answer may be in the rotated events: the board's last word of it, tstate)
                        last=max(float(it.get("last") or 0), float(p.get("tstate") or 0)) or None,
                        begun=bool(rec) and not rec.get("complete"), wait=rec.get("wait") if rec else None,
                        # (16.11 17:09 Ярополк, told of it: «я этого не помню и сам его не начинал» — his own order of 15.11)
                        own=str(p.get("for")) == str(bot), ordered=p.get("t")))
    return out


def board_words(p, first=None):
    """One board build of the resident's own, in words: what, where, how far it is and why it stands. first: the title
    of its begun build, which the body finishes before it draws a new one (routine.begun_builds — one at a time)."""
    kind = KIND_RU.get(p.get("kind"), p.get("kind") or "постройка")
    at = p.get("at") or []
    where = " у %s,%s" % (at[0], at[-1]) if len(at) >= 2 else ""
    head = "заказ %s «%s» (%s%s%s)" % (p["id"], p.get("title"), kind, where, (
        "; заказал ты сам %s" % time.strftime("%d.%m %H:%M", time.localtime(p["ordered"])) if p.get("ordered") else
        "; заказал ты сам") if p.get("own") else "")
    if p.get("state") == "design":
        # Not begun, and when it will be no one can say (16.11 «Проба» e162: Ярополк told Марфа «плетень ставлю, заказ 278,
        # ещё минут двадцать» — no plan for it, the body at «Дом собраний» all evening, and «стройка» draws a new one
        # only when the begun one is done).
        return head + (": чертежа ещё нет — НЕ НАЧАТ, ни одного блока; тело начертит его в занятии «стройка» только когда "
                       "достроит «%s» (одна стройка за раз) — срока назвать нельзя" % first if first else
                       ": чертежа ещё нет — НЕ НАЧАТ, ни одного блока; чертит его тело в занятии «стройка», срок не известен")
    if p.get("state") == "gather" and not p.get("laid"):
        return head + ": собираешь материалы, не начат"
    if p.get("laid"):
        words = head + ": НАЧАТ — положено %d из %d" % (p["laid"], p.get("cells") or 0)
    elif p.get("begun"):
        words = head + ": начат"
    else:
        words = head + ": начерчен, блоки ещё не клали"
    if p.get("lack"):
        when = time.strftime("%d.%m %H:%M", time.localtime(p["last"])) if p.get("last") else ""
        words += "; встал%s: не хватило %s" % (" " + when if when else "", lack_words(p["lack"]))
    if p.get("wait"):
        words += " (ждёт: %s)" % p["wait"]
    return words


DONE_RU = {"cellar": "погреб", "storehouse": "склад", "woodpile": "поленница", "compost": "компостная куча",
           "campfire": "костёр деревни", "garden": "огород"}
CELLAR_STATE = {"dig": "выкопан, не обложен", "line": "обкладывается", "vessels": "обложен, сосуды ставятся",
                "sealed": "обложен и закрыт заслонкой"}


def own_works(data, bot, board=None):
    """The village's works (village.json done.*) this resident built («by»): [{key, what, at, t, state, words}] — what
    the board says and, for the cellar, what of it is still short (16.11 «Проба» Зарево: Забава built and shut the
    cellar 15.11, told the elder «погреб я не строила … строит Гостомысл»; one vessel of two stood in it)."""
    import village
    b = board if board is not None else village.load(data)
    vid = village.place_of(b, bot)
    v = village.village_of(b, vid) if vid is not None else None
    out = []
    for key, rec in sorted(((v or {}).get("done") or {}).items()):
        if not isinstance(rec, dict) or str(rec.get("by")) != str(bot) or key not in DONE_RU:
            continue
        at = rec.get("at") or []
        words = "%s%s" % (DONE_RU[key], " у %s,%s" % (at[0], at[-1]) if len(at) >= 2 else "")
        when = time.strftime("%d.%m", time.localtime(rec["t"])) if rec.get("t") else ""
        words += ": построил(а) ты%s" % (" " + when if when else "")
        short = []
        if key == "cellar":
            words += " (%s)" % ("обложен, вход — дощатая дверь" if rec.get("door") and rec.get("state") == "sealed"
                                else CELLAR_STATE.get(rec.get("state"), rec.get("state") or "?"))
            try:
                import cellartree
                cells = cellartree.room_cells(rec)
            except Exception:      # noqa: BLE001
                cells = []
            stores = [s for s in (v or {}).get("stores") or [] if s.get("cellar") and (s.get("kind") or "") == "storagevessel"]
            have = sum(1 for s in stores if [int(c) for c in (s.get("pos") or [])[:3]] in cells) if cells else len(stores)
            need = 2
            try:
                import cellartree
                need = cellartree.IN_CELLAR
            except Exception:      # noqa: BLE001
                pass
            if have < need:
                short.append("сосудов для еды в нём %d из %d (`хочу сосуд в погребе %d`)" % (have, need, need))
            try:
                import cellartree
                lost = cellartree.seal_open(type("C", (), {"data": data})(), rec)
            except Exception:      # noqa: BLE001
                lost = None
            if lost:
                words = words.replace("(%s)" % CELLAR_STATE["sealed"], "(обложен; заслонку сняли)")
                short.append("заслонки в проходе нет — погреб открыт и не холодит: 2 сырцовых кирпича и `cellar close` "
                             "(или `хочу сосуд в погребе %d` — цель закроет его сама)" % need)
        out.append({"key": key, "what": DONE_RU[key], "at": at, "t": rec.get("t"), "state": rec.get("state"),
                    "words": words + ("; не хватает: " + ", ".join(short) if short else "")})
    return out


def board_line(data, bot, board=None):
    """The soul's own board builds for its turn, one line; "" with none. The body builds them only in the occupation
    «стройка»: that is what it is told. The village's works it built itself (own_works) follow."""
    try:
        ps = board_builds(data, bot, board)
    except Exception:       # noqa: BLE001
        ps = []
    try:
        ws = own_works(data, bot, board)
    except Exception:       # noqa: BLE001
        ws = []
    line = ""
    if ps:
        first = next((q.get("title") for q in ps if q.get("state") != "design" and (q.get("begun") or q.get("laid"))), None)
        line = ("Твои стройки (заказы доски, строитель — ты): " + "; ".join(board_words(p, first) for p in ps[:4])
                + ". Тело строит их только в занятии «стройка»: `занятие стройка` — недостающее оно возьмёт со склада или "
                  "сделает и будет класть дальше. Не начат — только то, где не положено ни блока.")
    if ws:
        line += (" " if line else "") + "Что ты построил(а) для деревни сам(а): " + "; ".join(w["words"] for w in ws[:4]) + "."
    return line


def board_later(rt, ctx, now=None):
    """A soul's own board build, begun and not built on for BOARD_STALL, the soul at no «стройка»: the occupation put into
    its «потом» (goals.py — it begins by itself when the soul is free), said once in its turn and the village's log;
    again after BOARD_AGAIN if it still stands. True when one was put or its stamps changed (the routine's state to save)."""
    import occupation
    now = time.time() if now is None else now
    data, me = ctx.data, ctx.id
    if not occupation.soul_on(data, me):
        return False                        # (no soul: the carpenter's routine builds it, finish_huts)
    occ = occupation.load(data, me)
    if occupation.running(occ) and occ.get("what") in ("стройка", "работа", "роль"):
        return False
    flags = rt.st.setdefault("flags", {})
    asked = dict(flags.get("board-later") or {})
    put = False
    for p in board_builds(data, me, getattr(ctx, "board", None)):
        key = str(p["id"])
        if p.get("state") != "build" or not (p.get("laid") or 0) > FORGET_LAID or not p.get("begun"):
            continue
        if now - float(p.get("last") or now) < BOARD_STALL or now - float(asked.get(key) or 0) < BOARD_AGAIN:
            continue
        import goals
        words = board_words(p)
        if any(r.get("what") == "стройка" for r in goals.later(data, me, now)):
            asked[key] = round(now)         # (already waiting there: only the stamp, saved below all the same)
            continue
        goals.add_later(data, me, {"what": "стройка", "src": "доска", "why": "достроить свой %s" % words[:150]}, now)
        asked[key] = round(now)
        put = True
        line = "своя стройка стоит: %s — «стройка» поставлена в «потом»" % words
        try:
            import village
            village.log_line(data, me, ctx.name(me), line)
        except Exception:       # noqa: BLE001
            pass
        if hasattr(rt, "ask"):
            try:
                rt.ask(None, important=False, text="Твоя стройка стоит: %s. Занятие «стройка» поставлено в «потом» — начнётся "
                                                   "само, когда будешь свободен; начать сейчас — `занятие стройка`, "
                                                   "отказаться — `village project drop %s`." % (words, p["id"]))
            except Exception:       # noqa: BLE001
                pass
    if asked != (flags.get("board-later") or {}):
        flags["board-later"] = asked
        return True                         # (tend saves the routine's state on True: the stamps too)
    return put


def apply(rt, ctx, it, verdict, why, names):
    """The decision done in the resident's records (forget, finish, keep) or begun (takedown: the queue's record, the
    body digs it by finish_huts), said in the village's log, the diary and the agent's turn."""
    import village
    label = title(it, names)
    me = ctx.id
    if verdict == "forget":
        forget(rt, ctx, it["name"])
        mark_gone(ctx.data, me, it["name"])
    elif verdict == "finish":
        huts = rt.st.setdefault("huts", {})
        key = it.get("rec") or (str(it["for"]) if it.get("for") is not None and it["kind"] in HOUSE_KINDS else it["name"])
        rec = huts.setdefault(key, {})
        rec.update(plan=it["name"], at=it["at"], complete=False, kind=it["kind"], halfbuilt="finish")
        rec.pop("takedown", None)
        if not str(key).isdigit() and key != "storehouse":
            rec["project"] = True           # (the storehouse's own record: hut_built marks the village's storehouse)
        if rt.st.get("hut", {}).get("plan") == it["name"]:
            rt.st.pop("hut", None)              # (its record is the queue's now: not drawn and gathered for twice)
    elif verdict == "takedown":
        huts = rt.st.setdefault("huts", {})
        key = it.get("rec") or it["name"]
        rec = huts.setdefault(key, {})
        rec.update(plan=it["name"], at=it["at"], complete=False, kind=it["kind"], takedown=True, project=True,
                   cells=None, box=it["box"])          # (the dig list is looked at by takedown_deed, strictly)
        if rt.st.get("hut", {}).get("plan") == it["name"]:
            rt.st.pop("hut", None)
    elif verdict == "keep":
        rec = (rt.st.get("huts") or {}).get(it.get("rec") or "")
        if rec and rec.get("takedown"):
            rec.pop("takedown", None)
    line = "недострой: %s — %s (%s)" % (label, VERDICT_RU[verdict], why)
    try:
        village.log_line(ctx.data, me, ctx.name(me), line)
    except Exception:       # noqa: BLE001
        pass
    village.diary_add(ctx.data, me, line)
    if verdict != "forget" and hasattr(rt, "ask"):
        try:
            rt.ask(None, important=False, text="Недострой в деревне: %s. Решено: %s — %s. %s" % (
                label, VERDICT_RU[verdict], why,
                {"finish": "Достраивается занятием «стройка» (или «дом», если это твой дом).",
                 "takedown": "Разбирается занятием «стройка»: свои блоки — в сумку.",
                 "keep": "Стоит как есть."}[verdict]
                + " Иначе — `недострой достроить|разобрать|оставить %s`." % it["name"]))
        except Exception:       # noqa: BLE001
            pass


def forget(rt, ctx, name):
    """The plan forgotten: its file to plans/_forgotten (kept for the history), the draft, the design and the queue's
    record of it gone — nothing kept for it any more (building_keeps)."""
    folder = plans_folder(ctx.data, ctx.id)
    gone = os.path.join(folder, "_forgotten")
    os.makedirs(gone, exist_ok=True)
    for n in (name, name + "-dismantle"):
        src = os.path.join(folder, n + ".json")
        if os.path.exists(src):
            os.replace(src, os.path.join(gone, n + ".json"))
    st = rt.st
    draft = st.get("hut") or {}
    if draft.get("plan") == name:
        st.pop("hut", None)
        d = st.get("design") or {}
        if d.get("took") == name or d.get("for") == draft.get("for"):
            st.pop("design", None)
    elif (st.get("design") or {}).get("took") == name:
        st.pop("design", None)
    for k in [k for k, r in (st.get("huts") or {}).items() if r.get("plan") == name and not r.get("complete")]:
        st["huts"].pop(k, None)
    bad = st.setdefault("design-bad", [])
    if name not in bad:
        bad.append(name)


def align_wood(data, bot, name, boxes):
    """A standing building whose logs were laid of another wood than its plan says (14.11 Гостомысл's copy 74752: walls
    of maple, the plan's wood changed to walnut after — 51 cells «not mine to fill», `build` could never finish it): the
    plan follows what is laid, cell by cell. Only log for log, only where the census sees the cell. Returns how many."""
    path = os.path.join(plans_folder(data, bot), name + ".json")
    plan = _read(path)
    if not isinstance(plan, dict):
        return 0
    seen = {}
    for b in boxes:
        if b.get("cells") is None:
            continue
        box, w, d = b["box"], b["box"][3] - b["box"][0] + 1, b["box"][5] - b["box"][2] + 1
        for c in plan.get("cells") or []:
            x, y, z = (int(v) for v in c[:3])
            if (x, y, z) in seen or not (box[0] <= x <= box[3] and box[1] <= y <= box[4] and box[2] <= z <= box[5]):
                continue
            i = b["cells"][((y - box[1]) * d + z - box[2]) * w + x - box[0]]
            if isinstance(i, int) and 0 <= i < len(b["palette"]):
                seen[(x, y, z)] = unsnow(b["palette"][i])
    changed = 0
    for c in plan.get("cells") or []:
        want, got = unsnow(c[3]), seen.get((int(c[0]), int(c[1]), int(c[2])), "")
        if want.startswith("log-placed-") and got.startswith("log-placed-") and want != got:
            c[3] = got
            changed += 1
    if changed:
        plan.setdefault("notes", []).append("%s: %d брёвен — по тому, что положено (halfbuilt.align_wood)" % (
            time.strftime("%d.%m %H:%M"), changed))
        _write(path, plan)
    return changed


def mark_gone(data, bot, name):
    p = state_path(data, bot)
    s = _read(p) or {}
    d = s.setdefault("decided", {}).setdefault(name, {})
    d["gone"] = round(time.time())
    _write(p, s)


# ---- the takedown, done by the body (routine.finish_huts) ----

def own_box(ctx, box):
    """A box of the resident's own village round the plan (the census's buildings.json), or None."""
    rows = (_read(os.path.join(ctx.data, "claudebots", "buildings.json")) or {}).get("boxes") or []
    vname = str(ctx.view.get("name") or "")
    for b in rows:
        bb = b.get("box") or []
        if len(bb) == 6 and str(b.get("village") or "") in (vname, str(ctx.vid)) and \
                bb[0] <= box[0] and bb[1] <= box[1] and bb[2] <= box[2] and bb[3] >= box[3] and bb[4] >= box[4] and bb[5] >= box[5]:
            return b
    return None


def ask_box(ctx, rec, name):
    """The village's box round the leftover (a manager order «box add»): the break guard lets a resident take down only its
    own village's building, and the census then says exactly what of it stands."""
    folder = os.path.join(ctx.data, "claudebots", "in")
    os.makedirs(folder, exist_ok=True)
    ms = int(time.time() * 1000)
    order = {"do": "box", "act": "add", "box": [int(v) for v in rec["box"]], "id": "h%d" % (ms % 100000000),
             "name": "Недострой (%s)" % ctx.name(ctx.id), "village": str(ctx.view.get("name") or ctx.vid),
             "owner": str(ctx.id), "plan": name, "kind": "halfbuilt", "note": "недострой: разобрать"}      # (no hut kind: mind.py reads those as homes)
    jsonio.write(os.path.join(folder, "%d-%s.json" % (ms, order["id"])), order)


def drop_box(ctx, name, owner=None):
    """The «Недострой» box taken away once it is down (a manager order «box remove»): no frame of a building that is
    not there any more. owner: also the box of that owner round this plan (a board project's, «p183»)."""
    rows = (_read(os.path.join(ctx.data, "claudebots", "buildings.json")) or {}).get("boxes") or []
    for b in rows:
        if b.get("plan") == name and b.get("id") is not None and (
                str(b.get("note") or "").startswith("недострой") or (owner is not None and b.get("owner") == owner)):
            remove_box(ctx.data, b["id"])


def remove_box(data, bid):
    """A manager order «box remove bid=N» (claudebots/in): the frame N dropped."""
    folder = os.path.join(data, "claudebots", "in")
    os.makedirs(folder, exist_ok=True)
    ms = int(time.time() * 1000)
    oid = "h%d%d" % (ms % 100000000, int(bid) % 10)
    jsonio.write(os.path.join(folder, "%d-%s.json" % (ms, oid)),
                 {"do": "box", "act": "remove", "bid": int(bid), "id": oid}, ensure_ascii=True)


def takedown_deed(ctx, rt, t, rec, Deed):
    """The deed taking a leftover down (its box first), or None while the box is awaited."""
    name = rec.get("plan") or t
    plan = _read(os.path.join(plans_folder(ctx.data, ctx.id), name + ".json")) or {}
    if not plan:
        def lost(c, t=t, job=rec.get("job")):
            (c.rt.st.get("huts") or {}).pop(t, None)
            if job:
                import takedown
                takedown.stuck(c, job, "чертежа %s нет" % name)
        return Deed("halfbuilt-lost-" + t, "недострой %s: чертежа нет — забыть" % name, fn=lost, night=True)
    box = rec.get("box") or [min(c[i] for c in plan["cells"]) for i in range(3)] + [max(c[i] for c in plan["cells"]) for i in range(3)]
    rec["box"] = box
    rows = (_read(os.path.join(ctx.data, "claudebots", "buildings.json")) or {}).get("boxes") or []
    job = rec.get("job")                        # (a whole building of the village taken down: takedown.py)
    near = [b for b in rows if len(b.get("box") or []) == 6 and not str(b.get("note") or "").startswith("недострой")
            and b.get("plan") != name           # (its own frame)
            and not (b["box"][3] < box[0] or box[3] < b["box"][0] or b["box"][4] < box[1] or box[4] < b["box"][1]
                     or b["box"][5] < box[2] or box[5] < b["box"][2])]
    if near:
        # Its place touches another building's box (a player's, a neighbour's, one that stands): our own village's box
        # round it would let the guard break that one's blocks too — never taken down, kept and said why.
        def kept(c, t=t, name=name, other=near[0].get("name") or near[0].get("plan") or "постройка"):
            (c.rt.st.get("huts") or {}).pop(t, None)
            say_word(c.data, c.id, name, "keep", "сам (вплотную к «%s» — не разбираю)" % other)
            if job:
                import takedown
                takedown.stuck(c, job, "вплотную к «%s»: рамка деревни задела бы её — не разбираю" % other)
        return Deed("halfbuilt-keep-" + t, "недострой %s вплотную к другой постройке — не разбирать" % name, fn=kept,
                    night=True)
    if own_box(ctx, box) is None:
        if time.time() - float(rec.get("boxAsked") or 0) < BOX_WAIT:
            return None
        if int(rec.get("boxAsks") or 0) >= BOX_ASKS:
            def no_box(c, t=t, name=name):
                (c.rt.st.get("huts") or {}).pop(t, None)
                say_word(c.data, c.id, name, "keep", "сам (рамку деревни вокруг не поставили — не разбираю)")
                if job:
                    import takedown
                    takedown.stuck(c, job, "рамку деревни вокруг не поставили")
            return Deed("halfbuilt-nobox-" + t, "недострой %s: рамки нет — не разбирать" % name, fn=no_box, night=True)

        def asked(c, t=t, rec=rec, name=name):
            ask_box(c, rec, name)
            rec["boxAsked"] = round(time.time())
            rec["boxAsks"] = int(rec.get("boxAsks") or 0) + 1
        return Deed("halfbuilt-box-" + t, "недострой «%s»: обвести его рамкой деревни, чтобы разобрать" % name, fn=asked,
                    night=True)
    piles = [p for p in rec.get("piles") or [] if isinstance(p, list) and len(p) >= 3]
    if piles:
        # Stock lying on its blocks (a pile of firewood on the base, 20.11 «Проба» t1): the mod digs nothing under a
        # holding pile — it is the village's stock, so it comes off into the bag first, then into the stores as usual.
        p = piles[0]

        def taken(r, c, msg, t=t, p=p):
            rec2 = (r.st.get("huts") or {}).get(t) or {}
            left = [q for q in rec2.get("piles") or [] if q != p]
            if re.search(r"\btook\b", msg or ""):
                left.append(p)                  # a pile is taken by stacks: looked at again until nothing is left
            rec2["piles"] = left

        def gone_(r, c, msg, t=t, p=p):
            rec2 = (r.st.get("huts") or {}).get(t) or {}
            rec2["piles"] = [q for q in rec2.get("piles") or [] if q != p]
        return Deed("halfbuilt-pile-" + t, "снять запас с разбираемой постройки у %d %d %d" % tuple(p[:3]),
                    ["take", "pos=%d,%d,%d" % tuple(p[:3])], done=taken, fail=gone_, night=True)
    cells = rec.get("cells")
    if not cells:
        # No census of it when decided: what of it stands now (the box's census, fresh after the box was set).
        seen, covered = census_look(plan_cells(plan), census(ctx.data), strict=True)
        if covered < len(plan_cells(plan)):
            return None                         # the census has not looked into the new box yet
        cells = [list(c) for c in seen]
        others = set()
        for o in _standing_cells(ctx, name):
            others |= o
        cells = [c for c in cells if tuple(c) not in others]
        rec["cells"] = cells
    if not cells:
        def nothing(c, t=t, name=name):
            drop_box(c, name)
            forget(c.rt, c, name)
            mark_gone(c.data, c.id, name)
            if job:
                import takedown
                takedown.finished(c, c.rt, job)
            import village
            village.diary_add(c.data, c.id, "недострой %s: своего в нём не осталось — чертёж забыт" % name)
        return Deed("halfbuilt-empty-" + t, "недострой %s: своего не стоит — забыть" % name, fn=nothing, night=True)
    out = name + "-dismantle"
    if job:
        import takedown
        takedown.touch(ctx.data, job)          # (worked on: not given to another — takedown.STALE)
    dig = sorted({tuple(c[:3]) for c in cells}, key=lambda c: (-c[1], c[0], c[2]))
    _write(os.path.join(plans_folder(ctx.data, ctx.id), out + ".json"),
           {"kind": "dismantle", "name": out, "of": name, "dig": [list(c) for c in dig]})

    def down(r, c, msg, t=t, name=name):
        import village
        # Whole: «dug N of N planned blocks» or nothing left to dig; a part dug (stopped, refused) is looked at anew.
        m = re.search(r"\bdug (\d+) of (\d+)", msg or "")
        # «dug 3 of 11» with no «not dug yet» is whole too: the other cells were air already (20.11 «Проба» t2: the last
        # three came down, the rest had gone before; read as a failure, looked at by the stale census, «dug 0 of 11»
        # twice more — the takedown stuck though nothing of it stood).
        whole = (m and (m.group(1) == m.group(2) or not re.search(r"not dug yet|out of reach", msg or ""))) or (
            not m and re.search(r"\bdug \d|nothing", msg or ""))
        if whole and not re.search(r"\brefused\b|\bstopped\b", msg or ""):
            drop_box(c, name)
            forget(r, c, name)
            mark_gone(c.data, c.id, name)
            if job:
                import takedown
                takedown.finished(c, r, job)
            village.diary_add(c.data, c.id, "%s %s разобран, его блоки — в сумке" % ("постройка" if job else "недострой", name))
            try:
                village.log_line(c.data, c.id, c.name(c.id), "недострой %s разобран" % name)
            except Exception:       # noqa: BLE001
                pass
            return
        failed(r, c, msg, t=t, name=name)

    def failed(r, c, msg, t=t, name=name):
        rec2 = (r.st.get("huts") or {}).get(t) or {}
        piles = [[int(v) for v in g] for g in re.findall(r"groundstorage at (-?\d+) (-?\d+) (-?\d+)", msg or "")]
        if piles:                               # stock on its blocks: taken off first (above), not a failure
            rec2["piles"] = [list(q) for q in {tuple(q) for q in piles}]
            rec2.pop("cells", None)
            return
        rec2["downFails"] = int(rec2.get("downFails") or 0) + 1
        rec2.pop("cells", None)                 # looked at anew next time (some came down)
        if rec2["downFails"] >= DOWN_TRIES:
            (r.st.get("huts") or {}).pop(t, None)
            import village
            village.diary_add(c.data, c.id, "недострой %s не разобрать: %s — оставил" % (name, (msg or "")[:160]))
            say_word(c.data, c.id, name, "keep", "сам (не разобрать: %s)" % (msg or "")[:60])
            if job:
                import takedown
                takedown.stuck(c, job, "не разобрать: %s" % (msg or "")[:200])
    return Deed("halfbuilt-down-" + t, "разобрать недострой: %s (%d блоков)" % (title(dict(
        kind=rec.get("kind") or "", at=box[:3], name=name)), len(dig)),
        # (a whole building: its empty stores come up too — store=true; the mod never breaks one holding things)
        ["dig", "plan=" + out, "takedown=true", "pickup=true", "only=" + (TAKE_ONLY + "|" + CONTAINERS if job else TAKE_ONLY)]
        + (["store=true"] if job else []), done=down, fail=failed)


def _standing_cells(ctx, but):
    """Cell sets of the village's other plans that stand by the census (never dug with a leftover)."""
    boxes = census(ctx.data)
    for b in ctx.residents():
        folder = plans_folder(ctx.data, b)
        try:
            names = [n[:-5] for n in os.listdir(folder) if n.endswith(".json")]
        except OSError:
            continue
        for n in names:
            if n == but:
                continue
            plan = _read(os.path.join(folder, n + ".json")) or {}
            if not isinstance(plan, dict) or not is_building(n, plan):
                continue
            cells = plan_cells(plan)
            seen, _ = census_look(cells, boxes)
            if cells and len(seen) >= STANDS_SHARE * len(cells):
                yield set(cells)


# ---- words: the resident's and the panel's ----

def say_word(data, bot, name, verdict, by):
    """`недострой достроить|разобрать|оставить <имя>`: written for the plan's owner, taken at its next look."""
    p = word_path(data, bot)
    w = _read(p) or {}
    w[name] = {"say": verdict, "by": by, "t": round(time.time())}
    _write(p, w)
    s = _read(state_path(data, bot)) or {}
    (s.get("decided") or {}).pop(name, None)        # decided anew at once by the word
    if s:
        _write(state_path(data, bot), s)


def village_items(data, bots, names=None):
    """The village's leftovers for the turn and the panel: [item with verdict, why, bot name]."""
    out = []
    for b in bots:
        s = _read(state_path(data, b)) or {}
        decided = s.get("decided") or {}
        for it in s.get("items") or []:
            d = decided.get(it["name"]) or {}
            if not (it.get("verdict") or d.get("verdict")):
                continue
            out.append(dict(it, verdict=it.get("verdict") or d.get("verdict"), why=it.get("why") or d.get("why"),
                            t=d.get("t"), who=(names or {}).get(b, str(b))))
        for name, d in decided.items():
            if d.get("gone") and not any(i["name"] == name for i in s.get("items") or []):
                out.append({"bot": b, "name": name, "verdict": d.get("verdict"), "why": d.get("why"), "t": d.get("t"),
                            "gone": d["gone"], "who": (names or {}).get(b, str(b)), "kind": "", "at": None})
    return out


def turn_line(data, bot):
    """The village's leftovers in a resident's turn, one line; "" with none."""
    try:
        import ctl
        import village
        b = village.load(data)
        vid = village.place_of(b, bot)
        if vid is None:
            return ""
        entries = {int(e["id"]): e for e in ctl.bots_list()}
        bots = [int(k) for k, m in (b.get("members") or {}).items() if m.get("village") == vid and str(k).isdigit()]
        names = {i: (entries.get(i) or {}).get("name") or str(i) for i in bots}
    except Exception:       # noqa: BLE001
        return ""
    items = [i for i in village_items(data, bots, names) if not i.get("gone") and i.get("verdict") != "forget"]
    gone = [i for i in village_items(data, bots, names) if i.get("gone")]
    if not items and not gone:
        return ""
    parts = []
    for i in items[:6]:
        parts.append("%s %s у %s,%s — %d из %d, %s: %s" % (
            KIND_RU.get(i["kind"], i["kind"]), i["who"], i["at"][0], i["at"][2], i.get("laid") or 0, i.get("cells") or 0,
            VERDICT_RU.get(i["verdict"], i["verdict"]), i.get("why") or ""))
    line = ("Недострои деревни: " + "; ".join(parts) + "." if parts else "")
    if gone:
        line += " Забыто/разобрано за сутки: %d (%s)." % (len(gone), ", ".join(i["name"] for i in gone[:4]))
    return (line + " Решить иначе — `недострой достроить|разобрать|оставить <имя>` (хозяин чертежа решает у себя).").strip()
