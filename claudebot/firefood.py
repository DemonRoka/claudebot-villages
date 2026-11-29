"""Готовое на брошенных кострах (16.11 «Проба», Зарево: «очень много костров с неснятым жареным мясом»).

Жарка, которую оборвал новый приказ («roast stopped: replaced by order»), перезапуск сервера («interrupted: the server
restarted») или полная сумка («my bag is full»), оставляла готовые куски в выходе костра: огонь дожаривал вход, а кусок за
куском ложился в выход — на костре у склада за сутки 13 штук. Никто их не снимал: запас еды считает склады и сумки, а не
костры. Игрок, проходя мимо, снимает готовое из окошка костра и несёт в погреб.

Глаза жителя (Eyes.cs) называют потухший костёр с готовым в выходе: sight[] — what «firepit-…», extra «done <код> x<n>»
(горящий не называют — у него свой повар). Дело — любой житель рядом (40 м), у кого есть место в сумке: `fireclear x y z what=<код>` —
`fireout done=true` (снять только выход, чужое и своё: вход не трогает, полную сумку не роняет на землю) и еду в штуках —
на склад (в сумке свои запасы остаются: keep). Готовый горшок с едой несут в сумке — подаёт его повар (`serve`).
Одно дело на костёр сразу (claim); не снял (кто-то у костра, сумка полна) — костёр на время откладывается.

    nodes(ctx, rt) → [(важность, routine.Deed)]
"""
import math
import re
import time

NEAR = 40               # a resident this near a fire takes the food off it
IMP = 7.1               # a short chore like the compost's (compost.IMP_CHORE): above the occupation's next step, which else always goes first
AGAIN = 600             # a fire that would not be cleared (someone at it, the bag full): not again for so long
SOON = 90               # after a clearing: the eyes' next look shows the fire empty; not before
DONE_RX = re.compile(r"^done (\S+) x(\d+)$")
KEY = "firefood-%d-%d-%d"


def fires(ctx):
    """{(x, y, z): (code, n)} of the fires the village's eyes report with finished food in the output, unlit."""
    out = {}
    for r in ctx.residents():
        for s in (ctx.state(r) or {}).get("sight") or []:
            p = s.get("pos")
            if not p or not str(s.get("what") or "").startswith("firepit"):
                continue
            m = DONE_RX.match(str(s.get("extra") or ""))
            if m:
                out[tuple(int(v) for v in p[:3])] = (m.group(1), int(m.group(2)))
    return out


def _aside(rt, key):
    return rt is not None and (rt.st.get("aside") or {}).get(key, 0) > time.time()


def _set_aside(rt, key, sec):
    rt.st.setdefault("aside", {})[key] = time.time() + sec


def nodes(ctx, rt):
    """(importance, Deed): the nearest fire with finished food in its output, cleared."""
    if rt is None:
        return
    me = ctx.pos()
    if not me or int(ctx.used() or 0) > 15:         # (no free place in the bag: nothing to carry it in)
        return
    best = None
    for pos, (code, n) in fires(ctx).items():
        key = KEY % pos
        d = math.dist([me[0], me[-1]], [pos[0], pos[-1]])
        if d > NEAR or abs(me[1] - pos[1]) > 12 or _aside(rt, key):
            continue
        if best is None or d < best[0]:
            best = (d, pos, code, n, key)
    if best is None:
        return
    d, pos, code, n, key = best
    import routine
    argv = ["fireclear"] + [str(v) for v in pos] + ["what=" + code]
    yield IMP, routine.Deed(
        key, "снять с брошенного костра готовое: %s ×%d (%d %d %d)" % (code, n, pos[0], pos[1], pos[2]), argv,
        ok=r"took out of the fire", quiet=True, claim=True,
        done=lambda r, c, msg, key=key: _set_aside(r, key, SOON),
        fail=lambda r, c, msg, key=key: _set_aside(r, key, AGAIN))
