"""Склонности жителя — что он любит и умеет делать (docs/work-layer.md §4; решение от 03.11 «ремесло проявится из
привычек» и 17.11 №10 «ролей нет; ремесло — из склонностей»).

A weight 0.5–2.0 for each craft group (the aptitudes of traits.json). The work giver (worklayer.py) multiplies a
deed's score by its group's weight. Initial weights from the resident's character (traits.json: its good and bad
aptitudes, a few traits); they grow with each deed of the group done; its soul changes them in words (stage 2).

claudebots/N/brain/inclines.json  {"w": {group: weight}, "seed": {group: weight}, "done": {group: n}, "t": ts}

    GROUP_OF[occupation key] -> group          group_of(key, arg="") -> group | None
    load(data, bot) -> record (seeded at first)    weight(data, bot, group) -> float
    grew(data, bot, key, arg="") -> new weight | None (a deed of the group done)
    set_weight(data, bot, group, value | "больше" | "меньше") -> words
    words(data, bot, n=3) -> «склонности: гончарное дело 1.6, лес 1.3, …»
"""
import os
import re
import time

import jsonio

FILE = "inclines.json"
LOW, HIGH = 0.5, 2.0
GOOD, BAD, PLAIN = 1.5, 0.6, 1.0
GROW = 0.03                 # a deed of the group done
STEP = 0.25                 # «больше» / «меньше» of the soul

# The occupations of each group (occupation.CATALOG keys); a goal («цель …») by the words of its tree (GOAL_RX).
GROUPS = {
    "охота": ("охота", "скот"),
    "рыбалка": ("рыбалка",),
    "собирательство": ("ягоды", "грибы", "корни", "собирательство", "мёд", "семена"),
    "земледелие": ("огород", "сад"),
    "скотина": ("скот", "пасека"),
    "лес": ("рубка", "дрова", "хворост", "торф"),
    "стройка": ("стройка", "дом", "короб"),
    "камень": (),
    "горное дело": ("руда", "разведка руды"),
    "кузнечное дело": (),
    "гончарное дело": ("глина", "погреб"),
    "готовка": ("готовка", "ужин", "поделиться"),
    "разведка": ("разведка", "поход"),
    "ремесло": ("склад",),
}
GROUP_OF = {}
for _g, _keys in GROUPS.items():
    for _k in _keys:
        GROUP_OF.setdefault(_k, _g)
GOAL_RX = (("гончарное дело", r"миск|котел|горш|сосуд|кувшин|крынк|форм|глин|кирпич|обжиг|bowl|pot|vessel|crock|mould|clay"),
           ("кузнечное дело", r"медн|бронз|желез|кирк|топор|лопат|мотыг|молот|нож|клещ|слит|наковал|copper|bronze|iron|ingot"),
           ("камень", r"кремн|камен|flint|stone|knap"),
           ("стройка", r"навес|дом|стен|крыш|сундук|ящик|доск|plank|chest|crate"),
           ("готовка", r"хлеб|каша|блюд|жарен|мук|bread|meal|stew"),
           ("лес", r"дров|бревн|брёвн|уголь|firewood|log|charcoal"),
           ("охота", r"копь|лук|стрел|spear|bow"))
# Traits that lean a group (a light hand only: the soul is the character, the weights a habit)
TRAIT_LEAN = {"домосед": {"разведка": 0.7}, "бродяга": {"разведка": 1.3}, "любопытный": {"разведка": 1.2},
              "мечтатель": {"разведка": 1.1}, "гордый мастер": {"кузнечное дело": 1.2, "гончарное дело": 1.1},
              "заботливый": {"готовка": 1.2}, "обжора": {"готовка": 1.2}, "нелюдим": {"разведка": 1.1},
              "любит уют": {"стройка": 1.2}, "чистюля": {"ремесло": 1.2}, "неряха": {"ремесло": 0.8},
              "кровожадный": {"охота": 1.3}, "мягкосердечный": {"охота": 0.8}}


