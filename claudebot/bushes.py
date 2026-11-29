"""Память ягодных кустов (19.10 «Инженер 3»: «разберем механику ягодных кустов… сбор урожая, самостоятельное
срезание черенков с самых лучших по параметрам… поиск таких черенков по миру»; этап 1 — осмотр как игрок, память,
сбор в сумку).

Что жители видели своими глазами. Тело (`bush look|pick`, src/Bushes.cs) кладёт строки кустов в итоговое событие
приказа ("bushes": {at, rows, gone}); sync() собирает их из событий всех жителей в claudebots/bushes.json — по месту
куста. Туда же — кусты, найденные через «где ягоды» (общая память находок poi.json), без подробностей.

Как видит игрок: издали (до 64 м) — куст и его вид; до 24 м — цветёт ли, зреют ли, спелые ли ягоды; вблизи (8 м,
подсказка блока) — дикий или посаженный, здоровье, качества, сколько дней до следующей стадии, когда можно срезать
черенок, питание почвы под посаженным. Качества переходят к черенку — по ним выбирают, с какого куста брать.

Запись: {pos, type, seen, seenBy, stage, stageAt, close: {wild, health, traits, days, cutIn, npk}, closeAt, picked}.

Этап 2 (19.10 «Инженер 2»): черенок ножом (`bush cut` → cutAt), посаженный черенок (`bush plant`, и осмотр видит его:
{cutting: true, growsDays, growsAt, plantedAt, plantedBy, close: {traits}}; вырос — снова куст, grownFrom), удобрение
почвы под посаженным (`bush feed` → fedAt). cut_candidates — лучшие, с которых черенок можно срезать сейчас; unread —
кусты, известные лишь издали (их качества не прочитаны): к ним идёт «ягоды искать».
"""
import geom
import jsonio
import math
import os
import re
import time

FILE = "bushes.json"
TAIL = 4_000_000            # bytes of a bot's events read the first time (older ones are not looked through)
FRESH_CLOSE = 6 * 3600      # a bush read closely within this long is not walked to again for it
GONE_KEEP = 500             # places remembered as gone (the newest), so an older find does not bring them back

TYPE_RU = {"blueberry": "голубика", "cranberry": "клюква", "cloudberry": "морошка", "strawberry": "клубника",
           "blackcurrant": "чёрная смородина", "redcurrant": "красная смородина", "whitecurrant": "белая смородина",
           "raspberry": "малина", "blackberry": "ежевика", "beautyberry": "красивоплодник"}
# (stems, types): the words a resident asks for, at a word's start; «смородина» with no colour is all three.
TYPE_STEMS = [(("голубик", "черник"), ["blueberry"]), (("клюкв",), ["cranberry"]), (("морошк",), ["cloudberry"]),
              (("клубник", "землян"), ["strawberry"]), (("малин",), ["raspberry"]), (("ежевик",), ["blackberry"]),
              (("красивоплод", "калликарп"), ["beautyberry"]),
              (("смородин",), ["blackcurrant", "redcurrant", "whitecurrant"])]
CURRANT_COLOUR = [(("черн", "чёрн"), "blackcurrant"), (("красн",), "redcurrant"), (("бел",), "whitecurrant")]
BERRY_STEMS = ("ягод", "куст", "ягодник")
STAGE_RU = {"young": "молодой", "mature": "без цвета и ягод", "flowering": "цветёт", "ripening": "ягоды зреют",
            "ripe": "спелые ягоды", "dormant": "в спячке от холода"}
HEALTH_RU = {"barren": "бесплодный (ягод не даст)", "struggling": "чахнет (ягод вдвое меньше)", "healthy": "здоровый",
             "bountiful": "урожайный (ягод в полтора раза больше)"}
