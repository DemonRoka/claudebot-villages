"""What a resident knows of the stores — the words' side of the census (22.11, docs/witnesses.md «Что житель знает о складах»).

The line between two things:
  - what the body USES (the routine, restock, storeall, getfood, the planners, the service, the panel, the overseer, the
    architect) is the whole census, claudebots/stores.json, as ever: stocks' functions give it by default;
  - what a resident KNOWS — everything that reaches its agent as words — is this view: view(data, bot), the census in its
    own shape with only this resident's knowledge in it. Whoever makes words for an agent passes it
    (stocks.brief(…, view=v), stocks.area(…, view=v), stocks.where(…, view=v)) and filters nothing of its own.

In the view:
  - a closed store (chest, crate, vessel, basket, trunk, barrel, crock) stands where it stands; its contents and free
    places are the resident's own last look into it (StoreLooks.cs: store-looks.json), `seen` that look's time; one it
    never looked into has known False, no items, no free places, no slots;
  - what stands open to the eye (piles, racks, what leans at a wall, mold racks, shelves) is as the census has it;
  - a player is a name and a place: nobody's pockets are seen;
  - the journal's «recent» is not in it.
Words built by helpers deep in other modules (the turn's prompt, a hunger line, a thread's finding) are made inside
`with storeknow.words(data, bot):` — there stocks' census is this view, and note() says how much is not known.
A thing not in the view is not «нет»: absent() words it («в тех, что видел(а), нет; N не смотрел(а)»).
Nor is it «мест нет»: with a store never looked into the free places are unknown (occupation._room_unknown).
"""
import contextlib
import os
import re
import time

import geom
import stocks

OPEN = stocks.NOT_STORES + ("shelf", "display", "displaycase")
# The census's installed objects (facilities.py) that are shut: the stores above, a barrel, a crock standing by itself.
SHUT_BLOCK = re.compile(r"^(?:game:)?(?:barrel(?:-|$)|crock(?:-|$))")
SECRET = ("contents", "liquid", "litres", "free", "food")
LOOK_IN = 12                # stores one «склады осмотреть» looks into (StoreLooks.cs LookInMax)
NEAR = 12                   # «рядом»


def closed(row):
    """A store's row of the census: are its things out of sight?"""
    return row.get("kind") not in OPEN


def closed_object(obj):
    if obj.get("storageKind"):
        return obj["storageKind"] not in OPEN
    return obj.get("kind") == "storage" or bool(SHUT_BLOCK.match(str(obj.get("block") or "")))


def _key(pos):
    return ",".join(str(int(v)) for v in pos[:3])


def _same_kind(look, row):
    """The look is of the store standing there now (not of a chest since replaced by a basket)."""
    a, b = str(look.get("block") or "").split(":")[-1], str(row.get("block") or "").split(":")[-1]
    return not a or not b or a.split("-")[0] == b.split("-")[0]


def _look_of(looks, row):
    pos = row.get("pos") or []
    if len(pos) < 3:
        return None
    look = looks.get(_key(pos))
    return look if isinstance(look, dict) and _same_kind(look, row) else None


def _store(row, looks):
    if not closed(row):
        return row
    out = {k: row[k] for k in ("pos", "kind", "block", "claim", "pit") if k in row}
    look = _look_of(looks, row)
    if look is None:
        out.update(known=False, items={}, free=None, slots=0)
        return out
    out.update(known=True, items=dict(look.get("items") or {}), seen=look.get("t"), free=look.get("free"),
               slots=look.get("slots") if look.get("slots") is not None else 0)
    if look.get("lived"):
        out["lived"] = True
    if look.get("food"):
        out["food"] = look["food"]
    return out


def _object(obj, looks):
    if not closed_object(obj):
        return obj
    out = {k: v for k, v in obj.items() if k not in SECRET}
    look = _look_of(looks, obj)
    if look is None:
        out.update(known=False, contents=[])
        out.pop("seen", None)
        out.pop("slots", None)
        return out
    out.update(known=True, seen=look.get("t"),
               contents=[{"code": c, "n": n} for c, n in (look.get("items") or {}).items()])
    if look.get("free") is not None:
        out["free"] = look["free"]
    return out


