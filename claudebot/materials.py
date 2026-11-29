"""Which material of a family a thing is made of — the order of preference and what a rare kind is kept for.

15.11: the residents formed bowls, pots, molds and crucibles of FIRE clay (clay-fire) while red and blue clay lay
in the stores and on the land. Fire clay is rare (dug in a few places, or 8 of it made of 8 red/blue clay and a powdered
calcined flint); the game takes it alone for refractory bricks, fire bricks and the clay oven. His rule: red or blue clay
for everything they can make; fire clay only for the fire bricks and the bread/pie oven — and for an ordinary thing only as
a last resort (none of red or blue had, in the stores or known on the land, and the thing wanted now), said or noted.

One table for every choice of a kind (the bag's clay for a form, the stores' take, the dig, the goal chains, the planner);
other families (good wood before rotten, flint before stone…) go in as rows of FAMILIES. The mod's mirror is
claudebot/src/Materials.cs (the same lists, no Regex; operations/material-priority/test_material_priority.py keeps the two
alike).

The game's recipes (assets/survival/recipes, 1.21; docs/game-facts.md «Глина: какая на что»):
  clayforming — every form takes clay-blue | clay-fire | clay-red, except clayoven.json: clay-fire only;
  grid — rawrefractorybrick.json: clay-fire ×2 + crushed quartz + bauxite (+ olivine, ilmenite) → refractorybrick-raw-tierN;
         rawbrick.json: 4 clay of one kind → rawbrick-{kind}; the fire one (burnedbrick-fire) builds the bloomery
         (bloomerybase/-chimney), the kiln door, claybricks-good-fire;
         claycovering.json: an iron/steel tool head + clay-fire → the head clay-covered for quenching (clay-fire only);
         mudbricks, roofing, daub, cobblestone: clay-* of any kind.
"""
import math
import re


class Family:
    """A family of interchangeable materials: codes in order of preference (tiers: equal ones together), the kinds kept
    for certain uses (code → the uses' regex over the made thing's code or a form's what=, and the words said of it), the
    world block each is dug from, and the regex of the kind's part in the code of a thing made of it."""

    def __init__(self, name, ru, tiers, kept, raw=None, part=None, things=None):
        self.name, self.ru = name, ru
        self.tiers = [tuple(t) for t in tiers]
        self.codes = [c for t in self.tiers for c in t]
        self.kept = {c: (re.compile(rx), words) for c, (rx, words) in kept.items()}
        self.raw = dict(raw or {})
        self.part = re.compile(part) if part else None
        self.things = re.compile(things) if things else None   # codes of things made of it (bowl-red-raw…)

    def rank(self, code):
        """The tier of a code (0 best), or None for a code not of this family."""
        for i, t in enumerate(self.tiers):
            if code in t:
                return i
        return None


# Things of clay (their codes carry the clay's kind: bowl-red-raw, toolmold-fire-raw-axe, crucible-blue-fired, rawbrick-red).
CLAY_THINGS = r"^(bowl|claypot|crucible|crock|flowerpot|clayplanter|jug|wateringcan|storagevessel|toolmold|ingotmold|shingle|" \
              r"claytile|oillamp|bullets|rawbrick|burnedbrick|brick|clayshingle)-"

# What fire clay is kept for: the oven (the game takes fire clay alone), refractory bricks (alone), the fire bricks of the
# bloomery and the kiln door (rawbrick-fire, burnedbrick-fire), a tool head's clay covering for quenching (alone).
FIRE_CLAY_FOR = r"^(clayoven|oven|refractorybrick|rawbrick-fire|burnedbrick-fire|claybricks-good-fire|claycovering)"
FIRE_CLAY_WORDS = "огнеупорную глину берегу: она на огнеупорные кирпичи, кирпичи для печи-крицы и глиняную печь для хлеба"

FAMILIES = {
    "clay": Family(
        "clay", "глина",
        tiers=[("clay-red", "clay-blue"), ("clay-fire",)],
        kept={"clay-fire": (FIRE_CLAY_FOR, FIRE_CLAY_WORDS)},
        raw={"clay-red": "rawclay-red", "clay-blue": "rawclay-blue", "clay-fire": "rawclay-fire"},
        part=r"(?<=-)(red|blue|fire)(?=-|$)",
        things=CLAY_THINGS),
}

