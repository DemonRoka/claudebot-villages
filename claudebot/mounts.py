"""Память ездовых животных (22.10: «ездить на приручённых ездовых оленях так же, как игрок, уметь
навешивать на него снаряжение… И что важно — запоминать, чей олень. Я хочу, чтобы мои НПС могли использовать моего и не
только оленя во время дальних путешествий»).

Что жители видели своими глазами. Тело (`ride look|equip|unequip|to|dismount|back|claim`, src/Riding.cs) после каждого
приказа пишет событие {"type": "mounts", "by", "at", "rows": [...]} — каждого видимого ручного ездового зверя, как его
видит игрок вблизи: номер (id сущности), вид, хозяин-игрок (медальон, «ownedby» игры) или житель (ride claim), снаряжение
по местам, здоровье, поколение, кто сидит, на верёвке ли, и метку на самом звере — кто взял, откуда, где и кем оставлен,
кто вернул. sync() собирает их из событий всех жителей в claudebots/mounts.json — по номеру зверя.

Правило «чей» (решение 22.10): своего жителя — бери; игрока (the player и других) — можно брать для дальней
дороги, но помнить, чей, и вернуть туда, откуда взял (`олень вернуть`), или сказать хозяину, где оставил. Хозяин, который
против, пишется в claudebot-mounts.json {"deny": ["имя"]} — тело тогда не сядет и не тронет его снаряжение.
"""
import geom
import jsonio
import math
import os
import time

FILE = "mounts.json"
TAIL = 4_000_000            # bytes of a bot's events read the first time
POLICY = "claudebot-mounts.json"
KIND_RU = {"elk": "лось", "albino elk": "лось-альбинос", "horse": "лошадь"}
GEAR_RU = {"saddle": "седло", "bridle": "уздечка", "saddlebags": "перемётные сумки", "medallion": "медальон",
           "blanket": "попона", "lantern": "фонарь", "bedroll": "скатка-постель", "pillion": "второе седло", "pot": "котелок",
           "falx": "фальшион", "one-handed weapon": "одноручное оружие", "short bow": "короткий лук", "long bow": "длинный лук",
           "gear": "шестерня", "face ornament": "украшение на морде"}
PLACE_RU = {"head": "голова", "face": "морда", "neck": "шея", "middleback": "спина (седло)", "middlebackunder": "под седлом",
            "lowerback": "круп", "lowerbackside": "бок сзади (сумки)", "frontrightside": "правый бок", "frontleftside": "левый бок",
            "gearleft": "шестерня слева", "gearback": "шестерня сзади", "gearright": "шестерня справа"}
WHY_RU = [("no saddle on it", "нет седла (без седла игра не даёт ехать)"),
          ("no bridle on it", "нет уздечки (без неё не поворачивает)"),
          ("too wild to ride", "слишком дикий (поколение мало)"),
          ("not broken in yet", "не объезжен — сбрасывает седока"),
          ("said no", "хозяин запретил брать"),
          ("someone rides it", "на нём сидят"),
          ("leads it on a rope", "его ведут на верёвке"), ("on a rope", "на верёвке"),
          ("too narrow", "проход узок для лося (нужен 2 клетки в ширину и в высоту)"), ("too low", "проход низок для лося"),
          ("will not let anyone sit", "сейчас никого не пускает (ранен?)")]


def _path(data):
    return os.path.join(data, "claudebots", FILE)


def load(data):
    m = jsonio.read(_path(data), kind=dict)
    if m is not None:
        m.setdefault("mounts", {})
        return m
    return {"mounts": {}, "offsets": {}}


def save(data, m):
    jsonio.write(_path(data), m)


def merge(m, ev, t, bot_id):
    """One body's look into the memory: each mount seen, as it was seen then."""
    for r in ev.get("rows") or []:
        if not isinstance(r, dict) or r.get("id") is None:
            continue
        key = str(r["id"])
        rec = m["mounts"].get(key) or {}
        if rec.get("seen", 0) > t:
            continue
        rec.update({k: r.get(k) for k in ("id", "code", "kind", "pos", "owner", "npcOwner", "name", "gear", "health", "gen",
                                          "rider", "roped", "tiedTo", "ledBy", "places", "takenBy", "takenFrom", "leftBy", "leftAt", "returnedBy",
                                          "canRide", "whyNot", "saddleBreaks")})
        for k in ("takenHoursAgo", "leftHoursAgo", "returnedHoursAgo"):
            rec[k] = r.get(k)
        rec["seen"] = t
        rec["seenBy"] = ev.get("by") or bot_id
        m["mounts"][key] = {k: v for k, v in rec.items() if v is not None}


def sync(data, bots=None):
    """New looks of the bodies in every bot's events since the last sync, into the memory. Returns the memory."""
    import ctl
    m = load(data)
    offsets = m.setdefault("offsets", {})
    for b in bots if bots is not None else ctl.bots_list():
        rel = b.get("events") or ("claudebots/%s/events.jsonl" % b.get("id"))
        path = os.path.join(data, *rel.split("/"))
        try:
            size = os.path.getsize(path)
        except OSError:
            continue
        start = offsets.get(rel)
        if start is None or start > size:
            start = max(0, size - TAIL)
        events, end = ctl.read_events(path, start)
        for e in events:
            if e.get("type") == "mounts":
                merge(m, e, float(e.get("t") or time.time()), str(b.get("id")))
        offsets[rel] = end
    save(data, m)
    return m


def denied(data):
    doc = jsonio.read(os.path.join(data, POLICY), {}, kind=dict)
    return [str(x) for x in (doc.get("deny") or [])]


