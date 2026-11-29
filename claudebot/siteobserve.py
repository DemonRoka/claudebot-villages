"""Step off a cell hidden by the worker before verifying a physical work plan."""
import math
import re
import time

from sitework import bounds, scan_bounds


def approach(ctx, phase, prefix):
    """Return to the vicinity before inspecting a site whose chunks may have unloaded."""
    import routine as r
    here = ctx.pos()
    if not here:
        return None
    box = bounds(phase["cells"])
    nearest = [max(box[0], min(box[3], here[0])), max(box[2], min(box[5], here[-1]))]
    if math.dist([here[0], here[-1]], nearest) <= 32:
        return None
    # Stay outside the work footprint. Let travel resolve the current terrain height
    # and its existing routing handle known buildings; excavation may have changed Y.
    for index, low, high in ((0, box[0], box[3]), (1, box[2], box[5])):
        coordinate = here[0] if index == 0 else here[-1]
        if coordinate < low:
            nearest[index] = low - 4
        elif coordinate > high:
            nearest[index] = high + 4
    return r.Deed(prefix + "-approach", "вернуться к участку: " + phase["label"],
                  ["travel", ",".join(str(int(v)) for v in nearest)], quiet=True, night=True)


def self_position(message):
    header = re.search(r"columns x (-?\d+)\.\..*?rows z (-?\d+)\.\.", message)
    if not header:
        return None
    x0, z0 = int(header[1]), int(header[2])
    y, z = None, z0
    for line in message.splitlines():
        if re.fullmatch(r"y=-?\d+", line.strip()):
            y, z = int(line.strip()[2:]), z0
        elif y is not None and line.startswith("  "):
            if "@" in line:
                return [x0 + line.strip().index("@"), y, z]
            z += 1
    return None


def schedule(phase, observed, message, state):
    """Use only scanned, supported air cells, outside the set this phase is verifying."""
    here = self_position(message)
    targets = {tuple(cell[:3]) for cell in phase["cells"]}
    if here is None or tuple(here) not in targets:
        return False  # a player or somebody else must move; do not shuffle the worker pointlessly
    box, choices = scan_bounds(phase), []
    bad = [row for row in state.get("inspectionBad", []) if row["until"] > time.time()]
    state["inspectionBad"] = bad
    for x in range(box[0], box[3] + 1):
        for z in range(box[2], box[5] + 1):
            for y in range(max(box[1] + 1, here[1] - 1), min(box[4] - 1, here[1] + 1) + 1):
                foot, head, under = (x, y, z), (x, y + 1, z), (x, y - 1, z)
                if foot in targets or head in targets or (phase["kind"] in ("dig", "delegate") and under in targets):
                    continue
                if observed.get(foot, "air") != "air" or observed.get(head, "air") != "air":
                    continue
                if not re.match(r"^(?:game:)?(?:soil-|forestfloor|rock-|cobblestone-|packeddirt$)", observed.get(under, "air")):
                    continue
                point = [x + 0.5, y, z + 0.5]
                distance = math.dist([here[0] + 0.5, here[1], here[2] + 0.5], point)
                if distance > 8 or any(row["point"] == point for row in bad):
                    continue
                choices.append((distance, abs(y - here[1]), point))
    if not choices:
        return False
    state["inspectionMove"] = min(choices)[2]
    state["inspectionBlockedCell"] = here
    return True


def move(phase, state, prefix):
    import routine as r
    point = state.get("inspectionMove")
    if not point:
        return None

    def moved(rr, ctx, message):
        state.pop("inspectionMove", None)
        state.pop("remaining", None)
        rr.st["aside"].pop(prefix + "-scan", None)

    def failed(rr, ctx, message):
        moved(rr, ctx, message)
        state["inspectionBad"] = (state.get("inspectionBad", []) + [{"point": point, "until": time.time() + 300}])[-8:]
        rr.st["aside"][prefix + "-scan"] = time.time() + 30

    return r.Deed(prefix + "-step-aside", "отойти с проверяемой клетки: " + phase["label"],
                  ["goto", "x=%s" % point[0], "y=%s" % point[1], "z=%s" % point[2], "near=0.1"],
                  done=moved, fail=failed, quiet=True, night=True)
