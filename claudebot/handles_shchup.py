"""«щуп» — the prospecting pick in node mode at the wall by the body, as a player hits the rock beside him with the pick
set to «узел» (30.10 Железный Брод №15: the agent had no word for it — `prospect mode=node` is the old stone scouting,
«разведка породы не задана», and `minesample` wants a block: the elder's own at the block under the feet — «never sample
below own feet»). No arguments: the rock beside the body at the feet or the head (the four sides), the pick from the bag;
the readings in words: what ore lies within the server's node radius and how much (never where: the game's own)."""
import json
import jsonio
import math
import os
import re

from handles import handle, Fail

AMOUNT_RU = {"trace": "следы", "small": "мало", "medium": "средне", "large": "много", "verylarge": "очень много",
             "huge": "огромно"}
ROCK = re.compile(r"^(rock|ore|crystalizedore|halite)-")     # what the pick reads (Prospecting.cs: propickable, natural)
SIDES = ((1, 0), (-1, 0), (0, 1), (0, -1))
WAIT = 90                   # seconds for the probe (the mod's own limit: a hit of 60 s at most)


def _names():
    names = jsonio.read(os.path.join(os.path.dirname(os.path.abspath(__file__)), "mineral_names.json"), {}, kind=dict)
    return {v: k for k, v in names.items()}


def pick_of(body):
    """The carried prospecting pick's words («prospectingpick-copper 23/150»), or None: in the bag or a hand."""
    hands = body.get("hands") or {}
    for h in (hands.get("right"), hands.get("left")):
        if str(h or "").startswith("prospectingpick-"):
            return str(h)
    for i in body.get("bag") or []:
        if str(i.get("code") or "").startswith("prospectingpick-"):
            return "%s %s/%s" % (i["code"], i.get("dur", "?"), i.get("durMax", "?"))
    return None


def cells_of(text):
    """{(x, y, z): code} of an `inspect` answer («512054 106 513904: rock-claystone …»)."""
    out = {}
    for line in str(text or "").splitlines():
        m = re.match(r"\s*(-?\d+) (-?\d+) (-?\d+): ([\w:-]+)", line)
        if m:
            out[(int(m.group(1)), int(m.group(2)), int(m.group(3)))] = m.group(4).split(":")[-1]
    return out


def wall(pos, ask):
    """The rock beside the body to hit: [x, y, z] and its code — the head's level first (the face at the eyes), then the
    feet's; None when none of the four sides is rock (in the open, by soil only). ask(order) → (state, text)."""
    fx, fy, fz = int(math.floor(pos[0])), int(math.floor(pos[1] + .01)), int(math.floor(pos[2]))
    seen = {}
    for dx, dz in SIDES:
        st, text = ask({"do": "inspect", "x": fx + dx + .5, "y": fy, "z": fz + dz + .5})
        if st:
            seen.update(cells_of(text))
    for dy in (1, 0):
        for dx, dz in SIDES:
            code = seen.get((fx + dx, fy + dy, fz + dz))
            if code and ROCK.match(code):
                return [fx + dx, fy + dy, fz + dz], code
    return None


def words(res, names=None):
    """The node reading in words: «в 6 блоках: касситерит — мало, кварц — следы», or that there is none."""
    names = _names() if names is None else names
    rows = res.get("readings") or []
    r = res.get("radius", "?")
    if not rows:
        return "в %s блоках вокруг руды нет" % r
    order = sorted(rows, key=lambda x: -list(AMOUNT_RU).index(x.get("amount")) if x.get("amount") in AMOUNT_RU else 0)
    return "в %s блоках вокруг: %s" % (r, ", ".join("%s — %s" % (names.get(x.get("ore"), x.get("ore")),
                                                                AMOUNT_RU.get(x.get("amount"), x.get("amount")))
                                                    for x in order))


@handle("щуп", "", "щуп узлом в стену рядом: какая руда вокруг и сколько",
        aliases=("щупнуть", "узел", "probe"), body=True)
def shchup(words_, kv):
    """Щуп в режиме «узел» — в камень стены рядом с тобой, как игрок: сам берёт камень сбоку на уровне головы или ног,
    щуп из сумки. Ответ — какая руда лежит в радиусе узла (у сервера — 6 блоков) и сколько её, без места блоков.
    Ищешь жилу — щупай в шахте, на ступенях, через несколько уровней: показание растёт — руда ближе. Нет щупа — «нужен
    щуп» (`хочу медный щуп да`). Каждая проба стоит щупу 2 прочности."""
    import macros
    body = (macros.state() or {}).get("bot") or {}
    pos = body.get("pos")
    if not pos:
        raise Fail("не знаю, где я: тело не в мире")
    pick = pick_of(body)
    if not pick:
        raise Fail("нужен щуп: ни в руке, ни в сумке его нет — `хочу медный щуп да` (со склада, у соседа или отлить)")
    hit = wall(pos, lambda o: macros.ask(o, 10))
    if not hit:
        raise Fail("рядом нет камня для щупа: с четырёх сторон на уровне ног и головы — не камень (земля, воздух). "
                   "Встань у каменной стены (в шахте — на ступени у стенки) и щупай снова")
    cell, code = hit
    st, msg = macros.ask({"do": "minesample", "mode": "node", "pos": cell}, WAIT)
    if st is None:
        raise Fail("щуп не ответил за %d с" % WAIT)
    if not str(msg).startswith("prospect "):
        raise Fail("щуп в %s (%d %d %d) не вышел: %s" % (code, cell[0], cell[1], cell[2], str(msg)[:200]))
    try:
        res = json.loads(msg[len("prospect "):])
    except ValueError:
        res = {}
    return "Щуп узлом в %s у %d %d %d: %s" % (code, cell[0], cell[1], cell[2], words(res))
