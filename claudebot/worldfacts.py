"""What the world is like for a resident, by the admin's switches — facts the turn may tell as facts (22.11, the night audit).

peaceful(data): the switch «⚔ Мобы на жителей» (claudebots/bots.json "hostileToBots", AsPlayer.cs) is off. Then the
game's hunters keep only "player" among their targets and a resident's body is "playerbot" (on: "player"): a wolf, a bear, a hyena, a
boar, a wild ram, the drifters and the other monsters never start a fight with a resident, by day or by night — they
strike one who struck them or their herd (retaliateAttacks, alarmherdondamage; docs/game-facts.md), the body strikes back
(Defense.cs) and backs off from one stronger than it (Beasts.cs Outmatches). A missing file or key: not known — not
peaceful (nothing is changed by it).
"""
import os
import re
import threading
import time

import jsonio

CACHE_S = 5                     # seconds a read of bots.json holds (the admin's switch is followed at once)
# SOUL.md's two kinds of words of the world's creatures, inline: <!--мирно-->…<!--/мирно--> and <!--угроза-->…<!--/угроза-->
BLOCK = re.compile(r"<!--(мирно|угроза)-->(.*?)<!--/\1-->", re.S)

_LOCK = threading.Lock()
_CACHE = {}                     # data folder -> (read at, peaceful)


def _read(data):
    m = jsonio.read(os.path.join(data, "claudebots", "bots.json"), {}, kind=dict)
    return m.get("hostileToBots") is False


def peaceful(data, now=None):
    """The world's creatures start no fight with a resident: hostileToBots is false (missing — not peaceful)."""
    if not data:
        return False
    now = time.time() if now is None else now
    with _LOCK:
        hit = _CACHE.get(data)
        if hit and 0 <= now - hit[0] < CACHE_S:
            return hit[1]
    value = _read(data)
    with _LOCK:
        _CACHE[data] = (now, value)
    return value


def blocks(text, calm):
    """A template with its «мирно» words when calm (peaceful), its «угроза» words else — the other kind dropped, the
    marks gone (inline: the text round them is kept as it stands)."""
    return BLOCK.sub(lambda m: m.group(2) if (m.group(1) == "мирно") == bool(calm) else "", text)


def forget():
    """Drop the cached reads (a test that rewrites the file)."""
    with _LOCK:
        _CACHE.clear()
