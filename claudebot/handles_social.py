"""Своё и чужое, мнение о людях — verbs of a soul (docs/soul.md «3а», 2; ownership.py, social.py, opinions.py):

  моё                                  что твоё: дом, постель, сундуки, что назвал своим
  моё здесь | at=N ['<что>']           назвать своим сундук (или угол, где стоишь), если он ничей
  чьё [здесь | at=N]                   чьё это: твоё, общее, чьё-то — словами
  отдать в общее [здесь | at=N]        своё — в общее деревни
  мнение [<имя> [±N '<за что>']]       что ты думаешь о людях; сказать своё — понемногу

Nothing here moves the body (free in bot.py); the code only knows and writes. Taking what is not one's own is not
forbidden — the body says whose it was (social.py), people see and remember.
"""
import math

import handles
from handles import Fail, handle

SOUL = ("soul",)
HERE_WORDS = ("здесь", "тут", "here", "сюда", "это")


def _me():
    e = handles.me()
    return str(e["id"]), e.get("name") or str(e["id"]), bool(e.get("female"))


def _g(fem, he, she):
    return she if fem else he


def _state():
    import ctl
    return ctl.read_json(ctl.bot_path("state")) or {}


def _here():
    pos = (_state().get("bot") or {}).get("pos")
    return [float(v) for v in pos[:3]] if isinstance(pos, list) and len(pos) >= 3 else None


def _strip_here(words):
    ws = [str(w) for w in words]
    here = any(w.lower() in HERE_WORDS for w in ws)
    return [w for w in ws if w.lower() not in HERE_WORDS], here


def _place(kv, here_word, data, bot):
    """(pos, how) of the thing meant: x= y= z= (bot.py turned at=N into them), pos=, at=N | at=взгляд, else here — the
    nearest container within a few steps, or the spot where the body stands. how: «thing» | «spot» | None (not given)."""
    if all(isinstance(kv.get(k), (int, float)) for k in ("x", "y", "z")):
        return [int(math.floor(kv[k])) for k in ("x", "y", "z")], "thing"
    p = kv.get("pos")
    if isinstance(p, list) and len(p) >= 3:
        return [int(math.floor(float(v))) for v in p[:3]], "thing"
    if p is not None:
        raise Fail("pos=x,y,z — три числа; проще at=N (номер вещи из «Сейчас») или «здесь»")
    if kv.get("at") not in (None, ""):
        import scene
        got = scene.resolve_at(data, int(bot), str(kv["at"]))
        if not got:
            raise Fail("не знаю, что это: at=%s — номер вещи из «Сейчас» или взгляд" % kv["at"])
        return [int(math.floor(float(v))) for v in list(got)[:3]], "thing"
    if not here_word:
        return None, None
    here = _here()
    if not here:
        raise Fail("тела нет в мире — не знаю, где ты")
    import ownership
    near = ownership.nearest_container(data, here, sight=_state().get("sight"))
    if near:
        return near, "thing"
    return [int(math.floor(v)) for v in here], "spot"


@handle("моё", "[здесь | at=N] ['<что>']", "что твоё (без слов); назвать своим ничей сундук или угол (здесь, at=N)",
        who=SOUL, aliases=("мое", "своё", "свое"),
        help="""Что твоё — твой дом, постель, сундуки в доме и то, что ты сам назвал своим:
  моё                          что у тебя своего
  моё at=3 'сундук для рыбы'   назвать своим третью вещь из «Сейчас» (если она ничья)
  моё здесь                    ближний сундук в паре шагов — или угол, где стоишь
Чужое и общее своим не назвать: общее делят на сходе. Своё можно отдать в общее: отдать в общее at=N.
В деревне, где всё общее, своего нет, кроме постели: вещи и сундуки — для дела, без счёта.""")
def h_mine(words, kv):
    bot, name, fem = _me()
    data = handles.data()
    import ownership
    ws, here = _strip_here(words)
    pos, how = _place(kv, here, data, bot)
    if pos is None:
        return _mine_list(data, bot)
    what = " ".join(ws).strip(" '\"")
    rec, err = ownership.claim(data, bot, name, pos, what=what or ownership.thing_words(data, pos) if how == "thing" else what or
                               "мой угол", kind="container" if how == "thing" else "spot")
    if err:
        raise Fail(err)
    try:                        # now its own: the next opening is compared with what it itself saw there (22.11: no opening here)
        import social
        social.claimed(data, bot, pos)
    except Exception:      # noqa: BLE001
        pass
    if how == "spot":
        return "Записано: этот угол — твой%s. Кто зайдёт, будет знать, чьё это место." % (" («%s»)" % what if what else "")
    noun = ownership.thing_words(data, pos)
    return "Записано: %s — %s%s." % (noun, ownership._yours(noun), " («%s»)" % what if what and what != noun else "")