# Traits (FruitingBushState.AllTraits): value for a cutting (passes to it), and what it means.
TRAITS = {"heavybearer": (3, "обильный урожай +15%"), "shybearer": (-3, "скудный урожай −15%"),
          "strongrooted": (2, "крепкие корни (−30% питания почвы)"), "weakrooted": (-2, "слабые корни (+30% питания)"),
          "thickskinnedfruit": (1, "толстая кожура (спелые висят на 35% дольше)"),
          "thinskinnedfruit": (-1, "тонкая кожура (спелые висят на 35% меньше)"),
          "strongclusteredberries": (1, "плотные грозди (собирать на 35% быстрее)"),
          "weakclusteredberries": (-1, "редкие грозди (собирать на 35% дольше)")}


def _path(data):
    return os.path.join(data, "claudebots", FILE)


def _key(pos):
    return "%d,%d,%d" % tuple(int(v) for v in pos[:3])


def load(data):
    m = jsonio.read(_path(data), kind=dict)
    if m and isinstance(m.get("bushes"), dict):
        m.setdefault("offsets", {})
        return m
    return {"bushes": {}, "offsets": {}}


def save(data, m):
    jsonio.write(_path(data), m, makedirs=False)


def merge(m, report, t, bot):
    """One answer of the body (its "bushes"): every row by its place; what is gone, forgotten. Returns how many rows."""
    bushes = m.setdefault("bushes", {})
    for g in report.get("gone") or []:
        bushes.pop(_key(g), None)
        # remembered as gone: the finds of «где» older than this do not bring it back (_from_poi, e428)
        m.setdefault("gone", {})[_key(g)] = t
    for g in report.get("noWay") or []:
        rec = bushes.get(_key(g))
        if rec is not None:
            rec["noWay"] = t                        # the cut found no way to it (cut_candidates leaves it a while)
    n = 0
    for row in report.get("rows") or []:
        pos = row.get("pos")
        if not isinstance(pos, list) or len(pos) < 3 or not row.get("type"):
            continue
        rec = bushes.setdefault(_key(pos), {"pos": [int(v) for v in pos[:3]]})
        if rec.get("type") != row["type"]:
            rec.pop("close", None)                  # another bush on that place now
            rec.pop("closeAt", None)
        rec.update(type=row["type"], seen=t, seenBy=bot)
        if row.get("cutting"):
            # a planted cutting: when it grows into a bush, and the traits it carries
            rec["cutting"] = True
            if row.get("days") is not None:
                rec.update(growsDays=row["days"], growsAt=t)
            if row.get("close"):
                rec["close"] = {"traits": row.get("traits") or []}
                rec["closeAt"] = t
            if report.get("planted"):
                rec.update(plantedAt=t, plantedBy=bot)
            n += 1
            continue
        if rec.pop("cutting", None):                # it grew into a bush
            rec["grownFrom"] = True
            rec.pop("close", None)
            rec.pop("closeAt", None)
            rec.pop("growsDays", None)
            rec.pop("growsAt", None)
        if row.get("justCut"):
            rec["cutAt"] = t
        if report.get("fed"):
            rec["fedAt"] = t
        if row.get("stage"):
            rec.update(stage=row["stage"], stageAt=t)
        if row.get("close"):
            rec["close"] = {k: row.get(k) for k in ("wild", "health", "traits", "days", "cutIn", "npk") if row.get(k) is not None}
            rec["closeAt"] = t
        if report.get("picked"):
            rec["picked"] = t
        n += 1
    return n


def _from_poi(data, m):
    """Bushes the residents found with «где» (poi.json): where they stand and their kind, nothing more."""
    try:
        import poimemory
        rows = poimemory.load(data)
    except Exception:      # noqa: BLE001
        return
    bushes = m.setdefault("bushes", {})
    gone = m.get("gone") or {}
    for r in rows:
        code = str(r.get("code") or "")
        if ":" in code:
            code = code.split(":", 1)[1]
        mt = re.match(r"^fruitingbush-(wild|grown)-([a-z]+)-", code)
        if not mt:
            continue
        k = _key(r["pos"])
        if k in bushes or float(r.get("t") or 0) <= float(gone.get(k) or 0):
            continue
        bushes[k] = {"pos": [int(v) for v in r["pos"][:3]], "type": mt.group(2), "seen": float(r.get("t") or 0),
                     "seenBy": str(r.get("bot") or ""), "found": True}