KEPT = {c for f in FAMILIES.values() for c in f.kept}      # every kept code (clay-fire)

# Things the game makes of ONE kind only: a form or craft of these takes that kind, whatever else is carried.
ONLY = ((re.compile(r"^(clayoven|oven|refractorybrick|claycovering)"), "clay-fire"),)

RU = {"clay-red": "красная", "clay-blue": "синяя", "clay-fire": "огнеупорная"}
RU_ACC = {"clay-red": "красную глину", "clay-blue": "синюю глину", "clay-fire": "огнеупорную глину"}
RU_GEN = {"clay-red": "красной", "clay-blue": "синей", "clay-fire": "огнеупорной"}


def family(name_or_code):
    """The family by its name (clay) or of a code in it (clay-fire, rawclay-red), or None."""
    if name_or_code in FAMILIES:
        return FAMILIES[name_or_code]
    c = str(name_or_code or "").split(":")[-1]
    for f in FAMILIES.values():
        if c in f.codes or c in f.raw.values():
            return f
    return None


def thing_of(thing):
    """The made thing's code or word as the table reads it (lower case, no «game:», no «=»)."""
    return str(thing or "").split(":")[-1].lstrip("=").strip().lower()


def only_code(thing, fam="clay"):
    """The one code of the family the game makes this thing of (clayoven: clay-fire), or None."""
    t = thing_of(thing)
    f = family(fam)
    for rx, code in ONLY:
        if rx.match(t) and f and code in f.codes:
            return code
    return None


def kept_for(code):
    """(uses regex, words) when the code is kept for certain uses, else None."""
    f = family(code)
    return f.kept.get(code) if f else None


def is_use(code, thing):
    """The thing is one of what the kept code is kept for (fire clay → the clay oven, refractory and fire bricks)."""
    k = kept_for(code)
    return bool(k) and bool(thing_of(thing)) and bool(k[0].match(thing_of(thing)))


def allowed(code, thing=None):
    """May this code go into the thing without a last resort: not a kept kind, or the thing is its use; for a thing the
    game makes of one kind only, that kind alone."""
    one = only_code(thing, getattr(family(code), "name", "clay")) if thing else None
    if one:
        return code == one
    return not kept_for(code) or is_use(code, thing)


def usable(fam, thing=None):
    """The family's codes a thing takes without a last resort, best first."""
    f = family(fam)
    if f is None:
        return []
    return [c for c in f.codes if allowed(c, thing)]


def rx(fam, thing=None):
    """A regex of the usable codes (^(clay-red|clay-blue)$ for a bowl, ^(clay-fire)$ for the oven)."""
    codes = usable(fam, thing)
    return r"^(%s)$" % "|".join(re.escape(c) for c in codes) if codes else r"^$"


def all_rx(fam):
    f = family(fam)
    return r"^(%s)$" % "|".join(re.escape(c) for c in f.codes)


def _counts(items):
    out = {}
    for c, n in (items.items() if isinstance(items, dict) else items or []):
        c = str(c or "").split(":")[-1]
        out[c] = out.get(c, 0) + int(n or 0)
    return out


def count(items, fam, thing=None):
    """How much of the usable kinds the items ([(code, n)] or {code: n}) hold."""
    have = _counts(items)
    return sum(have.get(c, 0) for c in usable(fam, thing))


def pick(items, fam, thing=None, need=1):
    """(code, n): the kind to use from the items for the thing — the best tier first, and in a tier the kind that holds
    `need` (most of it), else the most. (None, 0) when none of a usable kind is held (a kept one is not offered here: the
    last resort is the caller's, last_resort)."""
    f = family(fam)
    have = _counts(items)
    if f is None:
        return None, 0
    ok = set(usable(f.name, thing))
    for tier in f.tiers:
        rows = [(c, have.get(c, 0)) for c in tier if c in ok and have.get(c, 0) > 0]
        if not rows:
            continue
        full = [r for r in rows if r[1] >= need]
        return max(full or rows, key=lambda r: (r[1], -f.codes.index(r[0])))
    return None, 0


