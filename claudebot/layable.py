"""What can be laid on the ground — the game's own answer (15.11 «Проба»: «не все вещи можно складывать на землю.
Условно сухую траву положить так не получится, важно как-то автоматически это учитывать»).

A thing put down on the ground is an item entity, and the game despawns it after a while; only what has the ground-storable
behaviour lies in a pile that stays (the block `lay` sets, Placing.cs). The mod writes the list once when the world runs —
claudebots/layable.json {"ver":1,"n":N,"codes":{"stick":"Stacking:32","bowl-blue-raw":"SingleCenter:1",…}} (Layable.cs) — and
this module answers from it:

    can_lay(code)          True / False — the game's answer; None — no list (an old mod, the server never ran): the caller's old guess
    layout(code)           «Stacking:32» (the layout and how many one cell holds) or None
    vanishes_ok(code)      the thing is MEANT to vanish when put down: flowers, soil, gravel, sand, rot, debris
    why_not(code)          one line for a resident: it does not lie on the ground, so where it goes instead
    refusal(code)          the line for a plain `drop` of it, or None (may be dropped: lays, junk, or the list is missing)
"""
import os
import re
import time

import jsonio

_cache = {"path": None, "mtime": None, "codes": None, "checked": 0.0}
RECHECK = 20.0              # seconds between looks at the file's date

# Put down on purpose to be gone: junk of the bag (bagjunk.CLASSES), rot, what nothing keeps.
MEANT = re.compile(r"^(flower-|soil-|forestfloor-|peat-|gravel-|sand-|rot$|plantdebris)")


# Firewood and logs are never put down at the feet at all: ctl and macros send them to the village's woodpile, a store or the log
# stack (woodpile.py, 27.10) — the plain-drop refusal leaves them to that.
HANDLED_ELSEWHERE = re.compile(r"^(firewood|log-|log$)")


def _path(data=None):
    if data is None:
        import ctl
        data = ctl.data_path()
    return os.path.join(data, "claudebots", "layable.json")


def codes(data=None):
    """{code: «Layout:n»} from the mod's file (read again when it changes), or None when there is none."""
    path = _path(data)
    now = time.time()
    c = _cache
    if c["path"] == path and now - c["checked"] < RECHECK:
        return c["codes"]
    try:
        mt = os.path.getmtime(path)
    except OSError:
        c.update(path=path, mtime=None, codes=None, checked=now)
        return None
    if c["path"] != path or c["mtime"] != mt:
        got = (jsonio.read(path, {}) or {}).get("codes")
        got = got if isinstance(got, dict) and got else None
        c.update(path=path, mtime=mt, codes=got)
    c["checked"] = now
    return c["codes"]


def _bare(code):
    return str(code or "").lstrip("=").split(":")[-1]


def can_lay(code, data=None):
    got = codes(data)
    if got is None:
        return None
    bare = _bare(code)
    if not bare:
        return None
    # an exact code; or a kind's start as the orders say it (`stone`, `axe`: «stone-granite» is in the list) — the tool kinds
    # and variants of one thing; a code of a thing the game does not lay has none of its own under it
    return bare in got or any(c.startswith(bare + "-") for c in got)


def layout(code, data=None):
    got = codes(data)
    return None if got is None else got.get(_bare(code))


def vanishes_ok(code):
    return bool(MEANT.match(_bare(code)))


# A store itself (a chest, a crate, a basket, a fired vessel) is not laid on the ground as a pile or put into a store: it is
# SET, as a block, by a store of the village (macros `хранилище`, storeput.py). 20.11 «Проба» e253: Лука held a chest in the bag
# for an hour — «store» said «no store with room for chest-east», `drop` «на землю не сложить… держи в сумке», and he asked
# the elder where to put it down.
STORE_ITEM = re.compile(r"^(chest|trunk|labeledchest|stationarybasket|crate|storagevessel)(-|$)")
SET_STORE = ("%s — само хранилище: его не кладут в склад и не бросают, а ставят блоком у склада деревни — `хранилище %s` "
             "(сама найдёт свободную клетку на земле рядом со складом, не на пути к погребу и не у двери, поставит и "
             "запишет складом деревни; нет клетки — скажет, почему)")


def set_hint(code):
    """The line telling that a store item is set down with `хранилище`, or '' (not a store item)."""
    bare = _bare(code)
    if not STORE_ITEM.match(bare):
        return ""
    word = {"chest": "сундук", "trunk": "сундук", "labeledchest": "сундук", "stationarybasket": "короб", "crate": "ящик",
            "storagevessel": "сосуд"}[STORE_ITEM.match(bare).group(1)]
    return SET_STORE % (bare, word)


def why_not(code, data=None):
    """«drygrass: на землю не сложить (игра не кладёт это кучкой) — брошенное пропадёт; на склад с местом или в короб» when the
    game does not lay the thing, else ''."""
    if set_hint(code):
        return set_hint(code)
    if can_lay(code, data) is not False:
        return ""
    return ("%s: на землю не сложить (игра не кладёт это кучкой) — брошенное пропадёт; клади в склад с местом, в новый короб или "
            "горшок, отдай соседу для дела, а нет — держи в сумке" % _bare(code))


def refusal(code, data=None):
    """For a plain `drop` of the agent: the line that refuses it, or None (it lays, it is meant to vanish, or no list)."""
    if vanishes_ok(code) or HANDLED_ELSEWHERE.match(_bare(code)):
        return None
    why = why_not(code, data)
    if why and set_hint(code):
        return "нельзя: " + why + "."
    return ("нельзя: " + why + ". Выбросить нарочно (брошенное пропадёт, это тебе не нужно) — `drop … force=true`.") if why else None