def group_of(key, arg=""):
    if key == "цель":
        low = str(arg or "").lower()
        for g, rx in GOAL_RX:
            if re.search(rx, low):
                return g
        return "ремесло"
    return GROUP_OF.get(key)


def path(data, bot):
    return os.path.join(data, "claudebots", str(int(bot)), "brain", FILE)


def _write(data, bot, rec):
    jsonio.write(path(data, bot), rec, indent=1)


def seed(data, bot):
    """The initial weights from the character (traits.json of the resident)."""
    w = {g: PLAIN for g in GROUPS}
    try:
        import traits
        rec = traits.load(data, bot) or {}
    except Exception:      # noqa: BLE001 — no character: all plain
        rec = {}
    apt = rec.get("aptitudes") or {}
    for g in apt.get("good") or []:
        if g in w:
            w[g] = GOOD
    for g in apt.get("bad") or []:
        if g in w:
            w[g] = BAD
    for t in rec.get("traits") or []:
        for g, f in (TRAIT_LEAN.get(t) or {}).items():
            if g in w:
                w[g] = round(max(LOW, min(HIGH, w[g] * f)), 2)
    return w


def load(data, bot):
    rec = jsonio.read(path(data, bot), kind=dict)
    if rec is not None and isinstance(rec.get("w"), dict):
        for g in GROUPS:
            rec["w"].setdefault(g, PLAIN)
        return rec
    w = seed(data, bot)
    rec = {"w": w, "seed": dict(w), "done": {}, "t": round(time.time())}
    try:
        _write(data, bot, rec)
    except OSError:
        pass
    return rec


def weight(data, bot, group):
    if not group:
        return PLAIN
    return float((load(data, bot).get("w") or {}).get(group, PLAIN))


def grew(data, bot, key, arg=""):
    """A deed of the group done: the habit grows a little."""
    g = group_of(key, arg)
    if not g:
        return None
    rec = load(data, bot)
    rec["w"][g] = round(min(HIGH, float(rec["w"].get(g, PLAIN)) + GROW), 3)
    rec.setdefault("done", {})[g] = int(rec["done"].get(g, 0)) + 1
    rec["t"] = round(time.time())
    try:
        _write(data, bot, rec)
    except OSError:
        return None
    return rec["w"][g]


def find_group(words):
    low = str(words or "").lower().strip()
    for g in GROUPS:
        if low.startswith(g) or g.startswith(low) and len(low) >= 3:
            return g
    for g, keys in GROUPS.items():
        if any(low.startswith(k) for k in keys):
            return g
    for g, rx in GOAL_RX:
        if re.search(rx, low):
            return g
    return None


def set_weight(data, bot, group, value):
    g = find_group(group)
    if g is None:
        return "нет такого ремесла («%s»); есть: %s" % (group, ", ".join(GROUPS))
    rec = load(data, bot)
    cur = float(rec["w"].get(g, PLAIN))
    v = str(value).strip().lower()
    if v in ("больше", "+", "more"):
        new = cur + STEP
    elif v in ("меньше", "-", "less"):
        new = cur - STEP
    else:
        try:
            new = float(v.replace(",", "."))
        except ValueError:
            return "склонность: «больше», «меньше» или число от %.1f до %.1f" % (LOW, HIGH)
    rec["w"][g] = round(max(LOW, min(HIGH, new)), 2)
    rec["t"] = round(time.time())
    _write(data, bot, rec)
    return "склонность «%s»: %.2f → %.2f" % (g, cur, rec["w"][g])


def words(data, bot, n=3):
    w = load(data, bot).get("w") or {}
    top = sorted(((v, g) for g, v in w.items() if v > PLAIN), reverse=True)[:n]
    low = sorted((v, g) for g, v in w.items() if v < PLAIN)[:2]
    out = "склонности: " + (", ".join("%s %.1f" % (g, v) for v, g in top) or "ровные")
    if low:
        out += "; не любишь: " + ", ".join(g for v, g in low)
    return out
