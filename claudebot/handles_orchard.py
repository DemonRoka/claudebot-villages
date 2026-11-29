"""Сад: fruit trees and orchard zones for the residents' agents (orchardwork.py keeps them by code; the mod's `orchard`
does the work as a player would — src/Orchard.cs)."""
import math
import time

import handles
from handles import handle, Fail
import ctl

HELP = '''Плодовые деревья (яблони, груши, вишни, персики…) живут не как обычные: растут годами понемногу и плодоносят раз
в год. Сезонные деревья зимой стоят в покое без листьев и должны набрать холод (≈250 ч при 2–5 °C и ниже), потом в
тепле (15 °C) цветут ≈4 дня, ≈2–3 недели завязи, спелые плоды держатся ≈9–12 дней — потом опадают. Вечнозелёные (олива,
апельсин, манго…) цветут в своё время года. Сильный мороз (≈−20…−28 °C) губит дерево; закрытая стеклянная комната +5 °C.
Плоды висят на каждой ветке и листве кроны (не на стволе): каждую держат рукой ≈1,2 с. С земли достаётся почти вся крона.
Размножение: ветку срубают ТОПОРОМ (нож ветку не берёт) — выпадает черенок этого сорта; черенок сажают в почву (приживается
≈4 из 10 при первом тёплом шаге роста, от 12 °C), или прививают на обрубок боковой ветки (≈6 из 10; сезонное только к
сезонному). Деревья в рядах через 5 блоков.
  сад                       сады посёлка: деревья, что спелое, черенки, свободные места
  сад осмотр [ID]           подойти и осмотреть деревья сада (по умолчанию — ближний, что ты ведёшь)
  сад собрать [ID]          собрать все спелые плоды, до которых достать с земли
  сад черенки [ID] [n=3]    срубить топором концы веток на черенки (дерево сохраняет две боковые ветки, у молодого — верхушку)
  сад посадить [ID] [n=]    посадить черенки из сумки на свободные места рядов
  сад привить [ID] [вид=pear]  привить черенок на обрубок боковой ветки
  сад убрать [ID]           выкопать засохшие черенки (дают дрова), место освобождается
  сад заложить [имя="…"] [размер=13]   найти ровное место с почвой у посёлка и завести там зону-сад (ты её ведёшь)
  сад отметить x,z [r=8] [имя="…"]     завести зону-сад вокруг найденных деревьев (дикий сад)
  сад настроить ID [посадка=да|нет] [шаг=5]
Найти деревья: «где яблоня», «где плодовые деревья». Распорядок сам осматривает сады посёлка, собирает спелое, убирает
плоды на склад, весной и летом досаживает пустые места черенками (своими, со склада или с деревьев сада).'''


def _board():
    import village
    return village.load(handles.data())


def _place(board=None):
    import village
    return village.place_of(board or _board(), int(handles.me()["id"]))


def _zones_here():
    import orchardwork
    place = _place()
    return [z for z in orchardwork.orchard_zones(handles.data()) if z.get("place") == place]


def _pick_zone(words):
    """The zone named (ID or a word of its name), else the nearest one this bot keeps, else the nearest of its place."""
    import orchardwork
    here = _zones_here()
    if not here:
        raise Fail("в посёлке нет ни одного сада (зоны «Сад»): заведи — «сад заложить» или «сад отметить x,z»")
    if words:
        w = " ".join(str(x) for x in words).lower()
        for z in here:
            if z["id"] == w or w in z["name"].lower():
                return z
        raise Fail("сада «%s» нет; сады посёлка: %s" % (w, ", ".join("%s «%s»" % (z["id"], z["name"]) for z in here)))
    me = int(handles.me()["id"])
    st = ctl.read_json(ctl.bot_path("state")) or {}
    pos = (st.get("bot") or {}).get("pos") or [0, 0, 0]
    board = _board()
    mine = [z for z in here if orchardwork.keeper(board, z) == me] or here
    return min(mine, key=lambda z: math.dist(pos[::2], orchardwork.centre(z["boxes"][0])[::2]))