def sync(data, bots=None):
    """New answers of the body in every bot's events since the last sync, into the memory. Returns the memory."""
    import ctl
    m = load(data)
    offsets = m.setdefault("offsets", {})
    gone_before = dict(m.get("gone") or {})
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
            if e.get("type") == "task" and isinstance(e.get("bushes"), dict):
                merge(m, e["bushes"], float(e.get("t") or time.time()), str(b.get("id")))
        offsets[rel] = end
    gone = m.get("gone") or {}
    fresh = [k for k, t in gone.items() if gone_before.get(k) != t]
    if fresh:
        # Gone from the common memory of finds too: «где ягоды» named them on and on (21.10 e428).
        try:
            import poimemory
            for k in fresh:
                poimemory.forget(data, r"fruitingbush", [int(v) for v in k.split(",")], 0.5)
        except Exception:      # noqa: BLE001 — the finds' file half-written: the next sync
            pass
    if len(gone) > GONE_KEEP:
        m["gone"] = dict(sorted(gone.items(), key=lambda kv: -float(kv[1]))[:GONE_KEEP])
    _from_poi(data, m)
    save(data, m)
    return m


def types_of(words):
    """The kinds of bush named in the words ([] when none), and whether the words are about berries/bushes at all."""
    low = [str(w).lower().replace("ё", "е") for w in words]
    types, berry = [], False
    for w in low:
        for stems, codes in TYPE_STEMS:
            if any(w.startswith(s.replace("ё", "е")) for s in stems):
                berry = True
                if codes[0].endswith("currant"):
                    colour = [c for st, c in CURRANT_COLOUR for x in low if any(x.startswith(s.replace("ё", "е")) for s in st)]
                    codes = colour or codes
                types += [c for c in codes if c not in types]
        if any(w.startswith(s) for s in BERRY_STEMS):
            berry = True
    return types, berry


def score(rec):
    """How good a bush is to take cuttings from, by its traits (they pass to the cutting); None: never read closely."""
    c = rec.get("close")
    if not c or rec.get("cutting"):
        return None
    return sum(TRAITS.get(t, (0, ""))[0] for t in c.get("traits") or [])


