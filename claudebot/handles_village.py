"""The community's verbs of a soul (docs/soul.md «Деревня и сход — община»). 20.10: «Итогом я хотел бы, чтобы
НПС могли организовывать свои деревни и/или встраивать в них игроков, если те захотят присоединиться или организовать
свою деревню.»

    деревня                                    моя деревня словами: зачем, кто живёт, просьбы, зов, сход, нужды
    люди [имя] | деревня люди [имя]            мои односельчане сейчас: где от меня, чем заняты и сколько без дела,
                                               сытость, инструменты, что несут (villagewatch.py — без расспросов)
    деревня очаг [здесь|pos=|at=|нет]          общий очаг деревни: где он; поставить (стоя у костра; первый — любой житель, перенос — староста) или снять —
                                               жарка (cook) и голодные идут к нему первыми
    деревня правление [староста|сам сход=N]    как живёт деревня: «староста ведёт» (его слово — слово деревни) или «каждый
                                               сам»; менять — только решением схода N (назначенное админом — только он)
    деревня все | деревня <имя>                все деревни | одна деревня (примерно где от меня)
    деревня основать '<имя>' [здесь|pos=x,y,z|at=N] '<зачем>' [основатель=Игрок]
    деревня вступить <деревня> '<почему>' [кто=Игрок]
    деревня принять <кто> ['почему'] [кто=Игрок]   деревня отказать <кто> 'почему'
    деревня позвать <кто> '<зачем>'            деревня уйти '<почему>' [дом оставить]
    деревня роль <игрок> <роль|none> 'почему'  деревня дом <игрок> [здесь|pos=|at=|нет]
    деревня изгнать <кто> '<за что>'           только по сходу: решение «изгнать <кто>…» или слово основателя/старосты,
                                               когда на сходе о нём хоть кто-то «за»
    сход | сход '<вопрос>' | сход за|против|воздержусь N 'почему' | сход решено N '<итог>' | сход снять N 'почему'

Players install nothing (no client mods): a player founds, asks in, takes in or speaks on the council through a resident
who heard them — the resident writes it with основатель= / кто= the player. A resident writes only its own will or a
player's word: another resident decides for itself. The code keeps the record (village.py) and refuses only what cannot be;
whom to take in and what the council decides — the souls'. Nothing here moves the body: these are free (bot.py's FREE).
"""
import os
import re

import handles
from handles import Fail, handle

HERE_WORDS = ("здесь", "тут", "here", "сюда")
PLAYER_NAME = re.compile(r"^[\w\-]{2,32}$")
FOUND = ("основать", "основать_деревню", "заложить", "found")
JOIN = ("вступить", "проситься", "попроситься", "join")
ACCEPT = ("принять", "accept")
REFUSE = ("отказать", "отклонить", "refuse")
INVITE = ("позвать", "пригласить", "звать", "invite")
LEAVE = ("уйти", "покинуть", "выйти", "leave")
LIST = ("все", "деревни", "list", "all")
EXILE = ("изгнать", "выгнать", "прогнать", "exile")
PEOPLE = ("люди", "жители", "народ", "people")
HEARTH = ("очаг", "костёр", "костер", "hearth")
GOVERN = ("правление", "власть", "governance")
HEARTH_SNAP = 6             # a firepit the body sees this near the named place: the hearth is that firepit


def _firepit_near(p):
    """The firepit the body sees nearest to p (its eyes: state.json sight[]), within HEARTH_SNAP, or None."""
    import ctl
    import math
    st = ctl.read_json(ctl.bot_path("state")) or {}
    best = None
    for s in st.get("sight") or []:
        q = s.get("pos") if isinstance(s, dict) else None
        if not isinstance(q, list) or len(q) < 3 or "firepit" not in str(s.get("what") or ""):
            continue
        d = math.dist([float(c) for c in q[:3]], [float(c) for c in p[:3]])
        if d <= HEARTH_SNAP and (best is None or d < best[0]):
            best = (d, q)
    return [int(round(float(c))) for c in best[1][:3]] if best else None


