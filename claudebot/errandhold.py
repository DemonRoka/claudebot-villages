"""Вещи игрока под его поручение — держатся, пока поручение не сделано или не отклонено (16.11, «Проба»: PlayerE бросил
Путяте 63 корня рогоза и сказал «возьми у меня корни рогоза и посади их к западу от центра деревни». Агент попробовал
`plant` на месте (не вышло — у склада нет воды), а распорядок «руки сами» пожарил все 63 корня на костре, и их съели всей
деревней).

Здесь: просьба игрока жителю («посади корни», «посей семена», «сохрани/береги …») с названной вещью — запись в
`brain/errand-held.json`: что за вещь (по коду), кто просил, до какого часа. Пока запись жива, `occupation.goal_holds`
(его читают раскладка склада, мусор, бросить/отдать, возврат на склад) оставляет эту вещь в сумке, а `macros.s_cook` не
кладёт её в огонь.

Запись кончается: посадили (событие `plant` done с этой вещью), житель сказал `проверь вещи снять N` (отказ — и игроку это
говорится прямо), или прошло TTL (3 часа). Ошибка здесь ничего не держит и не ломает ход.
"""
import jsonio
import os
import re
import time

FILE = "errand-held.json"
TTL = 3 * 3600
MAX_ROWS = 6

# Clear requests only: an imperative (or the infinitive of planting) as a whole word — not «хранилище», «берег», «приберись»,
# «посадка» (16.11 review: «сложи дрова в хранилище» held the firewood for 3 hours).
W = r"(?<![а-яё])(?:%s)(?![а-яё])"
PLANT_RX = re.compile(W % r"посади(?:те|ть)?|сажай(?:те)?|высади(?:те|ть)?|воткни(?:те)?|закопай(?:те)?|засади(?:те)?|"
                          r"посе[йя](?:те)?|засе[йя](?:те)?", re.I)
KEEP_RX = re.compile(W % r"сохрани(?:те)?|сбереги(?:те)?|береги(?:те)?|храни(?:те)?|не\s+(?:жарь|ешь|трать|отдавай)(?:те)?", re.I)
ADDRESSED = ("name", "talk", "near-talk")       # (ClaudeBot.cs: why the line is this bot's; «nearest», «at» are guesses)

# (word regex, code regex, name, a part of the code for `fireout what=`): what the words name, by the game's codes
THINGS = [
    (r"(?<![а-яё])(?:корн\w*|корешк\w*|корень|рогоз\w*|камыш\w*|папирус\w*)", r"^(cattail|tule|papyrus)root$",
     "корни рогоза", "root"),
    (r"(?<![а-яё])(?:саженц\w*|росток|ростк\w*|желуд\w*|шишк\w*)", r"^(sapling-|treeseed-)", "саженцы", "sapling"),
    (r"(?<![а-яё])(?:семен\w*|семян\w*|семечк\w*)", r"^seeds-", "семена", "seeds-"),
]


def _path(data, bot):
    return os.path.join(data, "claudebots", str(int(bot)), "brain", FILE)


def load(data, bot):
    rows = jsonio.read(_path(data, bot), {}, kind=dict).get("rows")
    return [r for r in rows or [] if isinstance(r, dict) and r.get("rx")]


def save(data, bot, rows):
    path = _path(data, bot)
    try:
        jsonio.write(path, {"rows": rows[-MAX_ROWS:]}, indent=1)
    except OSError:
        pass


def live(rows, now=None):
    now = time.time() if now is None else now
    return [r for r in rows if float(r.get("until") or 0) > now]


def thing_of(text):
    """(code regex, name) the words name, or None."""
    for word, rx, name, what in THINGS:
        if re.search(word, text, re.I):
            return rx, name, what
    try:
        import deedcheck
        for word, rx, name in deedcheck.THINGS:
            if re.search(word, text, re.I):
                return rx, name, None
    except Exception:      # noqa: BLE001
        pass
    return None


NUMBERS = {"один": 1, "одну": 1, "два": 2, "две": 2, "три": 3, "четыре": 4, "пять": 5, "шесть": 6, "семь": 7, "восемь": 8,
           "девять": 9, "десять": 10, "двенадцать": 12, "пятнадцать": 15, "двадцать": 20}


def named_count(sentence, word):
    """The count the sentence names before the thing («16 корней», «пять семян»), or None."""
    m = re.search(r"(?<![а-яё\d])(\d+|%s)\s+(?:шт\w*\s+)?%s" % ("|".join(NUMBERS), word), sentence, re.I)
    if not m:
        return None
    t = m.group(1).lower()
    return int(t) if t.isdigit() else NUMBERS.get(t)


