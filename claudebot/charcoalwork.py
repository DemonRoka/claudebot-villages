"""Observe a charcoal pit in the world; wall-clock estimates cannot certify its contents."""
import re
import time

from sitework import bounds, scan_cells

# What a pit is covered with — not a stranger's block. The ring is soil, but the mod closes the lid's top with any firm block
# from the bag that does not burn (Charcoal.cs: soil or stone, not falling), and grass and snow come on it while it burns.
# 19.10 e398 Твердислав had packeddirt in the bag for the paths: the top 504831 117 514936 was packeddirt, the ready pit
# read «obstructed» for an hour, nobody opened it, and the headman Ратибор dug the charcoal out by hand.
COVER = re.compile(r"^(soil-|forestfloor|packeddirt|drypackeddirt|rammed-|cobblestone-|rock-|stonebricks-|claybricks-|"
                   r"mudbricks-|clay-|peat-)")
GROWN = re.compile(r"^(snowlayer|tallgrass-|frostedtallgrass-|flower-|fern-|mushroom-|tallplant-|wildcrop|sapling-|grass-)")
# The burnt pit opened as a player does: the cover over the piles dug off, then the charcoal (dig's only=, substrings).
DIG = "soil-|forestfloor|packeddirt|rammed-|cobblestone-|rock-|stonebricks-|claybricks-|mudbricks-|clay-|peat-|charcoalpile-"


def area(pit):
    return bounds([pit[key] for key in ("a", "b", "lid", "top")])


def inside(message, pit):
    """{(x, y, z): code} of the pit's box in a scan (air left out)."""
    if any("?" in row for row in message.splitlines() if row.startswith("  ")):
        raise ValueError("неизвестный блок в осмотре угольной ямы")
    cells = scan_cells(message)
    box = area(pit)
    return {pos: code.removeprefix("game:") for pos, code in cells.items()
            if all(box[i] <= pos[i] <= box[i + 3] for i in range(3))}


def strangers(cells):
    """The blocks of the box that are neither the pit's cover, nor grown on it, nor its charcoal: {pos: code}."""
    return {pos: code for pos, code in cells.items() if code != "air" and not code.startswith("charcoalpile-")
            and not COVER.match(code) and not GROWN.match(code)}


def classify(message, pit):
    cells = inside(message, pit)
    values = set(cells.values())
    if "unseen-body" in values:
        raise ValueError("житель закрывает угольную яму")
    if any(code.startswith("charcoalpit") for code in values):
        return "burning"
    if any(code == "firewood" or code.startswith("firewood-") for code in values):
        return "fuel-without-fire"
    if strangers(cells):
        return "obstructed"
    if any(code.startswith("charcoalpile-") for code in values):
        return "ready"
    # Spent. Earth or grass back in the piles' cells (20.10 09:47 e398: the plaza's fill put soil in Твердислав's pit the
    # headman had dug out) is dug out by the next laying (charpit-pile replace=true, e77).
    return "empty"


def why(message, pit, status):
    """What the keeper is told of a pit it does not open."""
    if status == "fuel-without-fire":
        return "остались дрова без действующей угольной печи"
    try:
        odd = strangers(inside(message, pit))
    except ValueError:
        odd = {}
    if odd:
        return "в яме чужие блоки: " + "; ".join("%s %s" % (" ".join(map(str, p)), c) for p, c in sorted(odd.items())[:4])
    return "изменились блоки ямы"


def observe(ctx, rt, pit, put):
    """One small scan at most every two minutes while burning, with persisted timing and issue notifications."""
    import routine as r
    if pit.get("inPit"):
        # The keeper's own body hides the cell it stands in (air or a pile of a few layers): out past the ring first, as a
        # player steps back to look (e398 stand: after the dig it stood in the second pile's hole, «@» in every look).
        a, b = pit["a"], pit["b"]
        x, z = a[0] - 2 * (b[0] - a[0]), a[2] - 2 * (b[2] - a[2])
        return r.Deed("charpit-away", "отойти от угольной ямы, чтобы её осмотреть",
                      ["goto", "x=%d" % x, "z=%d" % z, "near=1.5"], night=True, quiet=True,
                      done=lambda rr, c, msg: put(inPit=False, nextCheck=0), fail=lambda rr, c, msg: put(inPit=False))
    if time.time() < pit.get("nextCheck", 0):
        return None

    def checked(rr, c, message):
        now = time.time()
        try:
            status = classify(message or "", pit)
        except ValueError:
            own = any("@" in row for row in (message or "").splitlines() if row.startswith("  "))
            put(nextCheck=now + 30, checked=False, inPit=own)
            return
        if status == "burning":
            put(nextCheck=now + 120, checked=False, observation=status)
        elif status == "ready":
            put(nextCheck=now + 120, checked=True, observation=status)
        elif status == "empty":
            put(state="dug", laid=[], checked=False, observation=status, nextCheck=0)
            rr.note("угольная яма пуста: сбор завершён, место сохранено для следующей закладки")
        else:
            put(nextCheck=now + 300, checked=False, observation=status)
            if now - pit.get("issueAsked", 0) >= 600:
                put(issueAsked=now)
                rr.ask(None, "Угольная яма у %s требует осмотра: %s. Не вскрываю и не считаю уголь готовым." %
                       (pit["a"], why(message or "", pit, status)), important=True)

    return r.Deed("charpit-look", "проверить фактическое состояние угольной ямы",
                  ["scan", "box=" + ",".join(map(str, area(pit)))], night=True, quiet=True, done=checked)
