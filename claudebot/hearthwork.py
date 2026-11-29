"""Дежурный по очагу деревни (Пакет Б2 древа мыслей, docs/vs-thinktree-plan.md §6; 23.10 лаборатория «к железу»,
the player: «разжигают костёр и не могут зажарить» — жители по очереди шли жарить к потухшему кострищу).

Очаг деревни — villages[i].hearth (`деревня очаг здесь`). Глаза жителей видят кострище с пометкой «lit», когда горит
(Eyes.cs, state.json "sight"). Если очаг виден погасшим (или его никто не видит), а у кого-то у очага (32 м) сырое (мясо,
рыба, корни) — дело «развести очаг, подкинуть топлива» (campfire firepit=очаг fuel=6 light=true; торф, потом дрова мод
берёт из сумки и сундуков рядом). По часам ужина и ради сырого в чужой сумке вдали — не разжигает (12.11: «жечь дрова
просто так»). Важность 8,5 дежурному (хозяйка двора или повар деревни; нет такого — тот, кто
записал очаг), 6 любому в 32 м. Одно дело на очаг сразу (routine.CLAIM по ключу очага).

    nodes(ctx, rt) → [(важность, routine.Deed)]
"""
import json
import math
import re
import time
import worklines  # noqa: E402 — the line of work a resident is at (no roles since 28.11)

DUTY_LINES = ("S",)       # the household's line of work (worklines.py) keeps the hearth first; anyone may
NEAR = 32                   # any resident this near the hearth may light it (6)
DUTY_FAR = 200              # the one on duty walks to it from this far
FUEL = 6
RAW_RX = r"^(redmeat|bushmeat|poultry)-raw$|^fishraw-|^fish-raw$"     # (no roots: roasted in the last resort only, 12.11 / 16.11)
SUPPER = (17.5, 21.0)       # the game's hours of the evening meal


def hearth(ctx):
    """[x, y, z] of the village's hearth, or None."""
    try:
        import village
        h = village.hearth_of(ctx.board, ctx.vid)
    except Exception:      # noqa: BLE001
        return None
    if isinstance(h, dict):
        h = h.get("pos")
    return [int(v) for v in h[:3]] if h else None


def seen_lit(ctx, pos):
    """True — some resident sees the hearth burning; False — seen, not burning; None — nobody sees it."""
    out = None
    for r in ctx.residents():
        for s in (ctx.state(r) or {}).get("sight") or []:
            p = s.get("pos")
            if not p or not str(s.get("what") or "").startswith("firepit"):
                continue
            if all(abs(int(p[i]) - pos[i]) <= 1 for i in range(3)):
                if s.get("extra") == "lit":
                    return True
                out = False
    return out


def on_duty(ctx):
    """The one on duty at the hearth: one at the household's line of work now, else the one who set the hearth."""
    for r in ctx.residents():
        if worklines.ctx_line(ctx, r) in DUTY_LINES:
            return r
    try:
        h = (ctx.v or {}).get("hearth") or {}
        by = h.get("by") if isinstance(h, dict) else None
        return next((r for r in ctx.residents() if ctx.name(r) == by), None)
    except Exception:      # noqa: BLE001
        return None


def wanted(ctx, pos=None):
    """Why the hearth should burn now (a line), or None: someone at the hearth (NEAR) has raw food to roast on it.
    12.11: «НПС могут подойти к деревенскому костру и начать жечь дрова просто так» — it burnt 6 firewood every
    evening by the clock (17:30–21, the supper's hours, a supper cooked or not) and for raw food in any bag of the village,
    a kilometre off. The supper's cook lights the fire she cooks on herself (the mod's meal); a roast lights its own too —
    this is for the one at the hearth with raw food in hand."""
    pos = pos or hearth(ctx)
    for r in ctx.residents():
        p = ctx.pos(r)
        if not p or not pos or math.dist([p[0], p[-1]], [pos[0], pos[-1]]) > NEAR:
            continue
        if ctx.count(RAW_RX, r):
            return "у %s сырое" % ctx.name(r)
    return None