def _mine_list(data, bot):
    import ownership
    import village
    b = village.load(data)
    m = (b.get("members") or {}).get(str(bot)) or {}
    if ownership._in_commune(data, bot):
        return ("В деревне «%s» всё общее: склады, сумки, инструменты, формы, руда, еда — не чьи-то, а для дела. Твоя только "
                "постель%s. Кто что взял и кто кому должен — не считают: бери, что нужно для дела, клади на склад, когда "
                "не нужно." % (village.place_name(b, m.get("village")).split("«")[-1].rstrip("»"),
                               "" if m.get("bed") else " (пока её нет)"))
    out = []
    if m.get("home"):
        out.append("дом" + (" (в деревне «%s»)" % village.place_name(b, m.get("village")).split("«")[-1].rstrip("»")
                            if m.get("village") is not None else ""))
    if m.get("bed"):
        out.append("постель")
    if (m.get("furniture") or {}).get("chest"):
        out.append("сундук в доме")
    for c in ownership.claims_of(data, bot):
        out.append(("угол: %s" if c.get("kind") == "spot" else "%s") % (c.get("what") or "вещь"))
    if not out:
        return ("Своего у тебя пока ничего: ни дома, ни постели, ни сундука. Назвать своим ничей сундук — моё at=N, свой угол — "
                "моё здесь.")
    return "Твоё: " + ", ".join(out) + "."


@handle("чьё", "[здесь | at=N]", "чьё это: твоё, общее или чьё-то (сундук, постель, дом, место)", who=SOUL,
        aliases=("чье", "чей", "чья", "чьи"))
def h_whose(words, kv):
    bot, _, _ = _me()
    data = handles.data()
    import ownership
    ws, _here_word = _strip_here(words)
    pos, how = _place(kv, True, data, bot)
    if how == "spot":
        info = ownership.owner_of(data, pos, bot)
        rel, w = ownership.relation(data, info, bot)
        if rel == "own":
            return "Ты у себя (%s)." % (info.get("why") or "твоё")
        if rel == "ours":
            return "Это место — %s." % w
        if rel == "other":
            return "Это место %s (%s)." % (w, info.get("why") or "чужое")
        return "Здесь ничьё место%s." % (" — " + info["why"][7:] if str(info.get("why") or "").startswith("ничьё, ") else "")
    return ownership.words(data, pos, bot)


@handle("отдать", "в общее [здесь | at=N]", "своё — в общее деревни (сундук, кувшин)", who=SOUL,
        help="""Своё — в общее деревни: им смогут пользоваться все, кто живёт с тобой.
  отдать в общее at=3          третью вещь из «Сейчас»
  отдать в общее здесь         ближний свой сундук
Отдать вещь человеку — give (сам, из рук в руки).""")
def h_give_common(words, kv):
    bot, name, _ = _me()
    data = handles.data()
    ws = [str(w).lower() for w in words]
    if not any(w.startswith("общ") for w in ws):
        raise Fail("отдать в общее [здесь | at=N] — своё в общее деревни; вещь человеку — give")
    import ownership
    pos, how = _place(kv, True, data, bot)
    if how == "spot":
        raise Fail("рядом нет сундука — назови, какой: отдать в общее at=N")
    rec, err = ownership.give_to_common(data, bot, name, pos)
    if err:
        raise Fail(err)
    import village
    v = village.village_of(village.load(data), rec.get("village"))
    return "Отдано в общее: %s теперь деревни «%s»." % (rec.get("what") or "это", v["name"] if v else "")