def _govern(v, b, data, rest, kv):
    """`деревня правление` — how the village is ruled; `деревня правление староста|сам сход=N` — the residents' choice after
    the gathering N decided it (17.11; the admin's own setting stays his)."""
    key = _me()[0]
    vid = v.place_of(b, key)
    vil = v.village_of(b, vid)
    if not vil:
        raise Fail("правление — у деревни, а ты живёшь не в ней")
    if not rest:
        mode, explicit = v.governance(b, vid)
        g = vil.get("governance") or {}
        return "правление «%s»: %s%s" % (vil["name"], v.GOVERNANCE[mode], " (назначил %s%s)" % (
            g.get("by") or "?", ", по сходу №%s" % g["council"] if g.get("council") is not None else "") if explicit
            else " (не назначено: так, как есть староста)")
    n = kv.get("сход") if kv.get("сход") not in (None, "") else kv.get("council")
    num = _number(n) if n not in (None, "") else None
    if num is None:
        raise Fail("правление решает сход: деревня правление <староста|сам> сход=N (N — решённый вопрос схода)")
    word = " ".join(str(w) for w in rest if not str(w).startswith("сход"))
    return _answer(v.govern_by_council(data, key, _me()[1], word, num))


def _hearth(b, data, rest, kv):
    """`деревня очаг` — where the village's hearth is; `деревня очаг здесь|pos=|at=` sets it (the founder or an elder,
    or anyone while the village has none of them); `деревня очаг нет` takes it off."""
    v = _v()
    key, name = _me()
    vid = v.place_of(b, key)
    if vid is None:
        raise Fail("очаг бывает у деревни, а ты живёшь не в деревне")
    vil = v.village_of(b, vid)
    words = [_norm(w) for w in rest]
    if not words and kv.get("pos") is None and kv.get("at") in (None, ""):
        h = v.hearth_of(b, vid)
        here = _here()
        return ("Очаг «%s» — %d %d %d%s (поставил(а) %s)" % (vil["name"], h[0], h[1], h[2],
                                                          ", " + v._rough(here, h) if here else "",
                                                          (vil.get("hearth") or {}).get("by") or "?") if h else
                "у «%s» очага нет: жарят у ближнего горящего костра. Поставить: деревня очаг здесь (у костра)" % vil["name"])
    ppl = v.people(b, vid)
    heads = [k for k, m in ppl.items() if str((vil.get("founded") or {}).get("who") or "") == k or v.is_elder(m)]
    # 22.11.2026: the FIRST hearth anyone may set — it is where the village already cooks; moving or taking off one that
    # stands is the head's (the head of village 1 on «Проба» was a player away for days, and the village had no hearth).
    if heads and key not in heads and v.hearth_of(b, vid):
        raise Fail("очаг деревни переносит и снимает староста (%s) — скажи ему словами" % ", ".join(v.member_name(b, k) for k in heads))
    if any(w in ("нет", "снять", "убрать", "none") for w in words):
        return _answer(v.set_hearth(data, vid, None, key, name))
    pos = _where(kv)
    if not pos or len(pos) < 3:
        raise Fail("где? деревня очаг здесь (стоя у костра), pos=x,y,z или at=N")
    pos = _firepit_near(pos) or pos
    return _answer(v.set_hearth(data, vid, pos, key, name))
STANDS_NOT = ("не",)       # «сход не знаю 5»: two words of one stand


def _v():
    import village
    return village


def _norm(s):
    return _v()._norm(s)


def _me():
    e = handles.me()
    return str(e["id"]), e.get("name") or str(e["id"])


def _bots():
    import ctl
    return [e for e in ctl.bots_list() if not e.get("removing")]


def _known_players(data, b):
    """(names of the players the server knows, whether that list is the server's own): Playerdata/playerdata.json in
    the data folder (everyone who ever came), the census's players online (stores.json), the board's player members."""
    import ctl
    names, full = set(), False
    pd = ctl.read_json(os.path.join(data, "Playerdata", "playerdata.json"))
    if isinstance(pd, list):
        full = True
        names |= {str(p.get("LastKnownPlayername")) for p in pd if isinstance(p, dict) and p.get("LastKnownPlayername")}
    st = ctl.read_json(os.path.join(data, "claudebots", "stores.json")) or {}
    names |= {str(p.get("name")) for p in st.get("players") or [] if isinstance(p, dict) and p.get("name")}
    v = _v()
    names |= {v.member_name(b, k) for k in b["members"] if v.is_player(k)}
    return names, full