def _await(oid, timeout=90):
    """The mod's answer to an order of this bot (done/failed), or None after timeout."""
    path = ctl.bot_path("events")
    _, offset = ctl.read_events(path)
    offset = max(0, offset - 20000)
    t0 = time.time()
    while time.time() - t0 < timeout:
        events, offset2 = ctl.read_events(path, offset)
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


@handle("сад", "[осмотр|собрать|черенки|посадить|привить|убрать|заложить|отметить|настроить|помощь] [ID] …",
        "плодовые деревья и сады посёлка: осмотр, сбор плодов, черенки, посадка, новые сады-зоны", aliases=("сады",),
        help=HELP, body=True)
def h_orchard(words, kv):
    import orchardwork
    import zones
    data = handles.data()
    act = str(words[0]).lower() if words else "список"
    rest = words[1:]
    if act in ("помощь", "help", "как"):
        return HELP
    if act in ("список", "сады", "list"):
        here = _zones_here()
        if not here:
            return "садов (зон «Сад») в посёлке нет. Деревья ищи: «где плодовые деревья»; завести сад — «сад заложить» или «сад отметить x,z»."
        board = _board()
        lines = []
        for z in here:
            k = orchardwork.keeper(board, z)
            lines.append(orchardwork.summary(data, z) + "; ведёт: " + (handles.entry_of(k)["name"] if k else "никто"))
        return "\n".join(lines)
    if act in ("заложить", "новый", "завести"):
        board = _board()
        place = _place(board)
        c = orchardwork.place_centre(board, place)
        if not c:
            raise Fail("не знаю, где центр посёлка")
        size = int(kv.get("размер", 13))
        size = max(7, min(31, size))
        oid = _send({"do": "orchard", "act": "site", "x": int(c[0]), "z": int(c[1]), "w": size, "d": size, "rmin": 16,
                     "rmax": 120, "avoid": orchardwork.site_avoid(data, board, place)})
        e = _await(oid, 120)
        if not e:
            raise Fail("поиск места не ответил за 2 минуты; итог придёт событием %s" % oid)
        msg = e.get("msg") or ""
        if e.get("state") not in ("done", "ok") or not msg.startswith("site "):
            raise Fail("места под сад не нашлось: " + msg[:200])
        box = [int(v) for v in msg.split()[1].split(",")]
        zid, n = orchardwork.new_id(data, place)
        name = str(kv.get("имя") or "Сад %d" % n)
        zones.define(data, zid, name, "orchard", [box], place=place, source=dict(orchard="founded", by=int(handles.me()["id"])))
        _set(data, zid, plant=True, assigned=int(handles.me()["id"]))
        zones.request(data, zid)
        return ("сад «%s» заведён: зона %s, %s; ряды через 5 блоков. Его веду я: распорядок осмотрит место, а весной и летом "
                "будет сажать черенки (их нужно добыть топором с плодовых деревьев: «где плодовые деревья»)." % (name, zid, msg[5:]))
    if act in ("отметить", "дикий"):
        if not rest:
            raise Fail("сад отметить x,z [r=8] — где деревья")
        p = ctl.convert(str(rest[0]))
        if not isinstance(p, list) or len(p) not in (2, 3):
            raise Fail("место — x,z или x,y,z")
        r = max(4, min(24, int(kv.get("r", 8))))
        order = {"do": "orchard", "act": "look", "x": p[0], "z": p[-1], "r": r}
        if len(p) == 3:
            order["y"] = p[1]
        oid = _send(order)
        e = _await(oid, 180)
        if not e:
            raise Fail("осмотр не ответил за 3 минуты; итог придёт событием %s" % oid)
        look = orchardwork.parse_look(e.get("msg"))
        if e.get("state") not in ("done", "ok") or not look:
            raise Fail("не вышло осмотреть: " + (e.get("msg") or "")[:200])
        if not look["trees"] and not look["cuttings"]:
            raise Fail("плодовых деревьев там нет (в %d блоках от %s)" % (r, rest[0]))
        place = _place()
        zid, n = orchardwork.new_id(data, place)
        name = str(kv.get("имя") or "Сад у %d %d" % (p[0], p[-1]))
        zones.define(data, zid, name, "orchard", [look["box"]], place=place, source=dict(orchard="marked", by=int(handles.me()["id"])))
        _set(data, zid, plant=False)
        m = orchardwork.memory(data, zid)
        m.update(look=look, lookAt=time.time())
        orchardwork.save(data, zid, m)
        return "сад «%s» отмечен: зона %s, деревьев %d (%s), спелых веток %d. Распорядок будет собирать плоды; сажать здесь не будет (сад настроить %s посадка=да)." % (
            name, zid, look["trees"], look["kinds"] or "—", look["ripeParts"], zid)
    if act in ("настроить", "настройка"):
        z = _pick_zone(rest)
        if (z.get("orchard") or {}).get("byOwner"):
            raise Fail("порядок в саду «%s» задал хозяин (%s) — менять его может только он" % (
                z["name"], orchardwork.rules_text(z)))
        plant = kv.get("посадка")
        cut = kv.get("черенки")
        gap = kv.get("шаг")
        keep = kv.get("оставлять")
        yes = ("да", "yes", "true", "1", "вкл")
        _set(data, z["id"], plant=None if plant is None else str(plant).lower() in yes,
             cut=None if cut is None else str(cut).lower() in yes,
             gap=None if gap is None else max(3, min(9, int(gap))), keep=None if keep is None else max(0, min(32, int(keep))))
        return "сад %s: %s" % (z["id"], orchardwork.settings(zones.get(data, z["id"])))
    z = _pick_zone(rest)
    box = z["boxes"][0]
    verbs = {"осмотр": "look", "осмотреть": "look", "собрать": "pick", "сбор": "pick", "черенки": "cut", "срезать": "cut",
             "посадить": "plant", "посадка": "plant", "привить": "graft", "прививка": "graft", "убрать": "clear"}
    if act not in verbs:
        raise Fail("смотри «help сад»")
    cfg = orchardwork.settings(z)
    # The orchard's owner said what may be done there (19.10 the player about the base's: only pick, cut nothing).
    if verbs[act] in ("cut", "graft") and not cfg["cut"]:
        raise Fail("в саду «%s» ветки не режут и черенков не берут — так велел хозяин; здесь только собирают плоды (сад собрать)" % z["name"])
    if verbs[act] == "plant" and not cfg["plant"]:
        raise Fail("в саду «%s» не сажают — так велел хозяин; здесь только собирают плоды (сад собрать)" % z["name"])
    order = {"do": "orchard", "act": verbs[act], "box": box, "zone": z["id"]}
    if verbs[act] in ("cut", "plant", "graft") and kv.get("n") is not None:
        order["n"] = int(kv["n"])
    if verbs[act] == "cut":
        order.setdefault("n", 3)
    if verbs[act] in ("plant", "graft") and kv.get("вид"):
        order["type"] = str(kv["вид"])
    if verbs[act] == "plant":
        m = orchardwork.memory(data, z["id"])
        look = m.get("look")
        order["gap"] = cfg["gap"]
        if look:
            _, (ox, oz) = orchardwork.free_places(box, look, cfg["gap"])
            order.update(ox=ox, oz=oz)
    oid = _send(order)
    return "начато: %s в саду «%s» (%s); итог придёт событием %s" % (act, z["name"], z["id"], oid)


def _set(data, zid, plant=None, gap=None, keep=None, assigned=None, cut=None):
    """The orchard's own knobs on its zone record (zones.define keeps them across a redrawing)."""
    import zones
    with zones._lock(data):
        r = zones.registry(data)
        z = r["zones"][zid]
        o = dict(z.get("orchard") or {})
        if plant is not None:
            o["plant"] = bool(plant)
        if cut is not None:
            o["cut"] = bool(cut)
        if gap is not None:
            o["gap"] = int(gap)
        if keep is not None:
            o["keep"] = int(keep)
        z["orchard"] = o
        if assigned is not None:
            z["assignedBot"] = int(assigned)
        z["updated"] = time.time()
        zones._write(data, r)
