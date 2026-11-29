"""Метки на карте игрока (22.10 eng-metki: «научить НПС обмениваться данными с игроком и делать ему отметки на
карте… как торговцы дают карты с отметками»): житель ставит игроку метку места из своей памяти (находки руды, свои места,
то, что видел на чужой карте), читает его метки по его просьбе и запоминает их, убирает свои. Тело — приказ `mark`
(src/MapMarks.cs): метки настоящие, игрок правит и удаляет их сам; не в игре — лягут на карту при входе; дважды одну не ставит.

brain/mapmarks.json — {"seen": {игрок: [{"title", "icon", "pos", "by", "t"}]}}: что житель видел на картах игроков."""
import re
import time

import handles
from handles import handle, Fail
import ctl

HELP = '''Метки на карте игрока — как карта торговца: место ложится игроку на карту мира (значок, цвет, подпись).
Ставь только когда игрок попросил или согласился; скажи ему, что поставил. Метка — его: он может её удалить или поправить.
Игрок не в игре — метка ляжет на карту, когда он зайдёт. Одну и ту же метку дважды не ставлю.
  метка <игрок> <что>                поставить место из памяти: серебро / медь / олово… (свои находки руды и общие),
                                     #155 (находка по номеру), имя своего места (кузня, дом…), имя метки, что видела у игрока
  метка <игрок> x y z 'подпись'     поставить точку; значок= цвет= (кирка, щуп, дом, пещера, торговец, руины, транслокатор,
                                     ягоды, грибы, сад, склад, звезда… ; серебро, золото, медь, красный, синий… или #rrggbb)
  метка <игрок> здесь 'подпись'     там, где стою
  метки <игрок> [слово]              посмотреть метки игрока (только по его просьбе) и запомнить их себе
  метка мои <игрок>                  что из моих меток у него на карте (и что ждёт его входа)
  метка убрать <игрок> <слово|всё>  снять свои метки с его карты (чужие и его собственные не трогаю)
Несколько находок одного металла — ставлю до трёх (n= больше). Игрок может закрыть свою карту от жителей: /npcmarks off.'''

METALS = [("серебр", "silver", "Серебро"), ("золот", "gold", "Золото"), ("мед", "copper", "Медь"), ("мёд", "copper", "Медь"),
          ("олов", "tin", "Олово"), ("свин", "lead", "Свинец"), ("желез", "iron", "Железо"), ("цинк", "zinc", "Цинк"),
          ("висмут", "bismuth", "Висмут"), ("никел", "nickel", "Никель"), ("титан", "titanium", "Титан"),
          ("хром", "chromium", "Хром"), ("уран", "uranium", "Уран"), ("кобальт", "cobalt", "Кобальт")]
RU_METAL = {code: ru for _, code, ru in METALS}
COLOR = {"silver": "silver", "gold": "gold", "copper": "copper", "tin": "tin", "lead": "lead", "iron": "iron"}
ICONS = [("кузн", "gear"), ("мастерск", "gear"), ("мельн", "gear"), ("дом", "home"), ("изб", "home"), ("баз", "home"),
         ("склад", "vessel"), ("кладов", "vessel"), ("погреб", "vessel"), ("сундук", "vessel"), ("шахт", "pick"), ("руд", "pick"),
         ("жил", "pick"), ("карьер", "rocks"), ("глин", "rocks"), ("пещер", "cave"), ("торгов", "trader"), ("руин", "ruins"),
         ("транслок", "spiral"), ("портал", "spiral"), ("ягод", "berries"), ("куст", "berries"), ("гриб", "mushroom"),
         ("сад", "apple"), ("огород", "turnip"), ("поле", "grain"), ("пчел", "bee"), ("пчёл", "bee"), ("лес", "tree")]
SEEN_MAX = 60


def _seen_path():
    import os
    return os.path.join(handles.bot_dir(), "brain", "mapmarks.json")


def _seen():
    return handles.read_json(_seen_path(), {}) or {}


