"""Ездовые звери для жителей (22.10 eng-olen: «ездить на приручённых ездовых оленях так же, как игрок, уметь
навешивать на него снаряжение… запоминать, чей олень»): память зверей (mounts.py) и тело — приказ `ride` (src/Riding.cs):
осмотр как игрок, седло и уздечка из сумки, сесть, ехать к точке (где зверь не пройдёт — слезть, дальше пешком), слезть,
вернуть туда, откуда взял."""
import re
import time

import handles
from handles import handle, Fail
import ctl

HELP = '''Ездовые звери: ручной лось (tameddeer — приручённый, взрослый). Дикий не ездовой; полуручной не объезжен (сбрасывает).
Ехать можно только в СЕДЛЕ (без седла игра не пускает), поворачивает только с УЗДЕЧКОЙ. Седло, уздечка, перемётные сумки —
вещи (hoovedwearables-…): делает кожевник, продают торговцы. Медальон на морде — знак хозяина-игрока: его надевает и снимает
только хозяин. Верхом лось бежит втрое быстрее пешего (рысь, галоп), сам выбирает дорогу как зверь: обходит обрывы и воду,
шагает на уступы; дверей не открывает и в узкий проход не лезет — там житель слезает, оставляет его и идёт пешком.
Чей зверь: игрока — по медальону (видно при осмотре); житель может назвать ничьего своим («олень мой»). Своего — бери.
Игрока (админа и других) — можно брать для дальней дороги, но ПОМНИ, чей: верни, откуда взял («олень вернуть»), или
скажи хозяину, где оставил. Хозяин против — тело само не сядет. Зверь сам помнит, кто его взял, откуда и где оставили.
  олени                         что помнят жители: номер, чей, где видели, снаряжение, кто взял и откуда
  олень осмотр [r=48]           посмотреть вокруг (вид, чей, снаряжение, здоровье, можно ли ехать)
  олень найти [номер]           сходить туда, где его оставили/видели, и осмотреться
  олень что-куда                что игра вешает на лося, место за местом (с вещами игры)
  олень надеть <что> [место] [№]   надеть из сумки (седло, уздечка, попона, сумки, фонарь, лук, фальшион, котелок, скатка…)
  олень снять <что|место> [№]   снять в сумку (сумки — только пустые)
  олень сумки [№]               что в перемётных сумках
  олень положить <что|всё> [N] [№]   из своей сумки в перемётные (как в сундук)
  олень взять <что|всё> [N] [№]      из перемётных в свою сумку
  верхом x z | x y z [№]        сесть и ехать туда (ближе 24 м — пешком); у цели слезает, зверь остаётся там
  олень вернуть [№]             отвести туда, откуда взяли, и оставить (привязанного брали — привяжет к тому же столбу)
  олень отвязать [№] | олень привязать [№]   снять с верёвки (верёвка в сумку) / привязать к столбу или забору рядом
  олень мой [№] | олень не мой [№]   назвать ничьего своим (для жителей)
Номер зверя — «№998053» (из осмотра). Вблизи осмотр показывает все места на нём: что надето, что свободно, что туда идёт,
и что из твоей сумки куда подходит. Места: голова (уздечка), морда (украшение-медальон — только хозяин), шея (фонарь),
спина (седло), под седлом (попона), круп (скатка-постель или второе седло), бок сзади (перемётные сумки, 16–20 ячеек),
правый и левый бок спереди (котелок/горшок, одноручное оружие, фальшион, лук), три места для темпоральных шестерней.
Своё место назови словом: «олень надеть лук левый» (или slot=frontleftside).'''

# Russian names of the places on an elk (rideableaccessories wearableSlots codes).
# A stem matches a word's start; a word in `whole` only the whole word («шея», not «шестерня»).
PLACES = [(("голов",), "head"), (("морд",), "face"), (("спин",), "middleback"), (("круп",), "lowerback"),
          (("прав",), "frontrightside"), (("лев",), "frontleftside")]
WHOLE = {"шея": "neck", "шею": "neck", "шее": "neck", "под": "middlebackunder", "подседлом": "middlebackunder",
         "сзади": "lowerbackside", "зад": "lowerback"}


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


def _number(words, kv):
    """The mount's number: mount=/номер=, «№12»/«#12», or a bare number of 4 digits and more (entity numbers are big;
    a count of things is small)."""
    for k in ("mount", "номер"):
        if kv.get(k) is not None:
            return str(kv[k]).lstrip("№#")
    for w in words:
        s = str(w)
        if s[:1] in "№#" and re.fullmatch(r"\d+", s[1:]):
            return s[1:]
        if re.fullmatch(r"\d{4,}", s):
            return s
    return None


def _place(words, kv):
    if kv.get("slot") or kv.get("место"):
        return str(kv.get("slot") or kv.get("место"))
    for w in words:
        s = str(w).lower()
        if s in [p[1].lower() for p in PLACES] + [v.lower() for v in WHOLE.values()]:
            return s
        if s in WHOLE:
            return WHOLE[s]
        for stems, code in PLACES:
            if any(s.startswith(st) for st in stems):
                return code
    return None


def _what(words):
    """The thing named: the first word that is no number and no place (the body knows gear words: седло, лук, попона…)."""
    for w in words:
        s = str(w)
        if s[:1] in "№#" or re.fullmatch(r"\d+", s) or _place([s], {}):
            continue
        if s.lower() in ("всё", "все", "all"):
            return "all"
        return s
    return None


def _count(words, kv):
    if kv.get("n") is not None:
        return int(kv["n"])
    for w in words:
        if re.fullmatch(r"\d{1,3}", str(w)):
            return int(w)
    return None