def note(data, bot, who, text, now=None, why="name"):
    """A player's words to this resident: a clear request — a verb of planting (or of keeping) and the thing named in the
    same sentence — the record, or None. A line not addressed to the resident (why: not name/talk) holds nothing."""
    if why not in ADDRESSED:
        return None
    now = time.time() if now is None else now
    for sentence in re.split(r"[.!?;\n]+", str(text or "")):
        plant, keep = PLANT_RX.search(sentence), KEEP_RX.search(sentence)
        if not (plant or keep):
            continue
        th = None
        for word, rx, name, what in THINGS:                 # (planting: the plantable things only)
            if re.search(word, sentence, re.I):
                th = (rx, name, what, word)
                break
        if th is None and keep and not plant:
            try:
                import deedcheck
                for word, rx, name in deedcheck.THINGS:
                    if re.search(word, sentence, re.I):
                        th = (rx, name, None, word)
                        break
            except Exception:      # noqa: BLE001
                pass
        if th is None:
            continue
        rx, name, what, word = th
        try:
            import deedcheck
            have = sum(n for c, n in deedcheck.bag(data, bot).items() if re.search(rx, c))
        except Exception:      # noqa: BLE001
            have = 0
        row = {"who": str(who or ""), "rx": rx, "name": name, "what": what, "kind": "plant" if plant else "keep",
               "n": named_count(sentence, word), "base": have, "text": str(text).strip()[:160], "t": round(now),
               "until": round(now + TTL)}
        rows = [r for r in live(load(data, bot), now) if r.get("rx") != rx]
        rows.append(row)
        save(data, bot, rows)
        return row
    return None


def kept(row, have):
    """How many of the `have` in the bag this record keeps: the count it names, else what came after the request (what the
    player gave), never what the resident carried before."""
    n = row.get("n")
    if n:
        return min(have, int(n))
    return max(0, have - int(row.get("base") or 0))


def holds(data, bot, codes, now=None):
    """{code: n} of the bag's `codes` a live errand keeps (all of what the bag has of that kind), {} when none."""
    rows = live(load(data, bot), now)
    if not rows:
        return {}
    try:
        import deedcheck
        bag = deedcheck.bag(data, bot)
    except Exception:      # noqa: BLE001
        return {}
    out = {}
    for code in codes:
        c = str(code).split(":")[-1]
        n = int(bag.get(c, 0) or 0)
        k = max([kept(r, n) for r in rows if re.search(r["rx"], c)] or [0]) if n > 0 else 0
        if k > 0:
            out[code] = k
    return out


def holder(data, bot, code, now=None):
    """The live record that keeps this code, or None (for the words «корни рогоза PlayerE держит для поручения …»)."""
    c = str(code).split(":")[-1]
    return next((r for r in live(load(data, bot), now) if re.search(r["rx"], c)), None)


def line(row):
    return "%s — для поручения %s «%s»" % (row.get("name"), row.get("who") or "игрока", str(row.get("text") or "")[:80])


def release_on(data, bot, e):
    """A task event: the planting done frees what it planted — True when a record was dropped."""
    if e.get("type") != "task" or e.get("do") != "plant" or e.get("state") != "done":
        return False
    msg = str(e.get("msg") or "")
    if not msg.startswith("planted"):
        return False
    rows = load(data, bot)
    keep = []
    for r in rows:
        loose = str(r["rx"]).replace("^", "").replace("$", "")
        if r.get("kind") == "plant" and re.search(loose, msg):
            continue
        keep.append(r)
    if len(keep) == len(rows):
        return False
    save(data, bot, keep)
    return True


def drop(data, bot, which=None):
    """The record n (1…) or all of them dropped — [records dropped]."""
    rows = live(load(data, bot))
    if not rows:
        return []
    if which is None:
        gone, keep = rows, []
    else:
        i = int(which) - 1
        if not 0 <= i < len(rows):
            return []
        gone, keep = [rows[i]], rows[:i] + rows[i + 1:]
    save(data, bot, keep)
    return gone


FIRE_AFTER = 90         # seconds after the request: the thing was given and is not in the bag — look in the fires


def deeds(ctx, rt):
    """For routine.plan: a thing kept for a player's errand that is not in the bag (a roast of the hands put it on a fire, 16.11
    «Проба» Путята) — taken out of the fire as a player takes it back (`fireout`, src/FireOut.cs): where the bot's roast
    stood last, else the village's hearth, else the fires round it."""
    import time
    now = time.time()
    for r in live(load(ctx.data, ctx.id), now):
        what = r.get("what")
        if not what or now - float(r.get("t") or 0) < FIRE_AFTER or ctx.count(r["rx"]) > 0:
            continue
        key = "errand-fireout-%s" % what.strip("-")
        argv = ["fireout", "what=" + what]
        fire = None
        try:
            import workplaces
            fire = ((workplaces.memory(ctx.data, ctx.id).get("roast") or {}).get("targets") or {}).get("firepit", {}).get("pos")
            if not fire:
                import hearthwork
                fire = hearthwork.hearth(ctx)
        except Exception:      # noqa: BLE001
            fire = None
        if fire:
            argv.append("firepit=[%d,%d,%d]" % tuple(int(v) for v in fire[:3]))
        else:
            argv.append("r=24")
        import routine
        yield routine.Deed(key, "достать из костра: %s (под поручение %s)" % (r.get("name"), r.get("who") or "игрока"), argv,
                           quiet=True, ok=r"took out of the fire",
                           fail=lambda rt_, c, msg, key=key: rt_.st["aside"].__setitem__(key, time.time() + 900))
        return


def lines(data, bot):
    return ["%d. %s" % (i + 1, line(r)) for i, r in enumerate(live(load(data, bot)))]