def whose(rec):
    """«the player» (a player's, by the medallion), «Клод (житель)», or None (no one's)."""
    if rec.get("owner"):
        return rec["owner"]
    if rec.get("npcOwner"):
        return rec["npcOwner"] + " (житель)"
    return None


def _d(a, b):
    if not a or not b:
        return None
    return geom.flat(a, b)


def _p(v):
    return "%d %d %d" % tuple(int(math.floor(x)) for x in v[:3])


def _ago(t):
    s = max(0, time.time() - float(t))
    if s < 90:
        return "только что"
    if s < 5400:
        return "%d мин назад" % (s // 60)
    if s < 2 * 86400:
        return "%d ч назад" % (s // 3600)
    return "%d дн назад" % (s // 86400)


def why_ru(text):
    for en, ru in WHY_RU:
        if en in (text or ""):
            return ru
    return text or ""


def line(rec, pos=None, me=None):
    kind = KIND_RU.get(rec.get("kind"), rec.get("kind") or "зверь")
    parts = ["№%s %s%s" % (rec.get("id") or "?", kind, " «%s»" % rec["name"] if rec.get("name") else "")]
    w = whose(rec)
    parts.append(("чей: " + w) if w else "ничей")
    if rec.get("pos"):
        d = _d(rec["pos"], pos)
        parts.append("видели у %s%s, %s (%s)" % (_p(rec["pos"]), " — %d м от тебя" % d if d is not None else "",
                                                 _ago(rec.get("seen", 0)), rec.get("seenBy") or "?"))
    gear = [GEAR_RU.get(g.get("what"), g.get("what")) for g in rec.get("gear") or []]
    parts.append("снаряжение: " + (", ".join(gear) if gear else "нет"))
    places = rec.get("places") or []
    if places:
        free = [PLACE_RU.get(p.get("slot"), p.get("slot")) for p in places if not p.get("on")]
        bags = [p["bag"] for p in places if p.get("bag")]
        if bags:
            parts.append("перемётные сумки: занято %d из %d" % tuple(bags[0]))
        if free:
            parts.append("свободно: " + ", ".join(free))
    if rec.get("takenBy"):
        t = "взял %s" % rec["takenBy"]
        if rec.get("takenFrom"):
            t += ", откуда: %s" % _p(rec["takenFrom"])
        parts.append(t)
    if rec.get("leftBy"):
        parts.append("оставил %s%s" % (rec["leftBy"], " у %s" % _p(rec["leftAt"]) if rec.get("leftAt") else ""))
    if rec.get("returnedBy") and not rec.get("takenBy"):
        parts.append("вернул на место %s" % rec["returnedBy"])
    if rec.get("ledBy"):
        parts.append("на верёвке у " + rec["ledBy"])
    elif rec.get("tiedTo"):
        parts.append("привязан у %s (сядешь — отвяжешь, верёвка в сумку)" % _p(rec["tiedTo"]))
    if rec.get("rider"):
        parts.append("на нём сидит " + rec["rider"])
    if rec.get("canRide"):
        parts.append("ехать можно")
    elif rec.get("whyNot"):
        parts.append("ехать нельзя: " + why_ru(rec["whyNot"]))
    owner = rec.get("owner") or rec.get("npcOwner")
    if me and rec.get("takenBy") == me and owner and owner != me and not _common(rec, me):
        parts.append("ЧУЖОЙ — верни (олень вернуть %s) или скажи %s, где оставил" % (rec.get("id"), owner))
    return "; ".join(parts)


def _common(rec, me):
    """The mount's owner is a resident of the rider's own village, where everything is common (commune.py; the owner's
    24.11 word: no debts between residents) — nobody's to give back."""
    owner = rec.get("npcOwner")
    if not owner or rec.get("owner") or not me:
        return False
    try:
        import commune
        import ctl
        import village
        data = ctl.data_path()
        ids = {str(n).lower(): k for k, n in village.bot_names(data).items()}
        a, b = ids.get(str(me).lower()), ids.get(str(owner).lower())
        return bool(a and b) and commune.same(data, a, b)
    except Exception:      # noqa: BLE001
        return False


def nearest(m, pos, rideable=False):
    rows = list(m.get("mounts", {}).values())
    if rideable:
        rows = [r for r in rows if r.get("canRide")]
    rows.sort(key=lambda r: _d(r.get("pos"), pos) if _d(r.get("pos"), pos) is not None else 1e9)
    return rows


def mine_to_return(m, me):
    """Mounts someone else owns that this resident took and has not brought back."""
    out = []
    for r in m.get("mounts", {}).values():
        owner = r.get("owner") or r.get("npcOwner")
        if r.get("takenBy") == me and owner and owner != me and not _common(r, me):
            out.append(r)
    return out


def summary(m, pos=None, me=None):
    rows = nearest(m, pos)
    if not rows:
        return ("ездовых зверей в памяти нет. Ручной лось ходит у домов и загонов: «олень осмотр» там, где он есть "
                "(видно до 48 м); дикие лоси не ездовые.")
    out = ["Ездовые звери, что видели жители (%d):" % len(rows)]
    out += ["%d) %s" % (i, line(r, pos, me)) for i, r in enumerate(rows[:8], 1)]
    back = mine_to_return(m, me) if me else []
    if back:
        out.append("Ты взял чужих и не вернул: " + ", ".join("№%s (%s)" % (r.get("id"), whose(r)) for r in back))
    return "\n".join(out)