def _send(order, wait=20):
    try:
        oid = ctl.send(order)
    except ValueError as e:
        raise Fail(str(e))
    path = ctl.bot_path("events")
    _, offset = ctl.read_events(path)
    offset = max(0, offset - 20000)
    t0 = time.time()
    while time.time() - t0 < wait:
        events, _ = ctl.read_events(path, offset)
        for e in events:
            if e.get("id") == oid and e.get("state") in ("done", "ok", "failed", "stopped"):
                if e.get("state") not in ("done", "ok"):
                    raise Fail((e.get("msg") or "не вышло")[:400])
                return e.get("msg") or "готово"
        time.sleep(0.4)
    return "приказ %s ещё идёт; итог придёт событием" % oid


def _icon(name, kv):
    if kv.get("значок") or kv.get("icon"):
        return str(kv.get("значок") or kv.get("icon"))
    n = str(name).lower()
    for stem, icon in ICONS:
        if stem in n:
            return icon
    if any(_metal(w) for w in n.split()):
        return "pick"
    return "star1"


def _metal(word):
    w = str(word).lower().replace("ё", "е")
    for stem, code, _ in METALS:
        if w.startswith(stem.replace("ё", "е")) or w == code:
            return code
    return None


def _finds():
    import os
    d = ctl.read_json(os.path.join(handles.data(), "claudebots", "finds.json")) or {}
    return [f for f in d.get("finds") or [] if f.get("spots")]


def _find_title(f):
    ru = RU_METAL.get(f.get("metal"), f.get("ore") or "Руда")
    return "%s (%s, находка #%s)" % (ru, f.get("by") or "житель", f.get("id"))


def _mark_find(to, f, kv):
    x, y, z = f["spots"][0][:3]
    return _send(dict(do="mark", to=to, x=x, y=y, z=z, title=kv.get("title") or _find_title(f),
                      icon=kv.get("значок") or kv.get("icon") or "pick",
                      color=kv.get("цвет") or kv.get("color") or COLOR.get(f.get("metal"), "white")))


def _numbers(words):
    nums = []
    for w in words:
        try:
            nums.append(float(str(w).replace(",", ".")))
        except ValueError:
            pass
    return nums


def _text(words, skip):
    """The caption: what is left of the words once the player, numbers and the keyword are taken."""
    rest = [str(w) for w in words if str(w) not in skip and not re.fullmatch(r"-?\d+([.,]\d+)?", str(w))]
    return " ".join(rest).strip(" '\"")


@handle("метка", "<игрок> <что|x y z 'подпись'|здесь> | мои <игрок> | убрать <игрок> <слово|всё>",
        "поставить игроку метку на карту из своей памяти (руда, места), снять свои", aliases=("отметь", "отметить", "метку"),
        help=HELP)