def _body(order, timeout, what):
    oid = _send(order)
    e = _await(oid, timeout)
    if not e:
        return "%s ещё идёт; итог придёт событием %s." % (what, oid)
    if e.get("state") not in ("done", "ok"):
        raise Fail("не вышло: " + (e.get("msg") or "")[:400])
    return e.get("msg") or "готово"


@handle("олени", "[помощь]", "ездовые звери, что помнят жители: номер, чей, где видели, снаряжение, кто взял и откуда",
        aliases=("лоси", "ездовые"), help=HELP)
def h_mounts(words, kv):
    import mounts
    if words and str(words[0]).lower() in ("помощь", "help", "как"):
        return HELP
    m = mounts.sync(handles.data())
    return mounts.summary(m, _pos(), handles.me().get("name"))


@handle("олень", "осмотр | найти | что-куда | надеть <что> [место] | снять <что> | сумки | положить|взять <что> [N] | отвязать | привязать | вернуть | мой [№]",
        "ручной лось как игрок: осмотреть, найти, снаряжение по местам надеть/снять, перемётные сумки как сундук, вернуть хозяину на место", aliases=("лось",),
        help=HELP, body=True)
def h_mount(words, kv):
    import mounts
    act = str(words[0]).lower() if words else "осмотр"
    rest = words[1:]
    n = _number(rest, kv)
    order = {"do": "ride"}
    if n:
        order["mount"] = n
    if act in ("помощь", "help", "как"):
        return HELP
    if act in ("осмотр", "смотреть", "look"):
        order.update(act="look", r=int(kv.get("r", 48)))
        return _body(order, 60, "осмотр")
    if act in ("найти", "искать", "где"):
        m = mounts.sync(handles.data())
        rows = [r for r in mounts.nearest(m, _pos()) if not n or str(r.get("id")) == n]
        if not rows:
            raise Fail("такого зверя в памяти нет: «олень осмотр» там, где он может быть")
        rec = rows[0]
        at = rec.get("leftAt") or rec.get("pos")
        order.update(act="look", pos=[at[0], at[1], at[2]])
        order.pop("mount", None)
        return _body(order, 240, "поиск")
    if act in ("что-куда", "чтокуда", "снаряжение", "kit", "места"):
        order.update(act="kit")
        return _body(order, 60, "")
    if act in ("надеть", "надень", "повесить", "equip"):
        g, place = _what(rest), _place(rest, kv)
        if not g:
            raise Fail("что надеть: седло, уздечка, попона, сумки, фонарь, лук, фальшион… («олень осмотр» вблизи — что из сумки куда)")
        order.update(act="equip", what=g)
        if place:
            order["slot"] = place
        return _body(order, 120, "снаряжение")
    if act in ("снять", "сними", "unequip"):
        g, place = _what(rest), _place(rest, kv)
        order.update(act="unequip", what=g or "")
        if place:
            order["slot"] = place
        return _body(order, 120, "снаряжение")
    if act in ("отвязать", "отвяжи", "untie"):
        order.update(act="untie")
        return _body(order, 120, "верёвка")
    if act in ("привязать", "привяжи", "tie"):
        order.update(act="tie")
        return _body(order, 120, "верёвка")
    if act in ("сумки", "bags"):
        order.update(act="bags")
        return _body(order, 120, "сумки")
    if act in ("положить", "положи", "put", "взять", "возьми", "take"):
        g = _what(rest)
        if not g:
            raise Fail("что: «олень положить кремень 10» или «олень взять всё»")
        if g != "all" and re.search("[а-яё]", g.lower()):
            # a kept thing by its Russian name, as the stores read it (seewords.item_code: «кремень» → flint)
            import seewords
            c = seewords.item_code([g])
            if c and not c.startswith("~"):
                g = c.lstrip("=").rstrip("-")
        order.update(act="bags", **{("put" if act in ("положить", "положи", "put") else "take"): g})
        c = _count(rest, kv)
        if c:
            order["n"] = c
        return _body(order, 120, "сумки")
    if act in ("вернуть", "верни", "back"):
        if not n:
            me = handles.me().get("name")
            m = mounts.sync(handles.data())
            back = mounts.mine_to_return(m, me) or [r for r in mounts.nearest(m, _pos()) if r.get("takenBy") == me]
            if not back:
                raise Fail("какого? номер (олени — список); взятых тобой и не возвращённых в памяти нет")
            order["mount"] = str(back[0]["id"])
        order.update(act="back")
        return _body(order, 300, "возврат")
    if act in ("мой", "claim"):
        order.update(act="claim")
        return _body(order, 60, "")
    if act == "не" and rest and str(rest[0]).lower() == "мой":
        order.update(act="release")
        n = _number(rest[1:], kv)
        if n:
            order["mount"] = n
        return _body(order, 60, "")
    raise Fail("олень осмотр | найти | надеть … | снять … | вернуть | мой — help олени")


@handle("верхом", "x z | x y z [№]", "сесть на ручного лося (рядом, в седле) и ехать к точке; у цели слезает, зверь остаётся там",
        aliases=("ехать",), help=HELP, body=True)
def h_ride(words, kv):
    nums = [str(w).strip(",") for w in words]
    coords = [float(x) for x in nums if re.fullmatch(r"-?\d+(\.\d+)?", x)]
    n = kv.get("mount") or kv.get("номер")
    mark = [str(w) for w in words if str(w).startswith(("№", "#"))]
    if mark:
        n = mark[0].lstrip("№#")
    if len(coords) == 2:
        order = {"do": "ride", "act": "to", "x": coords[0], "z": coords[1]}
    elif len(coords) >= 3:
        order = {"do": "ride", "act": "to", "pos": coords[:3]}
    else:
        raise Fail("куда: верхом x z (или x y z), зверь — №номер")
    if n:
        order["mount"] = str(n)
    return _body(order, 300, "поездка")
