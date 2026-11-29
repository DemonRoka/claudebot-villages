"""A bag in the bag is put on at once (14.11 «Проба» Путята: a reed basket given at spawn lay in his bag for ten minutes
with «сумок надето 0 из 4» while he walked to the clay with 16 places full; his agent's `storeall` then took the basket to a
store). The routine's `wear` (routine.py) did it only on the autopilot's pass; a soul resident busy in an occupation never
came to it. Now it is a node of the tree for every resident, soul or routine (lifetree.PROVIDERS):

    nodes(ctx, rt)        (importance, Deed) — routine.wear's deed (a free place for bags: the biggest bag in the bag; all
                          four taken: swap for a bigger one), above the occupation's seven so it is not put off to evening
"""
IMP_WEAR = 7.7          # lifetree: just above the occupation (7) and the shed of a full bag's seeds (7.6)


def nodes(ctx, rt):
    import routine
    for d in routine.wear(ctx, rt):
        yield IMP_WEAR, d
