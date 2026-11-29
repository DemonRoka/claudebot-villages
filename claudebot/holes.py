"""Holes in the ground of a village's middle, found in scans, to be filled level with the ground (no model call).

12–13.10 the residents dug some 60 blocks of soil out of the plaza (round the fire, under the benches, round the cellar's
shaft) for a path's tail and got stuck in their own holes; the player: «пол в деревне знатно вскопали». A column whose
top of natural ground lies lower than its neighbours' (by 1–3) is a hole; the cells up to their level are filled with
soil, as a player levels his yard. Not in a building's box, a kiln's or a fire's column, a ladder's shaft, farmland or
water, nor where something built stands (the column is skipped)."""
import re
import statistics

GROUND = re.compile(r"^(soil-|forestfloor|packeddirt|stonepath|gravel-|sand-|rock-|rawclay|clay-|peat|muddygravel|crackedrock-)")
OPEN = re.compile(r"^(air|tallgrass|frostedtallgrass|fern|tallfern|flower|snowlayer|leaves|leavesbranchy|loose|smallberry|"
                  r"fruitingbush|mushroom|sapling|tallplant|wildvine|me|unseen)")
# What a fill may go in (the build replaces it); a bush, a sapling, a mushroom stand on the ground there: no hole (13.10 a
# blackberry bush in a dip was taken for a hole, the fill refused «taken by fruitingbush»).
FILLABLE = re.compile(r"^(air|tallgrass|frostedtallgrass|fern|tallfern|flower|snowlayer)")
# Things whose column is left alone: a pit or shaft dug on purpose, a fire, a field, water.
KEEP = re.compile(r"^(ladder|pitkiln|firepit|fire|charcoalpit|farmland|crop-|water|lakeice|trapdoor|door-)")


def tops(cells, box):
    """{(x, z): y of the highest natural ground} in the scanned box [x1, y1, z1, x2, y2, z2]; a column with something
    built or kept in it (KEEP or any other non-ground solid) is None."""
    x1, y1, z1, x2, y2, z2 = box
    out = {}
    for x in range(x1, x2 + 1):
        for z in range(z1, z2 + 1):
            top = None
            for y in range(y2, y1 - 1, -1):
                c = cells.get((x, y, z), "air")
                if KEEP.match(c):
                    top = None
                    break
                if OPEN.match(c):
                    continue
                if GROUND.match(c):
                    top = y
                else:
                    top = None             # a log, a chest, a plank: something built stands here
                break
            out[(x, z)] = top
    return out


def find(cells, box, skip=(), deepest=3):
    """[[x, y, z], …] to fill with soil: under the level of a column's neighbours (the median of the eight with natural
    ground) down to its own top, at most `deepest` cells deep; `skip`: [x1, z1, x2, z2] rectangles left alone (buildings'
    boxes, the cellar), each with a cell round it. Only cells the scan shows open (air, grass, snow)."""
    t = tops(cells, box)
    out = []
    for (x, z), top in sorted(t.items(), key=lambda kv: (kv[0][1], kv[0][0])):
        if top is None or any(a - 1 <= x <= c + 1 and b - 1 <= z <= d + 1 for a, b, c, d in skip):
            continue
        ring = [t.get((x + dx, z + dz)) for dx in (-1, 0, 1) for dz in (-1, 0, 1) if dx or dz]
        ring = [v for v in ring if v is not None]
        if len(ring) < 4:
            continue                       # at the box's edge or among buildings: not enough to judge by
        level = int(statistics.median_low(ring))
        if not 1 <= level - top <= deepest:
            continue
        cells_up = [(x, y, z) for y in range(top + 1, level + 1)]
        if all(FILLABLE.match(cells.get(c, "air")) for c in cells_up):
            out += [list(c) for c in cells_up]
    return out
