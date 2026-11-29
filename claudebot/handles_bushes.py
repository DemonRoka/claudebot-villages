"""Ягодные кусты для агентов жителей (19.10 «Инженер 3», этап 1 ягодника): память кустов (bushes.py) и работа телом —
осмотр как игрок и сбор спелых ягод в сумку (приказ `bush`, src/Bushes.cs). Этап 2 («Инженер 2»): черенок ножом с
лучших, посадка черенков, удобрение посаженных, поиск — сходить к кустам, известным лишь издали, и прочесть их качества."""
import re
import time

import handles
from handles import handle, Fail
import ctl

HELP = '''Ягодные кусты: голубика, клюква, морошка, клубника, малина, ежевика, смородина (чёрная, красная, белая),
красивоплодник. Дикие растут сами; посаженные — из черенков. Куст растёт так: молодой → взрослый → цветёт (≈4 игр. дня)
→ ягоды зреют (≈9) → спелые (держатся ≈9, потом опадают) → снова взрослый. Ниже −5 °C (смородина −2) засыпает до
тепла (15 °C, смородина 12). Ягод с куста ≈5–6 (клубника и морошка ≈3), больше у здорового: бесплодный — 0, чахнет — ½,
здоровый — 1, урожайный — ×1,5. Здоровье дикого случайно; посаженного — по питанию почвы под ним (её надо удобрять).
Качества куста (видно вблизи, переходят к черенку): обильный/скудный урожай ±15%, крепкие/слабые корни, толстая/тонкая
кожура (спелые висят дольше/меньше), плотные/редкие грозди. Черенок режут НОЖОМ раз в год с куста. Ягоды портятся за
2 игр. дня (клюква за 4): сразу в пресс (32 ягоды → 10 л сока), в погреб или съесть.
Черенок: созревший куст в посаженный превращается за 2–4 месяца; черенок, не посаженный за ≈15 дней, засыхает в палку.
Посаженный куст здоров, пока сыта почва под ним (N P K: ниже 10 — бесплодный, ниже 30 — чахнет, от 80 — урожайный):
удобряй компостом, костной мукой, селитрой, поташем.
  кусты [вид]               что помнят жители: сколько каких, где ближний, что спело, лучшие для черенков, посадки
  кусты лучшие [вид]        кусты с лучшими качествами (с них брать черенки)
  кусты где <вид>           ближние известные кусты этого вида
  ягоды искать [вид] [r=300] [близко=6]  сходить к кустам, известным лишь издали, и прочесть их качества (поиск лучших)
  ягоды осмотр [вид] [r=48] [близко=4]   посмотреть отсюда; к ближним, кого не смотрели, подойти и прочесть (качества)
  ягоды собрать [вид] [n=8] [r=24]       собрать спелые ягоды с кустов на виду, в сумку
  ягоды черенок [вид] [n=1] [любой]      срезать ножом черенок с лучших известных кустов (раз в год с куста)
  ягоды посадить [вид] [n=] [x z] [r=4] [gap=2]   посадить черенки из сумки на почву (здесь или у x z), рядами
  ягоды удобрить [компост|костная мука|селитра|поташ] [n=1] [r=16]   удобрить почву под посаженными кустами
Найти новые: «где ягоды», «где голубика», «где смородина» — или пойти туда, где не был, и «ягоды осмотр».'''

FERT_RU = [(("компост",), "compost"), (("кост", "мук"), "bonemeal"), (("селитр",), "saltpeter"), (("поташ",), "potash")]


def _pos():
    st = ctl.read_json(ctl.bot_path("state")) or {}
    return (st.get("bot") or {}).get("pos")


def _await(oid, timeout):
    path = ctl.bot_path("events")
    _, offset = ctl.read_events(path)
    offset = max(0, offset - 20000)
    t0 = time.time()
    while time.time() - t0 < timeout:
        events, _ = ctl.read_events(path, offset)
        for e in events:
            if e.get("id") == oid and e.get("state") in ("done", "ok", "failed", "stopped"):
                return e
        time.sleep(0.5)
    return None


