"""Indoors through a temporal storm, as a player goes (25.11 «Проба» 19:44–19:52: a heavy storm, drifters and shivers of
the nightmare kind about both villages; the residents went on with their work in the open — one even said «я в погреб,
под крышу», and its body kept carrying sticks — and died there).

A node of the survival tree (lifetree._survival), no agent's turn: while the storm the game announced is about to break
or raging (stormwatch.py, what every player is told), a resident that is not indoors (the body's own senses: the game's
room round it, Senses.cs) goes to the nearest roof it knows — its own home, its bed, a neighbour's home in its village
(in a village where all is common, a neighbour's house is open to it) — and stays there while the storm lasts (a wait of
STAY s, again and again). Nowhere to go within FAR m: it does not run about in the storm (the body fights what comes, the
death screen waits out a held spawn — SpawnCamp.cs). The storm waning or over: the node gives no deed, work goes on."""
import math

import stormwatch

FAR = 96            # m: a shelter further than this is not run to through the storm
NEAR = 2.5          # m: at the shelter
STAY = 30           # s: one wait at the shelter, again while the storm lasts


def _xyz(p):
    try:
        return [float(p[0]), float(p[1]), float(p[2])] if p and len(p) >= 3 and p[1] is not None else None
    except (TypeError, ValueError):
        return None


def shelters(ctx):
    """[(pos, words)] of the roofs it knows: its home, its bed, the homes of its village's members."""
    out = []
    try:
        board = ctx.board
        me = (board.get("members") or {}).get(str(ctx.id)) or {}
        own = _xyz(me.get("home"))
        if own:
            out.append((own, "свой дом"))
        try:
            import beds
            bed = _xyz(beds.bed_of(ctx.data, ctx.id, board))
            if bed:
                out.append((bed, "своя кровать"))
        except Exception:      # noqa: BLE001
            pass
        vid = getattr(ctx, "vid", None)
        if vid is not None:
            for k, m in (board.get("members") or {}).items():
                if k == str(ctx.id) or not isinstance(m, dict) or m.get("village") != vid:
                    continue
                h = _xyz(m.get("home"))
                if h:
                    out.append((h, "дом %s" % (m.get("name") or "соседа")))
    except Exception:      # noqa: BLE001
        return out
    return out


def nearest(ctx, here):
    best = None
    for pos, words in shelters(ctx):
        d = math.dist(here, pos)
        if d <= FAR and (best is None or d < best[0]):
            best = (d, pos, words)
    return best


def _senses(ctx):
    try:
        return (ctx.state() or {}).get("senses") or {}
    except Exception:      # noqa: BLE001
        return {}


def need(ctx):
    """The storm about to break or raging and the body not indoors (or at its shelter): True."""
    if not stormwatch.dangerous(ctx.data, ctx.id):
        return False
    b = ctx.body() or {}
    if b.get("alive") is False:
        return False
    return True


def deed(ctx, rt=None):
    """The deed «to shelter from the storm» or «stay in the shelter», or None."""
    if not need(ctx):
        return None
    import json
    R = __import__("routine")
    b = ctx.body() or {}
    here = _xyz(b.get("pos"))
    if not here:
        return None
    indoors = bool(_senses(ctx).get("indoors"))
    best = nearest(ctx, here)
    if best is None:
        if indoors:
            return R.Deed("instinct-storm-stay", "буря времени: переждать под крышей", ["wait", "sec=%d" % STAY],
                          night=True, quiet=True)
        return None                         # no roof it knows near: not run about in the storm
    d, pos, words = best
    if d <= NEAR or indoors:
        return R.Deed("instinct-storm-stay", "буря времени: переждать — %s" % words, ["wait", "sec=%d" % STAY],
                      night=True, quiet=True)
    x, y, z = (int(math.floor(v)) for v in pos)
    order = {"do": "seq", "label": "укрыться от бури", "steps": [
        {"do": "goto", "x": x, "y": y, "z": z, "near": 1.5}]}
    return R.Deed("instinct-storm-shelter", "буря времени: укрыться — %s (%d м)" % (words, int(d)),
                  ["raw", json.dumps(order, ensure_ascii=False)], night=True, quiet=True)


def urgent(ctx):
    """The storm on, the body out in it with a roof it knows near, and not walking there already: break off its order."""
    if not need(ctx):
        return False
    b = ctx.body() or {}
    task = str(b.get("task") or "")
    if "укрыться от бури" in task or task.startswith("wait"):
        return False
    if _senses(ctx).get("indoors"):
        return False
    here = _xyz(b.get("pos"))
    best = nearest(ctx, here) if here else None
    return best is not None and best[0] > NEAR