def _person(b, words, data):
    """Who the words name, from their start: (key, name, words used). A bot by its name (two-word names too) or number, a
    player by a name the server knows (any spelling of case). Fail when it is nobody known."""
    v = _v()
    if not words:
        raise Fail("кого? назови по имени")
    bots = _bots()
    players, full = _known_players(data, b)
    for k in range(min(3, len(words)), 0, -1):
        phrase = " ".join(str(w) for w in words[:k]).strip().lstrip("@")
        n = _norm(phrase[len(v.PLAYER):] if v.is_player(phrase) else phrase)
        if not n:
            continue
        if n.isdigit() and k == 1:
            e = next((e for e in bots if str(e["id"]) == n), None)
            if e:
                return str(e["id"]), e.get("name") or n, 1
        same = [e for e in bots if _norm(e.get("name")) == n]
        if len(same) > 1:
            raise Fail("с именем %s несколько жителей — назови номером: %s" % (phrase, ", ".join(str(e["id"]) for e in same)))
        if same and not v.is_player(phrase):
            return str(same[0]["id"]), same[0].get("name"), k
        pl = next((p for p in players if _norm(p) == n), None)
        if pl:
            return v.player_key(pl), pl, k
    w = str(words[0]).strip().lstrip("@")
    w = w[len(v.PLAYER):] if v.is_player(w) else w
    if not full and PLAYER_NAME.match(w) and not w.isdigit():
        return v.player_key(w), w, 1        # (no list of the server's players here: a name as given)
    raise Fail("не знаю, кто это: «%s» (жители: %s%s)" % (
        " ".join(str(x) for x in words[:2]), ", ".join(e.get("name") or str(e["id"]) for e in bots[:20]),
        "; игроки: " + ", ".join(sorted(players)[:10]) if players else ""))


def _subject(kv, b, data, *keys):
    """Whose act it is: mine, or a player's whose word I write (кто=Игрок / основатель=Игрок): (key, name, by — my name
    when I write another's word, else None). Another resident is not mine to speak for."""
    me, my = _me()
    word = next((kv[k] for k in keys + ("кто", "who") if kv.get(k) not in (None, "")), None)
    if word is None:
        return me, my, None
    key, name, _ = _person(b, str(word).split(), data)
    if key == me:
        return me, my, None
    if not _v().is_player(key):
        raise Fail("%s — житель и решает сам(а); скажи ему/ей словами" % name)
    return key, name, my


def _here():
    """The body's place now [x, y, z], or None (not in the world)."""
    import ctl
    st = ctl.read_json(ctl.bot_path("state")) or {}
    pos = (st.get("bot") or {}).get("pos")
    return pos if isinstance(pos, list) and len(pos) >= 3 else None


def _where(kv):
    """A place for the verb: pos=x,y,z (or x,z), at=N (a thing of the scene, scene.py), else here."""
    if kv.get("pos") is not None:
        p = kv["pos"]
        if not isinstance(p, list) or len(p) not in (2, 3):
            raise Fail("pos=x,y,z")
        return p
    if all(isinstance(kv.get(k), (int, float)) for k in ("x", "y", "z")):     # (bot.py turned an at=N into x= y= z=)
        return [kv["x"], kv["y"], kv["z"]]
    if kv.get("at") not in (None, ""):
        try:
            import scene        # (the soul's scene: «at=3» — the third thing of «Сейчас», «at=взгляд»)
            p = scene.resolve_at(handles.data(), int(_me()[0]), str(kv["at"]))
        except ImportError:
            raise Fail("at= здесь не работает — скажи «здесь» или pos=")
        if not p:
            raise Fail("не знаю, где это: at=%s — номер вещи из «Сейчас» или взгляд" % kv["at"])
        return list(p)[:3]
    return _here()


