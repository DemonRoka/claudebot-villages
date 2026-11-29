"""Топливо деревни: сколько есть и сколько нужно на зиму — одной строкой для хода жителя (17.11, «Проба», Ульяна, Зарево).

Why it exists: the soul's turn showed only the winter's FOOD stock («Зима близко; запасено около четверти нужного») and no
word of fuel; Ульяна took that share for the firewood («зима близко, дров около четверти от нужного», «торфа в деревне
15 процентов от нужного»), cut and dug for it with 142 firewood in the village's piles and baskets, offered wood to all and
the elder said «дрова мне не нужны». The numbers in her words came from nowhere — now the real ones are in the turn.

What counts as fuel (the census and the bags, as the village's code counts it: villageneeds._village_count): firewood, aged
firewood (it burns the same), peat bricks (a brick burns as a firewood, routine.PEAT_RX). Logs are not counted — they are
for building; they are said as what firewood can be split from.

    have(ctx)    -> {"firewood", "peat", "logs", "fuel"}
    need(ctx)    -> pieces of fuel the village wants for the winter
    enough(ctx)  -> True when the stock reaches it
    words(ctx)   -> «Топливо деревни: …» for the soul's turn, "" when the census knows nothing
"""
FIREWOOD_RX = r"^(firewood|agedfirewood)$"
PEAT_RX = r"^peatbrick$"
LOGS_RX = r"^log-placed-"
PER_RESIDENT = 16           # fuel a resident's winter takes (commonboard.ITEMS «firewood»: 16 for each)
MIN_NEED = 48               # a small village keeps at least this (aims.py «поленница на зиму»)


def _count(ctx, rx):
    import villageneeds
    return int(villageneeds._village_count(ctx, rx) or 0)


def _residents(ctx):
    try:
        return max(1, len(ctx.residents()))
    except Exception:      # noqa: BLE001
        return 1


def have(ctx):
    """The village's fuel by the census (stores, piles, baskets) and the residents' bags."""
    fire, peat, logs = _count(ctx, FIREWOOD_RX), _count(ctx, PEAT_RX), _count(ctx, LOGS_RX)
    return {"firewood": fire, "peat": peat, "logs": logs, "fuel": fire + peat}


def need(ctx):
    return max(MIN_NEED, PER_RESIDENT * _residents(ctx))


def enough(ctx):
    try:
        return have(ctx)["fuel"] >= need(ctx)
    except Exception:      # noqa: BLE001 — the census knows nothing: not «enough»
        return False


def words(ctx):
    """One line: what the village has, what it wants, and what follows — no shares of anything, only counts."""
    try:
        h, n = have(ctx), need(ctx)
    except Exception:      # noqa: BLE001
        return ""
    if h["fuel"] >= n:
        return ("Топливо деревни: дров %d%s — на зиму нужно ≈%d, хватает с запасом; рубить и копать торф впрок пока не нужно. "
                "(Запас еды на зиму — отдельно, он про еду.)" % (
                    h["firewood"], (", торфа %d" % h["peat"]) if h["peat"] else "", n))
    text = "Топливо деревни: дров %d, торфа %d — на зиму нужно ≈%d, не хватает ≈%d" % (
        h["firewood"], h["peat"], n, n - h["fuel"])
    if h["logs"] >= 4:
        text += "; брёвен на складах %d — их колют топором на дрова" % h["logs"]
    return text + ". (Запас еды на зиму — отдельно, он про еду.)"


def short_words(ctx):
    """For a refusal («торфа рядом не видно…»): where the fuel stands, in a clause; "" when the census does not know."""
    try:
        h, n = have(ctx), need(ctx)
    except Exception:      # noqa: BLE001
        return ""
    if h["fuel"] >= n:
        return "топлива хватает: дров %d, нужно ≈%d" % (h["firewood"] + h["peat"], n)
    return "дров %d и торфа %d из ≈%d" % (h["firewood"], h["peat"], n)