def _send(order):
    try:
        return ctl.send(order)
    except ValueError as e:
        raise Fail(str(e))


def _types(words):
    import bushes
    types, _ = bushes.types_of(words)
    return types


def _ints(words):
    out = []
    for w in words:
        if re.fullmatch(r"-?\d+", str(w)):
            out.append(int(w))
    return out


def _ended(e, oid, what):
    """The body's answer, or that it goes on (a long walk)."""
    if not e:
        return None, "%s ещё идёт (иду, работаю); итог придёт событием %s, память кустов обновится при следующем «кусты»." % (what, oid)
    if e.get("state") not in ("done", "ok"):
        raise Fail("не вышло: " + (e.get("msg") or "")[:300])
    return e, None


@handle("кусты", "[вид] | лучшие [вид] | где <вид> | помощь",
        "ягодные кусты, что помнят жители: сколько каких и где, что спело, с каких брать черенки (качества)",
        aliases=("ягодник",), help=HELP)
def h_bushes(words, kv):
    import bushes
    data = handles.data()
    act = str(words[0]).lower() if words else ""
    if act in ("помощь", "help", "как"):
        return HELP
    m = bushes.sync(data)
    pos = _pos()
    if act in ("лучшие", "лучший", "черенки"):
        types = _types(words[1:])
        top = bushes.best(m, types or None, pos, int(kv.get("n", 5)))
        if not top:
            return ("кустов, осмотренных вблизи%s, в памяти нет — качества видно только подойдя: «ягоды осмотр близко=6» там, "
                    "где растут." % (" (%s)" % ", ".join(bushes.TYPE_RU[t] for t in types) if types else ""))
        return "Лучшие для черенков (качества переходят к черенку):\n" + "\n".join(
            "%d) %s" % (i, bushes.line(b, pos)) for i, b in enumerate(top, 1))
    if act in ("где", "ближние", "ближний"):
        types = _types(words[1:])
        rows = bushes.nearby(m, pos, None, types or None)[:int(kv.get("n", 6))]
        if not rows:
            return bushes.summary(m, pos, types or None)
        return "\n".join("%d) %s" % (i, bushes.line(b, pos)) for i, b in enumerate(rows, 1))
    if act in ("искать", "найти", "поиск"):
        far = bushes.unread(m, pos, _types(words[1:]) or None, 300)
        return ("сходить к кустам и прочесть их — работа телом: «ягоды искать%s» (известных лишь издали в 300 м: %d)." % (
            "".join(" " + str(w) for w in words[1:]), len(far)))
    return bushes.summary(m, pos, _types(words) or None)


def _search(m, pos, words, kv):
    """To the nearest bushes known only from afar: walk there and read them close, as a player goes to look."""
    import bushes
    types = _types(words)
    r = max(16, min(800, int(kv.get("r", 300))))
    close = max(1, min(12, int(kv.get("близко", kv.get("close", 6)))))
    far = bushes.unread(m, pos, types or None, r)
    if not far:
        return ("кустов%s, известных лишь издали, в %d м в памяти нет. Новые ищи «где ягоды» (или «где голубика»…) в местах, где не "
                "был, — или иди туда (scout) и «ягоды осмотр»." % (" (%s)" % ", ".join(bushes.TYPE_RU[t] for t in types) if types else "", r))
    data = handles.data()
    no_way = []
    e = None
    for rec in far[:3]:
        goal = rec["pos"]
        order = {"do": "bush", "act": "look", "pos": goal, "r": 32, "close": close,
                 "known": bushes.known_cells(m, goal, 40), "skip": bushes.read_recently(m, goal, 40)}
        if types:
            order["type"] = types
        oid = _send(order)
        e = _await(oid, 120 + 40 * close)
        if e and e.get("state") not in ("done", "ok") and "could not get to" in (e.get("msg") or ""):
            # no way there (a ravine, over water): remembered, and the next one is tried
            bushes.mark_no_way(data, goal)
            no_way.append(goal)
            continue
        break
    if no_way and goal in no_way:
        return ("пути нет к ближним кустам (%s): они в овраге или за водой — запомнил, следующий поиск пойдёт к другим "
                "(снова «ягоды искать»)." % ", ".join("%d %d %d" % tuple(g) for g in no_way))
    e, going = _ended(e, oid, "поиск: иду к кустам у %d %d %d" % tuple(goal))
    if going:
        return going
    m = bushes.sync(data)
    rows = [row for row in (e.get("bushes") or {}).get("rows") or [] if row.get("close") and not row.get("cutting")]
    out = ["Сходил к кустам у %d %d %d, прочёл вблизи %d (неосмотренных в памяти ещё %d)%s." % (
        goal[0], goal[1], goal[2], len(rows), max(0, len(bushes.unread(m, pos, types or None, r))),
        "; пути нет к " + ", ".join("%d %d %d" % tuple(g) for g in no_way) if no_way else "")]
    for i, row in enumerate(rows[:8], 1):
        rec = m["bushes"].get(bushes._key(row["pos"]))
        if rec:
            out.append("%d) %s" % (i, bushes.line(rec, None)))
    top = bushes.best(m, types or None, pos, 3)
    if top:
        out.append("Лучшие для черенков сейчас: " + " | ".join(bushes.line(b, pos) for b in top))
    return "\n".join(out)