def colour(code):
    """clay-red → red (the form's clay=)."""
    return str(code or "").split(":")[-1].split("-", 1)[-1]


def kind_in(code, fam="clay"):
    """The family's kind a made thing's code carries (bowl-fire-raw → clay-fire, toolmold-red-raw-axe → clay-red), or None."""
    f = family(fam)
    c = thing_of(code)
    if f is None or not f.part or not (f.things and f.things.match(c)):
        return None
    m = f.part.search(c)
    return "%s-%s" % (f.name, m.group(1)) if m else None


def recolour(code, kind):
    """A made thing's code with another kind of the family (bowl-fire-raw, clay-red → bowl-red-raw)."""
    f = family(kind)
    if f is None or not f.part:
        return code
    return f.part.sub(colour(kind), str(code), count=1)


# ---- the last resort: a kept kind for an ordinary thing ----

KNOWN_FAR = 360         # a dig spot of a usable kind this far from the resident is «known nearby» (routine.CLAY_FAR)


def known_spots(data, fam, near, far=KNOWN_FAR):
    """[[x, y, z]] of the usable kinds' world blocks the residents saw or dug (poimemory) within `far` of near, nearest
    first; [] when none (or nothing read)."""
    f = family(fam)
    if f is None or not near:
        return []
    raws = {f.raw[c] for c in usable(f.name) if c in f.raw}
    try:
        import poimemory
        rows = poimemory.load(data)
    except Exception:      # noqa: BLE001
        return []
    def of_raw(code):           # rawclay-red-none, rawclay-blue-verysparse (the grass on it)
        code = code.split(":")[-1]
        return any(code == w or code.startswith(w + "-") for w in raws)
    pts = [r["pos"] for r in rows if of_raw(str(r.get("code") or ""))]
    pts = [p for p in pts if math.dist([p[0], p[2]], [near[0], near[-1]]) <= far]
    return sorted(pts, key=lambda p: math.dist([p[0], p[2]], [near[0], near[-1]]))


def stored(data, fam, near=None, area=None):
    """How much of the usable kinds the census finds in the stores of the area (None: the census does not know)."""
    try:
        import stocks
        rows = stocks.stores_for("|".join("=" + c for c in usable(fam)), 1, near=near, data=data, area=area)
    except Exception:      # noqa: BLE001
        return None
    if rows is None:
        return None
    return sum(int(n or 0) for _, n in rows)


def last_resort(items, fam, thing=None, data=None, near=None, area=None):
    """The kept kind an ordinary thing may be made of now, or None: no usable kind in the bag, none in the stores, none
    known on the land near — and a kept one in the bag. (15.11: «если есть хоть какой-то способ получить красную
    или синюю глину… лучше использовать её».)"""
    f = family(fam)
    if f is None or count(items, fam, thing):
        return None
    have = _counts(items)
    kept = [c for c in f.codes if not allowed(c, thing) and have.get(c, 0) > 0]
    if not kept:
        return None
    if data is not None:
        if stored(data, fam, near, area):
            return None
        if known_spots(data, fam, near):
            return None
    return kept[0]


def why_kept(code, thing=None):
    """Words for the resident: why the kept kind is not used for this thing."""
    k = kept_for(code)
    return (k[1] if k else "") or "%s — для особых вещей" % code


class Kept(ValueError):
    """An order that would spend a kept kind on an ordinary thing, with the words why not and what to do instead."""


