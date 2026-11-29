"""Distances between points of the world in one place (stage В of docs/audit-2026-11-28-code.md, 28.11.2026).

The lowest layer of the project: imports only the standard library. A point is a list [x, y, z] (or [x, z]); the world's
vertical axis is the MIDDLE one, so «horizontal» means the first and the LAST coordinate.

    flat(a, b)            horizontal Euclid distance, x and z (the first and the last coordinate): the usual «how far»
    flat_or(a, b, far)    the same, `far` when a point is missing (empty list / None)
    dist3(a, b)           Euclid in three dimensions [x, y, z]; a two-number point [x, z] has y = 0
    cheb(a, b)            Chebyshev (the greater of |dx|, |dz|) of the first two numbers: grid cells, chunks, squares
    box_flat(box, p)      horizontal distance from a point to a box [x1, y1, z1, x2, y2, z2] (the far corner included, so +1)

The old copies kept their own guards (a missing point → 1e9, 0, None); the guards stay with the callers, or use flat_or.
"""
import math


def flat(a, b):
    """Horizontal Euclid distance between two points: [x, y, z] or [x, z] (the first and the last number)."""
    return math.dist((a[0], a[-1]), (b[0], b[-1]))


def flat_or(a, b, default=1e9):
    """flat(a, b), or `default` when either point is missing."""
    return flat(a, b) if a and b else default


def dist3(a, b):
    """Euclid distance in three dimensions; a point of two numbers [x, z] counts as [x, 0, z]."""
    return math.dist((a[0], a[1] if len(a) > 2 else 0, a[-1]), (b[0], b[1] if len(b) > 2 else 0, b[-1]))


def cheb(a, b):
    """Chebyshev distance of the first two numbers: max(|dx|, |dz|) — squares, chunks, rings round a centre."""
    return max(abs(a[0] - b[0]), abs(a[1] - b[1]))


def box_flat(box, p):
    """Horizontal distance from the point p to the box [x1, y1, z1, x2, y2, z2] (the corners are cells: the far side is
    x2 + 1 / z2 + 1); 0 inside it."""
    dx = max(box[0] - p[0], 0, p[0] - box[3] - 1)
    dz = max(box[2] - p[2], 0, p[2] - box[5] - 1)
    return math.hypot(dx, dz)