@handle("ягоды", "осмотр [вид] [r=48] [близко=4] | собрать [вид] [n=8] [r=24] | черенок [вид] [n=1] | посадить [вид] [x z] | искать [вид] | "
        "удобрить [компост…]",
        "ягодные кусты телом, как игрок: осмотреть и прочесть качества, собрать ягоды, черенок ножом с лучших, посадить, удобрить",
        help=HELP, body=True)
def h_berries(words, kv):
    import bushes
    data = handles.data()
    act = str(words[0]).lower() if words else "осмотр"
    rest = words[1:]
    if act in ("помощь", "help", "как"):
        return HELP
    types = _types(rest)
    pos = _pos()
    if act in ("собрать", "сбор", "собери"):
        order = {"do": "bush", "act": "pick", "n": max(1, min(64, int(kv.get("n", 8)))),
                 "r": max(4, min(48, int(kv.get("r", 24))))}
        if types:
            order["type"] = types
        oid = _send(order)
        return ("начато: собираю спелые ягоды%s с кустов на виду в сумку; итог придёт событием %s. Ягоды портятся за 2 игр. "
                "дня — сразу в пресс, в погреб или в еду." % (" (%s)" % ", ".join(bushes.TYPE_RU[t] for t in types) if types else "", oid))
    if act in ("черенок", "черенки", "срезать", "cut"):
        return _cut(bushes.sync(data), pos, rest, kv)
    if act in ("посадить", "посади", "сажать", "plant"):
        return _plant(pos, rest, kv)
    if act in ("удобрить", "удобри", "подкормить", "feed"):
        return _feed(rest, kv)
    if act in ("искать", "найти", "поиск"):
        return _search(bushes.sync(data), pos, rest, kv)
    if act not in ("осмотр", "осмотреть", "посмотреть", "look"):
        raise Fail("смотри «help ягоды»")
    r = max(8, min(64, int(kv.get("r", 48))))
    close = max(0, min(12, int(kv.get("близко", kv.get("close", 4)))))
    m = bushes.sync(data)
    order = {"do": "bush", "act": "look", "r": r, "close": close}
    if pos:
        order["known"] = bushes.known_cells(m, pos, r + 8)
        order["skip"] = bushes.read_recently(m, pos, r + 8)
    if types:
        order["type"] = types
    oid = _send(order)
    e = _await(oid, 60 + 40 * close)
    if not e:
        return "осмотр ещё идёт (подхожу к кустам); итог придёт событием %s, память обновится при следующем «кусты»." % oid
    if e.get("state") not in ("done", "ok"):
        raise Fail("не вышло осмотреть: " + (e.get("msg") or "")[:200])
    m = bushes.sync(data)
    rep = e.get("bushes") or {}
    rows = rep.get("rows") or []
    if not rows:
        note = (e.get("msg") or "").splitlines()[-1:]
        return "кустов на виду нет (в %d м)%s. Иди туда, где не был, и посмотри снова (или «где ягоды»)." % (
            r, "; " + bushes.ru_rest(note[0]) if note and "sky" not in note[0] else "")
    kinds = {}
    bush_rows = [row for row in rows if not row.get("cutting")]
    for row in bush_rows:
        k = kinds.setdefault(row["type"], [0, 0])
        k[0] += 1
        k[1] += row.get("stage") == "ripe"
    near = [m["bushes"][bushes._key(row["pos"])] for row in rows if bushes._key(row["pos"]) in m["bushes"]][:8]
    planted = len(rows) - len(bush_rows)
    out = ["Вижу кустов: %d — %s; вблизи прочёл %d%s%s." % (
        len(bush_rows), "; ".join("%s %d%s" % (bushes.TYPE_RU.get(t, t), v[0], ", спелых %d" % v[1] if v[1] else "") for t, v in kinds.items()),
        sum(1 for row in bush_rows if row.get("close")), ", пропало %d" % len(rep["gone"]) if rep.get("gone") else "",
        "; посаженных черенков %d" % planted if planted else "")]
    out += ["%d) %s" % (i, bushes.line(b, pos)) for i, b in enumerate(near, 1)]
    if len(rows) > len(near):
        out.append("…и ещё %d (кусты — память, кусты лучшие — для черенков)" % (len(rows) - len(near)))
    return "\n".join(out)