def h_mark(words, kv):
    if not words or str(words[0]).lower() in ("помощь", "help", "как"):
        return HELP
    act = str(words[0]).lower()
    if act in ("мои", "убрать", "снять", "удалить"):
        if len(words) < 2:
            raise Fail("чью карту? метка %s <игрок>" % act)
        to = str(words[1])
        if act == "мои":
            return _send(dict(do="mark", act="mine", to=to))
        what = " ".join(str(w) for w in words[2:]).strip(" '\"")
        if not what and kv.get("title") is None:
            raise Fail("какую? метка убрать <игрок> <слово из подписи> (или «всё» — все мои)")
        if what.lower() in ("всё", "все", "all"):
            return _send(dict(do="mark", act="remove", to=to, all=True))
        return _send(dict(do="mark", act="remove", to=to, title=kv.get("title") or what))
    to = str(words[0])
    rest = [str(w) for w in words[1:]]
    if not rest and not kv:
        raise Fail("что отметить? метка %s серебро | #155 | кузня | x y z 'подпись' | здесь 'подпись'" % to)
    title = kv.get("title") or kv.get("подпись")
    nums = _numbers(rest)
    if rest and rest[0].lower() in ("здесь", "тут"):
        cap = title or _text(rest[1:], set())
        if not cap:
            raise Fail("подпись? метка %s здесь 'что тут'" % to)
        return _send(dict(do="mark", to=to, here=True, title=cap, icon=_icon(cap, kv), color=kv.get("цвет") or kv.get("color") or ""))
    if len(nums) >= 2:
        cap = title or _text(rest, set())
        if not cap:
            raise Fail("подпись? метка %s x y z 'что там'" % to)
        x, y, z = (nums[0], nums[1], nums[2]) if len(nums) >= 3 else (nums[0], None, nums[1])
        order = dict(do="mark", to=to, x=x, z=z, title=cap, icon=_icon(cap, kv), color=kv.get("цвет") or kv.get("color") or "")
        if y is not None:
            order["y"] = y
        return _send(order)
    what = " ".join(rest).strip(" '\"")
    w0 = rest[0].lower() if rest else ""
    # a find by its number
    m = None
    if w0[:1] in ("#", "№"):
        m = re.fullmatch(r"[#№](\d+)", w0)
    elif w0 == "находка" and len(rest) > 1:
        m = re.fullmatch(r"[#№]?(\d+)", rest[1])
    if m:
        fid = int(m.group(1))
        for f in _finds():
            if f.get("id") == fid:
                return _mark_find(to, f, kv)
        raise Fail("находки #%d нет в общей памяти (finds)" % fid)
    # ore of a metal: own finds first, then the others'; not the dug-out ones
    metal = _metal(w0) if w0 else None
    if metal:
        me = handles.me().get("name")
        fs = [f for f in _finds() if f.get("metal") == metal and f.get("state") not in ("dug", "gone", "empty")]
        if not fs:
            raise Fail("не знаю находок: %s — ни своих, ни в общей памяти (finds)" % RU_METAL.get(metal, metal))
        fs.sort(key=lambda f: (f.get("by") != me, -(f.get("t") or 0)))
        n = int(kv.get("n") or 3)
        out = [_mark_find(to, f, kv) for f in fs[:n]]
        more = len(fs) - n
        return "\n".join(out) + ("\nещё %d таких находок — n=%d, чтобы поставить больше" % (more, len(fs)) if more > 0 else "")
    # an own place
    import places
    pos = places.find(handles.data(), handles.me()["id"], what)
    if pos:
        cap = title or "%s (%s)" % (what[:1].upper() + what[1:], handles.me().get("name"))
        return _send(dict(do="mark", to=to, x=pos[0], y=pos[1], z=pos[2], title=cap, icon=_icon(what, kv),
                          color=kv.get("цвет") or kv.get("color") or ""))
    # a mark seen on a player's map
    key = what.lower()
    for owner, rows in (_seen().get("seen") or {}).items():
        for r in rows:
            if key and key in (r.get("title") or "").lower():
                x, y, z = r["pos"]
                return _send(dict(do="mark", to=to, x=x, y=y, z=z, title=title or r["title"], icon=r.get("icon") or "star1",
                                  color=kv.get("цвет") or kv.get("color") or ""))
    raise Fail("не помню места «%s»: ни находки руды (серебро, медь… или #номер), ни своего места (место <имя> x y z), "
               "ни метки с карты игрока (метки <игрок>). Или дай x y z 'подпись'." % what)


@handle("метки", "<игрок> [слово]", "посмотреть метки на карте игрока (по его просьбе) и запомнить их",
        help=HELP)
def h_marks(words, kv):
    if not words:
        raise Fail("чьи? метки <игрок> [слово] — только когда игрок сам попросил посмотреть его карту")
    to = str(words[0])
    q = " ".join(str(w) for w in words[1:]).strip(" '\"") or kv.get("q") or ""
    order = dict(do="mark", act="read", to=to)
    if q:
        order["q"] = q
    msg = _send(order)
    rows = []
    for line in msg.splitlines():
        m = re.match(r"«(.*)» (\S+) at (-?\d+) (-?\d+) (-?\d+)(?: \(map [^)]*\))?(?: — set by (.+))?$", line.strip())
        if m:
            rows.append(dict(title=m.group(1), icon=m.group(2), pos=[int(m.group(3)), int(m.group(4)), int(m.group(5))],
                             by=m.group(6) or to, t=round(time.time())))
    if rows:
        seen = _seen()
        have = seen.setdefault("seen", {}).setdefault(to, [])
        for r in rows:
            have[:] = [h for h in have if not (h["title"] == r["title"] and h["pos"] == r["pos"])]
            have.append(r)
        del have[:-SEEN_MAX]
        handles.write_json(_seen_path(), seen)
        msg += "\n(запомнила: %d — поставить другому игроку: метка <игрок> <слово из подписи>)" % len(rows)
    return msg