def _ago(t, now):
    mins = max(0, int((now - float(t or now)) / 60))
    return "%d мин" % mins if mins < 120 else ("%d ч" % (mins // 60) if mins < 2880 else "%d дн" % (mins // 1440))


def _dist(rec, pos):
    return geom.flat(rec["pos"], pos) if pos else 0


def traits_ru(traits):
    return ", ".join(TRAITS.get(t, (0, t))[1] for t in traits) if traits else "без особых качеств"


def line(rec, pos=None, now=None):
    """One bush in Russian: where, kind, what was seen on it and when, what it is worth for cuttings."""
    now = time.time() if now is None else now
    x, y, z = rec["pos"]
    if rec.get("cutting"):
        out = "черенок: %s — %d %d %d" % (TYPE_RU.get(rec.get("type"), rec.get("type")), x, y, z)
        if pos:
            out += " (%d м от тебя)" % _dist(rec, pos)
        if rec.get("growsDays") is not None:
            out += "; станет кустом через ≈%g игр. дн. (на %s назад)" % (round(float(rec["growsDays"]), 1), _ago(rec.get("growsAt"), now))
        c = rec.get("close")
        out += "; " + (traits_ru(c.get("traits")) if c else "качества вблизи не смотрели")
        return out
    out = "%s — %d %d %d" % (TYPE_RU.get(rec.get("type"), rec.get("type")), x, y, z)
    if pos:
        out += " (%d м от тебя)" % _dist(rec, pos)
    if rec.get("cutAt"):
        out += "; черенок срезан %s назад" % _ago(rec["cutAt"], now)
    if rec.get("fedAt"):
        out += "; почву удобряли %s назад" % _ago(rec["fedAt"], now)
    if rec.get("stage"):
        out += "; %s (видели %s назад)" % (STAGE_RU.get(rec["stage"], rec["stage"]), _ago(rec.get("stageAt"), now))
    else:
        out += "; видели издали %s назад" % _ago(rec.get("seen"), now)
    c = rec.get("close")
    if c:
        out += "; вблизи %s назад: %s, %s; %s" % (_ago(rec.get("closeAt"), now), "дикий" if c.get("wild") else "посаженный",
                                                HEALTH_RU.get(c.get("health"), c.get("health") or "?"), traits_ru(c.get("traits")))
        cut = c.get("cutIn")
        if cut is not None:
            out += "; черенок " + ("можно срезать (нож)" if cut == 0 else "через %d мес." % cut)
        if c.get("npk"):
            out += "; почва N%s P%s K%s" % tuple(c["npk"][:3])
    else:
        out += "; вблизи не смотрели — качеств не знаем"
    return out


def nearby(m, pos, r=None, types=None):
    rows = [b for b in m.get("bushes", {}).values() if (not types or b.get("type") in types)
            and (r is None or not pos or _dist(b, pos) <= r)]
    rows.sort(key=lambda b: _dist(b, pos))
    return rows


def known_cells(m, pos, r):
    """Remembered places round pos (for `bush look known=`: one in sight that holds no bush now is forgotten)."""
    return [b["pos"] for b in nearby(m, pos, r)][:200]


def read_recently(m, pos, r, now=None):
    """Bushes read closely a short while ago (for `bush look skip=`: not walked to again)."""
    now = time.time() if now is None else now
    return [b["pos"] for b in nearby(m, pos, r) if b.get("closeAt") and now - float(b["closeAt"]) < FRESH_CLOSE][:200]


def best(m, types=None, pos=None, n=5):
    """The bushes worth taking cuttings from: read closely, by their traits; a wild one in better health first when equal."""
    rows = [b for b in m.get("bushes", {}).values() if (not types or b.get("type") in types) and score(b) is not None]
    health = {"bountiful": 3, "healthy": 2, "struggling": 1, "barren": 0}
    rows.sort(key=lambda b: (-score(b), -health.get((b.get("close") or {}).get("health"), 0), _dist(b, pos)))
    return rows[:n]


def summary(m, pos=None, types=None, now=None):
    """What the village remembers, in a few lines: kinds with counts and the nearest, the ripe ones, the best ones."""
    now = time.time() if now is None else now
    rows = nearby(m, pos, None, types)
    cuttings = [b for b in rows if b.get("cutting")]
    rows = [b for b in rows if not b.get("cutting")]
    if not rows and not cuttings:
        return ("Ягодных кустов%s в памяти жителей нет. Найди: «где ягоды» (или «где голубика», «где смородина»…) — или "
                "«ягоды осмотр» там, где они растут." % (" (%s)" % ", ".join(TYPE_RU.get(t, t) for t in types) if types else ""))
    if not rows:
        return "Посажено черенков: %d.\n%s" % (len(cuttings), "\n".join(line(b, pos, now) for b in cuttings[:6]))
    kinds = {}
    for b in rows:
        kinds.setdefault(b.get("type"), []).append(b)
    out = ["Помню ягодных кустов: %d. По видам: %s." % (len(rows), "; ".join(
        "%s %d (ближний %d м)" % (TYPE_RU.get(k, k), len(v), _dist(v[0], pos)) for k, v in
        sorted(kinds.items(), key=lambda kv: _dist(kv[1][0], pos))))]
    ripe = [b for b in rows if b.get("stage") == "ripe" and now - float(b.get("stageAt") or 0) < 2 * 86400][:5]
    if ripe:
        out.append("Спелые (по последнему взгляду): " + " | ".join(line(b, pos, now) for b in ripe))
    top = best(m, types, pos, 3)
    if top:
        out.append("Лучшие для черенков: " + " | ".join(line(b, pos, now) for b in top))
    unread_n = sum(1 for b in rows if not b.get("close"))
    if unread_n:
        out.append("Вблизи не смотрели %d — их качества не известны (сходить и прочесть: «ягоды искать»)." % unread_n)
    if cuttings:
        out.append("Посажено черенков: %d — %s." % (len(cuttings), "; ".join(line(b, pos, now) for b in cuttings[:3])))
    return "\n".join(out)


def cut_candidates(m, types=None, pos=None, n=5, r=None, now=None):
    """The best bushes a cutting can be taken from now (read closely: «a cutting can be taken now»), best first; not one
    no way led to lately (21.10 19:41–19:51 e428: Клод to the ledge's bushes through water three times, 16 turns)."""
    now = time.time() if now is None else now
    out = []
    for b in best(m, types, pos, 10000):
        if (b.get("close") or {}).get("cutIn") != 0:
            continue
        if b.get("noWay") and now - float(b["noWay"]) < NO_WAY_FOR:
            continue
        if r is not None and pos and _dist(b, pos) > r:
            continue
        out.append(b)
    return out[:n]


NO_WAY_FOR = 6 * 3600       # a bush no way led to is not walked to again for this long


def mark_no_way(data, pos, t=None):
    """No way to that bush (in a ravine, over water): the search goes elsewhere for a while."""
    m = load(data)
    rec = m.get("bushes", {}).get(_key(pos))
    if rec is not None:
        rec["noWay"] = time.time() if t is None else t
        save(data, m)


def unread(m, pos, types=None, r=None, now=None):
    """Bushes known only from afar (their traits never read), nearest first — where «ягоды искать» goes."""
    now = time.time() if now is None else now
    rows = [b for b in nearby(m, pos, r, types) if not b.get("cutting") and not b.get("close")
            and not (b.get("noWay") and now - float(b["noWay"]) < NO_WAY_FOR)]
    if pos and len(pos) >= 3:                       # nearest by the walk: a bush in the ravine under the feet is not near
        rows.sort(key=lambda b: math.dist([float(v) for v in b["pos"][:3]], [float(v) for v in pos[:3]]))
    return rows


# The body's words about a bush (Bushes.BushRest) as «где» shows them.
RU_REST = [(r"a planted cutting, a bush in about ([\d.]+) days", r"посаженный черенок, станет кустом через ≈\1 игр. дн."),
           (r"a planted cutting", "посаженный черенок"),
           (r"too far to tell its berries", "далеко — ягод не разглядеть"),
           (r"ripe berries, fresh about ([\d.]+) days more", r"спелые ягоды, продержатся ещё ≈\1 игр. дн."),
           (r"ripe berries", "спелые ягоды"),
           (r"berries ripening, ripe in about ([\d.]+) days", r"ягоды зреют, поспеют через ≈\1 игр. дн."),
           (r"berries ripening", "ягоды зреют"),
           (r"in flower, berries set in about ([\d.]+) days", r"цветёт, завяжутся через ≈\1 игр. дн."),
           (r"in flower", "цветёт"),
           (r"young bush, bears in about ([\d.]+) days", r"молодой куст, начнёт плодоносить через ≈\1 игр. дн."),
           (r"young bush", "молодой куст"),
           (r"dormant, bare for the cold", "в спячке от холода"),
           (r"no flowers or berries, flowers in about ([\d.]+) days", r"без цвета и ягод, зацветёт через ≈\1 игр. дн."),
           (r"no flowers or berries", "без цвета и ягод"),
           (r"\bwild\b", "дикий"), (r"\bplanted\b", "посаженный"),
           (r"health (barren|struggling|healthy|bountiful)", lambda mt: "здоровье: " + HEALTH_RU[mt.group(1)]),
           (r"no traits", "без особых качеств"),
           (r"traits ([a-z ]+?)(?=, |$)", lambda mt: "качества: " + traits_ru(mt.group(1).split())),
           (r"a cutting can be taken now", "черенок можно срезать сейчас (нож)"),
           (r"a cutting in (\d+) months?", r"черенок — через \1 мес."),
           (r"soil N(\d+) P(\d+) K(\d+)", r"почва N\1 P\2 K\3")]


BUSH_REST = re.compile(r"berries|in flower|dormant, bare|young bush|planted cutting")


def ru_rest(rest):
    for pat, rep in RU_REST:
        rest = re.sub(pat, rep, rest)
    return rest