def _village_from(b, words):
    """The village the words start with (a two-word name too, or a number): (village, words used). Fail when none."""
    v = _v()
    for k in range(min(4, len(words)), 0, -1):
        found = v.village_named(b, " ".join(str(w) for w in words[:k]))
        if found:
            return found, k
    raise Fail("какая деревня? есть: %s" % (", ".join("«%s»" % x["name"] for x in b["villages"]) or "ни одной — деревня основать …"))


def _exile_after(data, cand, name, why, info):
    """What an exile does outside the board (it was in village.exile): the claims let go, the resident told in words and
    remembering it."""
    try:
        import ownership
        ownership.release(data, cand, village=info["vid"])
    except Exception:      # noqa: BLE001 — the board is what counts; the claims are let go next time
        pass
    if _v().is_bot_key(cand):
        text = ("Тебя изгнали из деревни «%s»: %s. Так решили — %s. Ты там больше не живёшь; дом и постель там — не твои."
                % (info["vname"], why, info["ground"]))
        try:
            import social
            social.tell(data, cand, text, what="exiled", village=info["vid"], by=name)
        except Exception:      # noqa: BLE001
            pass
        try:
            import soul
            if soul.on(data, cand):
                import soulmem
                soulmem.remember(data, cand, "Меня изгнали из деревни «%s»: %s (%s)." % (info["vname"], why, info["ground"]),
                                 importance=5, kind="event")
        except Exception:      # noqa: BLE001
            pass


def _answer(res):
    state, text = res
    if state is None:
        raise Fail(text)
    return text


@handle("деревня", "[основать|вступить|принять|отказать|позвать|уйти|все|<имя>] …",
        "моя деревня словами; основать свою, проситься в другую, принять, отказать, позвать, уйти (и за игрока: кто=Имя)",
        aliases=("community", "община", "поселение"),
        help=__doc__.split("\n\n")[1])
def h_village(words, kv):
    v = _v()
    data = handles.data()
    b = v.load(data)
    sub = _norm(words[0]) if words else ""
    rest = list(words[1:])
    if not sub:
        key, _, _ = _subject(kv, b, data)
        return "\n".join(v.community_text(data, key, here=_here()))
    if sub in PEOPLE:
        return h_people(rest, kv)
    if sub in HEARTH:
        return _hearth(b, data, rest, kv)
    if sub in GOVERN:
        return _govern(v, b, data, rest, kv)
    if sub in LIST:
        here = _here()
        names = v.bot_names(data)
        return "\n".join(v.village_words(b, x, names, here) for x in b["villages"]) or "деревень нет — основать: деревня основать …"
    if sub in FOUND:
        key, who, by = _subject(kv, b, data, "основатель", "founder")
        ws = [w for w in rest if _norm(w) not in HERE_WORDS]
        if not ws:
            raise Fail("деревня основать '<имя>' здесь '<зачем>'")
        pos = _where(kv)
        vid, err = v.found(data, ws[0], pos, " ".join(str(w) for w in ws[1:]), key, who, by=by)
        if err:
            raise Fail(err)
        return "деревня «%s» основана, %s — её первый житель; сход, просьбы и зов — её, принимать новых будут живущие в ней" % (
            ws[0], who)
    if sub in JOIN:
        key, who, by = _subject(kv, b, data)
        vil, used = _village_from(b, rest)
        return _answer(v.ask_join(data, key, who, vil["id"], " ".join(str(w) for w in rest[used:]), by=by))
    if sub in ACCEPT + REFUSE + INVITE:
        key, who, by = _subject(kv, b, data)
        cand, cname, used = _person(b, rest, data)
        if cand == key:
            raise Fail("это ты сам(а)")
        why = " ".join(str(w) for w in rest[used:])
        if sub in ACCEPT:
            return _answer(v.accept(data, key, who, cand, cname, why, by=by))
        if sub in REFUSE:
            return _answer(v.refuse(data, key, who, cand, cname, why, by=by))
        return _answer(v.invite(data, key, who, cand, cname, why, by=by))
    if sub in LEAVE:
        key, who, by = _subject(kv, b, data)
        text = " ".join(str(w) for w in rest)
        n = _norm(text)
        drop = any(p in n for p in ("дом оставить", "оставить дом", "оставляю дом", "дом оставляю", "без дома"))
        for p in ("дом оставить", "оставить дом", "оставляю дом", "дом оставляю", "без дома"):
            text = re.sub(p, "", text, flags=re.I)
        return _answer(v.leave(data, key, who, text.strip(" ,;.-"), drop_home=drop, by=by))
    if sub in EXILE:
        key, who, by = _subject(kv, b, data)
        cand, cname, used = _person(b, rest, data)
        if cand == key:
            raise Fail("себя не изгоняют — уйти можно самому: деревня уйти 'почему'")
        return _answer(v.exile(data, key, who, cand, cname, " ".join(str(w) for w in rest[used:]), by=by,
                               after=_exile_after))
    if sub in ("роль", "кем"):
        # (no roles since 28.11: a player's words of who he is, as he asked them written; a resident writes its own —
        # calling '<слова>')
        cand, cname, used = _person(b, rest, data)
        if not v.is_player(cand):
            raise Fail("ролей нет; кем себя считает житель — его собственные слова: calling '<слова>' (он сам)")
        if len(rest) <= used:
            raise Fail("деревня кем %s '<кем себя считает, его словами>' (или «-» — стереть)" % cname)
        text = " ".join(str(w) for w in rest[used:]).strip()
        return _answer(v.set_player(data, cand, _me()[1], calling="" if text.lower() in v.NO_CALLING else text))
    if sub == "дом":
        cand, cname, used = _person(b, rest, data)
        if not v.is_player(cand):
            raise Fail("свой дом житель записывает сам: home x,y,z")
        none = any(_norm(w) in ("нет", "none", "снять") for w in rest[used:])
        pos = None if none else _where(kv)
        if not none and not pos:
            raise Fail("где? здесь (у меня), pos=x,y,z или at=N")
        if pos is not None and len(pos) < 3:
            raise Fail("дом — точка x,y,z")
        return _answer(v.set_player(data, cand, _me()[1], home=pos))
    vil, _ = _village_from(b, words)
    return v.village_words(b, vil, v.bot_names(data), _here())