def _cut(m, pos, rest, kv):
    """A cutting with a knife from the best known bushes a cutting can be taken from now; none known — from those in sight."""
    import bushes
    types = _types(rest)
    n = max(1, min(8, int(kv.get("n", 1))))
    cands = bushes.cut_candidates(m, types or None, pos, n + 2, r=200)
    if "любой" not in [str(w).lower() for w in rest]:
        cands = [b for b in cands if (bushes.score(b) or 0) >= 0]
    order = {"do": "bush", "act": "cut", "n": n}
    if cands:
        order["cells"] = [b["pos"] for b in cands]
    if types:
        order["type"] = types
    oid = _send(order)
    e, going = _ended(_await(oid, 90 + 60 * n), oid, "черенок: иду к %s" % (
        "лучшим кустам (%s)" % "; ".join("%d %d %d" % tuple(b["pos"]) for b in cands) if cands else "кустам на виду"))
    if going:
        return going
    bushes.sync(handles.data())
    return ("срезал: %s\nЧеренок сохнет за ≈15 игр. дней — посади его: «ягоды посадить» (на почву, не на грядку)." %
            bushes.ru_rest(e.get("msg") or ""))


def _plant(pos, rest, kv):
    import bushes
    types = _types(rest)
    order = {"do": "bush", "act": "plant", "gap": max(1, min(8, int(kv.get("gap", 2)))), "r": max(1, min(16, int(kv.get("r", 4))))}
    if kv.get("n"):
        order["n"] = max(1, min(64, int(kv["n"])))
    xz = _ints(rest)
    if "x" in kv and "z" in kv:
        xz = [int(kv["x"]), int(kv["z"])]
    if len(xz) >= 2:
        order["x"], order["z"] = xz[0], xz[-1]             # the body finds the ground there
    if types:
        order["type"] = types
    oid = _send(order)
    e, going = _ended(_await(oid, 150), oid, "посадка")
    if going:
        return going
    bushes.sync(handles.data())
    return "посадил: %s" % (e.get("msg") or "")


def _feed(rest, kv):
    import bushes
    low = " ".join(str(w).lower() for w in rest)
    what = next((code for stems, code in FERT_RU if all(s in low for s in stems)), None)
    order = {"do": "bush", "act": "feed", "n": max(1, min(4, int(kv.get("n", 1)))), "r": max(4, min(32, int(kv.get("r", 16))))}
    if what:
        order["what"] = what
    oid = _send(order)
    e, going = _ended(_await(oid, 150), oid, "удобрение")
    if going:
        return going
    bushes.sync(handles.data())
    return "удобрил: %s" % (e.get("msg") or "")