def build(census, looks, bot=None):
    """The census as one resident knows it (pure: tests give it both)."""
    out = {k: census[k] for k in ("ts", "every", "claims", "household") if k in census}
    out["viewer"] = bot
    out["players"] = [{k: p[k] for k in ("name", "pos", "t") if k in p} for p in census.get("players") or []]
    out["recent"] = []
    areas = []
    for a in census.get("areas") or []:
        b = dict(a, seenBy=bot if bot is not None else 0)
        b["stores"] = [_store(s, looks) for s in a.get("stores") or []]
        for k in ("claimed",):
            if k in a:
                b[k] = [_store(s, looks) for s in a[k] or []]
        for k in ("objects", "claimedObjects"):
            if k in a:
                b[k] = [_object(o, looks) for o in a[k] or []]
        areas.append(b)
    out["areas"] = areas
    return out


def view(data, bot):
    """What resident `bot` knows, census-shaped. A bot that cannot be told (None) knows no closed store."""
    data = data or stocks.ctl.data_path()
    inside = stocks.knower(data)
    if inside and inside[1] == str(bot):
        return inside[2]

    def make():
        looks = {}
        if bot is not None:
            import storelook
            looks = storelook.looks(data, bot)
        return build(stocks.census_full(data) if inside else stocks.census(data), looks, bot)
    return stocks.pass_memo(("seen", data, str(bot)), make)


@contextlib.contextmanager
def words(data, bot):
    """`with storeknow.words(data, bot):` — everything counted inside is for that resident's ears: stocks' census is
    its view. Only words: nothing inside gives the body an order chosen by it."""
    data = data or stocks.ctl.data_path()
    with stocks.knowing(data, bot, view(data, bot)) as v:
        yield v


def speaking(data=None):
    """The resident words are being made for (words()), or None."""
    seen = stocks.knower(data)
    return seen[1] if seen else None


# ---- the agent's questions (ctlcmd.main asks storeask.answering()): which of its commands are words ----

# Answered in words, however they are put: made inside words(). A command that begins the body's work or writes a plan
# the body will follow is not here — it counts by the whole census and is worded by itself.
ASKS = frozenset((
    "склады", "запасы", "обстановка", "погреб", "стиль", "coalpit", "resin", "timber", "supper", "рецепт", "проверь",
    "gear", "cropplan", "hayplan", "farmyard", "feedplan", "milkplan", "garden", "процессы", "впрок", "люди", "заявки",
    "деревня", "кто", "кусты", "courier", "market",
    "whereis", "где", "board", "supplies", "status", "bag", "people", "places", "plan", "план", "building", "around",
    "nearest", "todo", "tree", "дела", "village", "routine", "inspect", "ниточки", "threads", "handles", "help"))
# Words only when asked bare (with words they begin or change something).
ASKS_BARE = frozenset(("занятие", "цель", "печи", "шахтёр", "жила", "forge", "pottery", "flowerpot", "недострой",
                       "выровнять", "дорога", "vessels", "paths", "workplan", "сход", "архитектор", "сад", "ягоды"))
# Those of them that tell amounts or absences out of the stores: their answer ends with how much is not known.
COUNTS = frozenset(("стиль", "coalpit", "resin", "timber", "supper", "рецепт", "проверь", "gear", "cropplan", "hayplan",
                    "farmyard", "garden", "впрок", "дело", "хочу", "supplies", "board", "занятие"))
YES = ("да", "go", "начать", "yes")


def note(data=None):
    """Inside words(): « (по тому, что видел(а); N хранилищ не смотрел(а))» for a total or an absence; outside — ""."""
    seen = stocks.knower(data)
    if not seen:
        return ""
    n, unseen, _oldest = counts(own_area(seen[0], seen[1], seen[2]))
    if not n:
        return ""
    return " (по тому, что видел(а)%s)" % ("; %d хранилищ не смотрел(а)" % unseen if unseen else "")