def form_order(order, items, data=None, near=None, area=None):
    """A `form` order as it goes to the mod (every form passes here: ctl.py, the routine's deeds and the agent's alike):
    the clay= chosen by the table. Returns the note to say/log (a swap, a last resort) or None; raises Kept for fire clay
    asked for an ordinary thing while red or blue can be had.
    - no clay= : the bag's best usable kind (red/blue; for the oven fire); none in the bag — the mod looks for red/blue
      within 16 m itself; only fire clay in the bag and no red/blue anywhere known — fire, as the last resort, noted;
    - clay=fire for an ordinary thing: red/blue in the bag — that instead; none, but in the stores or on the land — refused
      (go and get it); none known — the last resort, noted;
    - what= an exact code of a kept kind's ordinary thing (bowl-fire-raw) follows the clay chosen (bowl-red-raw)."""
    what = thing_of(order.get("what"))
    if not what:
        return None
    asked = order.get("clay")
    asked = ("clay-" + str(asked).lower()) if asked and str(asked).lower() in ("red", "blue", "fire") else None
    if not asked:
        asked = kind_in(what)           # an exact code names its clay: bowl-fire-raw is fire clay asked
    one = only_code(what)
    if one:
        order["clay"] = colour(one)
        return None
    note = None
    if asked and allowed(asked, what):
        return None
    code, _ = pick(items, "clay", what)
    if code:
        if asked:
            note = "%s на %s не трачу: леплю из %s (%s)" % (RU_ACC.get(asked, asked), what, RU_GEN.get(code, code),
                                                             why_kept(asked))
        order["clay"] = colour(code)
    else:
        last = last_resort(items, "clay", what, data=data, near=near, area=area)
        if last:
            order["clay"] = colour(last)
            note = ("в крайнем случае леплю %s из огнеупорной глины: красной и синей нет ни в сумке, ни на складах, ни на "
                    "примете" % what)
            code = last
        elif asked:
            where = []
            st = stored(data, "clay", near, area) if data is not None else None
            if st:
                where.append("на складах (restock clay)")
            spots = known_spots(data, "clay", near) if data is not None else []
            if spots:
                where.append("на земле у %d %d (digclay)" % (spots[0][0], spots[0][2]))
            raise Kept("%s; обычная глина есть: %s — возьми её. На обычную вещь огнеупорная идёт только в крайнем "
                       "случае: красной и синей нет ни в сумке, ни на складах, ни на примете" % (why_kept(asked), "; ".join(where) or
                       "красную или синюю ищи (`где глина`) и копай (digclay)"))
        else:
            order.pop("clay", None)     # the mod looks for red or blue within 16 m (Materials.cs); never fire by itself
            return None
    if code and kind_in(what) and kind_in(what) != code:
        order["what"] = recolour(what, code)
    return note


def note_last_resort(data, bot, text):
    """A swap or a last resort written down (claudebots/materials.jsonl), as the owner asked: said or logged."""
    if not data:
        return
    try:
        import json
        import os
        import time
        with open(os.path.join(data, "claudebots", "materials.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps({"t": round(time.time()), "bot": bot, "text": text}, ensure_ascii=False) + "\n")
    except OSError:
        pass


# ---- the chain planner (workgraph.Planner): no kept kind spent on an ordinary thing ----

def recipe_for_planner(recipe):
    """The recipe as the planner may use it, or None to leave it out:
    - a clay form of an ordinary thing in a kept kind (bowl-fire-raw of clay-fire) — left out: the bowl is made red or blue;
    - a need with a kept kind among others for a thing that is not its use (mudbricks: clay-blue|clay-fire|clay-red) —
      the kept kind taken off the options;
    - a need of the kept kind alone (refractory bricks, the oven, a clay covering, rawbrick-fire) — as the game asks."""
    if not any(c in KEPT for q in recipe.get("needs") or [] for c in q.get("options") or ()):
        return recipe           # (most recipes: nothing kept among their needs — the planner builds of 8000 of them)
    out = thing_of(recipe.get("output"))
    needs, changed = [], False
    for q in recipe.get("needs") or []:
        opts = list(q.get("options") or [])
        keep = [c for c in opts if not kept_for(c) or is_use(c, out)]
        if keep and len(keep) < len(opts):
            q = dict(q, options=keep)
            changed = True
        elif not keep and opts and (recipe.get("kind") == "clayform") and not any(is_use(c, out) for c in opts):
            return None
        needs.append(q)
    return dict(recipe, needs=needs) if changed else recipe
