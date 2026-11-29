"""Household events (21.11, package 3 of docs/world-events-catalog.md; docs/household-events.md): what a player at that
place notices — the field ripe or withered, a young one born in the pen, a beast dead or missing there, the temporal
storm coming and going. (A store's shortage or rot is learnt only by opening the store — the store journal's business.)

The mod (src/Household.cs) tells each resident of the place its own notice {"type": "notice", "what": crop|stock|storm,
"household": true, …} when it is near (or it is its plot, its pit; the storm — everyone). Here: the words for its turn
(scene._notice_words → words), what is kept in its own memory (on_event: a dead or missing beast), and which of them
wake a soul at once (wakes_now: only the storm imminent or raging; the rest wait for the notices' usual interval, a
birth and the storm's end wake none).
"""
import re

STRENGTH = {"light": "слабая", "medium": "сильная", "heavy": "жестокая"}
PEN = {"pit": "яме-загоне", "zone": "загоне"}
CAUSE = {"player": "убили", "resident": "забили на мясо", "fall": "разбилось, упав", "drown": "утонуло",
         "fire": "сгорело", "hunger": "от голода", "suffocation": "задохнулось"}


def _plural(n, one, few, many):
    n = abs(int(n))
    if n % 10 == 1 and n % 100 != 11:
        return one
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return few
    return many


def _at(ev):
    p = ev.get("pos") if isinstance(ev.get("pos"), list) and len(ev.get("pos")) >= 3 else None
    return " у %s" % ",".join(str(int(round(float(v)))) for v in p) if p else ""


def _dist(ev):
    import scene
    d = ev.get("d")
    return (" (%s)" % scene.dist_words(float(d))) if isinstance(d, (int, float)) and d > 0 else ""


def crop_name(crop):
    """turnip → «репа» (the game's name of its ripe block, without «созревшая»)."""
    import scene
    name = scene.ru_name("crop-%s-1" % crop, "block") if crop else ""
    name = re.sub(r"^(созревш|растущ|спел|зрел|молод)\S*\s+", "", name or "", flags=re.I)
    return name or str(crop or "урожай")


def beast(code, kind=None):
    import scene
    return scene.ru_name(code, "entity") if code else (scene.ru_name(kind, "entity") if kind else "животное")


def words(ev):
    """The words of a household notice for the resident's turn, or None."""
    what = ev.get("what")
    if what == "crop":
        n = int(ev.get("n") or 1)
        beds = "%d %s" % (n, _plural(n, "грядка", "грядки", "грядок"))
        field = ("твоём огороде" if ev.get("mine") else "огороде") + ((" «%s»" % ev["field"]) if ev.get("field") else "")
        if ev.get("state") == "dead":
            return "На %s%s%s засох урожай: %s, %s — погибло (мороз, жара или земля истощилась)." % (
                field, _at(ev), _dist(ev), crop_name(ev.get("crop")), beds)
        return "На %s%s%s поспел урожай: %s, %s — пора собирать." % (field, _at(ev), _dist(ev), crop_name(ev.get("crop")), beds)
    if what == "stock":
        pen = (("твоей " if ev.get("pen") == "pit" else "твоём ") if ev.get("mine") else "") + PEN.get(str(ev.get("pen")), "загоне")
        if ev.get("penName"):
            pen += " «%s»" % ev["penName"]
        where = "В %s%s%s" % (pen, _at(ev), _dist(ev)) if ev.get("pen") else "В деревне%s%s" % (_at(ev), _dist(ev))
        n = int(ev.get("n") or 1)
        many = (" ×%d" % n) if n > 1 else ""
        state = ev.get("state")
        if state == "born":
            return "%s прибавление: родился детёныш — %s%s." % (where, beast(ev.get("code"), ev.get("animal")), many)
        if state == "died":
            cause = ev.get("cause")
            if cause == "beast":
                how = "задрал(а) %s" % beast(ev.get("byCode"))
            else:
                how = CAUSE.get(str(cause or ""), "")
            return "%s погибло животное: %s%s%s." % (where, beast(ev.get("code"), ev.get("animal")), many, (" — " + how) if how else "")
        if state == "gone":
            return "%s не хватает: %s — %d. Ушло само или кто-то увёл — ты не видел(а)." % (where, beast(None, ev.get("animal")), n)
        return None
    if what == "storm":
        stage = ev.get("stage")
        hours = ev.get("hours")
        strong = STRENGTH.get(str(ev.get("strength") or ""), "")
        soon = (" (часа через %s)" % int(round(float(hours)))) if isinstance(hours, (int, float)) and hours >= 1 else ""
        left = (" — ещё часов %s" % int(round(float(hours)))) if isinstance(hours, (int, float)) and hours >= 1 else ""
        if stage == "approaching":
            return "Воздух дрожит, свет мутнеет — идёт буря времени%s%s. Пора думать, где укрыться: под крышей, у своих." % (
                (", " + strong) if strong else "", soon)
        if stage == "imminent":
            return "Буря времени вот-вот начнётся%s — иди под крышу, к людям, подальше от тёмных мест и пещер." % (
                (" (" + strong + ")") if strong else "")
        if stage == "raging":
            return "Бушует буря времени%s%s: из разломов лезут твари. Держись под крышей и рядом с людьми." % (
                (", " + strong) if strong else "", left)
        if stage == "waning":
            return "Буря времени стихает — ещё немного, и можно выходить."
        if stage == "over":
            return "Буря времени прошла."
    return None


IMPORTANCE = {("stock", "died"): 2, ("stock", "gone"): 2}


def memory_text(e):
    """What of a household notice is kept in the resident's own memory, or None (a ripe field, a birth, the storm: the moment)."""
    if (e or {}).get("type") != "notice" or not e.get("household"):
        return None
    what = e.get("what")
    key = (what, e.get("state")) if what == "stock" else (what, None)
    if key not in IMPORTANCE:
        return None
    w = words(e)
    if not w:
        return None
    w = re.sub(r" \((вплотную|в [^)]*(шаг|верст)[^)]*|в полуверсте|очень далеко)\)", "", w)   # (how far it was then: not for a memory)
    return "Заметил(а): " + w


# (the notice into the resident's own memory: soulnotes.household_event)


def wakes_now(e):
    """A soul woken at once, past the notices' interval: the storm about to break or raging."""
    return e.get("what") == "storm" and e.get("stage") in ("imminent", "raging")


def wakes(e):
    """Whether it may wake a soul at all (by the notices' usual interval): not a birth, the storm's waning or end."""
    what = e.get("what")
    if what == "stock" and e.get("state") == "born":
        return False
    if what == "storm" and e.get("stage") in ("waning", "over"):
        return False
    return True