def nodes(ctx, rt):
    """(importance, Deed) of lighting the village's hearth for this resident, if it is out and wanted."""
    import routine
    pos = hearth(ctx)
    if pos is None:
        return
    if seen_lit(ctx, pos):
        return
    why = wanted(ctx, pos)
    if not why:
        return
    me = ctx.pos()
    d = math.dist([me[0], me[-1]], [pos[0], pos[-1]]) if me else 1e9
    duty = on_duty(ctx) == ctx.id
    if duty and d <= DUTY_FAR:
        w = 8.5
    elif d <= NEAR:
        w = 6.0
    else:
        return
    key = "hearth-%d-%d-%d" % tuple(pos)
    if rt is not None and time.time() - float(rt.flag(LIT_FLAG + key, 0) or 0) < LIT_SEEN:
        return                              # lit a moment ago: the eyes have not seen it burn yet (e6: again 5 s after)
    if _rain_on(ctx):
        return                              # rain on the open hearth: lit, it goes out at once (naves: a roof first)
    who = "дежурный" if duty else "рядом"
    fuel = FUEL
    short = rt is not None and time.time() - float(rt.flag(SHORT_FLAG + key, 0) or 0) < SHORT_KEEP
    have = ctx.count(FUEL_RX)
    if short and have < FUEL:
        # The mod said the fire lacks fuel (its campfire takes the bag's and the chests' within 16 m — the bag alone tells
        # nothing): firewood first, as a player fetches it before lighting (26.11 «Проба» e6: Аксинья's «I need 6 firewood
        # and have 4» ×2) — the village's store, the log stack split, else lit with what there is
        d = _fuel_deed(ctx, rt)
        if d is not None:
            d.label = "%s: дрова для очага деревни (%s; в сумке %d из %d)" % (who, why, have, FUEL)
            yield w, d
            return
        if have < FUEL_MIN:
            return                          # nothing to get it with: no fire — not a failure every few minutes
        fuel = have
    order = {"do": "campfire", "firepit": pos, "fuel": fuel, "light": True}

    def lit(r, c, msg, key=key):
        r.set_flag(LIT_FLAG + key, time.time())
        r.set_flag(SHORT_FLAG + key, 0)

    def failed(r, c, msg, key=key):
        if SHORT_RX.search(msg or ""):
            r.set_flag(SHORT_FLAG + key, time.time())    # the next look fetches firewood: no long aside for it
            r.st["aside"][key] = time.time() + 20
            return
        r.st["aside"][key] = time.time() + (1800 if re.search(r"no firewood|not enough|have 0", msg or "") else 600)
    yield w, routine.Deed(key, "%s: развести очаг деревни (%s)" % (who, why),
                          ["raw", json.dumps(order)], ok=r"is burning", quiet=True, claim=True, night=True, done=lit,
                          fail=failed)


FUEL_RX = r"^(firewood|peat)"   # what the mod's campfire burns (peat counts as firewood)
FUEL_MIN = 2                    # a fire with less is not lit
LIT_FLAG = "lit-at-"
LIT_SEEN = 120                  # s: a hearth lit is not lit again so soon (the residents' eyes lag)
SHORT_FLAG = "fuel-short-"
SHORT_KEEP = 1800               # s: after the mod's «I need N firewood and have M», firewood is fetched first so long
SHORT_RX = re.compile(r"I need \d+ firewood and have [1-9]\d*")      # (have 0: «no firewood» — the long aside as before)


def _fuel_deed(ctx, rt):
    """The first deed of the tree «дрова» towards FUEL (the store, the woodpile, split logs), or None."""
    try:
        import skilltree
        return next(iter(skilltree.run(ctx, rt, "дрова", FUEL)), None)
    except Exception:      # noqa: BLE001
        return None


def _rain_on(ctx):
    """Rain felt in the village now and no roof known over its hearth."""
    try:
        import naves
        return naves.rain_now(ctx) > naves.RAIN and not naves.hearth_roofed(ctx)
    except Exception:      # noqa: BLE001
        return False