@handle("люди", "[имя]", "мои односельчане сейчас: где, чем заняты и сколько без дела, сытость, инструменты, что несут",
        aliases=("жители",),
        help="""люди — по строке на каждого жителя твоей деревни, как их видно со стороны (23.10, лаборатория «к железу»:
старосте не нужно расспрашивать каждого): где от тебя, занятие или что делает тело сейчас и сколько стоит без дела,
последний приказ, сытость (и «на исходе от голода»), инструменты и корзина, что несёт, есть ли готовая еда.
люди <имя> — один житель. Голодающего староста слышит и сам: «X голодает» приходит ему новостью.""")
def h_people(words, kv):
    import villagewatch
    name = " ".join(str(w) for w in words).strip() or kv.get("кто") or ""
    return "\n".join(villagewatch.people_lines(handles.data(), _me()[0], name))


def _number(w):
    m = re.fullmatch(r"[№#Nn]?\s*(\d+)", str(w).strip())
    return int(m.group(1)) if m else None


@handle("сход", "[за|против|воздержусь N 'почему' | решено N '<итог>' | снять N | '<вопрос>']",
        "сход деревни: открытые вопросы; поднять вопрос; сказать своё; записать решение (и за игрока: кто=Имя)",
        aliases=("council", "совет"),
        help="""Сход — у деревни, решают живущие в ней (жители и игроки):
  сход                              открытые вопросы, кто что сказал, кто молчит
  сход 'Строить ли общую избу?'     поднять вопрос (номер — в ответе)
  сход за 12 'почему'               сказать своё: за, против или воздержусь (не знаю)
  сход решено 12 'строим у площади' итог, когда договорились (поднявший — когда угодно, другие — когда кто-то высказался)
  сход снять 12 'почему'            снять свой вопрос
За игрока, который сказал это тебе словами: кто=Имя. Из решения само ничего не делается: постройка — village project add …""")
def h_council(words, kv):
    v = _v()
    data = handles.data()
    b = v.load(data)
    key, who, by = _subject(kv, b, data)
    if not words:
        return "\n".join(v.council_text(data, key))
    ws = [str(w) for w in words]
    if _norm(ws[0]) in STANDS_NOT and len(ws) > 1:
        ws = [ws[0] + " " + ws[1]] + ws[2:]
    first = _norm(ws[0])
    if first in v.STANDS or first.replace(" ", "_") in v.STANDS:
        n = _number(ws[1]) if len(ws) > 1 else None
        if n is not None:
            return _answer(v.council_say(data, key, who, n, first, " ".join(ws[2:]), by=by))
    if first in ("решено", "решили", "итог", "decided") and len(ws) > 1 and _number(ws[1]) is not None:
        return _answer(v.council_decide(data, key, who, _number(ws[1]), " ".join(ws[2:]), by=by))
    if first in ("снять", "убрать", "drop") and len(ws) > 1 and _number(ws[1]) is not None:
        return _answer(v.council_drop(data, key, who, _number(ws[1]), " ".join(ws[2:]), by=by))
    n, text = v.council_open(data, key, who, " ".join(ws), by=by)
    if n is None:
        raise Fail(text)
    return text


