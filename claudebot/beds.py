"""Whose bed is whose (no model call).

13.10 e59: the base's bots did not know their beds — they asked the player «укажи мне мою кровать», Аве's agent lay in
Клод's twice (a sleep with no bed=: the mod takes the nearest free one), Михаил had none at all and slept by the fire.
Now: a bed of its own on the board (members[N].bed), the beds of the players never given to a bot (playerBeds on the
board: the player's is in the room with the chests and the clutter), a sleep with no bed= goes to the bot's own (ctl),
and the agents have a tool to see the beds round them and take a free one (handles_home `кровать`) — not an answer
given to them, a way to find it themselves."""
import os

import ctl
import village


def _key(p):
    return tuple(int(v) for v in p[:3])


def bed_of(data, bot, board=None):
    """The bot's bed [x, y, z]: the board's, else its courier lodging (Клод), else its yard's (Аве's farmyard.json);
    None when it has none."""
    b = board if board is not None else village.load(data)
    m = (b.get("members") or {}).get(str(bot)) or {}
    if isinstance(m.get("bed"), list) and len(m["bed"]) == 3:
        return [int(v) for v in m["bed"]]
    cj = ctl.read_json(os.path.join(data, "claudebots", str(bot), "courier.json")) or {}
    bed = (cj.get("work_lodging") or {}).get("bed")
    if isinstance(bed, list) and len(bed) == 3:
        return [int(v) for v in bed]
    fy = ctl.read_json(os.path.join(data, "claudebots", str(bot), "farmyard.json")) or {}
    if isinstance(fy.get("bed"), list) and len(fy["bed"]) == 3:
        return [int(v) for v in fy["bed"]]
    return hut_bed(data, bot, b)


def hut_bed(data, bot, board):
    """A villager's bed: in its hut's plan (the builder's routine remembers the plan of every hut it built, as
    routine.hut_plan) — 13.10 Добрыня's agent said «sleep» and the mod laid him in Тихон's bed, the nearest free one."""
    if not (board.get("members") or {}).get(str(bot), {}).get("home"):
        return None
    for k in board.get("members") or {}:
        if not str(k).isdigit():            # a player member ("p:Name"): no routine, and "p:" would read as a drive
            continue
        st = ctl.read_json(os.path.join(data, "claudebots", str(k), "brain", "routine.json")) or {}
        rec = (st.get("huts") or {}).get(str(bot))
        if rec and rec.get("plan"):
            plan = ctl.read_json(os.path.join(data, "claudebots", str(k), "plans", rec["plan"] + ".json")) or {}
            head = (plan.get("bed") or {}).get("head")
            if isinstance(head, list) and len(head) == 3:
                return [int(v) for v in head]
    return None


def player_beds(board):
    """{(x, y, z): name} of the beds the players sleep in (never a bot's)."""
    return {_key(p["pos"]): p.get("who") or "игрок" for p in board.get("playerBeds") or [] if isinstance(p.get("pos"), list)}


def taken(data, board=None, names=None):
    """{(x, y, z): who} of every bed that is somebody's: the bots' (bed_of) and the players'."""
    b = board if board is not None else village.load(data)
    names = names or {int(e["id"]): e.get("name") or str(e["id"]) for e in ctl.bots_list()}
    out = dict(player_beds(b))
    for k in (b.get("members") or {}):
        try:
            bot = int(k)
        except ValueError:
            continue
        bed = bed_of(data, bot, b)
        if bed:
            out.setdefault(_key(bed), names.get(bot, str(bot)))
    return out


def head_of(code, pos):
    """A bed's head cell from one of its cells (the find order lists the head and the feet): the side in its code is
    the way it faces, the head lies the other way from the feet (base: bed-hay-feet-west 511823, head 511824; feet-north
    511733, head 511734)."""
    parts = str(code).split("-")
    if "head" in parts:
        return [int(v) for v in pos[:3]]
    side = parts[-1] if parts[-1] in ("north", "south", "east", "west") else None
    d = {"north": (0, 1), "south": (0, -1), "east": (-1, 0), "west": (1, 0)}.get(side, (0, 0))
    return [int(pos[0]) + d[0], int(pos[1]), int(pos[2]) + d[1]]


def set_bed(data, bot, name, pos):
    """The bed is the bot's now; refused when it is a player's or another bot's."""
    b = village.load(data)
    who = taken(data, b).get(_key(pos))
    if who and who != name:
        return "кровать %s — уже %s" % (" ".join(str(v) for v in pos), who)

    def fn(bb):
        m = village._member(bb, bot, name)
        m["bed"] = [int(v) for v in pos[:3]]
        village._log(bb, bot, name, "кровать: %s" % " ".join(str(v) for v in pos[:3]))
        return None
    village._change(data, fn)
    return None