def own_area(data, bot, v=None):
    """The resident's own place as it knows it ({} when the census has none)."""
    try:
        key = stocks.area_key(data, bot)
    except (TypeError, ValueError):
        return {}
    return stocks.area(data, key, view=v if v is not None else view(data, bot)) or {}


# ---- words ----

def counts(a):
    """(closed stores, of them never looked into, the time of the oldest look or None) of an area of a view."""
    n = unseen = 0
    oldest = None
    for s in (a or {}).get("stores") or []:
        if not closed(s):
            continue
        n += 1
        if not s.get("known"):
            unseen += 1
        elif s.get("seen") and (oldest is None or s["seen"] < oldest):
            oldest = s["seen"]
    return n, unseen, oldest


def ago(t, now=None):
    """An age in steps of hours and days: a line of the turn that must not change every minute."""
    if not t:
        return "давно"
    s = (now or time.time()) - float(t)
    if s < 3600:
        return "меньше часа назад"
    return "%d ч назад" % (s // 3600) if s < 48 * 3600 else "%d дн. назад" % (s // 86400)


def absent(a):
    """Instead of «нет на складах»: none in what it knows, and how much it does not know."""
    n, unseen, oldest = counts(a)
    if not n:
        return "на виду нет"
    if unseen == n:
        return "на виду нет; внутрь хранилищ не заглядывал(а) (%d не смотрел(а))" % n
    said = "в тех, что видел(а), нет"
    if unseen:
        return said + "; %d не смотрел(а)" % unseen
    return said + " (видел(а) %s — с тех пор могло появиться)" % ago(oldest)


def absent_for(data, bot):
    try:
        return absent(own_area(data, bot))
    except Exception:      # noqa: BLE001 — words only: the honest least
        return "не видел(а)"


def seen_words(s):
    """A closed store's age for a list: «видел(а) 2 ч назад»."""
    if not closed(s):
        return ""
    if not s.get("known"):
        return "не заглядывал(а)"
    return ("помнишь с прежней жизни здесь, %s" if s.get("lived") else "видел(а) %s") % ago(s.get("seen"))


# ---- «склады осмотреть»: which stores to walk to ----

KIND_WORDS = (("сундук", ("chest", "labeledchest", "trunk")), ("ящик", ("crate",)), ("кувшин", ("storagevessel",)),
              ("сосуд", ("storagevessel",)), ("корзин", ("stationarybasket",)), ("бочк", ("barrel",)), ("бочек", ("barrel",)))


def to_look(data, bot, pos=None, arg=None, skip=()):
    """([pos] to look into, the thing looked for or None). The choice is by what it knows only: never looked first, the
    nearest of them, then the oldest looks. arg: «рядом», a kind of store, or a thing — then it goes store by store
    until it finds it."""
    a = own_area(data, bot)
    rows = [s for s in a.get("stores") or [] if closed(s)]
    rows += [dict(o, kind=str(o.get("block") or "").split(":")[-1].split("-")[0])
             for o in a.get("objects") or [] if closed_object(o) and not o.get("storageKind")]
    skip = {tuple(int(v) for v in p[:3]) for p in skip}
    rows = [s for s in rows if len(s.get("pos") or []) >= 3 and tuple(int(v) for v in s["pos"][:3]) not in skip]
    word, what = str(arg or "").strip().lower(), None

    def dist(s):
        return geom.flat(pos, s["pos"]) if pos else 0
    if word in ("рядом", "near"):
        rows = [s for s in rows if pos and dist(s) <= NEAR and abs(s["pos"][1] - pos[1]) <= 4]
    elif word and word not in ("все", "всё", "all"):
        kinds = next((k for w, k in KIND_WORDS if word.startswith(w)), None)
        if kinds:
            rows = [s for s in rows if s.get("kind") in kinds]
        else:
            what = stocks.normalize(word)
    rows.sort(key=lambda s: (1, float(s.get("seen") or 0), dist(s)) if s.get("known") else (0, 0.0, dist(s)))
    out, seen = [], set()
    for s in rows:
        k = _key(s["pos"])
        if k not in seen:
            seen.add(k)
            out.append([int(v) for v in s["pos"][:3]])
    return out[:LOOK_IN], what