@handle("заявки", "[отдано N [сколько]]", "заявки деревни: кто просит что, для какой постройки и где; сколько у тебя; закрыть отданное",
        aliases=("requests",),
        help="""заявки — просьбы жителей деревни к соседям (доска): чья заявка, что просят и сколько, для какой постройки и где она
стоит, сколько этого у тебя в сумке.
  заявки                 список; под чужой заявкой, что у тебя есть, — готовая строка `give player=<кто> list=<вещь>:<сколько>`
  заявки отдано N [k]    после итога give: закрыть заявку N на отданное (k — сколько; без k — по событиям: сколько ушло просившему
                         за последний час). Не отдавал — «нельзя»
Своя заявка и вещь по ней уже у тебя (сам сделал, сам собрал) — отдавать некому: неси на свою стройку (место — в строке), заявку
сними — `need done N`.""")
def h_wants(words, kv):
    import ctl
    import wantsview
    data = handles.data()
    me = handles.me()
    bid = me["id"]
    st = ctl.read_json(ctl.bot_path("state")) or {}
    ws = [str(w) for w in words]
    if not ws:
        return wantsview.listing(data, bid, st)
    if _norm(ws[0]) not in ("отдано", "отдал", "отдала", "done") or len(ws) < 2 or not ws[1].lstrip("№#").isdigit():
        raise Fail("заявки — список; заявки отдано N [сколько] — закрыть отданное")
    wid = int(ws[1].lstrip("№#"))
    w = next((w for w, _v_ in _v().open_wants(data, bid) if w.get("id") == wid), None)
    if w is None:
        raise Fail("заявки №%s нет (или уже закрыта): `заявки` — список" % wid)
    if str(w.get("for")) == str(bid):
        raise Fail("это твоя заявка: отдавать некому; снимается она так: `need done %s`" % wid)
    gives = wantsview.gives_to(data, bid, w)
    if not gives:
        raise Fail("новой отдачи %s — %s в твоих событиях нет (после заявки, итогом done, ещё не учтённой): give player=… list=…, "
                   "дождись итога" % (w.get("name"), w.get("item")))
    cap = int(ws[2]) if len(ws) > 2 and ws[2].isdigit() else int(w.get("n") or 0)
    left, counted = min(cap, int(w.get("n") or 0)), 0
    for eid, n in gives:                                    # (each give is counted once: its id goes to the want's receipts)
        k = min(n, left)
        if k <= 0:
            break
        err = _v().settle_want(data, wid, k, by=me.get("name"), giver=bid, receipt=eid)
        if err:
            raise Fail(str(err))
        left -= k
        counted += k
    if not counted:
        raise Fail("заявка №%s: считать нечего" % wid)
    return "заявка №%s: учтено %d — %s ×%d осталось" % (wid, counted, w.get("item"), max(0, int(w.get("n") or 0) - counted))