def _signed(w):
    s = str(w).strip().replace("−", "-").replace("–", "-")
    if len(s) > 1 and s[0] in "+-" and s[1:].isdigit():
        return int(s)
    return None


@handle("мнение", "[<имя> [±N '<за что>']]", "что ты думаешь о людях; своё мнение о ком-то — понемногу, за что", who=SOUL,
        aliases=("мнения",),
        help="""Твоё мнение о людях — твоё, и за что — твоими словами:
  мнение                                 о ком что думаешь
  мнение <Имя>                           что думаешь о нём (о ней) и почему
  мнение <Имя> -2 'взял рыбу из моего сундука'
  мнение <Имя> +3 'выручила дровами'
Понемногу: за раз до ±5, о одном человеке за день — до 15 в каждую сторону. Тело и само помнит простое: подарок,
удар, кражу у тебя на глазах; а извинение, прощение, обещание, доброе слово, «уважаешь ли?» — как они легли на тебя,
записываешь ты (+1…+2 доброе слово, +2…+4 искреннее извинение, +5 — правда стало легче; обида уходит постепенно).
Слова без дел поднимают отношение к игроку не выше «ровного».""")
def h_opinion(words, kv):
    bot, name, fem = _me()
    data = handles.data()
    import opinions
    if not words:
        return opinions.text_of(data, bot)
    import handles_village
    import village
    b = village.load(data)
    key, who, used = handles_village._person(b, [str(w) for w in words], data)
    if key == bot:
        raise Fail("это ты сам(а) — о себе пишут в «Я»")
    rest = [str(w) for w in words[used:]]
    delta = _signed(rest[0]) if rest else None
    if delta is None and kv.get("delta") is not None:
        delta = int(kv["delta"])
    elif delta is not None:
        rest = rest[1:]
    if delta is None:
        if rest:
            raise Fail("на сколько? мнение %s +2 '<за что>' или -2 '<за что>'" % who)
        return opinions.text_of(data, bot, key)
    why = " ".join(rest).strip(" '\"")
    capped = False
    if delta > 0 and village.is_player(key):
        # Words alone lift a player's standing no higher than «ровное» (opinions.WORDS_CEIL); further — by deeds: a gift,
        # a deal, a job done (22.11, «слова без дел — не выше ровного»).
        room = opinions.word_room(data, bot, key)
        if room < 1:
            raise Fail("словами выше не поднять: к %s у тебя уже %s. Дальше — делом: подарок, сделка, работа вместе, "
                       "и время" % (who, opinions.level(opinions.opinion(data, bot, key))))
        if delta > room:
            delta, capped = int(room), True
    try:
        d, now = opinions.change(data, bot, key, delta, why, name=who)
    except ValueError as e:
        raise Fail(str(e))
    if village.is_player(key):              # a player: the body's standing with him moves too (deals, the mod's rep)
        try:
            import ctl
            ctl.send({"do": "rep", "player": who, "delta": d, "why": why[:80]})
        except BaseException:      # noqa: BLE001 — the server down: the opinion is written all the same
            pass
    softened = 0
    if d > 0:                               # warmer to him: an old grudge about him in the memory fades a little too
        try:
            import soulmem
            softened = soulmem.soften(data, bot, who, by=1.5 if d >= 3 else 0.75)
        except Exception:      # noqa: BLE001
            softened = 0
    short = " (за раз не больше ±%d)" % opinions.STEP if abs(delta) > abs(d) else (
        " (словами выше «ровного» не поднять — дальше делами)" if capped else "")
    more = " Старая обида в памяти смягчилась." if softened else ""
    return "Записано: %s тебе — %s (%+d: %s)%s.%s" % (who, opinions.level(now), round(d), why, short, more)
